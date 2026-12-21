"""开源插件：AI 语义判别插件（区分 B站/YouTube/浏览器灰区标题是学习还是沉迷）。

作为独立插件加载：不启用此插件时，核心桌宠 100% 离线运行，仅依赖本地规则 + 双端在线训练模型。
"""

from __future__ import annotations

from typing import Any

from focus_switch.detector import AISemanticClassifier
from focus_switch.plugin_sdk import FocusPlugin, PluginContext


class AISemanticPlugin(FocusPlugin):
    plugin_id = "ai_semantic"
    name = "AI 灰区标题语义识别"
    version = "1.0.0"
    description = "针对 B站 / YouTube / 浏览器模糊标题调用 OpenAI 兼容模型（DeepSeek/Ollama）辅助判别学习或沉迷。"

    def __init__(self) -> None:
        super().__init__()
        self._classifier: AISemanticClassifier | None = None

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        self._classifier = AISemanticClassifier(ctx.config.ai)
        state = "就绪" if self._classifier.is_available() else "未配置密钥（已自动降级为静默）"
        ctx.log(f"[ai_semantic] 语义识别插件已加载：{state}")

    def classify_gray_window(
        self,
        process_name: str,
        title: str,
        recent_titles: list[str],
        idle_seconds: float,
        hour: int,
    ) -> dict[str, Any] | None:
        if not self._classifier or not self._classifier.is_available():
            return None
        res = self._classifier.classify(
            process_name=process_name,
            title=title,
            recent_titles=recent_titles,
            idle_seconds=idle_seconds,
            hour=hour,
        )
        if res is None:
            return None
        return {
            "state": res.state,
            "confidence": res.confidence,
            "reason": res.reason,
            "suggested_micro_action": res.suggested_micro_action,
        }
