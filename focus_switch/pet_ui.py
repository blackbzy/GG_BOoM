"""桌面守护猫（桌宠）UI：猫哈气提醒 + 交互式训练反馈气泡 + 跨端融合状态面板。

设计特点：
- Windows 下采用透明背景悬浮（-transparentcolor），桌宠直接趴在桌面角落，无丑陋方框。
- 4 种情绪动画：calm（平静眨眼摇尾）、suspicious（竖耳盯屏）、hiss（飞机耳炸毛哈气 + 💢）、happy（被教乖/休息后眯眼）。
- 哈气时自动在猫上方弹出训练气泡：展示 PC 意识区 + 手机端融合理由，提供「准 / 不准 / 短暂放松」按钮即时训练模型，
  并可一键衔接「壁纸遮障 + 轻音乐 + 最小行动」休息闭环。
"""

from __future__ import annotations

import math
import sys
import tkinter as tk
from pathlib import Path
from typing import Callable

try:
    from PIL import Image, ImageTk  # type: ignore[import-not-found]
except Exception:
    Image = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]

from . import win_bridge
from .config import AppConfig
from .fusion_trainer import FusionPrediction, TrainingStats
from .plugin_sdk import PluginMenuItem, PluginPostFeedbackAction

CHROMA_KEY = "#010203"
BUBBLE_BG = "#16202B"
BUBBLE_CARD = "#1E2C3B"
BUBBLE_BORDER = "#33485E"
TEXT_MAIN = "#EDF2F7"
TEXT_SUB = "#9FB3C8"
COLOR_HISS = "#F06E6E"
COLOR_WARN = "#F0B464"
COLOR_OK = "#5EC29A"
COLOR_INFO = "#6CA8F1"


