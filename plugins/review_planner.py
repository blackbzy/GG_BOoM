"""开源插件：行为复盘与下一步计划规划（Review & Next-Step Planner）。

基于本地结构化时间线 `data/behavior_events.jsonl` 与 `tasks.json`，一键生成 Markdown 复盘报告：
1. 今日 / 近 7 天专注与高危时段分布（直观条形图）
2. 最容易触发沉迷的 PC + 手机跨屏诱因 Top 5
3. 桌宠预测准确率与误报复盘
4. 根据真实数据自动生成【行为修正建议】与【下一步最小行动规划表】
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from focus_switch import win_bridge
from focus_switch.config import load_tasks
from focus_switch.event_store import BehaviorEventStore
from focus_switch.plugin_sdk import FocusPlugin, PluginContext, PluginMenuItem


def _bar(ratio: float, width: int = 12) -> str:
    ratio = max(0.0, min(1.0, ratio))
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


class ReviewPlannerPlugin(FocusPlugin):
    plugin_id = "review_planner"
    name = "行为复盘与下一步规划"
    version = "1.0.0"
    description = "汇总监控与预测数据，生成每日/每周复盘报告和针对性的下一步最小行动计划。"

    def __init__(self) -> None:
        super().__init__()
        self._store: BehaviorEventStore | None = None

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        events_path = ctx.config.resolve_path(ctx.config.pet.behavior_events_file)
        self._store = BehaviorEventStore(events_path, device_id=ctx.config.device_id)

    def generate_report(self, days: int = 1, today: datetime | None = None) -> Path:
        """生成最近 N 天（1=今日，7=近7天）的行为复盘与修正规划 Markdown 报告。"""
        assert self.ctx is not None and self._store is not None
        now = today or datetime.now()
        target_dates = {
            (now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(max(1, days))
        }
        rows = self._store.read_by_dates(target_dates)

        snapshots = [r for r in rows if r.get("event_type") == "snapshot"]
        hisses = [r for r in rows if r.get("event_type") == "hiss"]
        feedbacks = [r for r in rows if r.get("event_type") == "feedback"]

        default_sec = max(5, self.ctx.config.pet.snapshot_log_interval_seconds)
        total_min = sum(float(s.get("duration_s", default_sec)) for s in snapshots) / 60.0
        high_risk_snaps = [
            s for s in snapshots if float(s.get("probability", 0.0)) >= self.ctx.config.pet.hiss_probability_threshold
        ]
        calm_snaps = [s for s in snapshots if float(s.get("probability", 0.0)) <= 0.35]
        calm_min = sum(float(s.get("duration_s", default_sec)) for s in calm_snaps) / 60.0
        high_risk_min = sum(float(s.get("duration_s", default_sec)) for s in high_risk_snaps) / 60.0

        acc_fb = [f for f in feedbacks if f.get("feedback") == "accurate"]
        inacc_fb = [f for f in feedbacks if f.get("feedback") == "inaccurate"]
        neu_fb = [f for f in feedbacks if f.get("feedback") == "neutral"]
        decisive = len(acc_fb) + len(inacc_fb)
        precision_str = f"{(len(acc_fb) / decisive) * 100:.1f}%" if decisive else "暂无足够反馈"

        def _row_hour(row: dict[str, Any]) -> int:
            if "hour" in row and row["hour"] is not None:
                return int(row["hour"])
            ts_str = str(row.get("ts", ""))
            return int(ts_str[11:13]) if len(ts_str) >= 13 and ts_str[11:13].isdigit() else 0

        # 按小时聚合风险与哈气次数
        hour_probs: dict[int, list[float]] = defaultdict(list)
        hour_hisses: Counter[int] = Counter()
        for s in snapshots:
            hour_probs[_row_hour(s)].append(float(s.get("probability", 0.0)))
        for h in hisses:
            hour_hisses[_row_hour(h)] += 1

        # 统计高频诱因组合（PC 意识区 + 分窗/手机前景 App）
        combo_counter: Counter[str] = Counter()
        cross_screen_hits = 0
        for ev in hisses + acc_fb:
            proc = str(ev.get("app") or ev.get("conscious_process") or "桌面")
            sec = str(ev.get("second_app") or "")
            mob = str(ev.get("mobile_app") or "")
            if mob:
                cross_screen_hits += 1
                combo = f"PC `{proc}` + 手机 `{mob}`"
            elif sec:
                combo = f"PC `{proc}` + 分窗 `{sec}`"
            else:
                combo = f"PC `{proc}`"
            combo_counter[combo] += 1

        # 找出最高危时段
        peak_hour: int | None = None
        peak_score = -1.0
        for hr, probs in hour_probs.items():
            avg_p = sum(probs) / len(probs)
            score = avg_p + hour_hisses[hr] * 0.25
            if score > peak_score:
                peak_score = score
                peak_hour = hr

        # 自动推导行为修正建议
        adjustments: list[str] = []
        if peak_hour is not None and (peak_score >= 0.55 or hour_hisses[peak_hour] > 0):
            prep_hour = (peak_hour - 1) % 24
            adjustments.append(
                f"高危时段集中在 **{peak_hour:02d}:00 左右**：建议在 **{prep_hour:02d}:30** 提前准备离电脑的画画/阅读材料，避免疲劳后惯性开游戏或看直播。"
            )
        if cross_screen_hits > 0 and cross_screen_hits >= max(1, (len(hisses) + len(acc_fb)) * 0.3):
            adjustments.append(
                "检测到明显的 **跨屏分心叠加（电脑媒体 + 手机社交/刷屏）**：接下来开始专注或看视频前，先把手机放到伸手够不到的位置。"
            )
        if len(inacc_fb) >= 2:
            adjustments.append(
                f"本周期纠正了 **{len(inacc_fb)} 次误报**：模型已更新权重；如果某些网站/工具长期属于学习，也可顺手加进 `config.json` 的白名单加速收敛。"
            )
        if not adjustments:
            adjustments.append(
                "本周期数据还在积累中，继续保持桌宠开启并在哈气时顺手点「准 / 不准」，3～5 天后即可看出清晰的高危规律。"
            )

        # 读取任务库，生成下一步最小行动规划
        tasks_path = self.ctx.base_dir / "tasks.json"
        custom_queue, presets = load_tasks(tasks_path) if tasks_path.exists() else ([], [])
        plan_candidates = (custom_queue + presets)[:4]

        label = "今日行为复盘" if days == 1 else f"近 {days} 天行为趋势复盘"
        date_tag = now.strftime("%Y-%m-%d") if days == 1 else f"{now.strftime('%Y-%m-%d')}_{days}d"

        lines: list[str] = [
            f"# 🐱 {label}与下一步行动规划（{now.strftime('%Y-%m-%d %H:%M')}）",
            "",
            "## 1. 核心数据概览",
            f"- 监测采样时长：约 **{total_min:.1f} 分钟**（共 {len(snapshots)} 条行为快照）",
            f"- 稳定专注/低风险时段：约 **{calm_min:.1f} 分钟**",
            f"- 高危娱乐/沉迷趋势时段：约 **{high_risk_min:.1f} 分钟**",
            f"- 桌宠猫哈气提醒：**{len(hisses)} 次**",
            f"- 训练反馈统计：准 **{len(acc_fb)}** / 不准（实为学习）**{len(inacc_fb)}** / 短暂放松 **{len(neu_fb)}** | 预测准确率：**{precision_str}**",
            "",
            "## 2. 按小时沉迷风险分布",
        ]

        if hour_probs:
            lines.append("```text")
            for hr in sorted(hour_probs.keys()):
                avg_p = sum(hour_probs[hr]) / len(hour_probs[hr])
                h_cnt = hour_hisses[hr]
                h_note = f"  🐱💢哈气 {h_cnt} 次" if h_cnt else ""
                lines.append(f"{hr:02d}:00  {_bar(avg_p)}  {int(round(avg_p * 100)):3d}%{h_note}")
            lines.append("```")
        else:
            lines.append("- 暂无分时段快照数据（保持桌宠运行片刻后会自动记录）。")

        lines.extend(["", "## 3. 高频沉迷诱因与跨屏组合 Top 5"])
        if combo_counter:
            for combo, cnt in combo_counter.most_common(5):
                lines.append(f"- {combo}：**{cnt} 次**")
        else:
            lines.append("- 暂无已触发的高频沉迷记录。")

        if inacc_fb:
            lines.extend(["", "## 4. 误报与边界复盘（模型已吸收学习）"])
            for item in inacc_fb[-5:]:
                lines.append(f"- `{item.get('ts', '')}`：{item.get('context_summary', '')}")

        lines.extend(["", "## 5. 后续行为修正建议"])
        for adj in adjustments:
            lines.append(f"- {adj}")

        # 读取 plans.json 中的长短期项目进度与今日预期（若存在）
        plans_path = self.ctx.config.resolve_path(
            str(self.ctx.config.plugin_configs.get("daily_planner", {}).get("plans_file", "plans.json"))
        )
        plans_raw: dict[str, Any] = {}
        if plans_path.exists():
            try:
                import json

                plans_raw = json.loads(plans_path.read_text(encoding="utf-8"))
            except Exception:
                plans_raw = {}

        if plans_raw:
            lines.extend(["", "## 6. 长期/短期项目进度与预期评估"])
            chk = plans_raw.get("today_checkin", {})
            if chk.get("date"):
                lines.append(
                    f"- 最近预期设定（`{chk.get('date')}`）：精力状态 `{chk.get('energy_level', 'normal')}` | 娱乐边界：{chk.get('entertainment_budget', '未填')}"
                )
            for proj in plans_raw.get("projects", []):
                total = max(1, int(proj.get("total_steps", 1)))
                done = max(0, int(proj.get("completed_steps", 0)))
                pct = min(100.0, (done / total) * 100.0)
                last_d = proj.get("last_touched_date") or "尚未开始"
                lines.append(
                    f"- **{proj.get('title', '')}**：`{_bar(pct / 100.0, width=10)}` **{int(round(pct))}%** ({done}/{total} 步，上次推进：{last_d})"
                )

        lines.extend(["", "## 7. 下一步最小行动规划（开个头清单）"])
        for act in plan_candidates:
            tag = "离电脑" if act.mode == "offline" else ("收工" if act.mode == "sleep" else "回电脑")
            lines.append(f"- [ ] **[{tag}] {act.title}**（{act.duration_minutes} 分钟）— 最小开头：{act.first_step}")

        lines.extend(
            [
                "",
                "## 8. 个人复盘手记（花 1 分钟填完即可）",
                "- 今天最容易失控的那一刻，触发点是什么：",
                "- 明天 / 下一时段最想保护的 1 个黄金时间段：",
                "- 明天最想完成开头的 1 件小事（画画 / 阅读 / 学习）：",
                "",
            ]
        )

        reports_dir = self.ctx.config.resolve_path(
            str(self.ctx.plugin_config.get("reports_dir", "reports"))
        )
        reports_dir.mkdir(parents=True, exist_ok=True)
        out_path = reports_dir / f"review_{date_tag}.md"
        out_path.write_text("\n".join(lines), encoding="utf-8")

        self.ctx.log(f"[review_planner] 已生成复盘报告：{out_path}")
        if bool(self.ctx.plugin_config.get("open_after_generate", True)):
            win_bridge.open_file_in_foreground(out_path, self.ctx.config.next_step_text.editor)
        self.ctx.show_toast(f"📊 已生成复盘与规划报告：{out_path.name}")
        return out_path

    def get_menu_items(self) -> list[PluginMenuItem]:
        return [
            PluginMenuItem(
                label="📊 生成今日行为复盘与计划",
                callback=lambda: self.generate_report(days=1),
            ),
            PluginMenuItem(
                label="📅 生成近 7 天行为趋势复盘",
                callback=lambda: self.generate_report(days=7),
            ),
        ]
