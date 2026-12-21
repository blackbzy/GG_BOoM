"""壁纸遮障、强制休息计时器、自动识别缓冲窗与“下一步最小行动”引导 UI。

完全基于 Python 内置 tkinter，无需额外 UI 框架。
支持两种壁纸遮障模式：
1. wallpaper_engine：最小化其他窗口 + 半透明深色玻璃遮罩，透出 Wallpaper Engine 动态壁纸同时拦截操作。
2. image：加载 wallpapers/ 目录下的本地图片作为全屏沉浸壁纸遮障（安装 Pillow 后支持 JPG/WEBP，否则支持 PNG/深色渐变）。
"""

from __future__ import annotations

import random
import tkinter as tk
from pathlib import Path
from typing import Callable

from . import win_bridge
from .config import AppConfig, MicroAction

# 配色方案：柔和深海蓝灰 + 暖米白文字 + 鼠尾草绿/琥珀强调色
BG_DEEP = "#0D131A"
CARD_BG = "#16202B"
CARD_HOVER = "#1E2C3B"
BORDER_COLOR = "#2A3B4D"
TEXT_PRIMARY = "#EDF2F7"
TEXT_MUTED = "#9FB3C8"
ACCENT_SAGE = "#5EC29A"
ACCENT_AMBER = "#F0B464"
ACCENT_BLUE = "#6CA8F1"
ACCENT_CORAL = "#E67E7E"

RELAX_CUES = [
    "摘下耳机，把视线离开屏幕，起身倒半杯温水",
    "缓慢吸气 4 秒 → 停顿 4 秒 → 缓缓呼气 6 秒，松开肩膀",
    "活动一下手腕和脖颈，让大脑从「再来一把」的惯性里退出来",
    "后台已自动准备好「下一步最小行动」文本，等会儿直接开个头就行",
]


def _pick_wallpaper_file(folder: Path) -> Path | None:
    if not folder.exists():
        return None
    exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts]
    return random.choice(files) if files else None


def _load_background_image(path: Path, width: int, height: int):
    """尝试加载并裁剪填充屏幕的壁纸图；无 Pillow 时退化为 tkinter PhotoImage (PNG)。"""
    try:
        from PIL import Image, ImageEnhance, ImageTk  # type: ignore

        img = Image.open(path).convert("RGB")
        iw, ih = img.size
        scale = max(width / iw, height / ih)
        nw, nh = int(iw * scale), int(ih * scale)
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        left = (nw - width) // 2
        top = (nh - height) // 2
        img = img.crop((left, top, left + width, top + height))
        # 适度压暗壁纸，保证前景计时器和文字清晰不刺眼
        img = ImageEnhance.Brightness(img).enhance(0.42)
        return ImageTk.PhotoImage(img)
    except Exception:
        if path.suffix.lower() == ".png":
            try:
                return tk.PhotoImage(file=str(path))
            except Exception:
                return None
        return None


