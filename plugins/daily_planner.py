"""开源插件：每日预期管理、长期/短期项目进度评估与 Microsoft To Do 轻量桥接。

解决痛点：
1. 路径依赖：工作后精力有限，很难靠自觉主动打开微软 To Do 面对一堆过期任务。
2. 预期管理：每天启动桌宠时用 15 秒温和提问（精力状态 + 挑 1~2 个项目 + 娱乐边界），
   自动按当前精力缩放最小行动，告别“预期过高→逃避去打游戏”的循环。
3. 全天提醒与评估：项目进度条一目了然、一键 +1 步打卡，并在猫哈气时把你自己定下的预期
   温柔地提醒出来；同时写入 behavior_events.jsonl 供复盘报告与云端长期分析。
"""

from __future__ import annotations

import json
import os
import threading
import tkinter as tk
from tkinter import filedialog, ttk
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from focus_switch.event_store import BehaviorEventStore
from focus_switch.fusion_trainer import FusionPrediction
from focus_switch.notes_store import NotesRepository
from focus_switch.plugin_sdk import FocusPlugin, PluginContext, PluginMenuItem

BG_MAIN = "#16202B"
BG_CARD = "#1E2C3B"
BG_INPUT = "#101820"
BORDER = "#33485E"
TEXT_MAIN = "#EDF2F7"
TEXT_MUTED = "#9FB3C8"
ACCENT_SAGE = "#5EC29A"
ACCENT_AMBER = "#F0B464"
ACCENT_BLUE = "#6CA8F1"

ENERGY_LABELS = {
    "tired": "🪫 极度疲惫（只做 2~3 分钟微开头，保护自己不强求）",
    "normal": "🙂 正常 / 略累（推进 10~15 分钟最小行动）",
    "high": "🔥 精力充沛（可专注推进 30~45 分钟）",
}

ENTERTAINMENT_PRESETS = [
    "先完成 1 个最小开头，再安心放松 30 分钟",
    "下班太累了：先放松 20 分钟回血，到点让小橘猫哈气叫我开个头",
    "今晚只保证 1 个 3 分钟微行动，其余时间彻底放松早睡",
]


def _progress_bar(pct: float, width: int = 10) -> str:
    filled = int(round(max(0.0, min(100.0, pct)) / 100.0 * width))
    return "█" * filled + "░" * (width - filled)


def project_progress_pct(proj: dict[str, Any]) -> float:
    total = max(1, int(proj.get("total_steps", 1)))
    done = max(0, int(proj.get("completed_steps", 0)))
    return min(100.0, (done / total) * 100.0)


def micro_step_for_energy(proj: dict[str, Any], energy_level: str) -> str:
    key = {
        "tired": "micro_step_tired",
        "normal": "micro_step_normal",
        "high": "micro_step_high",
    }.get(energy_level, "micro_step_normal")
    return str(proj.get(key) or proj.get("micro_step_normal") or proj.get("micro_step_tired") or "花 3 分钟开个头")


def days_since_touched(last_date: str, today: datetime | None = None) -> int | None:
    if not last_date or not last_date.strip():
        return None
    try:
        dt = datetime.strptime(last_date.strip()[:10], "%Y-%m-%d").date()
        cur = (today or datetime.now()).date()
        return max(0, (cur - dt).days)
    except ValueError:
        return None


@dataclass
class PlansData:
    long_term_goals: list[dict[str, Any]]
    projects: list[dict[str, Any]]
    today_checkin: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "long_term_goals": self.long_term_goals,
            "projects": self.projects,
            "today_checkin": self.today_checkin,
        }


