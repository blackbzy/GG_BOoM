"""开源桌面专属插件：乌云踏雪 · 反焦虑猫咪陪伴与初心纪念（Cat Companion）。

设计哲学：
1. 仅在桌面使用，完全独立解耦为外挂插件（状态存于本地 data/cat_companion.json，不进入手机端，不增肥行为日志）。
2. 「该克制的是人的行为，而不是动物的行为」——零惩罚、不饿死、不生病、不掉好感、不强迫签到。
3. 忠实还原那只瘦瘦的乌云踏雪奶牛猫：
   - 挠后脑勺：毛有点硬硬的，它把头往后仰，一动不动，很惬意
   - 挠下巴：非常配合地把头往上抬
   - 递小鱼干 / 一起晒太阳：靠克制自己（响应哈气、脱离环境、推进项目、专注时长）自然累积
   - 🍻 干杯 · 初心纪念：珍藏遇见它的那天，开发或创作想放弃时点开重新下定决心
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tkinter as tk
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import Any

from focus_switch.fusion_trainer import FusionPrediction, TrainingStats
from focus_switch.plugin_sdk import FocusPlugin, PluginContext, PluginMenuItem

BG_MAIN = "#16202B"
BG_CARD = "#1E2C3B"
BG_BOX = "#101820"
BORDER = "#33485E"
TEXT_MAIN = "#EDF2F7"
TEXT_MUTED = "#9FB3C8"
ACCENT_SAGE = "#5EC29A"
ACCENT_AMBER = "#F0B464"
ACCENT_BLUE = "#6CA8F1"

BOND_STAGES: list[tuple[int, str, str]] = [
    (0, "Lv.1 偶遇的瘦小奶牛猫", "它远远看着你，胡须和眼上的毛在阳光下闪闪发光。"),
    (12, "Lv.2 愿意拱背蹭腿", "它走过来靠近你边上，拱起背仰起头，从右腿蹭到左腿。"),
    (30, "Lv.3 绕两圈侧躺舒展", "它绕着你转了一圈两圈，找好位置侧躺下来，四只脚直直伸着，尾巴往后翘着。"),
    (60, "Lv.4 把后脑勺和下巴交给你", "你挠它后脑勺硬硬的毛，它仰着头一动不动；挠下巴时它非常配合地把头往上抬。"),
    (110, "Lv.5 阳光下的乌云踏雪", "小猫咪没有什么烦恼，晒晒太阳、看看蓝天和路人。一件该做的事，做完，干杯。"),
]

SCRATCH_HEAD_LINES = [
    "后脑勺的毛有点硬硬的，它把头往后仰，一动不动，很惬意 🐾",
    "它闭着眼睛享受你挠耳后，胡须在阳光下闪闪发光 ✨",
    "它轻轻呼噜了两声，好像什么烦恼都没有了 ☀️",
]

SCRATCH_CHIN_LINES = [
    "挠下巴的时候，它非常配合地把头往上抬，眯起了眼睛 😊",
    "小下巴翘得高高的，四只白爪子舒服地踩了踩空气 🐾",
    "它仰起白下巴贴着你的手指，安心得差点睡着 💤",
]

SUNBATHE_LINES = [
    "它找了个舒服的位置侧躺下来，四只脚直直伸着，尾巴向后翘着 ☀️",
    "它抬头看看蓝天，看看边上的路人，好好叫了两声，又继续躺下 🌤️",
    "它站起来走了两步，绕着你转一圈、两圈，又贴着你躺了下来 🐾",
]

TREAT_LINES = [
    "它开心地吃完小鱼干，拱起背从右腿蹭到左腿表示感谢 🐟",
    "咔嚓咔嚓吃完小鱼干，它舔了舔白爪子，躺回你旁边继续陪你 🐾",
    "吃完小鱼干，它喵喵叫了两声，又安安静静地闭上了眼睛 ✨",
]

DEFAULT_ORIGIN_MEMORY = (
    "那天遇到一只瘦瘦的奶牛猫，乌云踏雪，胡须和眼上的毛在阳光下闪闪发光。\n"
    "它走过来拱起背、仰起头，从右腿蹭到左腿，转两圈找个好位置侧躺下来，\n"
    "四只脚直直伸着，闭上眼睛，似乎就没有任何烦恼了。\n\n"
    "挠它后脑勺硬硬的毛，它仰着头一动不动；挠它下巴，它非常配合地把头往上抬。\n\n"
    "「该克制的其实是人的行为，而不是动物的行为。」\n"
    "也许在开发和创作的过程中会遇到各种问题、会想放弃，\n"
    "但希望每次回看这一刻，都能重新下定决心：\n"
    "一件该做的事，做完。干杯！🍻"
)


@dataclass
class CatCompanionState:
    cat_name: str = "乌云踏雪"
    bond_points: int = 5
    fish_treats: int = 3
    sunlight_minutes: float = 0.0
    pet_head_count: int = 0
    pet_chin_count: int = 0
    sunbathe_count: int = 0
    treats_given: int = 0
    cheers_count: int = 0
    last_interaction: str = ""
    origin_memory: str = DEFAULT_ORIGIN_MEMORY
    memory_media_path: str = ""
    unlocked_moments: list[str] = field(default_factory=lambda: ["阳光下闪闪发光的初遇"])

    def stage_info(self) -> tuple[str, str, int | None]:
        """返回 (当前阶段名, 阶段描写, 距离下一阶段所需点数或 None)。"""
        cur_name, cur_desc = BOND_STAGES[0][1], BOND_STAGES[0][2]
        next_need: int | None = None
        for idx, (threshold, title, desc) in enumerate(BOND_STAGES):
            if self.bond_points >= threshold:
                cur_name, cur_desc = title, desc
                if idx + 1 < len(BOND_STAGES):
                    next_need = BOND_STAGES[idx + 1][0] - self.bond_points
                else:
                    next_need = None
        return cur_name, cur_desc, next_need


class CatCompanionStore:
    """本地纯 JSON 陪伴状态仓库（无惩罚机制，只记正向陪伴与初心记忆）。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> CatCompanionState:
        if not self.path.exists():
            return CatCompanionState()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            defaults = asdict(CatCompanionState())
            defaults.update({k: v for k, v in raw.items() if k in defaults})
            return CatCompanionState(**defaults)
        except Exception:
            return CatCompanionState()

    def save(self, state: CatCompanionState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(asdict(state), ensure_ascii=False, indent=2), encoding="utf-8")

    def _unlock_check(self, st: CatCompanionState) -> str | None:
        milestones = [
            (st.pet_head_count >= 1, "硬硬的后脑勺与仰头享受"),
            (st.pet_chin_count >= 1, "非常配合地抬起下巴"),
            (st.sunbathe_count >= 1, "四脚直伸的午后侧躺"),
            (st.treats_given >= 1, "这次终于带了小鱼干"),
            (st.bond_points >= 30, "绕你转两圈的信任"),
            (st.cheers_count >= 1, "想放弃时的那声干杯"),
        ]
        newly: str | None = None
        for cond, label in milestones:
            if cond and label not in st.unlocked_moments:
                st.unlocked_moments.append(label)
                newly = label
        return newly

    def interact(self, action: str) -> tuple[CatCompanionState, str, bool]:
        """执行一次桌面互动：'scratch_head' | 'scratch_chin' | 'sunbathe' | 'give_treat' | 'cheers'。"""
        st = self.load()
        now = datetime.now().strftime("%Y-%m-%d %H:%M")

        if action == "scratch_head":
            st.pet_head_count += 1
            st.bond_points += 2
            msg = random.choice(SCRATCH_HEAD_LINES)
        elif action == "scratch_chin":
            st.pet_chin_count += 1
            st.bond_points += 2
            msg = random.choice(SCRATCH_CHIN_LINES)
        elif action == "sunbathe":
            st.sunbathe_count += 1
            st.bond_points += 2
            st.sunlight_minutes = round(st.sunlight_minutes + 5.0, 1)
            msg = random.choice(SUNBATHE_LINES)
        elif action == "give_treat":
            if st.fish_treats <= 0:
                return (
                    st,
                    "口袋里暂时没带小鱼干～没关系，它绕着你转了两圈，依然安心地躺在你脚边 🐾（完成专注/休息/打卡会自动获得小鱼干）",
                    False,
                )
            st.fish_treats -= 1
            st.treats_given += 1
            st.bond_points += 5
            msg = random.choice(TREAT_LINES)
        elif action == "cheers":
            st.cheers_count += 1
            st.bond_points += 1
            msg = "🍻 干杯！一件该做的事，做完。乌云踏雪在桌角陪着你。"
        else:
            return st, "未知互动", False

        st.last_interaction = now
        newly = self._unlock_check(st)
        self.save(st)
        if newly:
            msg += f"\n✨ 解锁回忆碎片：「{newly}」"
        return st, msg, True

    def reward_restraint(self, fish: int = 0, sunlight_min: float = 0.0, bond: int = 0) -> CatCompanionState:
        """来自自律行为（克制自己）的自然正向回馈。"""
        st = self.load()
        st.fish_treats += max(0, fish)
        st.sunlight_minutes = round(st.sunlight_minutes + max(0.0, sunlight_min), 1)
        st.bond_points += max(0, bond)
        self._unlock_check(st)
        self.save(st)
        return st

    def update_memory(self, memory_text: str | None = None, media_path: str | None = None) -> CatCompanionState:
        st = self.load()
        if memory_text is not None and memory_text.strip():
            st.origin_memory = memory_text.strip()
        if media_path is not None:
            st.memory_media_path = media_path.strip()
        self.save(st)
        return st


