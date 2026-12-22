"""开源插件：灵感速记与 Obsidian / 云端多端同步（Idea Inbox）。

解决痛点：
- 有道云笔记与 Obsidian 分散，大量灵感停留在有道云整理不到 Obsidian。
- 本插件提供极简文本记录 + 随时改标题（自动同步重命名 Obsidian 中的 .md 文件）+ 批量导入有道云 .md/.txt，
  并与 daily_planner 共享同一个“ToDo + 灵感”并集双 Tab 窗口，同时支持局域网手机网页端与 Supabase 云端双向同步。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable

from focus_switch.notes_store import NotesRepository
from focus_switch.plugin_sdk import FocusPlugin, PluginContext, PluginMenuItem
from focus_switch.vps_sync import sync_with_vps


class IdeaInboxPlugin(FocusPlugin):
    plugin_id = "idea_inbox"
    name = "灵感速记与 Obsidian 多端同步"
    version = "1.0.0"
    description = "极简文本记录、支持修改标题并自动同步到 Obsidian 收件箱与云端，与今日 ToDo 合并双 Tab。"

    def __init__(self) -> None:
        super().__init__()
        self.repo: NotesRepository | None = None
        self._open_tab_callback: Callable[[], None] | None = None

    def set_open_tab_callback(self, cb: Callable[[], None]) -> None:
        self._open_tab_callback = cb

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        cfg = ctx.plugin_config
        notes_file = ctx.config.resolve_path(str(cfg.get("notes_file", "data/notes.json")))
        obs_dir_raw = str(cfg.get("obsidian_inbox_dir", "")).strip()
        obs_dir = ctx.config.resolve_path(obs_dir_raw) if obs_dir_raw else None
        self.repo = NotesRepository(store_path=notes_file, obsidian_inbox_dir=obs_dir)

        obs_hint = str(obs_dir) if obs_dir else "未配置（可在 config.json 设置 obsidian_inbox_dir）"
        ctx.log(f"[idea_inbox] 灵感库已加载 | Obsidian 收件箱：{obs_hint}")

    def sync_to_obsidian(self) -> tuple[bool, int, str]:
        if not self.repo:
            return False, 0, "灵感库未就绪"
        ok, count, msg = self.repo.sync_all_to_obsidian()
        if self.ctx:
            self.ctx.show_toast(f"📝 {msg}")
        return ok, count, msg

    def sync_cloud_notes(self, silent: bool = False) -> tuple[bool, str]:
        if not self.ctx or not self.repo:
            return False, "插件未初始化"

        # 优先使用自有 VPS 验签双向同步（同步灵感 + ToDo + 项目进度）
        vps_url = str(self.ctx.plugin_config.get("vps_url", "")).strip()
        if vps_url:
            secret_env = str(self.ctx.plugin_config.get("vps_secret_env", "FOCUS_CLOUD_API_SECRET")).strip()
            api_secret = (
                str(self.ctx.plugin_config.get("vps_secret", "")).strip()
                or os.environ.get(secret_env, "").strip()
            )
            todos_file = self.ctx.config.resolve_path(str(self.ctx.plugin_config.get("todos_file", "data/todos.json")))
            daily_cfg = self.ctx.config.plugin_configs.get("daily_planner", {})
            plans_file = self.ctx.config.resolve_path(str(daily_cfg.get("plans_file", "plans.json")))
            ok, msg = sync_with_vps(
                vps_url=vps_url,
                api_secret=api_secret,
                notes_repo=self.repo,
                todos_path=todos_file,
                plans_path=plans_file,
            )
            if not silent:
                self.ctx.show_toast(f"☁️ {msg}")
            return ok, msg

        cloud_cfg = self.ctx.config.plugin_configs.get("cloud_sync", {})
        supabase_url = str(
            self.ctx.plugin_config.get("supabase_url") or cloud_cfg.get("supabase_url", "")
        ).strip()
        key_env = str(
            self.ctx.plugin_config.get("supabase_key_env")
            or cloud_cfg.get("supabase_key_env", "FOCUS_SUPABASE_KEY")
        )
        api_key = (
            str(self.ctx.plugin_config.get("supabase_key", "")).strip()
            or str(cloud_cfg.get("supabase_key", "")).strip()
            or os.environ.get(key_env, "").strip()
        )
        table = str(self.ctx.plugin_config.get("supabase_notes_table", "focus_notes"))
        ok, msg = self.repo.sync_with_supabase(supabase_url=supabase_url, api_key=api_key, table=table)
        if not silent:
            self.ctx.show_toast(f"☁️ {msg}")
        return ok, msg

    def import_youdao_folder(self, folder_path: str | Path) -> int:
        if not self.repo:
            return 0
        count = self.repo.import_folder(Path(folder_path), source="youdao")
        if self.ctx:
            self.ctx.show_toast(f"📥 已从有道云目录导入 {count} 条笔记并同步 Obsidian")
        return count

    def _open_notes_tab(self) -> None:
        if self._open_tab_callback is not None:
            self._open_tab_callback()
        elif self.ctx:
            self.ctx.show_toast("💡 请启用 daily_planner 插件以打开「ToDo + 灵感」双 Tab 窗口")

    def get_menu_items(self) -> list[PluginMenuItem]:
        return [
            PluginMenuItem(
                label="💡 灵感速记",
                callback=self._open_notes_tab,
            ),
            PluginMenuItem(
                label="☁️ 多端同步灵感与 ToDo",
                callback=lambda: threading.Thread(
                    target=self.sync_cloud_notes, kwargs={"silent": False}, daemon=True
                ).start(),
            ),
            PluginMenuItem(
                label="📤 按需导出灵感到 Obsidian",
                callback=lambda: self.sync_to_obsidian(),
            ),
        ]
