"""开源插件：一键环境切换（壁纸遮障 + 轻音乐 + 后台最小行动文本 + 冷却守护 + Android 勿扰）。

从精简桌宠核心中解耦为独立可选插件：
- 响应全局快捷键（默认 Ctrl+Alt+R）
- 在桌宠右键菜单增加“立刻切换休息环境”
- 在猫哈气反馈「准，在沉迷」后提供“顺手一键切去休息”快捷按钮
- 将每次切换与选择的最小行动写入行为时间线，供复盘与云端分析使用
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from focus_switch import win_bridge
from focus_switch.android_sync import AndroidSyncClient
from focus_switch.config import MicroAction, load_tasks
from focus_switch.event_store import BehaviorEventStore
from focus_switch.guard import CooldownGuard
from focus_switch.next_step import generate_next_step_text, pick_handoff_options
from focus_switch.overlay_ui import EnvironmentSwitchOverlay
from focus_switch.plugin_sdk import (
    FocusPlugin,
    PluginContext,
    PluginMenuItem,
    PluginPostFeedbackAction,
)


class EnvironmentBreakPlugin(FocusPlugin):
    plugin_id = "environment_break"
    name = "一键环境切换与壁纸遮障"
    version = "1.0.0"
    description = "清场游戏进程、壁纸遮障计时、播放轻音乐、后台打开最小行动文本并联动 Android 勿扰。"

    def __init__(self) -> None:
        super().__init__()
        self._guard: CooldownGuard | None = None
        self._music: win_bridge.MusicPlayer | None = None
        self._android: AndroidSyncClient | None = None
        self._store: BehaviorEventStore | None = None
        self._running = threading.Event()

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        cfg = ctx.config
        procs = list(cfg.kill_processes)
        if cfg.close_browser_on_trigger:
            procs.extend(cfg.browser_processes)
        self._guard = CooldownGuard(procs)
        self._music = win_bridge.MusicPlayer(
            cfg.resolve_path(cfg.music.folder),
            volume=cfg.music.volume,
        )
        self._android = AndroidSyncClient(cfg.android_sync)
        self._store = BehaviorEventStore(
            cfg.resolve_path(cfg.pet.behavior_events_file),
            device_id=cfg.device_id,
        )

    def on_unload(self) -> None:
        if self._guard:
            self._guard.stop()
        if self._music:
            self._music.stop()

    def _processes_to_block(self) -> list[str]:
        assert self.ctx is not None
        procs = list(self.ctx.config.kill_processes)
        if self.ctx.config.close_browser_on_trigger:
            procs.extend(self.ctx.config.browser_processes)
        return procs

    def trigger_break(self, reason: str, ai_suggestion: str = "") -> MicroAction | None:
        if not self.ctx or not self._guard or not self._music or not self._android:
            return None
        if self._running.is_set():
            return None

        self._running.set()
        cfg = self.ctx.config
        self.ctx.hide_pet()
        try:
            tasks_path = self.ctx.base_dir / "tasks.json"
            custom_queue, presets = load_tasks(tasks_path) if tasks_path.exists() else ([], [])

            killed = win_bridge.kill_processes(self._processes_to_block())
            self._guard.activate(cfg.break_duration_minutes + cfg.cooldown_guard_minutes)
            win_bridge.minimize_all_windows()
            time.sleep(0.18)

            options = pick_handoff_options(custom_queue, presets)
            txt_path = cfg.resolve_path(cfg.next_step_text.output_file)
            generate_next_step_text(
                output_path=txt_path,
                options=options,
                trigger_reason=reason,
                killed_processes=killed,
                ai_suggestion=ai_suggestion,
            )
            if cfg.next_step_text.open_in_background:
                win_bridge.open_file_in_background(txt_path, cfg.next_step_text.editor)

            if self._android.is_ready():
                threading.Thread(
                    target=self._android.notify_break_start,
                    args=(cfg.break_duration_minutes, reason),
                    daemon=True,
                ).start()

            if cfg.music.enabled:
                self._music.start()

            def _on_action_selected(action: MicroAction) -> str:
                generate_next_step_text(
                    output_path=txt_path,
                    options=options,
                    trigger_reason=reason,
                    killed_processes=killed,
                    ai_suggestion=ai_suggestion,
                    chosen_action=action,
                )
                self._guard.activate(max(cfg.cooldown_guard_minutes, float(action.duration_minutes)))
                _ok, status_msg = self._android.notify_action_selected(action)
                return status_msg

            overlay = EnvironmentSwitchOverlay(
                config=cfg,
                options=options,
                music_player=self._music,
                trigger_reason=reason,
                killed_processes=killed,
                on_action_selected=_on_action_selected,
                master=self.ctx.get_tk_root(),
            )
            chosen = overlay.run()

            if chosen is not None and chosen.mode == "online":
                win_bridge.open_file_in_foreground(txt_path, cfg.next_step_text.editor)

            if self._store is not None:
                self._store.append(
                    "break_session",
                    {
                        "context_summary": reason,
                        "conscious_process": ",".join(killed[:3]),
                        "conscious_title": chosen.title if chosen else "未选择后续行动",
                        "mobile_app": chosen.mode if chosen else "",
                        "mood": "calm",
                        "probability": 0.0,
                    },
                )

            self.ctx.reset_fusion_state()
            return chosen
        finally:
            self._music.stop()
            self._running.clear()
            self.ctx.restore_pet()

    def on_hotkey_triggered(self, reason: str) -> bool:
        self.trigger_break(reason)
        return True

    def get_menu_items(self) -> list[PluginMenuItem]:
        hotkey_label = self.ctx.config.hotkey.upper() if self.ctx else "CTRL+ALT+R"
        return [
            PluginMenuItem(
                label=f"🌿 立刻切换休息环境 ({hotkey_label})",
                callback=lambda: self.trigger_break("从桌宠右键菜单主动触发"),
            )
        ]

    def get_post_accurate_actions(self) -> list[PluginPostFeedbackAction]:
        return [
            PluginPostFeedbackAction(
                label="🌿 顺手一键切去休息",
                callback=lambda pred: self.trigger_break(
                    f"桌宠哈气确认：{', '.join(pred.reasons[:2])}",
                    ai_suggestion=pred.suggested_action,
                ),
            )
        ]
