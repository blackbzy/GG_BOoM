"""“下一步最小行动”决策推荐与后台提示文本生成器。

核心原则：
1. 休息完不能进入发呆真空（一发呆就会下意识重新开游戏/刷手机）。
2. 遵循“最小行动 · 先开个头”，把阻力降到 2 分钟以内。
3. 明确区分【离电脑（画画/阅读）】与【回电脑（学习）】两种衔接路径。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import MicroAction


def pick_handoff_options(
    custom_queue: list[MicroAction],
    presets: list[MicroAction],
    hour: int | None = None,
) -> list[MicroAction]:
    """生成 4 个低阻力、覆盖离电脑与回电脑的“下一步最小行动”选项。"""
    current_hour = datetime.now().hour if hour is None else hour
    selected: list[MicroAction] = []
    used_categories: set[str] = set()
    used_ids: set[str] = set()

    # 1. 优先从用户的今日自定义队列中选取（按类别去重，最多先取 2~3 个）
    for item in custom_queue:
        if item.category not in used_categories and len(selected) < 3:
            selected.append(item)
            used_categories.add(item.category)
            used_ids.add(item.id)

    # 2. 补齐核心类别，确保永远有“离电脑画画/阅读 + 回电脑学习 + 休息收工”
    desired_order = (
        ["rest_sleep", "offline_reading", "offline_creative", "online_study"]
        if (current_hour >= 23 or current_hour < 5)
        else ["offline_creative", "offline_reading", "online_study", "rest_sleep"]
    )

    for cat in desired_order:
        if cat in used_categories:
            continue
        for item in presets:
            if item.category == cat and item.id not in used_ids:
                selected.append(item)
                used_categories.add(cat)
                used_ids.add(item.id)
                break
        if len(selected) >= 4:
            break

    # 若预设不足 4 个，补充剩余条目
    for item in presets:
        if len(selected) >= 4:
            break
        if item.id not in used_ids:
            selected.append(item)
            used_ids.add(item.id)

    # 深夜时把“收工睡觉”放在第一顺位提醒，但不剥夺其他选择
    if current_hour >= 23 or current_hour < 5:
        selected.sort(key=lambda a: 0 if a.mode == "sleep" else 1)

    return selected[:4]


def generate_next_step_text(
    output_path: Path,
    options: list[MicroAction],
    trigger_reason: str,
    killed_processes: list[str],
    ai_suggestion: str = "",
    chosen_action: MicroAction | None = None,
    now: datetime | None = None,
) -> Path:
    """生成清晰、温柔、零压迫感的 next_step.txt，供后台打开或回电脑后第一时间看到。"""
    ts = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    lines: list[str] = [
        "========================================================",
        f"  🌿 环境已切换 · 下一步最小行动卡   ({ts})",
        "========================================================",
        "",
        f"触发原因：{trigger_reason}",
    ]

    if killed_processes:
        lines.append(f"已帮你清理的干扰进程：{', '.join(killed_processes)}")
    if ai_suggestion:
        lines.append(f"AI 贴心建议：{ai_suggestion}")

    lines.append("")

    if chosen_action is not None:
        mode_label = {
            "offline": "离电脑行动（电脑保持轻音乐+守护，手机已同步勿扰）",
            "online": "回电脑行动（娱乐进程已进入冷却锁，安心开个头）",
            "sleep": "收工休息（准备远离屏幕）",
        }.get(chosen_action.mode, chosen_action.mode)
        lines.extend(
            [
                "--------------------------------------------------------",
                f"▶ 你刚刚选定的下一步：{chosen_action.title}",
                f"  模式：{mode_label}",
                f"  建议时长：{chosen_action.duration_minutes} 分钟（先做完开个头就算赢）",
                "",
                f"  ★ 最小行动（只做这第一步）：",
                f"    {chosen_action.first_step}",
                "",
                f"  💡 提示：{chosen_action.after_tip}",
                "--------------------------------------------------------",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "放松结束后，别盯着空桌面发呆，直接从下面选一个【只开个头】：",
                "",
            ]
        )
        for idx, act in enumerate(options, start=1):
            tag = "【离电脑】" if act.mode == "offline" else ("【收工】" if act.mode == "sleep" else "【回电脑】")
            lines.append(f"  {idx}. {tag} {act.title}")
            lines.append(f"     开个头：{act.first_step}")
            lines.append("")

    lines.extend(
        [
            "--------------------------------------------------------",
            "⏱ 如果你现在不确定剩多少时间，按这个来：",
            "  • 还剩 30 分钟以上 → 优先挑【画画 / 阅读 / 学习】开个头，做满 5 分钟再决定继不继续",
            "  • 只剩 10～15 分钟 → 别碰手机，喝杯水 + 读 2 页书 / 随便画 2 分钟速写线条",
            "  • 已经很累/太晚了  → 直接合上电脑去洗漱，把明天想做的 1 件事写在下面",
            "--------------------------------------------------------",
            "",
            "✎ 顺手记一句（此刻脑子里的想法 / 马上要画或学的 1 个小主题）：",
            "  > ",
            "",
        ]
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path
