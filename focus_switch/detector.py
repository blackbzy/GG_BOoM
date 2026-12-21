"""三层混合行为识别引擎（本地规则 + 行为节律 + AI 语义判别）。

目标：准确区分“在 B站/YouTube/浏览器学习”和“陷入游戏/直播/刷信息流沉迷循环”，
并尽量减少误判与 AI API 调用开销（30 分钟标题缓存 + 停留满阈值才调用 AI）。
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .config import AIConfig, DetectionConfig
from .win_bridge import ActiveWindow


@dataclass
class ClassificationResult:
    state: str  # "addiction" | "learning" | "neutral"
    confidence: float
    reason: str
    source: str  # "exemption" | "rule" | "behavior" | "ai" | "fallback"
    suggested_micro_action: str = ""


@dataclass
class DetectionSnapshot:
    window: ActiveWindow
    classification: ClassificationResult
    accumulated_addiction_seconds: float
    trigger_threshold_seconds: float
    should_warn: bool


@dataclass
class _CacheEntry:
    result: ClassificationResult
    expires_at: float


@dataclass
class _HistoryEvent:
    ts: float
    process_name: str
    title: str
    state: str


def normalize_title(title: str) -> str:
    """清理标题中的未读数字/时间戳噪音，提高缓存命中率。"""
    cleaned = re.sub(r"^\(\d+\)\s*", "", title.strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:160]


def _extract_json_object(text: str) -> dict:
    text = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        if brace_match:
            text = brace_match.group(0)
    return json.loads(text)


class AISemanticClassifier:
    """OpenAI 兼容接口的轻量语义分类器（支持 DeepSeek / OpenAI / Ollama / 硅基流动等）。"""

    SYSTEM_PROMPT = (
        "你是一个专注力与防沉迷助手，负责判断用户在电脑上的当前窗口是在【学习/创作】还是在【娱乐沉迷/无意识刷屏】。\n"
        "请只返回严格 JSON，不要包含额外解释：\n"
        '{"state":"addiction|learning|neutral","confidence":0.0-1.0,"reason":"简短中文原因(20字内)","suggested_micro_action":"若为addiction给一句极低阻力的脱离开头建议，否则留空"}\n'
        "判断原则：\n"
        "1. 教程、公开课、编程、画画教程、阅读文档、论文、写作、查专业资料 -> learning。\n"
        "2. 直播、游戏实况、集锦、八卦、热搜、漫无目的刷首页/推荐流、频繁切换娱乐视频 -> addiction。\n"
        "3. 无法确定（如系统桌面、空白新标签页、普通聊天） -> neutral。"
    )

    def __init__(self, ai_cfg: AIConfig) -> None:
        self.cfg = ai_cfg
        self._cache: dict[str, _CacheEntry] = {}

    def is_available(self) -> bool:
        if not self.cfg.enabled:
            return False
        # 本地 Ollama 等 localhost 服务可以不需要 api_key
        if "localhost" in self.cfg.base_url or "127.0.0.1" in self.cfg.base_url:
            return True
        return bool(self.cfg.resolve_api_key())

    def classify(
        self,
        process_name: str,
        title: str,
        recent_titles: list[str],
        idle_seconds: float,
        hour: int,
    ) -> ClassificationResult | None:
        if not self.is_available():
            return None

        key = f"{process_name.lower()}::{normalize_title(title).lower()}"
        now = time.time()
        cached = self._cache.get(key)
        if cached and cached.expires_at > now:
            return cached.result

        user_payload = {
            "current_process": process_name,
            "current_title": normalize_title(title),
            "recent_titles": recent_titles[-6:],
            "idle_seconds_no_typing": round(idle_seconds, 1),
            "current_hour": hour,
        }

        body = {
            "model": self.cfg.model,
            "temperature": 0.1,
            "max_tokens": 180,
            "messages": [
                {"role": "system", "content": self.SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
        }

        headers = {"Content-Type": "application/json"}
        api_key = self.cfg.resolve_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        endpoint = f"{self.cfg.base_url}/chat/completions"
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.cfg.timeout_seconds) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            content = raw["choices"][0]["message"]["content"]
            parsed = _extract_json_object(content)
            state = str(parsed.get("state", "neutral")).lower().strip()
            if state not in ("addiction", "learning", "neutral"):
                state = "neutral"
            result = ClassificationResult(
                state=state,
                confidence=float(parsed.get("confidence", 0.7)),
                reason=str(parsed.get("reason", "AI 语义识别"))[:40],
                source="ai",
                suggested_micro_action=str(parsed.get("suggested_micro_action", ""))[:80],
            )
            self._cache[key] = _CacheEntry(
                result=result,
                expires_at=now + self.cfg.cache_minutes * 60.0,
            )
            return result
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError):
            return None


class BehaviorDetector:
    """结合规则、停留/切换行为和 AI 语义的沉迷状态机。"""

    def __init__(
        self,
        det_cfg: DetectionConfig,
        ai_cfg: AIConfig,
        ai_classifier: AISemanticClassifier | None = None,
        external_classifier: Callable[[str, str, list[str], float, int], dict | None] | None = None,
        clock: Callable[[], float] | None = None,
        hour_provider: Callable[[], int] | None = None,
    ) -> None:
        self.cfg = det_cfg
        self.ai_classifier = ai_classifier or AISemanticClassifier(ai_cfg)
        self.external_classifier = external_classifier
        self.ai_cfg = ai_cfg
        self._clock = clock or time.time
        self._hour_provider = hour_provider or (lambda: datetime.now().hour)

        self._accumulated_addiction_seconds: float = 0.0
        self._last_tick_ts: float | None = None
        self._current_sig: str = ""
        self._current_sig_since: float = 0.0
        self._history: deque[_HistoryEvent] = deque(maxlen=40)
        # 临时学习免打扰表：key -> (expires_ts, note)
        self._study_exemptions: dict[str, tuple[float, str]] = {}
        self.last_ai_suggestion: str = ""

    def grant_study_exemption(
        self,
        process_name: str,
        title: str,
        note: str,
        minutes: int | None = None,
    ) -> None:
        """用户确认“我正在学习 xxx”后，豁免当前标题一段时间并清零沉迷累计。"""
        duration = minutes if minutes is not None else self.cfg.study_exemption_minutes
        expires = self._clock() + max(5, duration) * 60.0
        key = self._sig(process_name, title)
        self._study_exemptions[key] = (expires, note.strip())
        self._accumulated_addiction_seconds = 0.0

    def reset_accumulation(self) -> None:
        """完成休息/切换环境后重置沉迷累计。"""
        self._accumulated_addiction_seconds = 0.0
        self._last_tick_ts = self._clock()

    def _sig(self, process_name: str, title: str) -> str:
        return f"{process_name.lower()}::{normalize_title(title).lower()}"

    def _is_late_night(self, hour: int) -> bool:
        start = self.cfg.late_night_start_hour
        end = self.cfg.late_night_end_hour
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end

    def _trigger_threshold_seconds(self, hour: int) -> float:
        if self._is_late_night(hour):
            return self.cfg.late_night_trigger_minutes * 60.0
        return self.cfg.addiction_trigger_minutes * 60.0

    def _check_exemption(self, sig: str, now: float) -> ClassificationResult | None:
        entry = self._study_exemptions.get(sig)
        if not entry:
            return None
        expires, note = entry
        if expires <= now:
            del self._study_exemptions[sig]
            return None
        return ClassificationResult(
            state="learning",
            confidence=1.0,
            reason=f"已确认学习中：{note or '免打扰'}",
            source="exemption",
        )

    def _detect_rapid_hopping(self, now: float) -> bool:
        """4 分钟内连续在灰区切换 6 个以上不同标题，通常是无意识刷视频/逛社区。"""
        window_start = now - 240.0
        recent_gray = [
            ev.title
            for ev in self._history
            if ev.ts >= window_start
            and ev.process_name in self.cfg.graylist_processes
            and ev.state != "learning"
        ]
        return len(set(recent_gray)) >= 6

    def classify_window(
        self,
        window: ActiveWindow,
        idle_seconds: float,
        dwell_seconds: float,
        now: float,
        hour: int,
    ) -> ClassificationResult:
        proc = window.process_name.lower().strip()
        title = normalize_title(window.title)
        title_lower = title.lower()
        sig = self._sig(proc, title)

        if not proc:
            return ClassificationResult("neutral", 0.5, "桌面或未知窗口", "rule")

        # 0. 用户主动申报的学习豁免
        exempt = self._check_exemption(sig, now)
        if exempt:
            return exempt

        # 1. 硬黑名单进程（游戏/启动器）
        if proc in self.cfg.blacklist_processes:
            return ClassificationResult(
                state="addiction",
                confidence=0.98,
                reason=f"游戏/娱乐客户端 ({proc})",
                source="rule",
            )

        # 2. 硬白名单进程（IDE / 笔记 / 绘画软件 / 文档）
        if proc in self.cfg.whitelist_processes:
            return ClassificationResult(
                state="learning",
                confidence=0.95,
                reason=f"学习/创作工具 ({proc})",
                source="rule",
            )

        # 3. 灰区进程（浏览器、B站、YouTube 等）：关键词 + 行为 + AI 语义
        if proc in self.cfg.graylist_processes:
            has_black_kw = any(kw in title_lower for kw in self.cfg.blacklist_title_keywords)
            has_white_kw = any(kw in title_lower for kw in self.cfg.whitelist_title_keywords)

            if has_black_kw and not has_white_kw:
                return ClassificationResult(
                    state="addiction",
                    confidence=0.92,
                    reason="命中直播/娱乐/社区关键词",
                    source="rule",
                )
            if has_white_kw and not has_black_kw:
                return ClassificationResult(
                    state="learning",
                    confidence=0.88,
                    reason="命中教程/课程/资料关键词",
                    source="rule",
                )

            # 模糊标题（例如 B站/YouTube 具体视频名、知乎问题）：停留够久后优先交由插件或内置 AI 判别
            if title and dwell_seconds >= self.ai_cfg.min_dwell_seconds_before_ai:
                recent_titles = [ev.title for ev in self._history if ev.title]
                if self.external_classifier is not None:
                    ext = self.external_classifier(proc, title, recent_titles, idle_seconds, hour)
                    if ext is not None:
                        ai_res = ClassificationResult(
                            state=str(ext.get("state", "neutral")),
                            confidence=float(ext.get("confidence", 0.7)),
                            reason=str(ext.get("reason", "插件语义识别"))[:40],
                            source="ai",
                            suggested_micro_action=str(ext.get("suggested_micro_action", ""))[:80],
                        )
                        if ai_res.suggested_micro_action:
                            self.last_ai_suggestion = ai_res.suggested_micro_action
                        return ai_res
                ai_res = self.ai_classifier.classify(
                    process_name=proc,
                    title=title,
                    recent_titles=recent_titles,
                    idle_seconds=idle_seconds,
                    hour=hour,
                )
                if ai_res is not None:
                    if ai_res.suggested_micro_action:
                        self.last_ai_suggestion = ai_res.suggested_micro_action
                    return ai_res

            # AI 未启用/离线时的本地行为兜底：快速切页刷信息流
            if self._detect_rapid_hopping(now):
                return ClassificationResult(
                    state="addiction",
                    confidence=0.75,
                    reason="短时间内频繁切换网页/视频，疑似刷屏循环",
                    source="behavior",
                )

            # 长时间无键鼠输入被动看视频（仅当标题含哔哩哔哩/youtube等常见视频站时作为弱信号）
            if idle_seconds >= self.cfg.passive_viewing_idle_seconds and any(
                site in title_lower for site in ("bilibili", "哔哩哔哩", "youtube", "斗鱼", "虎牙")
            ):
                return ClassificationResult(
                    state="addiction",
                    confidence=0.65,
                    reason="长时间被动观看视频且无操作输入",
                    source="behavior",
                )

        return ClassificationResult("neutral", 0.5, "常规状态", "fallback")

    def tick(self, window: ActiveWindow, idle_seconds: float = 0.0) -> DetectionSnapshot:
        """每次轮询调用一次，推进状态机并返回是否应弹出提醒。"""
        now = self._clock()
        hour = self._hour_provider()
        dt = 0.0 if self._last_tick_ts is None else max(0.0, min(60.0, now - self._last_tick_ts))
        self._last_tick_ts = now

        sig = self._sig(window.process_name, window.title)
        if sig != self._current_sig:
            self._current_sig = sig
            self._current_sig_since = now

        dwell_seconds = max(0.0, now - self._current_sig_since)
        res = self.classify_window(window, idle_seconds, dwell_seconds, now, hour)

        # 记录窗口历史（仅当标题变化或间隔超过 30 秒）
        norm_title = normalize_title(window.title)
        if not self._history or self._history[-1].title != norm_title or (now - self._history[-1].ts) >= 30.0:
            self._history.append(
                _HistoryEvent(
                    ts=now,
                    process_name=window.process_name.lower(),
                    title=norm_title,
                    state=res.state,
                )
            )

        # 推进沉迷积分：沉迷累加，真正学习快速冷却，普通中性缓慢衰减
        if res.state == "addiction":
            weight = 1.0 if res.confidence >= 0.8 else 0.7
            self._accumulated_addiction_seconds += dt * weight
        elif res.state == "learning":
            self._accumulated_addiction_seconds = max(0.0, self._accumulated_addiction_seconds - dt * 1.5)
        else:
            self._accumulated_addiction_seconds = max(0.0, self._accumulated_addiction_seconds - dt * 0.25)

        threshold = self._trigger_threshold_seconds(hour)
        should_warn = self._accumulated_addiction_seconds >= threshold

        return DetectionSnapshot(
            window=window,
            classification=res,
            accumulated_addiction_seconds=self._accumulated_addiction_seconds,
            trigger_threshold_seconds=threshold,
            should_warn=should_warn,
        )