class PlansRepository:
    """轻量本地 plans.json 读写器，支持一键推进进度与今日预期持久化。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> PlansData:
        if not self.path.exists():
            return PlansData(long_term_goals=[], projects=[], today_checkin={})
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return PlansData(
            long_term_goals=list(raw.get("long_term_goals", [])),
            projects=list(raw.get("projects", [])),
            today_checkin=dict(raw.get("today_checkin", {})),
        )

    def save(self, data: PlansData) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(data.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def bump_project_progress(
        self, project_id: str, delta: int = 1, today: datetime | None = None
    ) -> dict[str, Any] | None:
        data = self.load()
        today_str = (today or datetime.now()).strftime("%Y-%m-%d")
        for proj in data.projects:
            if proj.get("id") == project_id:
                total = max(1, int(proj.get("total_steps", 1)))
                cur = int(proj.get("completed_steps", 0))
                new_val = max(0, min(total, cur + delta))
                proj["completed_steps"] = new_val
                proj["last_touched_date"] = today_str
                if new_val >= total:
                    proj["status"] = "done"
                elif proj.get("status") == "done":
                    proj["status"] = "active"
                self.save(data)
                return proj
        return None

    def save_today_checkin(
        self,
        energy_level: str,
        focus_project_ids: list[str],
        entertainment_budget: str,
        custom_intention: str = "",
        ms_todo_titles: list[str] | None = None,
        today: datetime | None = None,
    ) -> dict[str, Any]:
        data = self.load()
        today_str = (today or datetime.now()).strftime("%Y-%m-%d")
        checkin = {
            "date": today_str,
            "energy_level": energy_level,
            "focus_project_ids": list(focus_project_ids),
            "entertainment_budget": entertainment_budget.strip(),
            "custom_intention": custom_intention.strip(),
            "ms_todo_imported_titles": list(
                ms_todo_titles
                if ms_todo_titles is not None
                else data.today_checkin.get("ms_todo_imported_titles", [])
            ),
        }
        data.today_checkin = checkin
        self.save(data)
        return checkin


def fetch_ms_todo_tasks(token: str, max_tasks: int = 8, timeout: int = 8) -> tuple[bool, list[str], str]:
    """通过 Microsoft Graph API 只读拉取微软 To Do 未完成任务（零第三方依赖）。"""
    if not token.strip():
        return False, [], "未配置微软 To Do 访问令牌"

    headers = {"Authorization": f"Bearer {token.strip()}", "Accept": "application/json"}
    try:
        req = urllib.request.Request(
            "https://graph.microsoft.com/v1.0/me/todo/lists?$top=5", headers=headers
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            lists_raw = json.loads(resp.read().decode("utf-8"))
        task_lists = lists_raw.get("value", [])
        titles: list[str] = []

        for tlist in task_lists:
            if len(titles) >= max_tasks:
                break
            list_id = tlist.get("id")
            list_name = str(tlist.get("displayName", "To Do"))
            if not list_id:
                continue
            t_url = (
                f"https://graph.microsoft.com/v1.0/me/todo/lists/{list_id}/tasks"
                f"?$filter=status%20ne%20'completed'&$top={max_tasks}"
            )
            t_req = urllib.request.Request(t_url, headers=headers)
            with urllib.request.urlopen(t_req, timeout=timeout) as t_resp:
                tasks_raw = json.loads(t_resp.read().decode("utf-8"))
            for item in tasks_raw.get("value", []):
                title = str(item.get("title", "")).strip()
                if title:
                    titles.append(f"[{list_name}] {title}")
                if len(titles) >= max_tasks:
                    break
        return True, titles, f"已从微软 To Do 拉取 {len(titles)} 条待办"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return False, [], f"微软 To Do 拉取失败: {exc}"


class DailyPlannerPlugin(FocusPlugin):
    plugin_id = "daily_planner"
    name = "每日预期管理与项目进度评估"
    version = "1.0.0"
    description = "启动时用 15 秒轻量提问设定今日预期、展示长短期计划与项目进度，并在猫哈气时温柔提醒你的预期。"

    def __init__(self) -> None:
        super().__init__()
        self._repo: PlansRepository | None = None
        self._store: BehaviorEventStore | None = None
        self._notes_repo: NotesRepository | None = None
        self._cloud_notes_sync: Callable[[], tuple[bool, str]] | None = None
        self._dialog: tk.Toplevel | None = None
        self._notebook: ttk.Notebook | None = None

    def attach_notes_bridge(
        self,
        notes_repo: NotesRepository,
        cloud_sync_fn: Callable[[], tuple[bool, str]] | None = None,
    ) -> None:
        """与 idea_inbox 插件共享同一份灵感库，实现“ToDo + 灵感速记”并集双 Tab。"""
        self._notes_repo = notes_repo
        self._cloud_notes_sync = cloud_sync_fn

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        plans_file = str(ctx.plugin_config.get("plans_file", "plans.json"))
        self._repo = PlansRepository(ctx.config.resolve_path(plans_file))
        self._store = BehaviorEventStore(
            ctx.config.resolve_path(ctx.config.pet.behavior_events_file),
            device_id=ctx.config.device_id,
        )
        # 若未显式加载 idea_inbox 插件，也自带默认本地灵感库保证双 Tab 可用
        idea_cfg = ctx.config.plugin_configs.get("idea_inbox", {})
        obs_raw = str(idea_cfg.get("obsidian_inbox_dir", "")).strip()
        obs_dir = ctx.config.resolve_path(obs_raw) if obs_raw else None
        self._notes_repo = NotesRepository(
            store_path=ctx.config.resolve_path(str(idea_cfg.get("notes_file", "data/notes.json"))),
            obsidian_inbox_dir=obs_dir,
        )

    def on_pet_ready(self) -> None:
        """如果今天尚未做过预期提问，在桌宠启动几秒后温和弹出（无需自觉打开任何 To Do 软件）。"""
        if not self.ctx or not self._repo:
            return
        if not bool(self.ctx.plugin_config.get("auto_prompt_on_startup", True)):
            return
        today_str = datetime.now().strftime("%Y-%m-%d")
        data = self._repo.load()
        if data.today_checkin.get("date") == today_str:
            return
        delay_ms = max(1, int(self.ctx.plugin_config.get("startup_prompt_delay_seconds", 3))) * 1000
        root = self.ctx.get_tk_root()
        if root is not None:
            root.after(delay_ms, lambda: self.open_daily_checkin(initial_tab="plans"))

    def has_checked_in_today(self, today: datetime | None = None) -> bool:
        if not self._repo:
            return False
        today_str = (today or datetime.now()).strftime("%Y-%m-%d")
        return self._repo.load().today_checkin.get("date") == today_str

    def build_hiss_hint(self, today: datetime | None = None) -> str:
        """生成嵌入猫哈气气泡里的 1~2 行今日预期提醒。"""
        if not self._repo:
            return ""
        data = self._repo.load()
        today_str = (today or datetime.now()).strftime("%Y-%m-%d")
        chk = data.today_checkin
        if chk.get("date") != today_str:
            return "🧭 今天还没定小预期（右键桌宠 → 今日预期提问，15 秒挑一件小事开个头）"

        energy = str(chk.get("energy_level", "normal"))
        focus_ids = set(chk.get("focus_project_ids", []))
        picked = [p for p in data.projects if p.get("id") in focus_ids]
        lines: list[str] = []

        if picked:
            p0 = picked[0]
            pct = int(round(project_progress_pct(p0)))
            step = micro_step_for_energy(p0, energy)
            lines.append(f"🎯 今日预期 [{p0.get('title')} {pct}%]：{step}")
        elif chk.get("custom_intention"):
            lines.append(f"🎯 今日预期：{chk['custom_intention']}")

        budget = str(chk.get("entertainment_budget", "")).strip()
        if budget:
            lines.append(f"💡 预期边界：{budget}")
        return "\n".join(lines)

    def get_hiss_context_hint(self, pred: FusionPrediction) -> str | None:
        hint = self.build_hiss_hint()
        return hint or None

    def sync_ms_todo(self) -> tuple[bool, list[str], str]:
        if not self.ctx or not self._repo:
            return False, [], "插件未加载"
        ms_cfg = dict(self.ctx.plugin_config.get("ms_todo_sync", {}))
        tok_env = str(ms_cfg.get("token_env", "FOCUS_MS_TODO_TOKEN"))
        token = str(ms_cfg.get("token", "")).strip() or os.environ.get(tok_env, "").strip()
        max_tasks = int(ms_cfg.get("max_tasks", 8))
        ok, titles, msg = fetch_ms_todo_tasks(token, max_tasks=max_tasks)
        if ok:
            data = self._repo.load()
            data.today_checkin["ms_todo_imported_titles"] = titles
            self._repo.save(data)
        return ok, titles, msg

    def record_progress_step(self, project_id: str, delta: int = 1) -> dict[str, Any] | None:
        if not self._repo:
            return None
        updated = self._repo.bump_project_progress(project_id, delta=delta)
        if updated and self._store:
            pct = round(project_progress_pct(updated), 1)
            self._store.append(
                "project_progress",
                {
                    "conscious_process": project_id,
                    "conscious_title": str(updated.get("title", "")),
                    "probability": pct / 100.0,
                    "mood": "happy",
                    "context_summary": f"项目推进 +{delta} 步 -> {updated.get('completed_steps')}/{updated.get('total_steps')} ({pct}%)",
                },
            )
        return updated

    def submit_checkin(
        self,
        energy_level: str,
        focus_project_ids: list[str],
        entertainment_budget: str,
        custom_intention: str = "",
    ) -> dict[str, Any]:
        assert self._repo is not None
        chk = self._repo.save_today_checkin(
            energy_level=energy_level,
            focus_project_ids=focus_project_ids,
            entertainment_budget=entertainment_budget,
            custom_intention=custom_intention,
        )
        if self._store:
            data = self._repo.load()
            picked_titles = [
                str(p.get("title", "")) for p in data.projects if p.get("id") in set(focus_project_ids)
            ]
            summary = f"精力={energy_level} | 聚焦={','.join(picked_titles) or custom_intention or '休整'} | 边界={entertainment_budget}"
            self._store.append(
                "daily_plan",
                {
                    "conscious_process": energy_level,
                    "conscious_title": ", ".join(picked_titles) or custom_intention,
                    "mood": "calm",
                    "probability": 0.0,
                    "context_summary": summary,
                },
            )
        return chk

    # ---------------- 统一并集双 Tab 窗口（ToDo 预期 + 灵感速记 -> Obsidian） ---------------- #
    def open_daily_checkin(self, initial_tab: str = "plans") -> None:
        if not self.ctx or not self._repo:
            return
        if self._dialog is not None:
            try:
                self._dialog.lift()
                if self._notebook is not None:
                    self._notebook.select(1 if initial_tab == "notes" else 0)
                return
            except tk.TclError:
                self._dialog = None
                self._notebook = None

        root = self.ctx.get_tk_root()
        win = tk.Toplevel(root) if root is not None else tk.Tk()
        self._dialog = win
        win.title("🧭 今日预期 / 项目进度  &  💡 灵感速记 (→ Obsidian)")
        win.configure(bg=BG_MAIN)
        win.geometry("760x690")
        win.attributes("-topmost", True)

        def _close() -> None:
            self._dialog = None
            self._notebook = None
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _close)

        style = ttk.Style(win)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Focus.TNotebook", background=BG_MAIN, borderwidth=0)
        style.configure(
            "Focus.TNotebook.Tab",
            background=BG_CARD,
            foreground=TEXT_MUTED,
            padding=[16, 8],
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        style.map(
            "Focus.TNotebook.Tab",
            background=[("selected", BG_MAIN)],
            foreground=[("selected", ACCENT_SAGE)],
        )

        notebook = ttk.Notebook(win, style="Focus.TNotebook")
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        self._notebook = notebook

        tab_plans = tk.Frame(notebook, bg=BG_MAIN)
        tab_notes = tk.Frame(notebook, bg=BG_MAIN)
        notebook.add(tab_plans, text="  🧭 今日预期 & 项目 / ToDo  ")
        notebook.add(tab_notes, text="  💡 灵感速记 → Obsidian  ")

        data = self._repo.load()
        self._build_plans_tab(tab_plans, data, _close)
        self._build_notes_tab(tab_notes, data)

        if initial_tab == "notes":
            notebook.select(1)

        if root is None:
            win.mainloop()

    def _build_plans_tab(self, parent: tk.Frame, data: PlansData, close_cb: Callable[[], None]) -> None:
        chk = data.today_checkin
        energy_var = tk.StringVar(value=str(chk.get("energy_level", "normal")))
        budget_var = tk.StringVar(
            value=str(chk.get("entertainment_budget") or ENTERTAINMENT_PRESETS[0])
        )
        custom_var = tk.StringVar(value=str(chk.get("custom_intention", "")))

        body = tk.Frame(parent, bg=BG_MAIN, padx=18, pady=12)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text="今天准备怎么办？（15 秒设个温和的小预期）",
            font=("Microsoft YaHei UI", 13, "bold"),
            bg=BG_MAIN,
            fg=TEXT_MAIN,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            body,
            text="根据此刻真实精力自动缩放最小开头，猫猫会在你快滑进循环时温柔提醒。",
            font=("Microsoft YaHei UI", 9),
            bg=BG_MAIN,
            fg=TEXT_MUTED,
            anchor="w",
        ).pack(fill="x", pady=(2, 8))

        if data.long_term_goals:
            goal_names = "  ·  ".join(f"🌟 {g.get('title', '')}" for g in data.long_term_goals[:3])
            goal_bar = tk.Frame(
                body, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=6
            )
            goal_bar.pack(fill="x", pady=(0, 8))
            tk.Label(
                goal_bar,
                text=f"长期方向：{goal_names}",
                font=("Microsoft YaHei UI", 8),
                bg=BG_CARD,
                fg=ACCENT_AMBER,
                wraplength=680,
                justify="left",
                anchor="w",
            ).pack(fill="x")

        tk.Label(
            body,
            text="1. 此刻真实精力状态：",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg=BG_MAIN,
            fg=ACCENT_BLUE,
            anchor="w",
        ).pack(fill="x")

        energy_frame = tk.Frame(body, bg=BG_MAIN)
        energy_frame.pack(fill="x", pady=(2, 8))

        project_step_labels: list[tuple[dict[str, Any], tk.Label]] = []
        project_prog_labels: dict[str, tk.Label] = {}

        def _refresh_steps() -> None:
            cur_e = energy_var.get()
            for proj, lbl in project_step_labels:
                lbl.config(text=f"最小开头：{micro_step_for_energy(proj, cur_e)}")

        for key in ("tired", "normal", "high"):
            tk.Radiobutton(
                energy_frame,
                text=ENERGY_LABELS[key],
                variable=energy_var,
                value=key,
                command=_refresh_steps,
                font=("Microsoft YaHei UI", 9),
                bg=BG_MAIN,
                fg=TEXT_MAIN,
                selectcolor=BG_CARD,
                activebackground=BG_MAIN,
                activeforeground=TEXT_MAIN,
                anchor="w",
            ).pack(fill="x", pady=1)

        tk.Label(
            body,
            text="2. 短期项目进度评估（勾 1~2 个今天想动一下的，完成顺手点 +1 步）：",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg=BG_MAIN,
            fg=ACCENT_SAGE,
            anchor="w",
        ).pack(fill="x", pady=(2, 4))

        proj_vars: dict[str, tk.BooleanVar] = {}
        saved_focus = set(chk.get("focus_project_ids", []))
        active_projects = [p for p in data.projects if p.get("status") != "done"]

        for proj in active_projects[:4]:
            pid = str(proj.get("id", ""))
            var = tk.BooleanVar(value=(pid in saved_focus))
            proj_vars[pid] = var

            card = tk.Frame(
                body, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=7
            )
            card.pack(fill="x", pady=3)

            top_row = tk.Frame(card, bg=BG_CARD)
            top_row.pack(fill="x")

            tk.Checkbutton(
                top_row,
                text=str(proj.get("title", "")),
                variable=var,
                font=("Microsoft YaHei UI", 10, "bold"),
                bg=BG_CARD,
                fg=TEXT_MAIN,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                activeforeground=TEXT_MAIN,
            ).pack(side="left")

            def _make_prog_text(p_obj: dict[str, Any]) -> str:
                pct = project_progress_pct(p_obj)
                idle_d = days_since_touched(str(p_obj.get("last_touched_date", "")))
                idle_tag = (
                    "今日已动 ✓"
                    if idle_d == 0
                    else (f"已 {idle_d} 天未动" if idle_d is not None else "待开启")
                )
                return f"[{_progress_bar(pct)}] {int(round(pct))}% ({p_obj.get('completed_steps', 0)}/{p_obj.get('total_steps', 1)}) · {idle_tag}"

            prog_lbl = tk.Label(
                top_row,
                text=_make_prog_text(proj),
                font=("Consolas", 9),
                bg=BG_CARD,
                fg=ACCENT_AMBER,
            )
            prog_lbl.pack(side="left", padx=(8, 6))
            project_prog_labels[pid] = prog_lbl

            def _bump(project_id: str = pid) -> None:
                updated = self.record_progress_step(project_id, delta=1)
                if updated and project_id in project_prog_labels:
                    project_prog_labels[project_id].config(text=_make_prog_text(updated))
                    if self.ctx:
                        self.ctx.show_toast(
                            f"🎉 {updated.get('title')} 进度 +1（{int(round(project_progress_pct(updated)))}%）！"
                        )

            tk.Button(
                top_row,
                text="+1 步",
                font=("Microsoft YaHei UI", 8, "bold"),
                bg=ACCENT_SAGE,
                fg="#0B1318",
                relief="flat",
                cursor="hand2",
                padx=8,
                pady=2,
                command=_bump,
            ).pack(side="right")

            step_lbl = tk.Label(
                card,
                text=f"最小开头：{micro_step_for_energy(proj, energy_var.get())}",
                font=("Microsoft YaHei UI", 9),
                bg=BG_CARD,
                fg=TEXT_MUTED,
                wraplength=670,
                justify="left",
                anchor="w",
            )
            step_lbl.pack(fill="x", pady=(2, 0))
            project_step_labels.append((proj, step_lbl))

        ms_titles = list(chk.get("ms_todo_imported_titles", []))
        if ms_titles:
            ms_box = tk.Frame(body, bg=BG_INPUT, padx=10, pady=5)
            ms_box.pack(fill="x", pady=(4, 4))
            tk.Label(
                ms_box,
                text="📋 微软 To Do 预览：" + "  |  ".join(ms_titles[:3]),
                font=("Microsoft YaHei UI", 8),
                bg=BG_INPUT,
                fg=TEXT_MUTED,
                wraplength=680,
                justify="left",
                anchor="w",
            ).pack(fill="x")

        tk.Label(
            body,
            text="3. 今晚娱乐预期边界：",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg=BG_MAIN,
            fg=ACCENT_AMBER,
            anchor="w",
        ).pack(fill="x", pady=(6, 3))

        for preset in ENTERTAINMENT_PRESETS:
            tk.Radiobutton(
                body,
                text=preset,
                variable=budget_var,
                value=preset,
                font=("Microsoft YaHei UI", 9),
                bg=BG_MAIN,
                fg=TEXT_MAIN,
                selectcolor=BG_CARD,
                activebackground=BG_MAIN,
                activeforeground=TEXT_MAIN,
                anchor="w",
            ).pack(fill="x")

        note_row = tk.Frame(body, bg=BG_MAIN)
        note_row.pack(fill="x", pady=(6, 10))
        tk.Label(
            note_row, text="补充一句想法：", font=("Microsoft YaHei UI", 9), bg=BG_MAIN, fg=TEXT_MUTED
        ).pack(side="left")
        tk.Entry(
            note_row,
            textvariable=custom_var,
            font=("Microsoft YaHei UI", 9),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
        ).pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=4)

        btn_bar = tk.Frame(body, bg=BG_MAIN)
        btn_bar.pack(fill="x")

        def _save_and_close() -> None:
            picked_ids = [pid for pid, v in proj_vars.items() if v.get()]
            self.submit_checkin(
                energy_level=energy_var.get(),
                focus_project_ids=picked_ids,
                entertainment_budget=budget_var.get(),
                custom_intention=custom_var.get(),
            )
            if self.ctx:
                self.ctx.show_toast("🧭 今日小预期已记下！猫猫会按这个节奏陪你～")
            close_cb()

        tk.Button(
            btn_bar,
            text="✅ 定好今日小预期",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg=ACCENT_SAGE,
            fg="#0B1318",
            relief="flat",
            cursor="hand2",
            padx=16,
            pady=6,
            command=_save_and_close,
        ).pack(side="left", padx=(0, 8))

        def _pull_ms_todo() -> None:
            ok, _titles, msg = self.sync_ms_todo()
            if self.ctx:
                self.ctx.show_toast(f"📋 {msg}")
            if ok:
                close_cb()
                self.open_daily_checkin(initial_tab="plans")

        tk.Button(
            btn_bar,
            text="📋 拉取微软 To Do",
            font=("Microsoft YaHei UI", 9),
            bg=BG_CARD,
            fg=TEXT_MAIN,
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=6,
            command=_pull_ms_todo,
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            btn_bar,
            text="今天先跳过",
            font=("Microsoft YaHei UI", 9),
            bg=BG_CARD,
            fg=TEXT_MUTED,
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=6,
            command=close_cb,
        ).pack(side="right")

    def _build_notes_tab(self, parent: tk.Frame, data: PlansData) -> None:
        """Tab 2：极简灵感速记（支持修改标题、记录文本、自动写入 Obsidian 收件箱、多端同步）。"""
        repo = self._notes_repo
        if repo is None:
            return

        wrapper = tk.Frame(parent, bg=BG_MAIN, padx=14, pady=12)
        wrapper.pack(fill="both", expand=True)

        # 顶部工具条
        top_bar = tk.Frame(wrapper, bg=BG_MAIN)
        top_bar.pack(fill="x", pady=(0, 8))

        search_var = tk.StringVar()
        tk.Entry(
            top_bar,
            textvariable=search_var,
            font=("Microsoft YaHei UI", 9),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
            width=26,
        ).pack(side="left", ipady=4, padx=(0, 8))

        status_var = tk.StringVar(
            value=(
                f"Obsidian 自动同步目录：{repo.obsidian_inbox_dir}"
                if repo.obsidian_inbox_dir
                else "提示：在 config.json 填写 obsidian_inbox_dir 即可保存时自动写入 Obsidian"
            )
        )

        split = tk.Frame(wrapper, bg=BG_MAIN)
        split.pack(fill="both", expand=True)

        # 左侧笔记列表
        left = tk.Frame(split, bg=BG_CARD, width=230, highlightbackground=BORDER, highlightthickness=1)
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)

        listbox = tk.Listbox(
            left,
            bg=BG_CARD,
            fg=TEXT_MAIN,
            selectbackground="#294258",
            selectforeground=ACCENT_SAGE,
            borderwidth=0,
            highlightthickness=0,
            font=("Microsoft YaHei UI", 10),
        )
        listbox.pack(fill="both", expand=True, padx=6, pady=6)

        # 右侧编辑区（标题 + 关联项目 + 正文）
        right = tk.Frame(split, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        right.pack(side="left", fill="both", expand=True)

        state: dict[str, Any] = {"notes": [], "current_id": None}

        title_var = tk.StringVar()
        tk.Label(
            right, text="标题（支持随时修改，Obsidian 文件会自动重命名）：", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=ACCENT_BLUE, anchor="w"
        ).pack(fill="x")
        title_entry = tk.Entry(
            right,
            textvariable=title_var,
            font=("Microsoft YaHei UI", 12, "bold"),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
        )
        title_entry.pack(fill="x", pady=(4, 8), ipady=5)

        proj_row = tk.Frame(right, bg=BG_CARD)
        proj_row.pack(fill="x", pady=(0, 8))
        tk.Label(proj_row, text="关联项目：", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=TEXT_MUTED).pack(side="left")
        proj_choices = ["（不关联）"] + [f"{p.get('id')} | {p.get('title')}" for p in data.projects]
        proj_var = tk.StringVar(value=proj_choices[0])
        proj_combo = ttk.Combobox(proj_row, textvariable=proj_var, values=proj_choices, state="readonly", width=36)
        proj_combo.pack(side="left", padx=(6, 0))

        tk.Label(right, text="正文内容：", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=TEXT_MUTED, anchor="w").pack(fill="x")
        content_text = tk.Text(
            right,
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            font=("Microsoft YaHei UI", 10),
            relief="flat",
            wrap="word",
            height=16,
        )
        content_text.pack(fill="both", expand=True, pady=(4, 10))

        def _selected_project_id() -> str:
            val = proj_var.get()
            if "|" in val:
                return val.split("|", 1)[0].strip()
            return ""

        def _set_project_choice(pid: str) -> None:
            for ch in proj_choices:
                if pid and ch.startswith(f"{pid} |"):
                    proj_var.set(ch)
                    return
            proj_var.set(proj_choices[0])

        def _refresh_list(select_id: str | None = None) -> None:
            items = repo.list_notes(query=search_var.get())
            state["notes"] = items
            listbox.delete(0, "end")
            for idx, n in enumerate(items):
                tag = "📱" if n.source == "mobile" else ("📥" if n.source == "youdao" else "💡")
                listbox.insert("end", f"{tag} {n.title}")
                if select_id and n.id == select_id:
                    listbox.selection_clear(0, "end")
                    listbox.selection_set(idx)

        def _new_note() -> None:
            state["current_id"] = None
            title_var.set("")
            content_text.delete("1.0", "end")
            _set_project_choice("")
            listbox.selection_clear(0, "end")
            title_entry.focus_set()
            status_var.set("正在新建一条灵感...")

        def _on_select(_event=None) -> None:
            sel = listbox.curselection()
            if not sel:
                return
            note = state["notes"][sel[0]]
            state["current_id"] = note.id
            title_var.set(note.title)
            content_text.delete("1.0", "end")
            content_text.insert("1.0", note.content)
            _set_project_choice(note.project_id)
            obs_tag = f" | Obsidian: {note.obsidian_file}" if note.obsidian_file else ""
            status_var.set(f"最后更新：{note.updated_at}（来源：{note.source}）{obs_tag}")

        def _save_note() -> None:
            t = title_var.get().strip()
            body_txt = content_text.get("1.0", "end-1c")
            pid = _selected_project_id()
            if not t and not body_txt.strip():
                status_var.set("标题和正文不能同时为空")
                return
            if state["current_id"]:
                updated = repo.update_note(
                    state["current_id"], title=t or "未命名灵感", content=body_txt, project_id=pid
                )
                if updated:
                    _refresh_list(select_id=updated.id)
                    status_var.set(f"✅ 已保存并更新标题：{updated.title}")
            else:
                created = repo.create_note(title=t, content=body_txt, project_id=pid, source="pc")
                state["current_id"] = created.id
                title_var.set(created.title)
                _refresh_list(select_id=created.id)
                status_var.set(f"✅ 新灵感已保存：{created.title}")

        def _delete_note() -> None:
            cid = state["current_id"]
            if not cid:
                return
            repo.delete_note(cid)
            _new_note()
            _refresh_list()
            status_var.set("已删除该条灵感")

        def _sync_obsidian() -> None:
            _ok, _cnt, msg = repo.sync_all_to_obsidian()
            status_var.set(msg)

        def _sync_cloud() -> None:
            if not self._cloud_notes_sync:
                status_var.set("请先在 config.json 启用 idea_inbox 插件并配置 Supabase")
                return

            def _worker() -> None:
                _ok, msg = self._cloud_notes_sync()  # type: ignore[misc]
                parent.after(0, lambda: (status_var.set(msg), _refresh_list(select_id=state["current_id"])))

            status_var.set("正在进行云端双向同步...")
            threading.Thread(target=_worker, daemon=True).start()

        def _import_youdao() -> None:
            folder = filedialog.askdirectory(title="选择有道云导出的 .md / .txt 文件夹")
            if not folder:
                return
            cnt = repo.import_folder(Path(folder), source="youdao")
            _refresh_list()
            status_var.set(f"📥 已从有道云目录导入 {cnt} 条笔记（并同步 Obsidian）")

        listbox.bind("<<ListboxSelect>>", _on_select)
        search_var.trace_add("write", lambda *_: _refresh_list(select_id=state["current_id"]))

        tk.Button(
            top_bar, text="＋ 新建灵感", font=("Microsoft YaHei UI", 9, "bold"),
            bg=ACCENT_SAGE, fg="#0B1318", relief="flat", cursor="hand2", padx=10, pady=4, command=_new_note
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            top_bar, text="🔄 同步 Obsidian", font=("Microsoft YaHei UI", 9),
            bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=8, pady=4, command=_sync_obsidian
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            top_bar, text="☁️ 云端多端同步", font=("Microsoft YaHei UI", 9),
            bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=8, pady=4, command=_sync_cloud
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            top_bar, text="📥 导入有道云", font=("Microsoft YaHei UI", 9),
            bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=8, pady=4, command=_import_youdao
        ).pack(side="left")

        act_bar = tk.Frame(right, bg=BG_CARD)
        act_bar.pack(fill="x")
        tk.Button(
            act_bar, text="💾 保存（自动同步 Obsidian）", font=("Microsoft YaHei UI", 9, "bold"),
            bg=ACCENT_SAGE, fg="#0B1318", relief="flat", cursor="hand2", padx=14, pady=5, command=_save_note
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            act_bar, text="删除", font=("Microsoft YaHei UI", 9),
            bg="#3D262B", fg="#F08A8A", relief="flat", cursor="hand2", padx=10, pady=5, command=_delete_note
        ).pack(side="right")

        tk.Label(
            wrapper, textvariable=status_var, font=("Microsoft YaHei UI", 8), bg=BG_MAIN, fg=TEXT_MUTED, anchor="w"
        ).pack(fill="x", pady=(6, 0))

        _refresh_list()
        if state["notes"]:
            listbox.selection_set(0)
            _on_select()

    def get_menu_items(self) -> list[PluginMenuItem]:
        return [
            PluginMenuItem(
                label="🧭 今日预期 / 项目进度 & 灵感",
                callback=lambda: self.open_daily_checkin(initial_tab="plans"),
            )
        ]
