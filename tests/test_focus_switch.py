"""Focus Switch 核心与开源插件全链路自动化单元测试。"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from focus_switch.android_sync import AndroidSyncClient
from focus_switch.config import (
    AIConfig,
    AndroidSyncConfig,
    MobileTelemetryConfig,
    load_config,
    load_tasks,
)
from focus_switch.detector import (
    AISemanticClassifier,
    BehaviorDetector,
    ClassificationResult,
    _extract_json_object,
    normalize_title,
)
from focus_switch.event_store import BehaviorEventStore
from focus_switch.fusion_trainer import HybridFusionEngine, OnlineFusionLearner
from focus_switch.guard import CooldownGuard
from focus_switch.mobile_server import MobileTelemetryServer, MobileTelemetryStore
from focus_switch.next_step import generate_next_step_text, pick_handoff_options
from focus_switch.notes_store import NotesRepository
from focus_switch.plugin_sdk import PluginContext, PluginManager
from focus_switch.win_bridge import (
    ActiveWindow,
    ConsciousZoneTracker,
    MOD_ALT,
    MOD_CONTROL,
    parse_hotkey,
)


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class StubAIClassifier(AISemanticClassifier):
    def __init__(self, mapping: dict[str, ClassificationResult]) -> None:
        super().__init__(AIConfig(enabled=True, api_key="dummy"))
        self.mapping = mapping
        self.calls: int = 0

    def classify(self, process_name, title, recent_titles, idle_seconds, hour):
        self.calls += 1
        for key, res in self.mapping.items():
            if key in title:
                return res
        return ClassificationResult("neutral", 0.5, "stub", "ai")


class TestFocusSwitch(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(__file__).resolve().parent.parent
        self.cfg = load_config(self.root / "config.json")
        self.custom_queue, self.presets = load_tasks(self.root / "tasks.json")

    def test_config_and_tasks_load(self) -> None:
        self.assertEqual(self.cfg.run_mode, "pet_train")
        self.assertEqual(self.cfg.hotkey, "ctrl+alt+r")
        self.assertEqual(self.cfg.vault_dir, "vault")
        self.assertFalse(self.cfg.detection.enabled)
        self.assertIn("environment_break", self.cfg.enabled_plugins)
        self.assertGreaterEqual(len(self.custom_queue), 2)
        self.assertGreaterEqual(len(self.presets), 4)

    def test_hotkey_parser(self) -> None:
        mods, vk = parse_hotkey("ctrl+alt+r")
        self.assertTrue(mods & MOD_CONTROL)
        self.assertTrue(mods & MOD_ALT)
        self.assertEqual(vk, ord("R"))
        with self.assertRaises(ValueError):
            parse_hotkey("ctrl+alt")

    def test_extract_json_object_and_normalize(self) -> None:
        raw = '```json\n{"state": "learning", "confidence": 0.9, "reason": "网课"}\n```'
        self.assertEqual(_extract_json_object(raw)["state"], "learning")
        self.assertEqual(normalize_title("(3)  线性代数  公开课 "), "线性代数 公开课")

    def test_conscious_zone_tracks_primary_mouse_window(self) -> None:
        tracker = ConsciousZoneTracker(window_seconds=20.0)
        w_draw = ActiveWindow("clipstudiopaint.exe", "人物草图.clip", 10, 100)
        w_live = ActiveWindow("chrome.exe", "某主播直播间 - 哔哩哔哩", 11, 200)

        t = 100.0
        for step in range(5):
            snap = tracker.record_sample(
                now=t + step,
                cursor_pos=(300 + step * 25, 400 + step * 10),
                cursor_win=w_draw,
                fg_win=w_live,
                mouse_pressed=(step % 2 == 0),
                idle_seconds=0.5,
            )
        self.assertEqual(snap.conscious_window.process_name, "clipstudiopaint.exe")
        self.assertTrue(snap.is_actively_operating)

    def test_mobile_telemetry_http_server(self) -> None:
        mob_cfg = MobileTelemetryConfig(
            enabled=True,
            host="127.0.0.1",
            port=0,
            auth_token="test-secret",
            stale_seconds=60,
            entertainment_apps=["twitter", "com.twitter.android", "x"],
            learning_apps=["weread", "kindle"],
        )
        store = MobileTelemetryStore(mob_cfg)
        server = MobileTelemetryServer(mob_cfg, store)
        self.assertTrue(server.start())
        try:
            url = f"http://127.0.0.1:{server.bound_port}/api/mobile/heartbeat"
            bad_req = urllib.request.Request(
                url,
                data=b'{"app_name": "X"}',
                headers={"Content-Type": "application/json", "X-Focus-Token": "wrong"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=3)
            self.assertEqual(ctx.exception.code, 401)

            ok_req = urllib.request.Request(
                url,
                data=json.dumps(
                    {"app_name": "X", "package_name": "com.twitter.android", "screen_on": True}
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Focus-Token": "test-secret"},
                method="POST",
            )
            with urllib.request.urlopen(ok_req, timeout=3) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])
            self.assertEqual(body["mobile"]["category"], "entertainment")
        finally:
            server.stop()

    def test_hybrid_fusion_catches_pc_stream_plus_mobile_twitter(self) -> None:
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            learner = OnlineFusionLearner(Path(tmp) / "w.json", Path(tmp) / "log.jsonl")
            det = BehaviorDetector(
                self.cfg.detection, AIConfig(enabled=False), clock=clock, hour_provider=lambda: 22
            )
            engine = HybridFusionEngine(
                self.cfg.detection, self.cfg.pet, det, learner, clock=clock, hour_provider=lambda: 22
            )
            mob_store = MobileTelemetryStore(self.cfg.mobile_telemetry, clock=clock)
            mob_store.update("X", "com.twitter.android", screen_on=True)

            tracker = ConsciousZoneTracker()
            w_live = ActiveWindow("chrome.exe", "英雄联盟直播间 - 哔哩哔哩", 1, 101)
            zone = tracker.record_sample(clock(), (100, 100), w_live, w_live, False, idle_seconds=95.0)

            pred = None
            hiss_count = 0
            for _ in range(8):
                clock.advance(25)
                mob_store.update("X", "com.twitter.android", screen_on=True)
                pred = engine.evaluate(
                    conscious_zone=zone,
                    background_processes={"chrome.exe"},
                    visible_windows=[w_live],
                    mobile=mob_store.get_current(),
                    idle_seconds=95.0,
                )
                if pred.should_hiss:
                    hiss_count += 1
            assert pred is not None
            self.assertEqual(pred.features["cross_pc_media_mobile_ent"], 1.0)
            self.assertGreaterEqual(pred.probability, 0.75)
            self.assertEqual(hiss_count, 1)

    def test_online_training_adapts_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            w_path = Path(tmp) / "weights.json"
            log_path = Path(tmp) / "feedback.jsonl"
            learner = OnlineFusionLearner(w_path, log_path)

            personal_features = {
                "pc_conscious_learning": 0.0,
                "pc_bg_stream_visible": 1.0,
                "cross_pc_study_bg_stream": 1.0,
                "ctx::krita.exe+none": 1.0,
            }
            p_before = learner.predict_probability(personal_features)
            for _ in range(4):
                stats = learner.record_feedback(personal_features, "inaccurate", "画画+后台视频", p_before)
            p_after = learner.predict_probability(personal_features)
            self.assertLess(p_after, p_before - 0.15)
            self.assertEqual(stats.inaccurate_count, 4)

            reloaded = OnlineFusionLearner(w_path, log_path)
            self.assertAlmostEqual(reloaded.predict_probability(personal_features), p_after, places=3)

    def test_plugin_discovery_review_planner_and_cloud_sync(self) -> None:
        received_batches: list[list[dict]] = []

        class MockCloudHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                received_batches.append(payload.get("events", []))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockCloudHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                cfg = load_config(self.root / "config.json")
                cfg.base_dir = tmp_path
                cfg.pet.behavior_events_file = str(tmp_path / "data" / "behavior_events.jsonl")

                # 写入模拟行为时间线（快照 + 猫哈气 + 反馈）
                store = BehaviorEventStore(Path(cfg.pet.behavior_events_file))
                now = datetime(2026, 12, 20, 23, 15)
                store.append(
                    "snapshot",
                    {
                        "conscious_process": "chrome.exe",
                        "conscious_title": "某直播间",
                        "mobile_app": "X",
                        "mobile_category": "entertainment",
                        "probability": 0.86,
                        "mood": "hiss",
                        "context_summary": "PC直播 + 手机刷推特",
                    },
                    now=now,
                )
                store.append(
                    "hiss",
                    {
                        "conscious_process": "chrome.exe",
                        "mobile_app": "X",
                        "probability": 0.86,
                        "mood": "hiss",
                        "context_summary": "PC直播 + 手机刷推特",
                    },
                    now=now,
                )
                store.append(
                    "feedback",
                    {
                        "conscious_process": "chrome.exe",
                        "mobile_app": "X",
                        "probability": 0.86,
                        "feedback": "accurate",
                        "context_summary": "PC直播 + 手机刷推特",
                    },
                    now=now,
                )

                # 自动发现并加载 plugins/ 中的全部官方插件（共 6 个）
                pm = PluginManager(self.root / "plugins")
                plugin_cfgs = {
                    "daily_planner": {
                        "plans_file": str(tmp_path / "plans.json"),
                        "auto_prompt_on_startup": False,
                    },
                    "idea_inbox": {
                        "notes_file": str(tmp_path / "data" / "notes.json"),
                        "obsidian_inbox_dir": str(tmp_path / "obsidian_inbox"),
                    },
                    "review_planner": {
                        "reports_dir": str(tmp_path / "reports"),
                        "open_after_generate": False,
                    },
                    "cloud_sync": {
                        "enabled": False,
                        "backend": "webhook",
                        "webhook_url": f"http://127.0.0.1:{port}/ingest",
                        "batch_size": 2,
                        "export_csv_dir": str(tmp_path / "exports"),
                    },
                }
                # 拷贝 plans.json 到临时目录测试预期管理与项目进度
                (tmp_path / "plans.json").write_text(
                    (self.root / "plans.json").read_text(encoding="utf-8"), encoding="utf-8"
                )
                cfg.plugin_configs = plugin_cfgs

                loaded = pm.discover_and_load(
                    [
                        "daily_planner",
                        "idea_inbox",
                        "review_planner",
                        "cloud_sync",
                        "environment_break",
                        "ai_semantic",
                    ],
                    lambda pid: PluginContext(
                        config=cfg,
                        base_dir=self.root,
                        data_dir=tmp_path / "data",
                        plugin_config=plugin_cfgs.get(pid, {}),
                    ),
                )
                self.assertEqual(len(loaded), 6)
                self.assertGreaterEqual(len(pm.collect_menu_items()), 9)
                self.assertGreaterEqual(len(pm.collect_post_accurate_actions()), 1)

                # 0. 验证每日预期管理、精力缩放微行动、+1 步进度与猫哈气提示注入
                daily_plugin = pm.get("daily_planner")
                assert daily_plugin is not None
                daily_plugin.submit_checkin(  # type: ignore[attr-defined]
                    energy_level="tired",
                    focus_project_ids=["proj_sketch_30"],
                    entertainment_budget="先完成 1 个最小开头，再安心放松 30 分钟",
                )
                updated_proj = daily_plugin.record_progress_step("proj_sketch_30", delta=1)  # type: ignore[attr-defined]
                self.assertEqual(updated_proj["completed_steps"], 7)

                hiss_hint = daily_plugin.build_hiss_hint()  # type: ignore[attr-defined]
                self.assertIn("速写与动态练习", hiss_hint)
                self.assertIn("2 分钟", hiss_hint)  # tired 模式自动缩放为 2 分钟微开头！
                self.assertIn("安心放松 30 分钟", hiss_hint)

                # 1. 验证复盘规划插件生成报告（含项目进度评估）
                review_plugin = pm.get("review_planner")
                assert review_plugin is not None
                report_file = review_plugin.generate_report(days=1, today=now)  # type: ignore[attr-defined]
                report_text = report_file.read_text(encoding="utf-8")
                self.assertIn("23:00", report_text)
                self.assertIn("手机 `X`", report_text)
                self.assertIn("长期/短期项目进度与预期评估", report_text)
                self.assertIn("7/30 步", report_text)

                # 2. 验证云端插件分批增量同步（3 条行为事件 + 1 条 daily_plan + 1 条 project_progress = 5 条）
                cloud_plugin = pm.get("cloud_sync")
                assert cloud_plugin is not None
                ok, _msg = cloud_plugin.sync_now(silent=True)  # type: ignore[attr-defined]
                self.assertTrue(ok)
                self.assertEqual(sum(len(b) for b in received_batches), 5)

                # 再次同步应无重复上传
                received_batches.clear()
                ok2, msg2 = cloud_plugin.sync_now(silent=True)  # type: ignore[attr-defined]
                self.assertTrue(ok2)
                self.assertEqual(len(received_batches), 0)
                self.assertIn("已是最新", msg2)

                csv_file = cloud_plugin.export_csv()  # type: ignore[attr-defined]
                assert csv_file is not None and csv_file.exists()
                self.assertIn("chrome.exe", csv_file.read_text(encoding="utf-8-sig"))

                pm.unload_all()
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_notes_obsidian_rename_youdao_and_mobile_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            obs_dir = tmp_path / "obsidian_inbox"
            youdao_dir = tmp_path / "youdao_export"
            youdao_dir.mkdir()
            (youdao_dir / "旧点子_漫画分镜.txt").write_text("第一格从低角度切入", encoding="utf-8")

            repo = NotesRepository(tmp_path / "notes.json", obsidian_inbox_dir=obs_dir)

            # 1. 新建灵感并自动落地 Obsidian，再修改标题验证自动重命名不产生副本
            note = repo.create_note("随手想法", "下班后画一张速写", project_id="proj_sketch_30", source="pc")
            self.assertTrue((obs_dir / "随手想法.md").exists())

            updated = repo.update_note(note.id, title="速写分镜灵感", content="更新后的构图说明")
            assert updated is not None
            self.assertFalse((obs_dir / "随手想法.md").exists())
            self.assertTrue((obs_dir / "速写分镜灵感.md").exists())
            md_txt = (obs_dir / "速写分镜灵感.md").read_text(encoding="utf-8")
            self.assertIn('project: "proj_sketch_30"', md_txt)
            self.assertIn("更新后的构图说明", md_txt)

            # 2. 导入有道云文件夹
            cnt = repo.import_folder(youdao_dir)
            self.assertEqual(cnt, 1)
            self.assertTrue((obs_dir / "旧点子_漫画分镜.md").exists())

            # 3. 验证手机端局域网双 Tab 网页 (/notes) 与 REST API (/api/notes + /api/plans/bump)
            mob_cfg = MobileTelemetryConfig(enabled=True, host="127.0.0.1", port=0, auth_token="tok-123")
            bumped_log: list[tuple[str, int]] = []
            server = MobileTelemetryServer(
                mob_cfg,
                MobileTelemetryStore(mob_cfg),
                notes_repo=repo,
                plans_provider=lambda: {"projects": [{"id": "p1", "title": "测试项目", "completed_steps": 1, "total_steps": 5}]},
                plans_bumper=lambda pid, d: (bumped_log.append((pid, d)) or {"id": pid, "completed_steps": 2}),
            )
            self.assertTrue(server.start())
            try:
                base = f"http://127.0.0.1:{server.bound_port}"
                # 获取双 Tab 手机网页 HTML
                with urllib.request.urlopen(f"{base}/notes", timeout=3) as resp:
                    html = resp.read().decode("utf-8")
                self.assertIn("灵感速记", html)
                self.assertIn("今日预期", html)

                # 从手机新增灵感 -> 自动落盘 Obsidian
                headers = {"Content-Type": "application/json", "X-Focus-Token": "tok-123"}
                post_req = urllib.request.Request(
                    f"{base}/api/notes",
                    data=json.dumps({"title": "手机地铁灵感", "content": "人物光影配色", "source": "mobile"}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(post_req, timeout=3) as resp:
                    created_id = json.loads(resp.read().decode("utf-8"))["note"]["id"]
                self.assertTrue((obs_dir / "手机地铁灵感.md").exists())

                # 从手机修改标题 -> Obsidian 文件同步改名
                put_req = urllib.request.Request(
                    f"{base}/api/notes",
                    data=json.dumps({"id": created_id, "title": "光影配色笔记", "content": "冷暖对比"}).encode("utf-8"),
                    headers=headers,
                    method="PUT",
                )
                with urllib.request.urlopen(put_req, timeout=3) as resp:
                    self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
                self.assertFalse((obs_dir / "手机地铁灵感.md").exists())
                self.assertTrue((obs_dir / "光影配色笔记.md").exists())

                # 从手机给项目点 +1 步
                bump_req = urllib.request.Request(
                    f"{base}/api/plans/bump",
                    data=json.dumps({"project_id": "p1", "delta": 1}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(bump_req, timeout=3) as resp:
                    self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
                self.assertEqual(bumped_log, [("p1", 1)])
            finally:
                server.stop()

    def test_detector_plugin_hook_and_fallback(self) -> None:
        clock = FakeClock()
        hook_calls = 0

        def fake_plugin_classifier(proc, title, recent_titles, idle_seconds, hour):
            nonlocal hook_calls
            hook_calls += 1
            return {"state": "learning", "confidence": 0.95, "reason": "插件判定为建模课程"}

        det = BehaviorDetector(
            det_cfg=self.cfg.detection,
            ai_cfg=AIConfig(enabled=False, min_dwell_seconds_before_ai=45),
            external_classifier=fake_plugin_classifier,
            clock=clock,
            hour_provider=lambda: 21,
        )
        w = ActiveWindow("chrome.exe", "Blender骨骼绑定实战 - 哔哩哔哩", 1, 1)
        det.tick(w)
        clock.advance(50)
        snap = det.tick(w)
        self.assertEqual(hook_calls, 1)
        self.assertEqual(snap.classification.state, "learning")

    def test_next_step_handoff_and_android_sync(self) -> None:
        day_opts = pick_handoff_options(self.custom_queue, self.presets, hour=20)
        self.assertEqual(len(day_opts), 4)
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "next_step.txt"
            generate_next_step_text(
                output_path=out_file,
                options=day_opts,
                trigger_reason="测试",
                killed_processes=["steam.exe"],
                chosen_action=day_opts[0],
                now=datetime(2026, 12, 20, 21, 30),
            )
            self.assertIn(day_opts[0].first_step, out_file.read_text(encoding="utf-8"))

        client = AndroidSyncClient(
            AndroidSyncConfig(enabled=True, ntfy_server="https://ntfy.sh", ntfy_topic="secret-topic")
        )
        self.assertIn("[FOCUS:OFFLINE:25]", client.build_action_payload(self.custom_queue[0]).message)

    def test_cooldown_guard_kills_restarted_processes(self) -> None:
        hits: list[list[str]] = []
        guard = CooldownGuard(["steam.exe"], poll_seconds=0.05, killer=lambda p: (hits.append(p) or ["steam.exe"]))
        guard.activate(0.05)
        time.sleep(0.15)
        guard.stop()
        self.assertGreaterEqual(len(hits), 1)

    def test_lightweight_compact_change_only_logging(self) -> None:
        from focus_switch.fusion_trainer import FusionPrediction
        from focus_switch.main import FocusSwitchApp

        self.assertEqual(self.cfg.detection.poll_interval_seconds, 10)
        self.assertTrue(self.cfg.detection.lightweight_mode)
        self.assertEqual(self.cfg.detection.max_visible_windows, 2)
        self.assertTrue(self.cfg.pet.compact_event_log)
        self.assertTrue(self.cfg.pet.record_on_change_only)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_copy = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
            cfg_copy["pet"]["behavior_events_file"] = str(tmp_path / "events.jsonl")
            cfg_copy["pet"]["training_log_file"] = str(tmp_path / "train.jsonl")
            cfg_copy["pet"]["model_weights_file"] = str(tmp_path / "weights.json")
            cfg_path = tmp_path / "config.json"
            cfg_path.write_text(json.dumps(cfg_copy, ensure_ascii=False), encoding="utf-8")

            app = FocusSwitchApp(cfg_path, self.root / "tasks.json")
            long_title = "这是一个非常非常长的浏览器标签页标题用来验证超过四十字符会被自动截断保持数据集轻量"
            p1 = FusionPrediction(
                probability=0.22,
                mood="calm",
                should_hiss=False,
                reasons=["常规状态"],
                features={"pc_learning": 1.0},
                context_summary="PC=code.exe",
                conscious_process="code.exe",
                conscious_title=long_title,
                mobile_app="",
                trend_minutes=0.0,
            )
            p2 = FusionPrediction(
                probability=0.81,
                mood="hiss",
                should_hiss=True,
                reasons=["娱乐窗口持续"],
                features={"pc_addiction": 1.0},
                context_summary="PC=chrome.exe",
                conscious_process="chrome.exe",
                conscious_title="直播间",
                mobile_app="",
                trend_minutes=5.0,
            )

            # 同一状态连续 3 次（共 30s）不写盘，切应用才合并落盘 1 行
            app._track_snapshot_segment(p1, "chrome.exe", 10.0)
            app._track_snapshot_segment(p1, "chrome.exe", 10.0)
            app._track_snapshot_segment(p1, "chrome.exe", 10.0)
            self.assertEqual(len(app.event_store.read_all()), 0)

            app._track_snapshot_segment(p2, "", 10.0)
            app._record_event("hiss", p2, second_app="")
            app._flush_pending_snapshot()

            lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 3)
            snap1 = json.loads(lines[0])
            hiss_ev = json.loads(lines[1])
            snap2 = json.loads(lines[2])

            self.assertEqual(snap1["app"], "code.exe")
            self.assertEqual(snap1["duration_s"], 30)
            self.assertEqual(snap1["second_app"], "chrome.exe")
            self.assertLessEqual(len(snap1["title"]), 40)
            self.assertNotIn("reasons", snap1)
            self.assertNotIn("features", snap1)
            self.assertNotIn("context_summary", snap1)
            self.assertLess(len(lines[0].encode("utf-8")), 300)

            # hiss 事件保留 reasons 与 features
            self.assertEqual(hiss_ev["event_type"], "hiss")
            self.assertIn("reasons", hiss_ev)
            self.assertIn("features", hiss_ev)
            self.assertEqual(snap2["app"], "chrome.exe")
            self.assertEqual(snap2["duration_s"], 10)

    def test_cat_companion_desktop_plugin_zero_anxiety_and_restraint_rewards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pm = PluginManager(self.root / "plugins")
            loaded = pm.discover_and_load(
                ["cat_companion"],
                lambda pid: PluginContext(
                    config=self.cfg,
                    base_dir=self.root,
                    data_dir=tmp_path / "data",
                    plugin_config={"state_file": str(tmp_path / "cat_companion.json")},
                ),
            )
            self.assertEqual(len(loaded), 1)
            comp = pm.get("cat_companion")
            assert comp is not None and comp.store is not None  # type: ignore[attr-defined]

            # 挠后脑勺 + 挠下巴 + 干杯：正向增长并解锁回忆碎片
            st1, msg1, ok1 = comp.store.interact("scratch_head")  # type: ignore[attr-defined]
            self.assertTrue(ok1)
            self.assertGreater(st1.bond_points, 5)
            self.assertIn("硬硬的后脑勺与仰头享受", st1.unlocked_moments)

            st2, _msg2, ok2 = comp.store.interact("scratch_chin")  # type: ignore[attr-defined]
            self.assertTrue(ok2)
            self.assertIn("非常配合地抬起下巴", st2.unlocked_moments)

            # 模拟克制自己（完成脱离环境 + 25 分钟稳定专注快照）自动奖励小鱼干与阳光
            fish_before = st2.fish_treats
            pm.emit_behavior_event({"event_type": "break_session", "app": "steam.exe"})
            pm.emit_behavior_event({"event_type": "snapshot", "probability": 0.2, "duration_s": 1500})
            st3 = comp.store.load()  # type: ignore[attr-defined]
            self.assertEqual(st3.fish_treats, fish_before + 3)
            self.assertGreaterEqual(st3.sunlight_minutes, 25.0)

            # 干杯纪念与关联视频路径持久化
            comp.store.update_memory(media_path="E:/videos/cat.mp4")  # type: ignore[attr-defined]
            st4, _msg4, ok4 = comp.store.interact("cheers")  # type: ignore[attr-defined]
            self.assertTrue(ok4)
            self.assertEqual(st4.memory_media_path, "E:/videos/cat.mp4")
            self.assertIn("想放弃时的那声干杯", st4.unlocked_moments)


if __name__ == "__main__":
    unittest.main()
