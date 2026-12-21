"""PC（意识活动区 + 后台进程/可见窗口）与 Android 手机混合计算 + 在线可训练模型。

核心特性：
1. 解决单端失真：融合【鼠标主要操作的意识活动区】+【后台游戏/分屏直播】+【手机前台 App（如推特/X）】。
2. 桌宠交互式在线训练：用户每次点击「准 / 不准 / 只是短暂放松」，立即将特征向量写入本地训练集，
   并通过带 L2 正则与近期经验回放的在线逻辑回归更新权重，越用越懂你的个人习惯。
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import DetectionConfig, PetConfig
from .detector import BehaviorDetector, ClassificationResult, normalize_title
from .mobile_server import MobileState
from .win_bridge import ActiveWindow, ConsciousZoneSnapshot

# 默认先验权重（第 1 天零样本时也有合理的直觉，随后会被你的反馈持续微调）
DEFAULT_BIAS = -1.15
DEFAULT_WEIGHTS: dict[str, float] = {
    "pc_conscious_addiction": 1.85,
    "pc_conscious_learning": -2.10,
    "pc_conscious_passive": 0.65,
    "pc_bg_game_running": 1.15,
    "pc_bg_stream_visible": 0.85,
    "mobile_entertainment": 1.45,
    "mobile_learning": -1.30,
    "cross_pc_media_mobile_ent": 1.60,     # 一边电脑看直播/视频 + 一边手机刷推特/抖音
    "cross_pc_idle_mobile_ent": 1.35,      # 电脑停在页面上不动 + 手机在刷娱乐 App
    "cross_pc_study_bg_stream": 0.25,      # 一边学习/画画 + 后台挂着直播/视频（因人而异，交给训练）
    "trend_ratio": 1.30,                   # 娱乐趋势持续时长
    "is_late_night": 0.65,                 # 深夜更易陷入循环
}

FEATURE_LABELS_ZH: dict[str, str] = {
    "pc_conscious_addiction": "电脑鼠标正在操作游戏/直播/娱乐页",
    "pc_conscious_learning": "电脑鼠标正在操作学习/创作工具",
    "pc_conscious_passive": "电脑长时间无操作被动看视频",
    "pc_bg_game_running": "后台运行着游戏客户端",
    "pc_bg_stream_visible": "屏幕上有可见的直播/娱乐视频窗口",
    "mobile_entertainment": "手机前台正在刷社交/视频/游戏",
    "mobile_learning": "手机正在阅读/学习 App",
    "cross_pc_media_mobile_ent": "跨屏叠加：电脑看直播/视频 + 手机刷推/刷屏",
    "cross_pc_idle_mobile_ent": "隐性摸鱼：电脑静止不动 + 手机刷娱乐",
    "cross_pc_study_bg_stream": "边学/边画边挂后台直播或视频",
    "trend_ratio": "娱乐/分心趋势已持续一段时间",
    "is_late_night": "深夜时段（更容易停不下来）",
}


def _sigmoid(z: float) -> float:
    z = max(-20.0, min(20.0, z))
    return 1.0 / (1.0 + math.exp(-z))


@dataclass
class FusionContext:
    conscious_zone: ConsciousZoneSnapshot
    pc_classification: ClassificationResult
    background_processes: set[str]
    visible_windows: list[ActiveWindow]
    mobile: MobileState
    idle_seconds: float
    trend_minutes: float
    hour: int


@dataclass
class FusionPrediction:
    probability: float
    mood: str  # "calm" | "suspicious" | "hiss"
    should_hiss: bool
    reasons: list[str]
    features: dict[str, float]
    context_summary: str
    conscious_process: str
    conscious_title: str
    mobile_app: str
    trend_minutes: float
    suggested_action: str = ""


@dataclass
class TrainingStats:
    total_samples: int = 0
    accurate_count: int = 0
    inaccurate_count: int = 0
    neutral_count: int = 0
    recent_precision: float | None = None
    top_addiction_signals: list[tuple[str, float]] = field(default_factory=list)
    top_learning_signals: list[tuple[str, float]] = field(default_factory=list)


class OnlineFusionLearner:
    """持久化在线逻辑回归模型：记录每次猫哈气反馈并即时更新权重。"""

    def __init__(self, weights_path: Path, log_path: Path) -> None:
        self.weights_path = weights_path
        self.log_path = log_path
        self.bias: float = DEFAULT_BIAS
        self.weights: dict[str, float] = dict(DEFAULT_WEIGHTS)
        self._history: list[dict] = []
        self._load()

    def _load(self) -> None:
        if self.weights_path.exists():
            try:
                raw = json.loads(self.weights_path.read_text(encoding="utf-8"))
                self.bias = float(raw.get("bias", DEFAULT_BIAS))
                saved_w = raw.get("weights", {})
                if isinstance(saved_w, dict):
                    merged = dict(DEFAULT_WEIGHTS)
                    for k, v in saved_w.items():
                        merged[str(k)] = float(v)
                    self.weights = merged
            except Exception:
                pass

        if self.log_path.exists():
            try:
                for line in self.log_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        self._history.append(json.loads(line))
            except Exception:
                self._history = []

    def _save_weights(self) -> None:
        self.weights_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "bias": round(self.bias, 5),
            "weights": {k: round(v, 5) for k, v in self.weights.items()},
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.weights_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def predict_probability(self, features: dict[str, float]) -> float:
        z = self.bias
        for k, val in features.items():
            if val != 0.0:
                z += self.weights.get(k, 0.0) * val
        return _sigmoid(z)

    def explain_top_factors(self, features: dict[str, float], limit: int = 3) -> list[str]:
        contributions: list[tuple[float, str]] = []
        for k, val in features.items():
            if val <= 0.05:
                continue
            w = self.weights.get(k, 0.0)
            contrib = w * val
            if contrib > 0.25:
                label = FEATURE_LABELS_ZH.get(k)
                if not label and k.startswith("ctx::"):
                    label = f"历史习惯记忆 ({k.removeprefix('ctx::')})"
                if label:
                    contributions.append((contrib, label))
        contributions.sort(key=lambda x: x[0], reverse=True)
        return [lbl for _, lbl in contributions[:limit]]

    def record_feedback(
        self,
        features: dict[str, float],
        feedback: str,
        context_summary: str,
        predicted_prob: float,
    ) -> TrainingStats:
        """根据用户点击按钮更新在线模型。

        feedback:
          - "accurate": 准！确实在游戏/娱乐沉迷 (target = 1.0)
          - "inaccurate": 不准，我在学习/创作 (target = 0.0)
          - "neutral": 只是短暂放松 (target = 0.35)
        """
        target_map = {"accurate": 1.0, "inaccurate": 0.0, "neutral": 0.35}
        if feedback not in target_map:
            raise ValueError(f"未知反馈类型: {feedback}")

        target = target_map[feedback]
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "feedback": feedback,
            "target": target,
            "predicted_prob": round(predicted_prob, 4),
            "context_summary": context_summary,
            "features": {k: round(v, 4) for k, v in features.items() if abs(v) > 1e-4},
        }
        self._history.append(record)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        # 即时梯度更新 + 近期 40 条样本小批量回放（收敛快且不遗忘先验）
        self._sgd_step(features, target, lr=0.35, l2=0.015)
        recent = self._history[-40:]
        for _ in range(4):
            for rec in recent:
                self._sgd_step(rec["features"], float(rec["target"]), lr=0.08, l2=0.008)

        self._save_weights()
        return self.get_stats()

    def _sgd_step(self, features: dict[str, float], target: float, lr: float, l2: float) -> None:
        pred = self.predict_probability(features)
        err = target - pred
        self.bias = max(-4.0, min(4.0, self.bias + lr * err * 0.5))
        for k, val in features.items():
            if val == 0.0:
                continue
            prior = DEFAULT_WEIGHTS.get(k, 0.0)
            cur = self.weights.get(k, prior)
            # 朝先验轻微正则收缩，避免极少样本导致权重发散
            updated = cur + lr * (err * val - l2 * (cur - prior))
            self.weights[k] = max(-5.0, min(5.0, updated))

    def get_stats(self) -> TrainingStats:
        total = len(self._history)
        acc = sum(1 for r in self._history if r.get("feedback") == "accurate")
        inacc = sum(1 for r in self._history if r.get("feedback") == "inaccurate")
        neu = sum(1 for r in self._history if r.get("feedback") == "neutral")

        decisive = [r for r in self._history[-20:] if r.get("feedback") in ("accurate", "inaccurate")]
        recent_prec = (
            sum(1 for r in decisive if r["feedback"] == "accurate") / len(decisive)
            if decisive
            else None
        )

        ranked_add: list[tuple[str, float]] = []
        ranked_learn: list[tuple[str, float]] = []
        for k, w in self.weights.items():
            label = FEATURE_LABELS_ZH.get(k, k.removeprefix("ctx::") if k.startswith("ctx::") else k)
            if w > 0.35:
                ranked_add.append((label, round(w, 2)))
            elif w < -0.35:
                ranked_learn.append((label, round(w, 2)))

        ranked_add.sort(key=lambda x: x[1], reverse=True)
        ranked_learn.sort(key=lambda x: x[1])

        return TrainingStats(
            total_samples=total,
            accurate_count=acc,
            inaccurate_count=inacc,
            neutral_count=neu,
            recent_precision=recent_prec,
            top_addiction_signals=ranked_add[:4],
            top_learning_signals=ranked_learn[:4],
        )


class HybridFusionEngine:
    """结合 PC 意识活动区、后台进程/可见窗口与 Android 手机数据的实时混合评估器。"""

    def __init__(
        self,
        det_cfg: DetectionConfig,
        pet_cfg: PetConfig,
        detector: BehaviorDetector,
        learner: OnlineFusionLearner,
        clock: Callable[[], float] | None = None,
        hour_provider: Callable[[], int] | None = None,
    ) -> None:
        self.det_cfg = det_cfg
        self.pet_cfg = pet_cfg
        self.detector = detector
        self.learner = learner
        self._clock = clock or time.time
        self._hour_provider = hour_provider or (lambda: datetime.now().hour)

        self._trend_seconds: float = 0.0
        self._last_eval_ts: float | None = None
        self._last_hiss_ts: float = 0.0
        self.last_prediction: FusionPrediction | None = None

    def _is_late_night(self, hour: int) -> bool:
        s, e = self.det_cfg.late_night_start_hour, self.det_cfg.late_night_end_hour
        return (s <= hour < e) if s <= e else (hour >= s or hour < e)

    def _window_looks_like_stream_or_video(self, win: ActiveWindow) -> bool:
        proc = win.process_name.lower()
        title_l = win.title.lower()
        if proc in self.det_cfg.blacklist_processes:
            return True
        if proc in self.det_cfg.graylist_processes:
            if any(kw in title_l for kw in self.det_cfg.whitelist_title_keywords):
                return False
            media_hints = (
                "直播",
                "斗鱼",
                "虎牙",
                "twitch",
                "哔哩哔哩",
                "bilibili",
                "youtube",
                "抖音",
                "实况",
                "集锦",
            )
            if any(h in title_l for h in media_hints) or any(
                kw in title_l for kw in self.det_cfg.blacklist_title_keywords
            ):
                return True
        return False

    def extract_features(self, ctx: FusionContext) -> tuple[dict[str, float], str]:
        conscious = ctx.conscious_zone.conscious_window
        proc = conscious.process_name.lower()
        title = normalize_title(conscious.title)

        pc_add = 1.0 if ctx.pc_classification.state == "addiction" else 0.0
        pc_learn = 1.0 if ctx.pc_classification.state == "learning" else 0.0
        pc_passive = (
            1.0
            if (
                not ctx.conscious_zone.is_actively_operating
                and ctx.idle_seconds >= self.det_cfg.passive_viewing_idle_seconds
                and proc in self.det_cfg.graylist_processes
            )
            else 0.0
        )

        # 后台进程里是否有黑名单游戏正在运行（且不一定是当前鼠标窗口）
        bg_games = [p for p in ctx.background_processes if p in self.det_cfg.blacklist_processes]
        pc_bg_game = 1.0 if bg_games else 0.0

        # 可见窗口里是否有非学习类的直播/视频窗口（含副屏/分屏）
        bg_streams = [
            w
            for w in ctx.visible_windows
            if w.hwnd != conscious.hwnd and self._window_looks_like_stream_or_video(w)
        ]
        pc_bg_stream = 1.0 if bg_streams else 0.0

        # 手机端状态
        mob_ent = 1.0 if (ctx.mobile.is_fresh and ctx.mobile.category == "entertainment") else 0.0
        mob_learn = 1.0 if (ctx.mobile.is_fresh and ctx.mobile.category == "learning") else 0.0

        # 跨屏混合关键交互特征：
        # 1) PC 正在放直播/视频（无论前台还是分屏后台） + 手机正在刷推/抖音等娱乐
        pc_has_media = (
            pc_add > 0
            or pc_bg_stream > 0
            or self._window_looks_like_stream_or_video(conscious)
        )
        cross_media_mob = 1.0 if (pc_has_media and mob_ent > 0) else 0.0

        # 2) PC 静止不动（可能停在文档或空桌面）+ 手机正在刷娱乐 App
        cross_idle_mob = (
            1.0 if (not ctx.conscious_zone.is_actively_operating and mob_ent > 0) else 0.0
        )

        # 3) PC 意识活动区在学习/画画 + 后台挂着直播/视频（是否算分心，交给你的训练决定！）
        cross_study_bg = 1.0 if (pc_learn > 0 and pc_bg_stream > 0) else 0.0

        trend_ratio = min(1.0, ctx.trend_minutes / max(1.0, self.pet_cfg.min_trend_minutes_before_hiss * 2.0))
        late_night = 1.0 if self._is_late_night(ctx.hour) else 0.0

        features: dict[str, float] = {
            "pc_conscious_addiction": pc_add,
            "pc_conscious_learning": pc_learn,
            "pc_conscious_passive": pc_passive,
            "pc_bg_game_running": pc_bg_game,
            "pc_bg_stream_visible": pc_bg_stream,
            "mobile_entertainment": mob_ent,
            "mobile_learning": mob_learn,
            "cross_pc_media_mobile_ent": cross_media_mob,
            "cross_pc_idle_mobile_ent": cross_idle_mob,
            "cross_pc_study_bg_stream": cross_study_bg,
            "trend_ratio": trend_ratio,
            "is_late_night": late_night,
        }

        # 细粒度个人情境组合键（如 chrome.exe+x / clipstudiopaint.exe+none），让桌宠记住你的具体习惯
        mob_key = (ctx.mobile.app_name or ctx.mobile.package_name or "none").lower() if ctx.mobile.is_fresh else "none"
        if proc:
            features[f"ctx::{proc}+{mob_key}"] = 1.0

        parts = [f"PC意识区={proc or '桌面'}({title[:22] or '无标题'})"]
        if bg_games:
            parts.append(f"后台游戏={bg_games[0]}")
        if bg_streams:
            parts.append(f"可见直播/视频={bg_streams[0].title[:18]}")
        if ctx.mobile.is_fresh and ctx.mobile.screen_on:
            parts.append(f"手机={ctx.mobile.app_name or ctx.mobile.package_name}({ctx.mobile.category})")
        else:
            parts.append("手机=未活跃/未连接")

        return features, " | ".join(parts)

    def evaluate(
        self,
        conscious_zone: ConsciousZoneSnapshot,
        background_processes: set[str],
        visible_windows: list[ActiveWindow],
        mobile: MobileState,
        idle_seconds: float,
    ) -> FusionPrediction:
        now = self._clock()
        hour = self._hour_provider()
        dt = 0.0 if self._last_eval_ts is None else max(0.0, min(60.0, now - self._last_eval_ts))
        self._last_eval_ts = now

        # 用意识活动区窗口推进底层行为识别器（含规则 + AI 语义缓存）
        snap = self.detector.tick(conscious_zone.conscious_window, idle_seconds=idle_seconds)

        # 先用当前趋势时长抽特征算一次即时概率
        ctx = FusionContext(
            conscious_zone=conscious_zone,
            pc_classification=snap.classification,
            background_processes=background_processes,
            visible_windows=visible_windows,
            mobile=mobile,
            idle_seconds=idle_seconds,
            trend_minutes=self._trend_seconds / 60.0,
            hour=hour,
        )
        features, summary = self.extract_features(ctx)
        prob = self.learner.predict_probability(features)

        # 推进“沉迷趋势”累计时长：跨屏高危或高概率快速累积，专注学习则快速回落
        if prob >= self.pet_cfg.suspicious_probability_threshold:
            speed = 1.6 if features.get("cross_pc_media_mobile_ent", 0.0) > 0 else 1.0
            self._trend_seconds += dt * speed
        elif prob <= 0.30:
            self._trend_seconds = max(0.0, self._trend_seconds - dt * 1.5)
        else:
            self._trend_seconds = max(0.0, self._trend_seconds - dt * 0.4)

        # 趋势更新后重算最终概率
        trend_minutes = self._trend_seconds / 60.0
        features["trend_ratio"] = min(
            1.0, trend_minutes / max(1.0, self.pet_cfg.min_trend_minutes_before_hiss * 2.0)
        )
        prob = self.learner.predict_probability(features)

        cooldown_ok = (now - self._last_hiss_ts) >= self.pet_cfg.hiss_cooldown_minutes * 60.0
        # 若跨屏直播+刷推等明显高危，趋势满一半即可提前哈气；常规情况需满足 min_trend_minutes_before_hiss
        required_trend = (
            self.pet_cfg.min_trend_minutes_before_hiss * 0.5
            if features.get("cross_pc_media_mobile_ent", 0.0) > 0
            else self.pet_cfg.min_trend_minutes_before_hiss
        )
        should_hiss = (
            prob >= self.pet_cfg.hiss_probability_threshold
            and trend_minutes >= required_trend
            and cooldown_ok
        )

        if should_hiss:
            mood = "hiss"
            self._last_hiss_ts = now
        elif prob >= self.pet_cfg.suspicious_probability_threshold:
            mood = "suspicious"
        else:
            mood = "calm"

        reasons = self.learner.explain_top_factors(features)
        if not reasons:
            reasons = [snap.classification.reason]

        pred = FusionPrediction(
            probability=prob,
            mood=mood,
            should_hiss=should_hiss,
            reasons=reasons,
            features=features,
            context_summary=summary,
            conscious_process=conscious_zone.conscious_window.process_name,
            conscious_title=normalize_title(conscious_zone.conscious_window.title),
            mobile_app=mobile.app_name or mobile.package_name if mobile.is_fresh else "",
            trend_minutes=trend_minutes,
            suggested_action=self.detector.last_ai_suggestion,
        )
        self.last_prediction = pred
        return pred

    def apply_user_feedback(self, pred: FusionPrediction, feedback: str) -> TrainingStats:
        """用户点击桌宠的「准 / 不准 / 中性」按钮时调用，立即训练并调整后续状态。"""
        stats = self.learner.record_feedback(
            features=pred.features,
            feedback=feedback,
            context_summary=pred.context_summary,
            predicted_prob=pred.probability,
        )
        self._last_hiss_ts = self._clock()
        if feedback == "inaccurate":
            # 误报：给该意识窗口授予学习免打扰并清零趋势
            self.detector.grant_study_exemption(
                process_name=pred.conscious_process,
                title=pred.conscious_title,
                note="桌宠反馈纠正：学习/创作",
            )
            self._trend_seconds = 0.0
        elif feedback == "neutral":
            self._trend_seconds = max(0.0, self._trend_seconds * 0.3)
        return stats

    def reset_after_break(self) -> None:
        self._trend_seconds = 0.0
        self._last_hiss_ts = self._clock()
        self.detector.reset_accumulation()
