"""Focus Switch 精简微内核主入口。

核心职责（最小化）：
1. 采集 PC 鼠标意识活动区 + 后台进程/可见窗口 + Android 局域网状态
2. 运行可训练双端混合行为预测器，并记录标准化时间线（data/behavior_events.jsonl）
3. 运行精简悬浮桌宠（猫哈气 + 准/不准反馈训练）
4. 通过 PluginManager 动态加载 `plugins/` 中的开源扩展插件（复盘规划、云端同步、壁纸遮障、AI 语义）
"""

from __future__ import annotations

import argparse
import queue
import threading
import time
from datetime import datetime
from pathlib import Path

from . import win_bridge
from .config import AIConfig, AppConfig, load_config
from .detector import AISemanticClassifier, BehaviorDetector
from .event_store import BehaviorEventStore
from .fusion_trainer import FusionPrediction, HybridFusionEngine, OnlineFusionLearner
from .mobile_server import MobileTelemetryServer, MobileTelemetryStore
from .pet_ui import DesktopCatPet
from .plugin_sdk import PluginContext, PluginManager


class FocusSwitchApp:
    """微内核应用：自身保持精简，将壁纸遮障、复盘规划、云端同步、AI 判别全部委托给插件。"""

    def __init__(self, config_path: Path, tasks_path: Path) -> None:
        self.config_path = config_path
        self.tasks_path = tasks_path
        self.cfg: AppConfig = load_config(config_path)
        self.data_dir = self.cfg.resolve_path("data")

        self.event_store = BehaviorEventStore(
            self.cfg.resolve_path(self.cfg.pet.behavior_events_file),
            device_id=self.cfg.device_id,
        )
        self.plugin_manager = PluginManager(
            plugins_dir=self.cfg.resolve_path(self.cfg.plugins_dir),
            log_fn=self._log,
        )

        # 核心检测器保持纯离线本地化；若启用了 ai_semantic 插件，则通过插件钩子接入 AI
        self.detector = BehaviorDetector(
            det_cfg=self.cfg.detection,
            ai_cfg=AIConfig(enabled=False, min_dwell_seconds_before_ai=self.cfg.ai.min_dwell_seconds_before_ai),
            external_classifier=self.plugin_manager.classify_gray_window,
        )
        self.learner = OnlineFusionLearner(
            weights_path=self.cfg.resolve_path(self.cfg.pet.model_weights_file),
            log_path=self.cfg.resolve_path(self.cfg.pet.training_log_file),
        )
        self.fusion = HybridFusionEngine(
            det_cfg=self.cfg.detection,
            pet_cfg=self.cfg.pet,
            detector=self.detector,
            learner=self.learner,
        )

        self.zone_tracker = win_bridge.ConsciousZoneTracker(
            window_seconds=25.0,
            ignore_titles={DesktopCatPet.PET_TITLE, self.cfg.pet.name},
        )
        self._latest_zone: win_bridge.ConsciousZoneSnapshot | None = None
        self._zone_lock = threading.Lock()

        self.mobile_store = MobileTelemetryStore(self.cfg.mobile_telemetry)
        self.mobile_server = MobileTelemetryServer(
            cfg=self.cfg.mobile_telemetry,
            store=self.mobile_store,
            status_provider=self._api_fusion_status,
        )

        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._stop_event = threading.Event()
        self._paused_monitoring = threading.Event()
        self._hotkey_listener: win_bridge.GlobalHotkeyListener | None = None
        self._sampler_thread: threading.Thread | None = None
        self._monitor_thread: threading.Thread | None = None
        self._pet: DesktopCatPet | None = None
        self._last_snapshot_log_ts: float = 0.0

    def _log(self, msg: str) -> None:
        now_str = datetime.now().strftime("%H:%M:%S")
        print(f"[{now_str}] {msg}", flush=True)

    def load_plugins(self) -> None:
        def _make_ctx(plugin_id: str) -> PluginContext:
            return PluginContext(
                config=self.cfg,
                base_dir=self.cfg.base_dir,
                data_dir=self.data_dir,
                plugin_config=self.cfg.plugin_configs.get(plugin_id, {}),
                log=self._log,
                get_tk_root=lambda: self._pet.root if self._pet else None,
                hide_pet=self._pause_for_plugin_ui,
                restore_pet=self._resume_after_plugin_ui,
                show_toast=lambda text: self._pet.show_toast(text) if self._pet else self._log(text),
                reset_fusion_state=self.fusion.reset_after_break,
                get_training_stats=self.learner.get_stats,
            )

        self.plugin_manager.discover_and_load(self.cfg.enabled_plugins, _make_ctx)

        # 桥接 daily_planner、idea_inbox 与局域网手机双 Tab 服务，保证三处实时共用同一份笔记和项目库
        daily_p = self.plugin_manager.get("daily_planner")
        idea_p = self.plugin_manager.get("idea_inbox")

        if idea_p is not None and getattr(idea_p, "repo", None) is not None:
            self.mobile_server.notes_repo = idea_p.repo  # type: ignore[attr-defined]
            if daily_p is not None:
                daily_p.attach_notes_bridge(  # type: ignore[attr-defined]
                    idea_p.repo,  # type: ignore[attr-defined]
                    cloud_sync_fn=lambda: idea_p.sync_cloud_notes(silent=True),  # type: ignore[attr-defined]
                )
                idea_p.set_open_tab_callback(  # type: ignore[attr-defined]
                    lambda: daily_p.open_daily_checkin(initial_tab="notes")  # type: ignore[attr-defined]
                )
        elif daily_p is not None and getattr(daily_p, "_notes_repo", None) is not None:
            self.mobile_server.notes_repo = daily_p._notes_repo  # type: ignore[attr-defined]

        if daily_p is not None and getattr(daily_p, "_repo", None) is not None:
            self.mobile_server.plans_provider = lambda: daily_p._repo.load().to_dict()  # type: ignore[attr-defined]
            self.mobile_server.plans_bumper = lambda pid, delta: daily_p.record_progress_step(pid, delta)  # type: ignore[attr-defined]

    def _pause_for_plugin_ui(self) -> None:
        self._paused_monitoring.set()
        if self._pet is not None:
            self._pet.hide_for_break()

    def _resume_after_plugin_ui(self) -> None:
        self._paused_monitoring.clear()
        if self._pet is not None:
            self._pet.restore_after_break()

    def _on_hotkey(self) -> None:
        if not self._paused_monitoring.is_set():
            self._events.put(("hotkey", "全局快捷键触发"))

    def _api_fusion_status(self) -> dict:
        pred = self.fusion.last_prediction
        stats = self.learner.get_stats()
        return {
            "probability": round(pred.probability, 3) if pred else 0.0,
            "mood": pred.mood if pred else "calm",
            "context_summary": pred.context_summary if pred else "",
            "trained_samples": stats.total_samples,
            "recent_precision": stats.recent_precision,
            "loaded_plugins": [p.plugin_id for p in self.plugin_manager.plugins],
        }

    def _inspector_status_dict(self) -> dict:
        pred = self.fusion.last_prediction
        mob = self.mobile_store.get_current()
        stats = self.learner.get_stats()

        with self._zone_lock:
            zone = self._latest_zone

        if zone and zone.conscious_window.process_name:
            op_txt = "活跃操作中" if zone.is_actively_operating else "静止/被动观看"
            conscious_txt = (
                f"{zone.conscious_window.process_name} — {zone.conscious_window.title[:40] or '无标题'}\n"
                f"最近 25 秒鼠标移动 {zone.mouse_moves} 次 / 点击 {zone.mouse_clicks} 次（{op_txt}）"
            )
        else:
            conscious_txt = "正在采集鼠标意识活动区..."

        if mob.is_fresh and mob.screen_on:
            mobile_txt = f"在线 · 前台 App：{mob.app_name or mob.package_name}（分类：{mob.category}，心跳 {self.mobile_store.total_heartbeats}）"
        else:
            mobile_txt = f"当前未活跃或未接入上报（历史心跳 {self.mobile_store.total_heartbeats} 次）"

        if pred:
            pct = int(round(pred.probability * 100))
            fusion_txt = (
                f"沉迷概率：{pct}%（阈值 {int(self.cfg.pet.hiss_probability_threshold * 100)}%） | "
                f"趋势：{pred.trend_minutes:.1f} 分钟\n"
                f"主因：{'；'.join(pred.reasons[:2])}"
            )
        else:
            fusion_txt = "等待首次采样..."

        prec_txt = (
            f"{int(round(stats.recent_precision * 100))}%"
            if stats.recent_precision is not None
            else "待积累"
        )
        stats_txt = (
            f"已反馈 {stats.total_samples} 次（准 {stats.accurate_count} / 不准 {stats.inaccurate_count} / 放松 {stats.neutral_count}） | "
            f"近期准确率：{prec_txt}"
        )

        loaded_names = ", ".join(p.plugin_id for p in self.plugin_manager.plugins) or "无（纯核心）"
        cloud_p = self.plugin_manager.get("cloud_sync")
        cloud_status = getattr(cloud_p, "last_sync_status", "未加载") if cloud_p else "未加载"
        plugins_txt = f"已加载：{loaded_names}\n云端同步：{cloud_status}"

        endpoint_txt = (
            f"MacroDroid 上报：POST {self.mobile_server.endpoint_url()}\n"
            f"手机双Tab速记网页：{self.mobile_server.mobile_notes_url()}"
            if self.cfg.mobile_telemetry.enabled
            else "手机端遥测服务未开启"
        )

        return {
            "conscious": conscious_txt,
            "mobile": mobile_txt,
            "fusion": fusion_txt,
            "stats": stats_txt,
            "plugins": plugins_txt,
            "endpoint": endpoint_txt,
        }

    def _record_event(self, event_type: str, pred: FusionPrediction, feedback: str = "") -> dict:
        mob = self.mobile_store.get_current()
        payload = {
            "conscious_process": pred.conscious_process,
            "conscious_title": pred.conscious_title,
            "mobile_app": pred.mobile_app,
            "mobile_category": mob.category if mob.is_fresh else "offline",
            "probability": round(pred.probability, 4),
            "mood": pred.mood,
            "feedback": feedback,
            "context_summary": pred.context_summary,
            "reasons": pred.reasons,
            "features": {k: round(v, 4) for k, v in pred.features.items() if abs(v) > 1e-4},
        }
        rec = self.event_store.append(event_type, payload)
        self.plugin_manager.emit_behavior_event(rec)
        return rec

    def _conscious_sampler_loop(self) -> None:
        while not self._stop_event.is_set():
            if not self._paused_monitoring.is_set():
                try:
                    snap = self.zone_tracker.sample_live()
                    with self._zone_lock:
                        self._latest_zone = snap
                except Exception:
                    pass
            self._stop_event.wait(0.45)

    def _fusion_monitor_loop(self) -> None:
        interval = max(2, self.cfg.detection.poll_interval_seconds)
        exclude_titles = {DesktopCatPet.PET_TITLE, self.cfg.pet.name}
        while not self._stop_event.is_set():
            if self.cfg.detection.enabled and not self._paused_monitoring.is_set():
                try:
                    with self._zone_lock:
                        zone = self._latest_zone
                    if zone is None:
                        zone = self.zone_tracker.sample_live()
                        with self._zone_lock:
                            self._latest_zone = zone

                    bg_procs = win_bridge.list_running_processes()
                    vis_wins = win_bridge.list_visible_windows(exclude_titles=exclude_titles)
                    mob_state = self.mobile_store.get_current()
                    idle = win_bridge.get_idle_seconds()

                    pred = self.fusion.evaluate(
                        conscious_zone=zone,
                        background_processes=bg_procs,
                        visible_windows=vis_wins,
                        mobile=mob_state,
                        idle_seconds=idle,
                    )
                    self.plugin_manager.emit_prediction(pred)

                    # 定期落盘结构化行为快照（用于复盘与云端数据分析）
                    now_ts = time.time()
                    if (now_ts - self._last_snapshot_log_ts) >= max(
                        10, self.cfg.pet.snapshot_log_interval_seconds
                    ):
                        self._last_snapshot_log_ts = now_ts
                        self._record_event("snapshot", pred)

                    self._events.put(("pet_update", pred))
                    if pred.should_hiss:
                        self._record_event("hiss", pred)
                        self.plugin_manager.emit_hiss(pred)
                        self._events.put(("pet_hiss", pred))
                except Exception as exc:
                    self._log(f"混合监测异常（已忽略）: {exc}")
            self._stop_event.wait(interval)

    def _make_simulated_hiss(self) -> FusionPrediction:
        if self.fusion.last_prediction is not None:
            p = self.fusion.last_prediction
            return FusionPrediction(
                probability=max(0.78, p.probability),
                mood="hiss",
                should_hiss=True,
                reasons=p.reasons or ["模拟测试：电脑后台直播 + 手机正在刷推特(X)"],
                features=p.features or {"cross_pc_media_mobile_ent": 1.0, "mobile_entertainment": 1.0},
                context_summary=p.context_summary or "PC意识区=chrome.exe(直播间) | 手机=X(entertainment)",
                conscious_process=p.conscious_process or "chrome.exe",
                conscious_title=p.conscious_title or "模拟测试窗口",
                mobile_app=p.mobile_app or "X",
                trend_minutes=max(5.0, p.trend_minutes),
            )
        return FusionPrediction(
            probability=0.84,
            mood="hiss",
            should_hiss=True,
            reasons=["跨屏叠加：电脑看直播/视频 + 手机刷推/刷屏", "娱乐/分心趋势已持续一段时间"],
            features={
                "pc_bg_stream_visible": 1.0,
                "mobile_entertainment": 1.0,
                "cross_pc_media_mobile_ent": 1.0,
                "trend_ratio": 0.6,
            },
            context_summary="PC意识区=chrome.exe(某直播间) | 手机=X(entertainment)",
            conscious_process="chrome.exe",
            conscious_title="某直播间 - 哔哩哔哩",
            mobile_app="X",
            trend_minutes=5.2,
        )

    def _start_background_services(self) -> None:
        self._hotkey_listener = win_bridge.GlobalHotkeyListener(self.cfg.hotkey, self._on_hotkey)
        if self._hotkey_listener.start():
            self._log(f"全局快捷键已就绪：{self.cfg.hotkey.upper()}")

        if self.mobile_server.start():
            self._log(
                f"Android 遥测服务已启动：POST {self.mobile_server.endpoint_url()} "
                f"(X-Focus-Token: {self.cfg.mobile_telemetry.auth_token})"
            )

        self._sampler_thread = threading.Thread(
            target=self._conscious_sampler_loop, daemon=True, name="ConsciousZoneSampler"
        )
        self._sampler_thread.start()

        if self.cfg.detection.enabled:
            self._monitor_thread = threading.Thread(
                target=self._fusion_monitor_loop, daemon=True, name="FusionMonitor"
            )
            self._monitor_thread.start()

    def run_pet_mode(self, test_hiss_immediately: bool = False) -> None:
        self.load_plugins()
        self._start_background_services()

        def _poll_events() -> None:
            while True:
                try:
                    kind, payload = self._events.get_nowait()
                except queue.Empty:
                    break

                if kind == "hotkey":
                    self.plugin_manager.dispatch_hotkey(str(payload))
                elif kind == "pet_update" and isinstance(payload, FusionPrediction):
                    if payload.mood != "hiss":
                        pet.set_mood(payload.mood)
                elif kind == "pet_hiss" and isinstance(payload, FusionPrediction):
                    self._log(f"桌宠猫哈气 ({int(payload.probability * 100)}%): {payload.context_summary}")
                    pet.trigger_hiss_prompt(payload)

        def _on_feedback(pred: FusionPrediction, feedback: str):
            stats = self.fusion.apply_user_feedback(pred, feedback)
            rec = self._record_event("feedback", pred, feedback=feedback)
            self.plugin_manager.emit_feedback(pred, feedback, stats, rec)
            self._log(f"记录训练反馈 [{feedback}] | 累计 {stats.total_samples} 次")
            return stats

        pet = DesktopCatPet(
            config=self.cfg,
            on_feedback=_on_feedback,
            on_simulate_hiss=self._make_simulated_hiss,
            status_snapshot_provider=self._inspector_status_dict,
            poll_tick_callback=_poll_events,
            on_quit=self.shutdown,
            plugin_menu_items=self.plugin_manager.collect_menu_items(),
            post_accurate_actions=self.plugin_manager.collect_post_accurate_actions(),
            hiss_hints_provider=self.plugin_manager.collect_hiss_hints,
        )
        self._pet = pet
        if test_hiss_immediately:
            pet.root.after(700, lambda: pet.trigger_hiss_prompt(self._make_simulated_hiss()))
        else:
            pet.root.after(300, self.plugin_manager.emit_pet_ready)

        self._log("精简桌面守护猫已上线（右键可调用已安装的预期管理/复盘/云端同步/休息遮障插件）。")
        pet.run()

    def shutdown(self) -> None:
        self._stop_event.set()
        if self._hotkey_listener:
            self._hotkey_listener.stop()
        self.mobile_server.stop()
        self.plugin_manager.unload_all()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Focus Switch — 开源可训练桌面猫宠（微内核 + 插件化）")
    default_root = Path(__file__).resolve().parent.parent
    parser.add_argument("--config", type=Path, default=default_root / "config.json")
    parser.add_argument("--tasks", type=Path, default=default_root / "tasks.json")
    parser.add_argument("--test-hiss", action="store_true", help="启动桌宠并立即模拟一次猫哈气训练")
    parser.add_argument("--checkin", action="store_true", help="打开「今日预期 & 项目/ToDo」与灵感双 Tab 窗口")
    parser.add_argument("--notes", action="store_true", help="直接打开「灵感速记 → Obsidian」标签页")
    parser.add_argument("--trigger-now", action="store_true", help="直接调用 environment_break 插件切换环境")
    parser.add_argument("--review", type=int, nargs="?", const=1, help="生成最近 N 天行为复盘与计划报告（默认 1 天）")
    parser.add_argument("--sync-cloud", action="store_true", help="立即将本地行为数据增量同步到云端")
    parser.add_argument("--export-csv", action="store_true", help="将行为时间线导出为 CSV 文件")
    parser.add_argument("--test-ai", action="store_true", help="测试 AI 语义分类接口")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if args.test_ai:
        clf = AISemanticClassifier(cfg.ai)
        if not clf.is_available():
            print("AI 未配置：请设置环境变量 FOCUS_AI_API_KEY 或配置本地 Ollama。")
            return 1
        for title in ("【速写基础】如何画人物动态 - 哔哩哔哩", "英雄联盟下饭集锦 - 哔哩哔哩"):
            print(title, "->", clf.classify("chrome.exe", title, [title], 100.0, 22))
        return 0

    app = FocusSwitchApp(args.config, args.tasks)
    if args.checkin or args.notes:
        app.load_plugins()
        plugin = app.plugin_manager.get("daily_planner")
        if plugin is None:
            print("未启用 daily_planner 插件。")
            return 1
        plugin.open_daily_checkin(initial_tab="notes" if args.notes else "plans")  # type: ignore[attr-defined]
        app.shutdown()
        return 0

    if args.review is not None:
        app.load_plugins()
        plugin = app.plugin_manager.get("review_planner")
        if plugin is None:
            print("未启用 review_planner 插件。")
            return 1
        report_path = plugin.generate_report(days=args.review)  # type: ignore[attr-defined]
        print(f"已生成复盘报告：{report_path}")
        app.shutdown()
        return 0

    if args.sync_cloud:
        app.load_plugins()
        plugin = app.plugin_manager.get("cloud_sync")
        if plugin is None:
            print("未启用 cloud_sync 插件。")
            return 1
        ok, msg = plugin.sync_now(silent=True)  # type: ignore[attr-defined]
        print(f"云端同步结果: ok={ok} | {msg}")
        app.shutdown()
        return 0 if ok else 1

    if args.export_csv:
        app.load_plugins()
        plugin = app.plugin_manager.get("cloud_sync")
        if plugin is None:
            print("未启用 cloud_sync 插件。")
            return 1
        out = plugin.export_csv()  # type: ignore[attr-defined]
        print(f"已导出 CSV：{out}")
        app.shutdown()
        return 0

    if args.trigger_now:
        app.load_plugins()
        app.plugin_manager.dispatch_hotkey("手动点击「一键脱离环境」")
        app.shutdown()
        return 0

    app.run_pet_mode(test_hiss_immediately=args.test_hiss)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