def show_grace_warning(
    reason: str,
    window_title: str,
    countdown_seconds: int,
    exemption_minutes: int,
) -> tuple[str, str]:
    """在右下角弹出自动识别缓冲窗。

    返回值:
        ("trigger", "") -> 倒计时归零或用户点击“立刻切去休息”
        ("exempt", study_note) -> 用户填写正在学习的内容，申请免打扰
    """
    result: dict[str, str] = {"action": "trigger", "note": ""}

    root = tk.Tk()
    root.title("专注状态确认")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=CARD_BG)

    win_w, win_h = 420, 260
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    pos_x = max(20, screen_w - win_w - 28)
    pos_y = max(20, screen_h - win_h - 68)
    root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")

    frame = tk.Frame(root, bg=CARD_BG, highlightbackground=ACCENT_AMBER, highlightthickness=2)
    frame.pack(fill="both", expand=True, padx=1, pady=1)

    remaining = {"sec": max(5, countdown_seconds)}
    paused_for_input = {"value": False}

    header = tk.Label(
        frame,
        text="检测到你可能进入循环消耗状态",
        font=("Microsoft YaHei UI", 12, "bold"),
        bg=CARD_BG,
        fg=ACCENT_AMBER,
        anchor="w",
    )
    header.pack(fill="x", padx=18, pady=(14, 4))

    short_title = (window_title[:32] + "...") if len(window_title) > 35 else window_title
    detail = tk.Label(
        frame,
        text=f"原因：{reason}\n当前窗口：{short_title or '未知'}",
        font=("Microsoft YaHei UI", 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        justify="left",
        anchor="w",
    )
    detail.pack(fill="x", padx=18, pady=(0, 8))

    countdown_lbl = tk.Label(
        frame,
        text=f"{remaining['sec']} 秒后自动切换到休息环境",
        font=("Microsoft YaHei UI", 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    )
    countdown_lbl.pack(fill="x", padx=18, pady=(0, 10))

    # 隐藏的学习声明输入框（点击“我在学习”时展开，用微摩擦过滤无意识敷衍）
    study_box = tk.Frame(frame, bg=CARD_BG)
    study_hint = tk.Label(
        study_box,
        text=f"写一句你正在学什么（至少 4 个字，免打扰 {exemption_minutes} 分钟）：",
        font=("Microsoft YaHei UI", 9),
        bg=CARD_BG,
        fg=ACCENT_SAGE,
        anchor="w",
    )
    study_hint.pack(fill="x")
    note_var = tk.StringVar()
    note_entry = tk.Entry(
        study_box,
        textvariable=note_var,
        font=("Microsoft YaHei UI", 10),
        bg="#0F1720",
        fg=TEXT_PRIMARY,
        insertbackground=TEXT_PRIMARY,
        relief="flat",
    )
    note_entry.pack(fill="x", pady=(4, 6), ipady=4)

    err_lbl = tk.Label(
        study_box, text="", font=("Microsoft YaHei UI", 8), bg=CARD_BG, fg=ACCENT_CORAL, anchor="w"
    )
    err_lbl.pack(fill="x")

    def confirm_study(_event=None) -> None:
        note = note_var.get().strip()
        if len(note) < 4:
            err_lbl.config(text="请至少写 4 个字说明学习主题（例如：看操作系统网课）")
            return
        result["action"] = "exempt"
        result["note"] = note
        root.destroy()

    note_entry.bind("<Return>", confirm_study)

    btn_row = tk.Frame(frame, bg=CARD_BG)
    btn_row.pack(fill="x", padx=18, pady=(4, 14))

    def trigger_now() -> None:
        result["action"] = "trigger"
        root.destroy()

    def expand_study() -> None:
        if not paused_for_input["value"]:
            paused_for_input["value"] = True
            study_box.pack(fill="x", padx=18, pady=(0, 6), before=btn_row)
            root.geometry(f"{win_w}x340+{pos_x}+{max(20, screen_h - 340 - 68)}")
            countdown_lbl.config(text="已暂停倒计时，请确认学习内容：")
            study_btn.config(text="确认提交学习说明", command=confirm_study)
            note_entry.focus_set()

    rest_btn = tk.Button(
        btn_row,
        text="立刻切去休息",
        font=("Microsoft YaHei UI", 10, "bold"),
        bg=ACCENT_SAGE,
        fg="#0B1318",
        activebackground="#76D4AE",
        relief="flat",
        cursor="hand2",
        padx=14,
        pady=6,
        command=trigger_now,
    )
    rest_btn.pack(side="left", padx=(0, 10))

    study_btn = tk.Button(
        btn_row,
        text=f"我在学习（免打扰{exemption_minutes}分）",
        font=("Microsoft YaHei UI", 9),
        bg=CARD_HOVER,
        fg=TEXT_PRIMARY,
        activebackground=BORDER_COLOR,
        relief="flat",
        cursor="hand2",
        padx=10,
        pady=6,
        command=expand_study,
    )
    study_btn.pack(side="left")

    def tick_timer() -> None:
        if paused_for_input["value"]:
            return
        remaining["sec"] -= 1
        if remaining["sec"] <= 0:
            trigger_now()
            return
        countdown_lbl.config(text=f"{remaining['sec']} 秒后自动切换到休息环境")
        root.after(1000, tick_timer)

    root.after(1000, tick_timer)
    root.mainloop()
    return result["action"], result["note"]


class EnvironmentSwitchOverlay:
    """三阶段全屏壁纸遮障：
    Phase 1: 强制休息倒计时（锁定切屏 + 播放放松音乐 + 后台已生成下一步文本）
    Phase 2: 最小行动“开个头”选择面板（画画 / 阅读 / 回电脑学习 / 收工）
    Phase 3: 离电脑伴奏守护态（选画画/阅读/收工后，电脑变为轻音乐海报墙并可自动熄屏）
    """

    def __init__(
        self,
        config: AppConfig,
        options: list[MicroAction],
        music_player: win_bridge.MusicPlayer,
        trigger_reason: str,
        killed_processes: list[str],
        on_action_selected: Callable[[MicroAction], str],
        master: tk.Tk | None = None,
    ) -> None:
        self.cfg = config
        self.options = options
        self.music = music_player
        self.trigger_reason = trigger_reason
        self.killed_processes = killed_processes
        self.on_action_selected = on_action_selected
        self._master = master

        self.selected_action: MicroAction | None = None
        self._phase: str = "break"  # "break" | "handoff" | "offline_companion"
        self._remaining_break_sec: int = max(5, int(round(config.break_duration_minutes * 60)))
        self._cue_index: int = 0
        self._typed_buffer: str = ""
        self._offline_remaining_sec: int = 0
        self._screen_off_remaining_sec: int = 0
        self._screen_off_enabled: bool = False
        self._bg_photo = None
        self._secondary_windows: list[tk.Toplevel] = []
        self._root: tk.Tk | tk.Toplevel | None = None

    def run(self) -> MicroAction | None:
        """阻塞运行遮障界面直到用户选择回电脑任务或结束离线守护。"""
        root: tk.Tk | tk.Toplevel = tk.Toplevel(self._master) if self._master is not None else tk.Tk()
        self._root = root
        root.title("Focus Switch · 环境切换")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=BG_DEEP)

        monitors = win_bridge.get_monitors()
        primary = monitors[0]
        root.geometry(f"{primary.width}x{primary.height}+{primary.left}+{primary.top}")

        # 副屏同样加遮罩，避免注意力跳到副屏
        for mon in monitors[1:]:
            sub = tk.Toplevel(root)
            sub.overrideredirect(True)
            sub.attributes("-topmost", True)
            sub.configure(bg=BG_DEEP)
            sub.geometry(f"{mon.width}x{mon.height}+{mon.left}+{mon.top}")
            if self.cfg.overlay_mode == "wallpaper_engine":
                sub.attributes("-alpha", self.cfg.wallpaper_alpha)
            sub.protocol("WM_DELETE_WINDOW", lambda: None)
            self._secondary_windows.append(sub)

        # 壁纸遮障样式：Wallpaper Engine 透显模式 或 自定义图片模式
        self._canvas = tk.Canvas(root, bg=BG_DEEP, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)

        if self.cfg.overlay_mode == "wallpaper_engine":
            root.attributes("-alpha", self.cfg.wallpaper_alpha)
        else:
            wp_dir = self.cfg.resolve_path(self.cfg.wallpaper_folder)
            wp_file = _pick_wallpaper_file(wp_dir)
            if wp_file is not None:
                self._bg_photo = _load_background_image(wp_file, primary.width, primary.height)
                if self._bg_photo is not None:
                    self._canvas.create_image(0, 0, anchor="nw", image=self._bg_photo)

        # 拦截常规关闭与快捷键逃逸
        root.protocol("WM_DELETE_WINDOW", self._ignore_event)
        root.bind("<Alt-F4>", self._ignore_event)
        root.bind("<Escape>", self._ignore_event)
        root.bind("<Key>", self._on_key_press)

        # 居中主卡片容器
        self._card = tk.Frame(
            self._canvas,
            bg=CARD_BG,
            highlightbackground=BORDER_COLOR,
            highlightthickness=1,
            padx=42,
            pady=36,
        )
        self._canvas.create_window(
            primary.width // 2, primary.height // 2, window=self._card, anchor="center"
        )

        self._render_break_phase()
        self._enforce_focus_loop()
        self._tick_break_timer()
        if self._master is not None:
            self._master.wait_window(root)
        else:
            root.mainloop()
        return self.selected_action

    def _ignore_event(self, _event=None) -> str:
        return "break"

    def _on_key_press(self, event: tk.Event) -> None:
        """隐藏的紧急解锁口令：仅用于真实紧急情况，防止锁死电脑。"""
        phrase = self.cfg.emergency_unlock_phrase
        if not phrase or not event.char or not event.char.isprintable():
            return
        self._typed_buffer = (self._typed_buffer + event.char.lower())[-len(phrase) :]
        if self._typed_buffer == phrase:
            self._close_overlay()

    def _enforce_focus_loop(self) -> None:
        if not self._root:
            return
        try:
            if self._phase == "break":
                self._root.lift()
                self._root.attributes("-topmost", True)
                self._root.focus_force()
            self._root.after(450, self._enforce_focus_loop)
        except tk.TclError:
            pass

    def _clear_card(self) -> None:
        for child in self._card.winfo_children():
            child.destroy()

    def _build_music_bar(self, parent: tk.Widget) -> None:
        if not self.cfg.music.enabled:
            return
        bar = tk.Frame(parent, bg=CARD_BG)
        bar.pack(pady=(16, 0))

        track_text = (
            f"♪ 放松伴奏：{self.music.current_track_name}"
            if self.music.current_track_name
            else "♪ 将 MP3/WAV 放入 music 文件夹可自动播放伴奏"
        )
        track_lbl = tk.Label(
            bar, text=track_text, font=("Microsoft YaHei UI", 10), bg=CARD_BG, fg=TEXT_MUTED
        )
        track_lbl.pack(side="left", padx=(0, 14))

        if self.music.current_track_name:
            def _next() -> None:
                name = self.music.next_track()
                if name:
                    track_lbl.config(text=f"♪ 放松伴奏：{name}")

            def _mute() -> None:
                muted = self.music.toggle_mute()
                mute_btn.config(text="取消静音" if muted else "静音")

            tk.Button(
                bar,
                text="换一首",
                font=("Microsoft YaHei UI", 9),
                bg=CARD_HOVER,
                fg=TEXT_PRIMARY,
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=3,
                command=_next,
            ).pack(side="left", padx=(0, 8))

            mute_btn = tk.Button(
                bar,
                text="静音",
                font=("Microsoft YaHei UI", 9),
                bg=CARD_HOVER,
                fg=TEXT_PRIMARY,
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=3,
                command=_mute,
            )
            mute_btn.pack(side="left")

    # ---------------- Phase 1: 强制休息倒计时 ---------------- #
    def _render_break_phase(self) -> None:
        self._phase = "break"
        self._clear_card()

        killed_info = (
            f"已清理：{', '.join(self.killed_processes[:4])}"
            if self.killed_processes
            else "已切出当前窗口，进入冷静缓冲"
        )
        tk.Label(
            self._card,
            text=f"🌿 环境已切换 · {killed_info}",
            font=("Microsoft YaHei UI", 11),
            bg=CARD_BG,
            fg=ACCENT_SAGE,
        ).pack(pady=(0, 12))

        self._timer_lbl = tk.Label(
            self._card,
            text=self._fmt_mmss(self._remaining_break_sec),
            font=("Segoe UI", 64, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
        )
        self._timer_lbl.pack(pady=(4, 14))

        self._cue_lbl = tk.Label(
            self._card,
            text=RELAX_CUES[0],
            font=("Microsoft YaHei UI", 14),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
            wraplength=640,
            justify="center",
        )
        self._cue_lbl.pack(pady=(0, 10))

        tk.Label(
            self._card,
            text="倒计时结束前暂不允许切回桌面 · 后台已同步打开「下一步最小行动」文本",
            font=("Microsoft YaHei UI", 10),
            bg=CARD_BG,
            fg=TEXT_MUTED,
        ).pack(pady=(4, 6))

        self._build_music_bar(self._card)

    def _tick_break_timer(self) -> None:
        if not self._root or self._phase != "break":
            return
        if self._remaining_break_sec <= 0:
            win_bridge.play_gentle_chime()
            self._render_handoff_phase()
            return

        self._timer_lbl.config(text=self._fmt_mmss(self._remaining_break_sec))
        if self._remaining_break_sec % 40 == 0:
            self._cue_index = (self._cue_index + 1) % len(RELAX_CUES)
            self._cue_lbl.config(text=RELAX_CUES[self._cue_index])

        self._remaining_break_sec -= 1
        self._root.after(1000, self._tick_break_timer)

    # ---------------- Phase 2: 下一步最小行动面板 ---------------- #
    def _render_handoff_phase(self) -> None:
        self._phase = "handoff"
        self._clear_card()

        tk.Label(
            self._card,
            text="✨ 放松完成 · 选一个最小行动，只开个头",
            font=("Microsoft YaHei UI", 18, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
        ).pack(pady=(0, 6))

        tk.Label(
            self._card,
            text="不要盯着空桌面发呆。选好后：离电脑任务会联动 Android 防刷屏，回电脑任务会直接拉起提示文本。",
            font=("Microsoft YaHei UI", 10),
            bg=CARD_BG,
            fg=TEXT_MUTED,
        ).pack(pady=(0, 18))

        grid = tk.Frame(self._card, bg=CARD_BG)
        grid.pack(fill="both", expand=True)

        mode_style = {
            "offline": ("离电脑 · 伴奏+手机联动", ACCENT_SAGE),
            "online": ("回电脑 · 打开文本+锁游戏", ACCENT_BLUE),
            "sleep": ("今日收工 · 熄屏+勿扰", ACCENT_AMBER),
        }

        for idx, action in enumerate(self.options):
            badge_text, accent = mode_style.get(action.mode, ("下一步", ACCENT_SAGE))
            row = idx // 2
            col = idx % 2

            tile = tk.Frame(
                grid,
                bg=CARD_HOVER,
                highlightbackground=BORDER_COLOR,
                highlightthickness=1,
                padx=18,
                pady=14,
                width=350,
                height=155,
            )
            tile.grid(row=row, column=col, padx=10, pady=10, sticky="nsew")
            tile.grid_propagate(False)

            tk.Label(
                tile,
                text=f"{badge_text} · {action.duration_minutes} 分钟",
                font=("Microsoft YaHei UI", 9, "bold"),
                bg=CARD_HOVER,
                fg=accent,
                anchor="w",
            ).pack(fill="x")

            tk.Label(
                tile,
                text=action.title,
                font=("Microsoft YaHei UI", 13, "bold"),
                bg=CARD_HOVER,
                fg=TEXT_PRIMARY,
                anchor="w",
            ).pack(fill="x", pady=(4, 4))

            tk.Label(
                tile,
                text=f"开个头：{action.first_step}",
                font=("Microsoft YaHei UI", 9),
                bg=CARD_HOVER,
                fg=TEXT_MUTED,
                wraplength=310,
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            tk.Button(
                tile,
                text="就从这个开始 →",
                font=("Microsoft YaHei UI", 9, "bold"),
                bg=accent,
                fg="#0B1318",
                relief="flat",
                cursor="hand2",
                padx=12,
                pady=4,
                command=lambda a=action: self._handle_choose_action(a),
            ).pack(anchor="e", side="bottom")

        self._build_music_bar(self._card)

    def _handle_choose_action(self, action: MicroAction) -> None:
        self.selected_action = action
        sync_status = self.on_action_selected(action)

        if action.mode == "online":
            # 回电脑学习模式：释放遮障，回到后台文本
            self._close_overlay()
        else:
            # 离电脑画画/阅读/收工模式：进入伴奏海报守护态
            self._render_offline_companion(action, sync_status)

    # ---------------- Phase 3: 离电脑伴奏守护态 ---------------- #
    def _render_offline_companion(self, action: MicroAction, sync_status: str) -> None:
        self._phase = "offline_companion"
        self._clear_card()

        self._offline_remaining_sec = max(60, action.duration_minutes * 60)
        self._screen_off_remaining_sec = max(0, action.auto_screen_off_seconds)
        self._screen_off_enabled = self._screen_off_remaining_sec > 0

        tk.Label(
            self._card,
            text="🎨 离电脑守护态 · 电脑已转为安静伴奏模式"
            if action.mode == "offline"
            else "🌙 今晚收工 · 远离屏幕安心休息",
            font=("Microsoft YaHei UI", 12, "bold"),
            bg=CARD_BG,
            fg=ACCENT_SAGE if action.mode == "offline" else ACCENT_AMBER,
        ).pack(pady=(0, 10))

        tk.Label(
            self._card,
            text=action.title,
            font=("Microsoft YaHei UI", 24, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
        ).pack(pady=(0, 10))

        step_box = tk.Frame(
            self._card,
            bg="#101820",
            highlightbackground=ACCENT_SAGE,
            highlightthickness=1,
            padx=22,
            pady=16,
        )
        step_box.pack(fill="x", pady=(4, 14))

        tk.Label(
            step_box,
            text=f"★ 现在只做这第一步：\n{action.first_step}",
            font=("Microsoft YaHei UI", 13),
            bg="#101820",
            fg=TEXT_PRIMARY,
            wraplength=600,
            justify="left",
        ).pack(anchor="w")

        if action.after_tip:
            tk.Label(
                step_box,
                text=f"💡 {action.after_tip}",
                font=("Microsoft YaHei UI", 10),
                bg="#101820",
                fg=TEXT_MUTED,
                wraplength=600,
                justify="left",
            ).pack(anchor="w", pady=(8, 0))

        self._offline_timer_lbl = tk.Label(
            self._card,
            text=f"本次守护计时：{self._fmt_mmss(self._offline_remaining_sec)}",
            font=("Segoe UI", 20, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
        )
        self._offline_timer_lbl.pack(pady=(4, 6))

        if sync_status:
            tk.Label(
                self._card,
                text=f"📱 {sync_status}",
                font=("Microsoft YaHei UI", 10),
                bg=CARD_BG,
                fg=ACCENT_BLUE,
            ).pack(pady=(0, 8))

        self._screen_off_lbl = tk.Label(
            self._card,
            text="",
            font=("Microsoft YaHei UI", 9),
            bg=CARD_BG,
            fg=ACCENT_AMBER,
        )
        self._screen_off_lbl.pack(pady=(0, 10))

        ctrl_row = tk.Frame(self._card, bg=CARD_BG)
        ctrl_row.pack(pady=(6, 4))

        if self._screen_off_enabled:
            def _toggle_screen_off() -> None:
                self._screen_off_enabled = not self._screen_off_enabled
                toggle_btn.config(
                    text="开启自动熄屏" if not self._screen_off_enabled else "取消自动熄屏"
                )
                if not self._screen_off_enabled:
                    self._screen_off_lbl.config(text="已取消自动熄屏，保持海报墙常亮")

            toggle_btn = tk.Button(
                ctrl_row,
                text="取消自动熄屏",
                font=("Microsoft YaHei UI", 9),
                bg=CARD_HOVER,
                fg=TEXT_PRIMARY,
                relief="flat",
                cursor="hand2",
                padx=12,
                pady=6,
                command=_toggle_screen_off,
            )
            toggle_btn.pack(side="left", padx=6)

        tk.Button(
            ctrl_row,
            text="立即熄屏去行动",
            font=("Microsoft YaHei UI", 9),
            bg=CARD_HOVER,
            fg=TEXT_PRIMARY,
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=win_bridge.turn_off_monitor,
        ).pack(side="left", padx=6)

        confirm_state = {"armed": False}

        def _unlock_click() -> None:
            if not confirm_state["armed"]:
                confirm_state["armed"] = True
                unlock_btn.config(text="再次点击确认返回电脑桌面", bg=ACCENT_AMBER, fg="#0B1318")
            else:
                self._close_overlay()

        unlock_btn = tk.Button(
            ctrl_row,
            text="完成离线行动 · 解锁电脑",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=BORDER_COLOR,
            fg=TEXT_PRIMARY,
            relief="flat",
            cursor="hand2",
            padx=14,
            pady=6,
            command=_unlock_click,
        )
        unlock_btn.pack(side="left", padx=6)

        if self.cfg.music.keep_playing_in_offline_mode:
            self._build_music_bar(self._card)
        else:
            self.music.stop()

        self._tick_offline_companion()

    def _tick_offline_companion(self) -> None:
        if not self._root or self._phase != "offline_companion":
            return
        if self._offline_remaining_sec > 0:
            self._offline_remaining_sec -= 1
            self._offline_timer_lbl.config(
                text=f"本次守护计时：{self._fmt_mmss(self._offline_remaining_sec)}"
            )
        else:
            self._offline_timer_lbl.config(text="🎉 本轮离线专注时间已满，随时可以回来或继续")

        if self._screen_off_enabled and self._screen_off_remaining_sec > 0:
            self._screen_off_lbl.config(
                text=f"电脑将在 {self._screen_off_remaining_sec} 秒后自动熄屏（轻音乐仍会继续播放）"
            )
            self._screen_off_remaining_sec -= 1
            if self._screen_off_remaining_sec == 0:
                self._screen_off_enabled = False
                self._screen_off_lbl.config(text="已自动熄屏，动一下鼠标可唤醒")
                win_bridge.turn_off_monitor()

        self._root.after(1000, self._tick_offline_companion)

    def _close_overlay(self) -> None:
        self.music.stop()
        for sub in self._secondary_windows:
            try:
                sub.destroy()
            except Exception:
                pass
        self._secondary_windows.clear()
        if self._root:
            try:
                self._root.destroy()
            except Exception:
                pass
            self._root = None

    @staticmethod
    def _fmt_mmss(total_sec: int) -> str:
        total_sec = max(0, total_sec)
        m, s = divmod(total_sec, 60)
        return f"{m:02d}:{s:02d}"