class DesktopCatPet:
    """精简透明桌面守护猫：仅负责情绪动画、猫哈气反馈训练与插件菜单挂载。"""

    PET_TITLE = "Focus Switch · 桌宠"

    def __init__(
        self,
        config: AppConfig,
        on_feedback: Callable[[FusionPrediction, str], TrainingStats],
        on_simulate_hiss: Callable[[], FusionPrediction],
        status_snapshot_provider: Callable[[], dict],
        poll_tick_callback: Callable[[], None],
        on_quit: Callable[[], None],
        plugin_menu_items: list[PluginMenuItem] | None = None,
        post_accurate_actions: list[PluginPostFeedbackAction] | None = None,
        hiss_hints_provider: Callable[[FusionPrediction], list[str]] | None = None,
        on_timer_freeze: Callable[[str], None] | None = None,
        on_open_vault: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = config
        self.on_feedback = on_feedback
        self.on_simulate_hiss = on_simulate_hiss
        self.status_snapshot_provider = status_snapshot_provider
        self.poll_tick_callback = poll_tick_callback
        self.on_quit = on_quit
        self._plugin_menu_items = list(plugin_menu_items or [])
        self._post_accurate_actions = list(post_accurate_actions or [])
        self._hiss_hints_provider = hiss_hints_provider
        self.on_timer_freeze = on_timer_freeze
        self.on_open_vault = on_open_vault

        self.root = tk.Tk()
        self.root.title(self.PET_TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=CHROMA_KEY)
        if sys.platform == "win32":
            self.root.attributes("-transparentcolor", CHROMA_KEY)

        self._sprites: dict[str, list[tk.PhotoImage]] = self._load_custom_sprites()
        self._use_sprites: bool = bool(self._sprites)

        self.pet_w = 196 if self._use_sprites else 128
        self.pet_h = 196 if self._use_sprites else 128
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self._pos_x = max(20, sw - self.pet_w - 36)
        self._pos_y = max(20, sh - self.pet_h - 86)
        self.root.geometry(f"{self.pet_w}x{self.pet_h}+{self._pos_x}+{self._pos_y}")

        self._canvas = tk.Canvas(
            self.root,
            width=self.pet_w,
            height=self.pet_h,
            bg=CHROMA_KEY,
            highlightthickness=0,
            cursor="hand2",
        )
        self._canvas.pack(fill="both", expand=True)

        self._mood: str = "calm"  # "calm" | "suspicious" | "hiss" | "happy"
        self._frame: int = 0
        self._happy_until_frame: int = 0
        self._drag_dx: int = 0
        self._drag_dy: int = 0
        self._press_root_x: int = 0
        self._press_root_y: int = 0
        self._drag_moved: bool = False
        self._dragging: bool = False
        self._click_after_id: str | None = None

        # 主动约时倒计时状态（点击桌边小猫自选 30m/1h/1.5h/2h，到点自动遮障）
        self._timer_total_sec: int = 0
        self._timer_remaining_sec: int = 0
        self._timer_running: bool = False
        self._timer_paused: bool = False
        self._timer_warned_5m: bool = False
        self._timer_snooze_used: bool = False
        self._timer_wrapup_after_id: str | None = None

        self._bubble: tk.Toplevel | None = None
        self._inspector: tk.Toplevel | None = None
        self._inspector_labels: dict[str, tk.Label] = {}
        self._active_prediction: FusionPrediction | None = None
        self._paused: bool = False

        # 绑定点击（约时胶囊）、双击（打开本地 Vault）、拖拽与右键菜单
        self._canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self._canvas.bind("<B1-Motion>", self._on_drag_move)
        self._canvas.bind("<ButtonRelease-1>", self._on_drag_end)
        self._canvas.bind("<Button-3>", self._show_context_menu)
        self._canvas.bind("<Double-Button-1>", self._on_double_click)

        self._menu = tk.Menu(self.root, tearoff=0, bg=BUBBLE_BG, fg=TEXT_MAIN)
        self._rebuild_menu()

        self._draw_cat()
        self._animate_loop()
        self._poll_loop()
        self._timer_tick_loop()

    def set_plugin_extensions(
        self,
        menu_items: list[PluginMenuItem],
        post_accurate_actions: list[PluginPostFeedbackAction],
    ) -> None:
        """在插件加载完成后动态挂载插件菜单项与反馈快捷按钮。"""
        self._plugin_menu_items = list(menu_items)
        self._post_accurate_actions = list(post_accurate_actions)
        self._rebuild_menu()

    def _rebuild_menu(self) -> None:
        self._menu.delete(0, "end")
        self._menu.add_command(label="⏱️ 约定游戏/放松倒计时", command=self.open_timer_picker)
        if self.on_open_vault is not None:
            self._menu.add_command(label="📂 打开今日记录 & ToDo", command=self.on_open_vault)
        if self.cfg.detection.enabled:
            self._menu.add_separator()
            self._menu.add_command(label="📊 实时监测与训练进度", command=self.open_inspector)
            self._menu.add_command(label="🐱💢 模拟猫哈气（测试训练）", command=self._handle_simulate_hiss)
        if self._plugin_menu_items:
            self._menu.add_separator()
            for item in self._plugin_menu_items:
                self._menu.add_command(label=item.label, command=item.callback)
        self._menu.add_separator()
        self._menu.add_command(label="🚪 退出", command=self._quit)

    def show_toast(self, text: str) -> None:
        """线程安全地通过猫气泡弹出一条精简提示（供插件调用）。"""
        self.root.after(0, lambda: self._show_simple_toast(text, accent=COLOR_INFO, duration_ms=4200))

    # ---------------- 拖拽与窗口控制 ---------------- #
    def _on_drag_start(self, event: tk.Event) -> None:
        self._drag_dx = event.x
        self._drag_dy = event.y
        self._press_root_x = event.x_root
        self._press_root_y = event.y_root
        self._drag_moved = False
        self._dragging = True

    def _on_drag_move(self, event: tk.Event) -> None:
        if not self._dragging:
            return
        if abs(event.x_root - self._press_root_x) + abs(event.y_root - self._press_root_y) >= 6:
            self._drag_moved = True
        if not self._drag_moved:
            return
        self._pos_x = self.root.winfo_x() + (event.x - self._drag_dx)
        self._pos_y = self.root.winfo_y() + (event.y - self._drag_dy)
        self.root.geometry(f"+{self._pos_x}+{self._pos_y}")
        self._reposition_bubble()

    def _on_drag_end(self, _event: tk.Event) -> None:
        was_drag = self._drag_moved
        self._dragging = False
        if not was_drag:
            if self._click_after_id:
                try:
                    self.root.after_cancel(self._click_after_id)
                except Exception:
                    pass
            self._click_after_id = self.root.after(230, self._handle_single_click)

    def _handle_single_click(self) -> None:
        self._click_after_id = None
        if self._bubble is not None:
            self._close_bubble()
        else:
            self.open_timer_picker()

    def _on_double_click(self, _event: tk.Event) -> None:
        if self._click_after_id:
            try:
                self.root.after_cancel(self._click_after_id)
            except Exception:
                pass
            self._click_after_id = None
        self._close_bubble()
        if self.on_open_vault is not None:
            self.on_open_vault()
        elif self.cfg.detection.enabled:
            self.open_inspector()

    def _show_context_menu(self, event: tk.Event) -> None:
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def hide_for_break(self) -> None:
        self._paused = True
        self._close_bubble()
        self.root.withdraw()

    def restore_after_break(self) -> None:
        self._paused = False
        self.root.deiconify()
        self.root.lift()
        self.set_happy("休息完啦，挑个最小行动开个头吧 🐾")

    # ---------------- 情绪与动画绘制 ---------------- #
    def set_mood(self, mood: str) -> None:
        if self._mood == "happy" and self._frame < self._happy_until_frame and mood != "hiss":
            return
        self._mood = mood

    def set_happy(self, toast_text: str = "") -> None:
        self._mood = "happy"
        self._happy_until_frame = self._frame + 16
        if toast_text:
            self._show_simple_toast(toast_text, accent=COLOR_OK, duration_ms=3800)

    def _animate_loop(self) -> None:
        self._frame += 1
        if self._mood == "happy" and self._frame >= self._happy_until_frame:
            self._mood = "calm"
        if not self._paused:
            self._draw_cat()
        self.root.after(260, self._animate_loop)

    def _poll_loop(self) -> None:
        if not self._paused:
            try:
                self.poll_tick_callback()
            except Exception:
                pass
            if self._inspector is not None:
                self._refresh_inspector()
        self.root.after(450, self._poll_loop)

    def _load_custom_sprites(self) -> dict[str, list[tk.PhotoImage]]:
        """从 pet_assets/sprites 加载自定义手绘桌宠贴图；若缺失则自动回退到矢量橘猫。"""
        sprites_dir_cfg = getattr(self.cfg.pet, "sprites_dir", "pet_assets/sprites")
        if not sprites_dir_cfg:
            return {}
        sprites_dir = self.cfg.resolve_path(sprites_dir_cfg)
        if not sprites_dir.is_dir():
            return {}

        loaded: dict[str, list[tk.PhotoImage]] = {}
        for mood in ("calm", "suspicious", "hiss", "happy"):
            img_path = sprites_dir / f"{mood}.png"
            if not img_path.is_file():
                continue
            frames = self._build_sprite_frames(img_path, mood)
            if frames:
                loaded[mood] = frames
        return loaded

    def _build_sprite_frames(self, img_path: Path, mood: str) -> list[tk.PhotoImage]:
        if Image is not None and ImageTk is not None:
            try:
                base = Image.open(img_path).convert("RGBA")
                max_dim = 172 if mood == "hiss" else 168
                if max(base.size) > max_dim:
                    base.thumbnail((max_dim, max_dim), Image.LANCZOS)

                if mood == "hiss":
                    angles = (-4.0, 4.0)
                elif mood == "happy":
                    angles = (-2.0, 2.0)
                else:
                    angles = (0.0,)

                frames: list[tk.PhotoImage] = []
                for deg in angles:
                    if deg != 0.0:
                        rot = base.rotate(deg, resample=Image.BICUBIC, expand=False)
                        r, g, b, a = rot.split()
                        a_bin = a.point(lambda p: 255 if p >= 128 else 0)
                        frame_img = Image.merge("RGBA", (r, g, b, a_bin))
                    else:
                        frame_img = base
                    frames.append(ImageTk.PhotoImage(frame_img, master=self.root))
                return frames
            except Exception:
                pass

        try:
            return [tk.PhotoImage(file=str(img_path), master=self.root)]
        except Exception:
            return []

    def _draw_sprite_cat(self) -> None:
        c = self._canvas
        c.delete("all")

        frames = self._sprites.get(self._mood) or self._sprites.get("calm") or next(iter(self._sprites.values()))
        frame_idx = (self._frame // (1 if self._mood == "hiss" else 3)) % len(frames)
        sprite = frames[frame_idx]

        shake_x = (5 if self._frame % 2 == 0 else -5) if self._mood == "hiss" else 0
        bob_amp = 3.0 if self._mood == "hiss" else 2.2
        bob_y = int(round(math.sin(self._frame * 0.45) * bob_amp))
        cx = self.pet_w // 2 + shake_x
        cy = self.pet_h // 2 + 4 + bob_y

        c.create_image(cx, cy, image=sprite, anchor="center")

        if self._mood == "hiss":
            c.create_text(cx + 68, cy - 66, text="💢", font=("Segoe UI Emoji", 18), fill=COLOR_HISS)
            c.create_text(cx - 56, cy - 68, text="哈!!", font=("Microsoft YaHei UI", 12, "bold"), fill=COLOR_HISS)
        elif self._mood == "suspicious":
            c.create_text(cx + 64, cy - 62, text="👀", font=("Segoe UI Emoji", 15), fill=COLOR_WARN)
        elif self._mood == "happy":
            float_y = int(round(math.sin(self._frame * 0.7) * 4))
            c.create_text(cx + 62, cy - 64 + float_y, text="♥", font=("Segoe UI Symbol", 15, "bold"), fill=COLOR_OK)

        self._draw_timer_badge(c)

    def _draw_timer_badge(self, c: tk.Canvas) -> None:
        """约时倒计时运行中时，在猫脚边显示极简倒计时胶囊，不遮挡游戏画面。"""
        if not self._timer_running:
            return
        txt = self._fmt_timer(self._timer_remaining_sec)
        prefix = "⏸ " if self._timer_paused else "⏱ "
        accent = COLOR_WARN if self._timer_remaining_sec <= 300 else COLOR_OK
        bw, bh = 98, 22
        x0 = (self.pet_w - bw) // 2
        y0 = self.pet_h - bh - 2
        c.create_rectangle(x0, y0, x0 + bw, y0 + bh, fill=BUBBLE_BG, outline=accent, width=2)
        c.create_text(
            self.pet_w // 2,
            y0 + bh // 2,
            text=f"{prefix}{txt}",
            font=("Segoe UI", 9, "bold"),
            fill=accent,
        )

    @staticmethod
    def _fmt_timer(total_sec: int) -> str:
        s = max(0, int(total_sec))
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        if h > 0:
            return f"{h}:{m:02d}:{sec:02d}"
        return f"{m:02d}:{sec:02d}"

    # ---------------- 桌边主动约时倒计时（到点自动遮障） ---------------- #
    def start_play_timer(self, minutes: float) -> None:
        sec = max(10, int(round(minutes * 60)))
        self._timer_total_sec = sec
        self._timer_remaining_sec = sec
        self._timer_running = True
        self._timer_paused = False
        self._timer_warned_5m = sec <= 300
        self._timer_snooze_used = False
        self._mood = "calm"
        self._close_bubble()
        label = f"{minutes:g} 分钟" if minutes < 60 else f"{minutes / 60:g} 小时"
        self._show_simple_toast(f"⏱️ 已约定倒计时 {label}，放心玩，到点自动提醒收尾并遮障", accent=COLOR_OK, duration_ms=3400)

    def cancel_play_timer(self) -> None:
        self._timer_running = False
        self._timer_paused = False
        self._timer_remaining_sec = 0
        if self._timer_wrapup_after_id:
            try:
                self.root.after_cancel(self._timer_wrapup_after_id)
            except Exception:
                pass
            self._timer_wrapup_after_id = None
        self._mood = "calm"
        self._close_bubble()

    def _timer_tick_loop(self) -> None:
        if self._timer_running and not self._timer_paused and not self._paused:
            if self._timer_remaining_sec > 0:
                self._timer_remaining_sec -= 1
                if self._timer_remaining_sec == 300 and not self._timer_warned_5m:
                    self._timer_warned_5m = True
                    self._mood = "suspicious"
                    self._show_simple_toast("⏳ 还剩 5 分钟，记得准备收尾/存档啦", accent=COLOR_WARN, duration_ms=5200)
                elif self._timer_remaining_sec == 0:
                    self._on_play_timer_expired()
        self.root.after(1000, self._timer_tick_loop)

    def _on_play_timer_expired(self) -> None:
        self._timer_running = False
        self._mood = "hiss"
        sound_path = self.cfg.resolve_path(self.cfg.pet.hiss_sound_file)
        win_bridge.play_sound_effect(sound_path)

        self._close_bubble()
        bubble = tk.Toplevel(self.root)
        self._bubble = bubble
        bubble.overrideredirect(True)
        bubble.attributes("-topmost", True)
        bubble.configure(bg=BUBBLE_BG)

        frame = tk.Frame(bubble, bg=BUBBLE_BG, highlightbackground=COLOR_HISS, highlightthickness=2, padx=16, pady=12)
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame,
            text="⏰ 约定的时间到啦！准备切出休息",
            font=("Microsoft YaHei UI", 11, "bold"),
            bg=BUBBLE_BG,
            fg=COLOR_HISS,
            anchor="w",
        ).pack(fill="x")

        cd_lbl = tk.Label(
            frame,
            text="15 秒后自动进入全屏壁纸遮障",
            font=("Microsoft YaHei UI", 9),
            bg=BUBBLE_BG,
            fg=TEXT_SUB,
            anchor="w",
        )
        cd_lbl.pack(fill="x", pady=(4, 10))

        btn_row = tk.Frame(frame, bg=BUBBLE_BG)
        btn_row.pack(fill="x")

        def trigger_freeze_now() -> None:
            self.cancel_play_timer()
            if self.on_timer_freeze is not None:
                self.on_timer_freeze("自定游戏/放松倒计时结束")

        tk.Button(
            btn_row,
            text="🌿 立刻冻结遮障",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=COLOR_OK,
            fg="#0B1318",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=trigger_freeze_now,
        ).pack(side="left", padx=(0, 8))

        if not self._timer_snooze_used:
            def snooze_once() -> None:
                self._timer_snooze_used = True
                if self._timer_wrapup_after_id:
                    try:
                        self.root.after_cancel(self._timer_wrapup_after_id)
                    except Exception:
                        pass
                    self._timer_wrapup_after_id = None
                self._timer_remaining_sec = 300
                self._timer_running = True
                self._timer_paused = False
                self._timer_warned_5m = True
                self._mood = "suspicious"
                self._show_simple_toast("⏳ 已给唯一一次 5 分钟收尾，打完这局就切出", accent=COLOR_WARN, duration_ms=3600)

            tk.Button(
                btn_row,
                text="+5 分钟收尾（仅限 1 次）",
                font=("Microsoft YaHei UI", 9),
                bg=BUBBLE_CARD,
                fg=COLOR_WARN,
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=6,
                command=snooze_once,
            ).pack(side="left")

        rem = {"sec": 15}

        def auto_tick() -> None:
            if self._bubble is not bubble:
                return
            rem["sec"] -= 1
            if rem["sec"] <= 0:
                trigger_freeze_now()
                return
            cd_lbl.config(text=f"{rem['sec']} 秒后自动进入全屏壁纸遮障")
            self._timer_wrapup_after_id = self.root.after(1000, auto_tick)

        bubble.update_idletasks()
        self._reposition_bubble()
        self._timer_wrapup_after_id = self.root.after(1000, auto_tick)

    def open_timer_picker(self) -> None:
        """单击桌边小猫弹出极简约时胶囊（选时长 / 管理运行中倒计时 / 一键开 Vault）。"""
        self._close_bubble()
        bubble = tk.Toplevel(self.root)
        self._bubble = bubble
        bubble.overrideredirect(True)
        bubble.attributes("-topmost", True)
        bubble.configure(bg=BUBBLE_BG)

        frame = tk.Frame(bubble, bg=BUBBLE_BG, highlightbackground=BUBBLE_BORDER, highlightthickness=1, padx=14, pady=12)
        frame.pack(fill="both", expand=True)

        if self._timer_running:
            tk.Label(
                frame,
                text=f"⏱️ 倒计时进行中：{self._fmt_timer(self._timer_remaining_sec)}",
                font=("Microsoft YaHei UI", 10, "bold"),
                bg=BUBBLE_BG,
                fg=COLOR_OK if not self._timer_paused else COLOR_WARN,
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            row = tk.Frame(frame, bg=BUBBLE_BG)
            row.pack(fill="x")

            def toggle_pause() -> None:
                self._timer_paused = not self._timer_paused
                self._close_bubble()

            tk.Button(
                row,
                text="▶ 继续" if self._timer_paused else "⏸ 暂停",
                font=("Microsoft YaHei UI", 9, "bold"),
                bg=BUBBLE_CARD,
                fg=TEXT_MAIN,
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=5,
                command=toggle_pause,
            ).pack(side="left", padx=(0, 6))

            if self.on_timer_freeze is not None:
                tk.Button(
                    row,
                    text="🌿 提前遮障",
                    font=("Microsoft YaHei UI", 9, "bold"),
                    bg=COLOR_OK,
                    fg="#0B1318",
                    relief="flat",
                    cursor="hand2",
                    padx=10,
                    pady=5,
                    command=lambda: (self.cancel_play_timer(), self.on_timer_freeze("提前结束倒计时进入休息")),  # type: ignore[misc]
                ).pack(side="left", padx=(0, 6))

            tk.Button(
                row,
                text="取消",
                font=("Microsoft YaHei UI", 9),
                bg=BUBBLE_CARD,
                fg=COLOR_HISS,
                relief="flat",
                cursor="hand2",
                padx=9,
                pady=5,
                command=self.cancel_play_timer,
            ).pack(side="left")
        else:
            tk.Label(
                frame,
                text="⏱️ 准备玩/放松多久？（到点自动遮障）",
                font=("Microsoft YaHei UI", 10, "bold"),
                bg=BUBBLE_BG,
                fg=TEXT_MAIN,
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            presets_row = tk.Frame(frame, bg=BUBBLE_BG)
            presets_row.pack(fill="x", pady=(0, 8))
            for lbl, mins in (("30分", 30), ("1小时", 60), ("1.5小时", 90), ("2小时", 120)):
                tk.Button(
                    presets_row,
                    text=lbl,
                    font=("Microsoft YaHei UI", 9, "bold"),
                    bg=BUBBLE_CARD,
                    fg=COLOR_OK,
                    relief="flat",
                    cursor="hand2",
                    padx=10,
                    pady=6,
                    command=lambda m=mins: self.start_play_timer(m),
                ).pack(side="left", padx=(0, 6))

            custom_row = tk.Frame(frame, bg=BUBBLE_BG)
            custom_row.pack(fill="x", pady=(0, 8))
            tk.Label(custom_row, text="自定义(分):", font=("Microsoft YaHei UI", 9), bg=BUBBLE_BG, fg=TEXT_SUB).pack(side="left")
            custom_var = tk.StringVar(value="45")
            ent = tk.Entry(
                custom_row,
                textvariable=custom_var,
                width=6,
                font=("Microsoft YaHei UI", 9),
                bg="#0F1720",
                fg=TEXT_MAIN,
                insertbackground=TEXT_MAIN,
                relief="flat",
            )
            ent.pack(side="left", padx=6, ipady=3)

            def start_custom(_e=None) -> None:
                try:
                    val = float(custom_var.get().strip())
                except ValueError:
                    return
                if val > 0:
                    self.start_play_timer(val)

            ent.bind("<Return>", start_custom)
            tk.Button(
                custom_row,
                text="开始",
                font=("Microsoft YaHei UI", 9, "bold"),
                bg=COLOR_OK,
                fg="#0B1318",
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=3,
                command=start_custom,
            ).pack(side="left", padx=(0, 8))

            if self.on_open_vault is not None:
                tk.Button(
                    custom_row,
                    text="📂 今日记录 & ToDo",
                    font=("Microsoft YaHei UI", 9),
                    bg=BUBBLE_CARD,
                    fg=COLOR_INFO,
                    relief="flat",
                    cursor="hand2",
                    padx=9,
                    pady=3,
                    command=lambda: (self._close_bubble(), self.on_open_vault()),  # type: ignore[misc]
                ).pack(side="right")

        bubble.update_idletasks()
        self._reposition_bubble()

    def _draw_cat(self) -> None:
        if self._use_sprites:
            self._draw_sprite_cat()
            return

        c = self._canvas
        c.delete("all")

        # 哈气时轻微抖动 + 平时轻呼吸起伏
        shake_x = (3 if self._frame % 2 == 0 else -3) if self._mood == "hiss" else 0
        bob_y = int(round(math.sin(self._frame * 0.45) * (2.5 if self._mood == "hiss" else 1.5)))
        cx = 68 + shake_x
        cy = 76 + bob_y

        fur_main = "#F3A354" if self._mood != "hiss" else "#F28D4B"
        fur_dark = "#C9742D"
        belly = "#FFF1DC"
        outline = "#2B1E17"

        # 尾巴（哈气时炸毛竖起，平静时轻摆）
        tail_wave = int(math.sin(self._frame * 0.6) * 8)
        if self._mood == "hiss":
            c.create_line(
                cx + 26, cy + 20, cx + 44, cy - 4, cx + 38, cy - 28,
                smooth=True, width=13, fill=fur_main, capstyle="round",
            )
            c.create_line(
                cx + 26, cy + 20, cx + 44, cy - 4, cx + 38, cy - 28,
                smooth=True, width=4, fill=fur_dark, capstyle="round",
            )
        else:
            c.create_line(
                cx + 24, cy + 24, cx + 44 + tail_wave // 2, cy + 16, cx + 48 + tail_wave, cy - 2,
                smooth=True, width=9, fill=fur_main, capstyle="round",
            )

        # 身体（圆润坐姿，哈气时微弓背）
        arch = -5 if self._mood == "hiss" else 0
        c.create_oval(
            cx - 32, cy - 2 + arch, cx + 32, cy + 42,
            fill=fur_main, outline=outline, width=2,
        )
        c.create_oval(cx - 17, cy + 12, cx + 17, cy + 40, fill=belly, outline="")

        # 小爪子
        c.create_oval(cx - 22, cy + 32, cx - 6, cy + 44, fill=belly, outline=outline, width=2)
        c.create_oval(cx + 6, cy + 32, cx + 22, cy + 44, fill=belly, outline=outline, width=2)

        # 耳朵（哈气时“飞机耳”向两侧压扁！）
        if self._mood == "hiss":
            c.create_polygon(
                cx - 22, cy - 22, cx - 44, cy - 26, cx - 30, cy - 8,
                fill=fur_main, outline=outline, width=2,
            )
            c.create_polygon(
                cx + 22, cy - 22, cx + 44, cy - 26, cx + 30, cy - 8,
                fill=fur_main, outline=outline, width=2,
            )
        else:
            ear_lift = -4 if self._mood == "suspicious" else 0
            c.create_polygon(
                cx - 26, cy - 22, cx - 28, cy - 46 + ear_lift, cx - 8, cy - 30,
                fill=fur_main, outline=outline, width=2,
            )
            c.create_polygon(
                cx + 26, cy - 22, cx + 28, cy - 46 + ear_lift, cx + 8, cy - 30,
                fill=fur_main, outline=outline, width=2,
            )
            c.create_polygon(cx - 23, cy - 24, cx - 24, cy - 39 + ear_lift, cx - 13, cy - 29, fill="#F7B7B7")
            c.create_polygon(cx + 23, cy - 24, cx + 24, cy - 39 + ear_lift, cx + 13, cy - 29, fill="#F7B7B7")

        # 头部
        c.create_oval(
            cx - 30, cy - 34, cx + 30, cy + 14,
            fill=fur_main, outline=outline, width=2,
        )
        # 额头橘猫三道虎斑
        for dx in (-7, 0, 7):
            c.create_line(cx + dx, cy - 32, cx + dx, cy - 22, fill=fur_dark, width=2, capstyle="round")

        # 眼睛
        blinking = self._mood == "calm" and (self._frame % 14 == 0)
        if self._mood == "happy":
            c.create_arc(cx - 20, cy - 16, cx - 6, cy - 4, start=10, extent=160, style="arc", width=2.5, outline=outline)
            c.create_arc(cx + 6, cy - 16, cx + 20, cy - 4, start=10, extent=160, style="arc", width=2.5, outline=outline)
        elif blinking:
            c.create_line(cx - 19, cy - 10, cx - 7, cy - 10, fill=outline, width=2)
            c.create_line(cx + 7, cy - 10, cx + 19, cy - 10, fill=outline, width=2)
        elif self._mood == "hiss":
            # 哈气怒目 + 细竖瞳
            c.create_oval(cx - 20, cy - 19, cx - 6, cy - 3, fill="#FFE66D", outline=outline, width=2)
            c.create_oval(cx + 6, cy - 19, cx + 20, cy - 3, fill="#FFE66D", outline=outline, width=2)
            c.create_oval(cx - 14, cy - 17, cx - 12, cy - 5, fill=outline)
            c.create_oval(cx + 12, cy - 17, cx + 14, cy - 5, fill=outline)
            # 皱眉线条
            c.create_line(cx - 22, cy - 22, cx - 6, cy - 16, fill=outline, width=2.5)
            c.create_line(cx + 22, cy - 22, cx + 6, cy - 16, fill=outline, width=2.5)
        else:
            # 平静 / 盯屏大圆眼
            c.create_oval(cx - 19, cy - 17, cx - 7, cy - 4, fill="#222222", outline=outline)
            c.create_oval(cx + 7, cy - 17, cx + 19, cy - 4, fill="#222222", outline=outline)
            c.create_oval(cx - 16, cy - 15, cx - 12, cy - 11, fill="#FFFFFF", outline="")
            c.create_oval(cx + 10, cy - 15, cx + 14, cy - 11, fill="#FFFFFF", outline="")

        # 鼻子与嘴巴
        c.create_polygon(cx - 3, cy - 3, cx + 3, cy - 3, cx, cy + 1, fill="#E87A88")
        if self._mood == "hiss":
            # 张大嘴哈气 + 两颗小虎牙！
            c.create_oval(cx - 10, cy + 1, cx + 10, cy + 12, fill="#B93B4A", outline=outline, width=1.8)
            c.create_polygon(cx - 7, cy + 2, cx - 4, cy + 7, cx - 2, cy + 2, fill="#FFFFFF")
            c.create_polygon(cx + 7, cy + 2, cx + 4, cy + 7, cx + 2, cy + 2, fill="#FFFFFF")
            # 头顶红色 💢 与 哈!! 符号
            c.create_text(cx + 38, cy - 44, text="💢", font=("Segoe UI Emoji", 16), fill=COLOR_HISS)
            c.create_text(cx - 36, cy - 44, text="哈!", font=("Microsoft YaHei UI", 11, "bold"), fill=COLOR_HISS)
        else:
            c.create_arc(cx - 8, cy - 2, cx, cy + 6, start=190, extent=160, style="arc", width=1.8, outline=outline)
            c.create_arc(cx, cy - 2, cx + 8, cy + 6, start=190, extent=160, style="arc", width=1.8, outline=outline)
            if self._mood == "suspicious":
                c.create_text(cx + 36, cy - 42, text="👀", font=("Segoe UI Emoji", 13), fill=COLOR_WARN)

        # 胡须
        for dy in (-2, 3):
            c.create_line(cx - 35, cy + dy, cx - 20, cy + dy + 1, fill=outline, width=1.4)
            c.create_line(cx + 20, cy + dy + 1, cx + 35, cy + dy, fill=outline, width=1.4)

    # ---------------- 猫哈气 + 训练反馈气泡 ---------------- #
    def trigger_hiss_prompt(self, pred: FusionPrediction) -> None:
        """跳出猫哈气表情、播放哈气音效并弹出“准不准”训练反馈气泡。"""
        self._active_prediction = pred
        self._mood = "hiss"
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)

        sound_path = self.cfg.resolve_path(self.cfg.pet.hiss_sound_file)
        win_bridge.play_sound_effect(sound_path)

        self._close_bubble()
        bubble = tk.Toplevel(self.root)
        self._bubble = bubble
        bubble.overrideredirect(True)
        bubble.attributes("-topmost", True)
        bubble.configure(bg=BUBBLE_BG)

        frame = tk.Frame(
            bubble, bg=BUBBLE_BG, highlightbackground=COLOR_HISS, highlightthickness=2, padx=16, pady=12
        )
        frame.pack(fill="both", expand=True)

        prob_pct = int(round(pred.probability * 100))
        tk.Label(
            frame,
            text=f"🐱💢 哈——!! 疑似进入娱乐/沉迷循环（{prob_pct}%）",
            font=("Microsoft YaHei UI", 11, "bold"),
            bg=BUBBLE_BG,
            fg=COLOR_HISS,
            anchor="w",
        ).pack(fill="x")

        reasons_text = "\n".join(f"• {r}" for r in pred.reasons[:3])
        tk.Label(
            frame,
            text=f"{reasons_text}\n[{pred.context_summary}]",
            font=("Microsoft YaHei UI", 9),
            bg=BUBBLE_BG,
            fg=TEXT_SUB,
            justify="left",
            wraplength=350,
            anchor="w",
        ).pack(fill="x", pady=(6, 8))

        hints = self._hiss_hints_provider(pred) if self._hiss_hints_provider else []
        if hints:
            hint_box = tk.Frame(
                frame, bg=BUBBLE_CARD, highlightbackground=COLOR_OK, highlightthickness=1, padx=10, pady=6
            )
            hint_box.pack(fill="x", pady=(0, 8))
            tk.Label(
                hint_box,
                text="\n".join(hints[:2]),
                font=("Microsoft YaHei UI", 9),
                bg=BUBBLE_CARD,
                fg=COLOR_OK,
                justify="left",
                wraplength=330,
                anchor="w",
            ).pack(fill="x")

        tk.Label(
            frame,
            text="请告诉我这次判断准不准（帮我越训越准）：",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=BUBBLE_BG,
            fg=TEXT_MAIN,
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        btn_row = tk.Frame(frame, bg=BUBBLE_BG)
        btn_row.pack(fill="x")

        tk.Button(
            btn_row,
            text="✅ 准，在沉迷",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=COLOR_HISS,
            fg="#111111",
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=5,
            command=lambda: self._handle_feedback(pred, "accurate"),
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            btn_row,
            text="❌ 不准，在学习/创作",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=COLOR_INFO,
            fg="#0B1318",
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=5,
            command=lambda: self._handle_feedback(pred, "inaccurate"),
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            btn_row,
            text="☕ 短暂歇会儿",
            font=("Microsoft YaHei UI", 9),
            bg=BUBBLE_CARD,
            fg=TEXT_MAIN,
            relief="flat",
            cursor="hand2",
            padx=8,
            pady=5,
            command=lambda: self._handle_feedback(pred, "neutral"),
        ).pack(side="left")

        bubble.update_idletasks()
        self._reposition_bubble()

    def _handle_feedback(self, pred: FusionPrediction, feedback: str) -> None:
        stats = self.on_feedback(pred, feedback)
        prec_str = (
            f"近期准确率 {int(round(stats.recent_precision * 100))}%"
            if stats.recent_precision is not None
            else "训练起步中"
        )

        if feedback == "accurate":
            # 用户确认“准！确实在沉迷”，给出低阻力入口：可顺手一键切去休息，也可以只做训练不打断
            self._show_post_accurate_offer(pred, stats.total_samples, prec_str)
        elif feedback == "inaccurate":
            self._close_bubble()
            self.set_happy(f"喵呜～记住了！已纠正为学习态（已训 {stats.total_samples} 次 · {prec_str}）")
        else:
            self._close_bubble()
            self.set_mood("calm")
            self._show_simple_toast(
                f"好哒，算短暂放松不扣分（已训 {stats.total_samples} 次）",
                accent=COLOR_WARN,
                duration_ms=3200,
            )

    def _show_post_accurate_offer(self, pred: FusionPrediction, total: int, prec_str: str) -> None:
        self._close_bubble()
        bubble = tk.Toplevel(self.root)
        self._bubble = bubble
        bubble.overrideredirect(True)
        bubble.attributes("-topmost", True)
        bubble.configure(bg=BUBBLE_BG)

        frame = tk.Frame(
            bubble, bg=BUBBLE_BG, highlightbackground=COLOR_OK, highlightthickness=2, padx=16, pady=12
        )
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame,
            text=f"🐾 已记入训练集！（累计 {total} 次 · {prec_str}）",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg=BUBBLE_BG,
            fg=COLOR_OK,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            frame,
            text="既然已经察觉到停不下来，要不要趁现在清醒顺手切走？",
            font=("Microsoft YaHei UI", 9),
            bg=BUBBLE_BG,
            fg=TEXT_MAIN,
            anchor="w",
        ).pack(fill="x", pady=(4, 10))

        row = tk.Frame(frame, bg=BUBBLE_BG)
        row.pack(fill="x")

        for act in self._post_accurate_actions:
            def _run_plugin_act(action_obj=act) -> None:
                self._close_bubble()
                action_obj.callback(pred)

            tk.Button(
                row,
                text=act.label,
                font=("Microsoft YaHei UI", 9, "bold"),
                bg=COLOR_OK,
                fg="#0B1318",
                relief="flat",
                cursor="hand2",
                padx=12,
                pady=5,
                command=_run_plugin_act,
            ).pack(side="left", padx=(0, 8))

        tk.Button(
            row,
            text="知道了，继续训练",
            font=("Microsoft YaHei UI", 9),
            bg=BUBBLE_CARD,
            fg=TEXT_SUB,
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=5,
            command=lambda: (self._close_bubble(), self.set_mood("calm")),
        ).pack(side="left")

        bubble.update_idletasks()
        self._reposition_bubble()

    def _show_simple_toast(self, text: str, accent: str = COLOR_OK, duration_ms: int = 3500) -> None:
        self._close_bubble()
        bubble = tk.Toplevel(self.root)
        self._bubble = bubble
        bubble.overrideredirect(True)
        bubble.attributes("-topmost", True)
        bubble.configure(bg=BUBBLE_BG)
        frame = tk.Frame(
            bubble, bg=BUBBLE_BG, highlightbackground=accent, highlightthickness=1, padx=14, pady=9
        )
        frame.pack(fill="both", expand=True)
        tk.Label(
            frame,
            text=text,
            font=("Microsoft YaHei UI", 9),
            bg=BUBBLE_BG,
            fg=TEXT_MAIN,
            wraplength=310,
            justify="left",
        ).pack()
        bubble.update_idletasks()
        self._reposition_bubble()
        bubble.after(duration_ms, lambda b=bubble: self._close_if_same(b))

    def _close_if_same(self, target: tk.Toplevel) -> None:
        if self._bubble is target:
            self._close_bubble()

    def _close_bubble(self) -> None:
        if self._bubble is not None:
            try:
                self._bubble.destroy()
            except Exception:
                pass
            self._bubble = None

    def _reposition_bubble(self) -> None:
        if self._bubble is None:
            return
        try:
            self._bubble.update_idletasks()
            bw = self._bubble.winfo_reqwidth()
            bh = self._bubble.winfo_reqheight()
            sw = self.root.winfo_screenwidth()
            bx = min(max(12, self._pos_x + self.pet_w - bw), max(12, sw - bw - 12))
            by = max(12, self._pos_y - bh - 8)
            self._bubble.geometry(f"+{bx}+{by}")
        except tk.TclError:
            pass

    # ---------------- 实时跨端融合 & 训练进度面板 ---------------- #
    def open_inspector(self) -> None:
        if self._inspector is not None:
            try:
                self._inspector.lift()
                self._refresh_inspector()
                return
            except tk.TclError:
                self._inspector = None

        win = tk.Toplevel(self.root)
        self._inspector = win
        win.title("Focus Switch · 行为监测与训练面板")
        win.configure(bg=BUBBLE_BG)
        win.geometry("540x480")
        win.attributes("-topmost", True)

        def _on_close() -> None:
            self._inspector = None
            self._inspector_labels.clear()
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _on_close)

        body = tk.Frame(win, bg=BUBBLE_BG, padx=20, pady=16)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text="🐱 行为监测、预测训练与已加载插件",
            font=("Microsoft YaHei UI", 13, "bold"),
            bg=BUBBLE_BG,
            fg=TEXT_MAIN,
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        fields = [
            ("conscious", "PC 鼠标意识活动区"),
            ("mobile", "Android 手机实时状态"),
            ("fusion", "双端混合沉迷概率 & 趋势"),
            ("stats", "训练统计与准确率"),
            ("plugins", "已加载开源插件 & 云端同步状态"),
            ("endpoint", "Android MacroDroid 局域网上报地址"),
        ]
        self._inspector_labels = {}
        for key, heading in fields:
            box = tk.Frame(
                body, bg=BUBBLE_CARD, highlightbackground=BUBBLE_BORDER, highlightthickness=1, padx=12, pady=7
            )
            box.pack(fill="x", pady=4)
            tk.Label(
                box, text=heading, font=("Microsoft YaHei UI", 9, "bold"), bg=BUBBLE_CARD, fg=COLOR_INFO, anchor="w"
            ).pack(fill="x")
            val_lbl = tk.Label(
                box,
                text="加载中...",
                font=("Microsoft YaHei UI", 9),
                bg=BUBBLE_CARD,
                fg=TEXT_MAIN,
                justify="left",
                wraplength=470,
                anchor="w",
            )
            val_lbl.pack(fill="x", pady=(2, 0))
            self._inspector_labels[key] = val_lbl

        btn_bar = tk.Frame(body, bg=BUBBLE_BG)
        btn_bar.pack(fill="x", pady=(10, 0))
        tk.Button(
            btn_bar,
            text="🐱💢 模拟猫哈气（测试训练）",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=COLOR_HISS,
            fg="#111111",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=5,
            command=self._handle_simulate_hiss,
        ).pack(side="left", padx=(0, 8))

        self._refresh_inspector()

    def _refresh_inspector(self) -> None:
        if self._inspector is None or not self._inspector_labels:
            return
        try:
            snap = self.status_snapshot_provider()
            for key, lbl in self._inspector_labels.items():
                if key in snap:
                    lbl.config(text=str(snap[key]))
        except tk.TclError:
            self._inspector = None

    def _handle_simulate_hiss(self) -> None:
        pred = self.on_simulate_hiss()
        self.trigger_hiss_prompt(pred)

    def _quit(self) -> None:
        self._close_bubble()
        try:
            self.on_quit()
        finally:
            self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