class CatCompanionPlugin(FocusPlugin):
    plugin_id = "cat_companion"
    name = "乌云踏雪 · 桌面猫咪陪伴与初心纪念"
    version = "1.0.0"
    description = "仅限桌面的反焦虑猫咪陪伴外挂：挠后脑勺/下巴、晒太阳、自律换小鱼干与「干杯」初心纪念。"

    def __init__(self) -> None:
        super().__init__()
        self.store: CatCompanionStore | None = None
        self._dialog: tk.Toplevel | None = None
        self._calm_accum_sec: float = 0.0

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        state_file = str(ctx.plugin_config.get("state_file", "data/cat_companion.json"))
        self.store = CatCompanionStore(ctx.config.resolve_path(state_file))
        st = self.store.load()
        stage_name, _, _ = st.stage_info()
        ctx.log(f"[cat_companion] 桌面陪伴外挂已就绪：{st.cat_name} ({stage_name} | 小鱼干 {st.fish_treats})")

    def on_feedback(
        self,
        pred: FusionPrediction,
        feedback: str,
        stats: TrainingStats,
        record: dict[str, Any],
    ) -> None:
        if not self.store:
            return
        self.store.reward_restraint(fish=1, bond=1)

    def on_behavior_event(self, event: dict[str, Any]) -> None:
        if not self.store:
            return
        etype = str(event.get("event_type", ""))
        if etype in ("break_session", "project_progress"):
            self.store.reward_restraint(fish=2, bond=2)
        elif etype == "snapshot":
            prob = float(event.get("probability", 1.0))
            dur = float(event.get("duration_s", 0.0) or 0.0)
            if prob <= 0.35 and dur > 0:
                self._calm_accum_sec += dur
                if self._calm_accum_sec >= 1500.0:  # 每稳定专注 25 分钟自然得 1 条小鱼干 + 阳光
                    self._calm_accum_sec -= 1500.0
                    self.store.reward_restraint(fish=1, sunlight_min=25.0, bond=2)

    def get_menu_items(self) -> list[PluginMenuItem]:
        return [
            PluginMenuItem(label="🐾 撸一撸乌云踏雪（陪伴面板）", callback=self.open_companion_window),
            PluginMenuItem(label="🍻 干杯 · 回看初心纪念", callback=self.open_cheers_memory_window),
        ]

    # ---------------- 极简桌面互动卡片（Anki 低心智负担风格） ---------------- #
    def open_companion_window(self) -> None:
        if not self.ctx or not self.store:
            return
        root = self.ctx.get_tk_root()
        if root is None:
            return

        if self._dialog is not None:
            try:
                if self._dialog.winfo_exists():
                    self._dialog.lift()
                    self._dialog.focus_force()
                    return
            except tk.TclError:
                pass

        win = tk.Toplevel(root)
        self._dialog = win
        win.title("🐾 乌云踏雪 · 桌面陪伴（无烦恼模式）")
        win.configure(bg=BG_MAIN)
        win.attributes("-topmost", True)
        win.resizable(False, False)

        w, h = 470, 500
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        header_lbl = tk.Label(win, text="", font=("Microsoft YaHei UI", 14, "bold"), bg=BG_MAIN, fg=TEXT_MAIN, anchor="w")
        header_lbl.pack(fill="x", padx=20, pady=(16, 4))

        desc_lbl = tk.Label(
            win, text="", font=("Microsoft YaHei UI", 9), bg=BG_MAIN, fg=TEXT_MUTED, wraplength=430, justify="left", anchor="w"
        )
        desc_lbl.pack(fill="x", padx=20, pady=(0, 10))

        stat_card = tk.Frame(win, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
        stat_card.pack(fill="x", padx=20, pady=(0, 12))
        stat_lbl = tk.Label(stat_card, text="", font=("Microsoft YaHei UI", 10, "bold"), bg=BG_CARD, fg=ACCENT_AMBER, anchor="w")
        stat_lbl.pack(fill="x")
        sub_stat_lbl = tk.Label(stat_card, text="", font=("Microsoft YaHei UI", 8), bg=BG_CARD, fg=TEXT_MUTED, anchor="w")
        sub_stat_lbl.pack(fill="x", pady=(4, 0))

        # 实时互动反馈框
        react_box = tk.Frame(win, bg=BG_BOX, highlightbackground=ACCENT_SAGE, highlightthickness=1, padx=14, pady=12)
        react_box.pack(fill="x", padx=20, pady=(0, 12))
        react_lbl = tk.Label(
            react_box,
            text="它静静趴在桌面角落晒太阳。想互动就点下面任意一个按钮，不点它也会很惬意 ☀️",
            font=("Microsoft YaHei UI", 10),
            bg=BG_BOX,
            fg=TEXT_MAIN,
            wraplength=400,
            justify="left",
            anchor="w",
        )
        react_lbl.pack(fill="x")

        # 4 个低心智负担直观大按钮（2x2）
        grid = tk.Frame(win, bg=BG_MAIN)
        grid.pack(fill="x", padx=20, pady=(0, 12))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        moments_lbl = tk.Label(
            win, text="", font=("Microsoft YaHei UI", 9), bg=BG_MAIN, fg=ACCENT_BLUE, wraplength=430, justify="left", anchor="w"
        )

        def refresh() -> None:
            assert self.store is not None
            st = self.store.load()
            stage_name, stage_desc, next_need = st.stage_info()
            header_lbl.config(text=f"🐱 {st.cat_name} · {stage_name}")
            desc_lbl.config(text=stage_desc)
            next_txt = f"距下一阶段还差 {next_need} 点陪伴" if next_need is not None else "已达成最高信任陪伴"
            stat_lbl.config(text=f"🐟 小鱼干：{st.fish_treats}   |   ☀️ 阳光陪伴：{st.sunlight_minutes:.0f} 分钟   |   💛 亲密度：{st.bond_points}")
            sub_stat_lbl.config(
                text=f"{next_txt} · 挠后脑勺 {st.pet_head_count} 次 / 挠下巴 {st.pet_chin_count} 次 · 零惩罚零焦虑"
            )
            moments_lbl.config(text="✨ 已解锁回忆：" + " / ".join(st.unlocked_moments[-5:]))

        def do_act(action: str) -> None:
            assert self.store is not None and self.ctx is not None
            _st, msg, ok = self.store.interact(action)
            react_lbl.config(text=msg, fg=ACCENT_SAGE if ok else ACCENT_AMBER)
            refresh()
            if ok:
                first_line = msg.splitlines()[0]
                self.ctx.trigger_pet_happy(first_line)

        buttons = [
            ("🖐️ 挠后脑勺（毛硬硬的）", "scratch_head", BG_CARD, TEXT_MAIN),
            ("🤏 挠下巴（仰头配合）", "scratch_chin", BG_CARD, TEXT_MAIN),
            ("🐟 递一条小鱼干", "give_treat", ACCENT_AMBER, "#111111"),
            ("☀️ 一起晒太阳放空", "sunbathe", ACCENT_SAGE, "#0B1318"),
        ]
        for idx, (label, act, bg_c, fg_c) in enumerate(buttons):
            r, c = divmod(idx, 2)
            tk.Button(
                grid,
                text=label,
                font=("Microsoft YaHei UI", 10, "bold"),
                bg=bg_c,
                fg=fg_c,
                relief="flat",
                cursor="hand2",
                pady=10,
                command=lambda a=act: do_act(a),
            ).grid(row=r, column=c, sticky="ew", padx=4, pady=4)

        moments_lbl.pack(fill="x", padx=20, pady=(0, 10))

        bottom = tk.Frame(win, bg=BG_MAIN)
        bottom.pack(fill="x", padx=20, pady=(2, 14))
        tk.Button(
            bottom,
            text="🍻 干杯 · 回看遇见它的初心",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg=ACCENT_BLUE,
            fg="#0B1318",
            relief="flat",
            cursor="hand2",
            padx=14,
            pady=7,
            command=self.open_cheers_memory_window,
        ).pack(side="left")

        tk.Button(
            bottom,
            text="收起",
            font=("Microsoft YaHei UI", 9),
            bg=BG_CARD,
            fg=TEXT_MAIN,
            relief="flat",
            cursor="hand2",
            padx=14,
            pady=7,
            command=win.destroy,
        ).pack(side="right")

        refresh()

    def open_cheers_memory_window(self) -> None:
        """「干杯 · 初心纪念」独立小窗：想放弃时看看当初为什么想把这件事做完，还可一键打开你拍的猫咪视频。"""
        if not self.ctx or not self.store:
            return
        root = self.ctx.get_tk_root()
        if root is None:
            return

        win = tk.Toplevel(root)
        win.title("🍻 干杯 · 乌云踏雪初心纪念")
        win.configure(bg=BG_MAIN)
        win.attributes("-topmost", True)
        w, h = 500, 420
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        st = self.store.load()
        tk.Label(
            win,
            text="🍻 遇见乌云踏雪的那天 · 一件该做的事，做完，干杯",
            font=("Microsoft YaHei UI", 12, "bold"),
            bg=BG_MAIN,
            fg=ACCENT_AMBER,
            anchor="w",
        ).pack(fill="x", padx=20, pady=(16, 8))

        txt = tk.Text(
            win,
            font=("Microsoft YaHei UI", 10),
            bg=BG_BOX,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
            wrap="word",
            height=11,
            padx=12,
            pady=10,
        )
        txt.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        txt.insert("1.0", st.origin_memory)

        media_var = tk.StringVar(value=st.memory_media_path)
        media_lbl = tk.Label(
            win,
            text=f"关联纪念视频/照片：{media_var.get() or '尚未绑定（可点击下方选择你拍的猫咪视频）'}",
            font=("Microsoft YaHei UI", 8),
            bg=BG_MAIN,
            fg=TEXT_MUTED,
            anchor="w",
            wraplength=460,
        )
        media_lbl.pack(fill="x", padx=20, pady=(0, 8))

        row = tk.Frame(win, bg=BG_MAIN)
        row.pack(fill="x", padx=20, pady=(0, 14))

        def pick_media() -> None:
            assert self.store is not None
            path = filedialog.askopenfilename(
                parent=win,
                title="选择遇见乌云踏雪的视频或照片",
                filetypes=[("媒体文件", "*.mp4 *.mov *.mkv *.jpg *.jpeg *.png *.webp"), ("所有文件", "*.*")],
            )
            if path:
                media_var.set(path)
                self.store.update_memory(media_path=path)
                media_lbl.config(text=f"关联纪念视频/照片：{path}")

        def open_media() -> None:
            p = media_var.get().strip()
            if not p:
                pick_media()
                p = media_var.get().strip()
            if not p or not Path(p).exists():
                return
            if sys.platform == "win32":
                os.startfile(p)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", p])

        def save_and_cheers() -> None:
            assert self.store is not None and self.ctx is not None
            self.store.update_memory(memory_text=txt.get("1.0", "end"), media_path=media_var.get())
            _s, msg, _ok = self.store.interact("cheers")
            self.ctx.trigger_pet_happy(msg.splitlines()[0])
            win.destroy()

        tk.Button(
            row, text="🎬 打开纪念视频", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=10, pady=6, command=open_media
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            row, text="📎 绑定视频/照片", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=10, pady=6, command=pick_media
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            row, text="🍻 保存并干杯", font=("Microsoft YaHei UI", 9, "bold"), bg=ACCENT_SAGE, fg="#0B1318", relief="flat", cursor="hand2", padx=12, pady=6, command=save_and_cheers
        ).pack(side="right")
