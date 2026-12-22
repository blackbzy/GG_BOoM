"""Focus Switch 开源插件 SDK 与插件管理器。

设计理念（微内核）：
- 桌宠核心只负责：双端行为采集、在线可训练预测、精简猫哈气提示与结构化事件日志。
- 所有扩展能力（壁纸遮障、AI 语义判别、云端同步、复盘与计划生成、自定义动作/音效等）
  均通过继承 `FocusPlugin` 放入 `plugins/` 目录自动发现加载。
- 单个插件异常会被隔离捕获，绝不会导致桌宠核心崩溃。
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .config import AppConfig
    from .fusion_trainer import FusionPrediction, TrainingStats


@dataclass
class PluginMenuItem:
    """插件向桌宠右键菜单注入的动作项。"""

    label: str
    callback: Callable[[], None]


@dataclass
class PluginPostFeedbackAction:
    """当用户在猫哈气气泡点击「准，在沉迷」后，插件可提供的快捷后续按钮（如“顺手切去休息”）。"""

    label: str
    callback: Callable[[FusionPrediction], None]


@dataclass
class PluginContext:
    """核心向插件暴露的受控上下文能力。"""

    config: AppConfig
    base_dir: Path
    data_dir: Path
    plugin_config: dict[str, Any] = field(default_factory=dict)
    log: Callable[[str], None] = field(default=lambda _m: None)
    get_tk_root: Callable[[], Any] = field(default=lambda: None)
    hide_pet: Callable[[], None] = field(default=lambda: None)
    restore_pet: Callable[[], None] = field(default=lambda: None)
    show_toast: Callable[[str], None] = field(default=lambda _t: None)
    trigger_pet_happy: Callable[[str], None] = field(default=lambda _t="": None)
    reset_fusion_state: Callable[[], None] = field(default=lambda: None)
    get_training_stats: Callable[[], TrainingStats | None] = field(default=lambda: None)


class FocusPlugin:
    """所有开源插件的基类。按需覆写关心的生命周期钩子即可。"""

    plugin_id: str = ""
    name: str = "Unnamed Plugin"
    version: str = "1.0.0"
    description: str = ""

    def __init__(self) -> None:
        self.ctx: PluginContext | None = None

    def on_load(self, ctx: PluginContext) -> None:
        """插件加载时调用。"""
        self.ctx = ctx

    def on_pet_ready(self) -> None:
        """桌宠窗口就绪后在主线程调用（适合做每日首次轻量预期提问等非阻塞初始化）。"""

    def on_unload(self) -> None:
        """桌宠退出时调用，用于清理后台线程或资源。"""

    def get_hiss_context_hint(self, pred: FusionPrediction) -> str | None:
        """桌宠猫哈气时，插件可补充 1 行高价值上下文提示（例如“今日预期与最小行动”）。"""
        return None

    def on_behavior_event(self, event: dict[str, Any]) -> None:
        """核心记录一条行为时间线事件时触发（可用于云端同步/实时分析）。"""

    def on_prediction(self, pred: FusionPrediction) -> None:
        """每次双端混合预测完成时触发。"""

    def on_hiss(self, pred: FusionPrediction) -> None:
        """桌宠触发猫哈气提示时触发。"""

    def on_feedback(
        self,
        pred: FusionPrediction,
        feedback: str,
        stats: TrainingStats,
        record: dict[str, Any],
    ) -> None:
        """用户点击「准 / 不准 / 短暂放松」反馈训练时触发。"""

    def classify_gray_window(
        self,
        process_name: str,
        title: str,
        recent_titles: list[str],
        idle_seconds: float,
        hour: int,
    ) -> dict[str, Any] | None:
        """可选：为灰区浏览器/视频标题提供语义分类（返回 dict: state/confidence/reason/suggested_micro_action）。"""
        return None

    def on_hotkey_triggered(self, reason: str) -> bool:
        """当用户按下全局快捷键时触发；若插件接管处理则返回 True。"""
        return False

    def get_menu_items(self) -> list[PluginMenuItem]:
        """向精简桌宠的右键菜单追加入口。"""
        return []

    def get_post_accurate_actions(self) -> list[PluginPostFeedbackAction]:
        """当用户确认「准，在沉迷」后，在气泡下方提供的快捷按钮。"""
        return []


class PluginManager:
    """自动发现、加载并隔离运行 `plugins/` 目录下的开源插件。"""

    def __init__(self, plugins_dir: Path, log_fn: Callable[[str], None] | None = None) -> None:
        self.plugins_dir = plugins_dir
        self._log = log_fn or (lambda _m: None)
        self.plugins: list[FocusPlugin] = []
        self._by_id: dict[str, FocusPlugin] = {}

    def discover_and_load(
        self,
        enabled_ids: list[str],
        context_factory: Callable[[str], PluginContext],
    ) -> list[FocusPlugin]:
        """按 enabled_ids 顺序加载 plugins/ 目录下匹配的插件模块。"""
        if not self.plugins_dir.exists():
            return []

        discovered: dict[str, type[FocusPlugin]] = {}
        for py_file in sorted(self.plugins_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            mod_name = f"focus_switch_plugin_{py_file.stem}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, py_file)
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = module
                spec.loader.exec_module(module)
                for _attr_name, obj in inspect.getmembers(module, inspect.isclass):
                    if (
                        issubclass(obj, FocusPlugin)
                        and obj is not FocusPlugin
                        and getattr(obj, "plugin_id", "")
                    ):
                        discovered[obj.plugin_id] = obj
            except Exception as exc:
                self._log(f"加载插件文件 {py_file.name} 失败（已隔离）: {exc}")

        # 若 enabled_ids 包含 "*"，加载所有发现的插件；否则按配置列表顺序加载
        ordered_ids = list(discovered.keys()) if "*" in enabled_ids else enabled_ids
        for pid in ordered_ids:
            cls = discovered.get(pid)
            if cls is None or pid in self._by_id:
                continue
            try:
                instance = cls()
                ctx = context_factory(pid)
                instance.on_load(ctx)
                self.plugins.append(instance)
                self._by_id[pid] = instance
                self._log(f"已加载插件：{instance.name} ({pid} v{instance.version})")
            except Exception as exc:
                self._log(f"初始化插件 {pid} 失败（已隔离）: {exc}")

        return list(self.plugins)

    def get(self, plugin_id: str) -> FocusPlugin | None:
        return self._by_id.get(plugin_id)

    def emit_behavior_event(self, event: dict[str, Any]) -> None:
        for p in self.plugins:
            try:
                p.on_behavior_event(event)
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.on_behavior_event 异常: {exc}")

    def emit_prediction(self, pred: FusionPrediction) -> None:
        for p in self.plugins:
            try:
                p.on_prediction(pred)
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.on_prediction 异常: {exc}")

    def emit_hiss(self, pred: FusionPrediction) -> None:
        for p in self.plugins:
            try:
                p.on_hiss(pred)
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.on_hiss 异常: {exc}")

    def emit_feedback(
        self,
        pred: FusionPrediction,
        feedback: str,
        stats: TrainingStats,
        record: dict[str, Any],
    ) -> None:
        for p in self.plugins:
            try:
                p.on_feedback(pred, feedback, stats, record)
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.on_feedback 异常: {exc}")

    def classify_gray_window(
        self,
        process_name: str,
        title: str,
        recent_titles: list[str],
        idle_seconds: float,
        hour: int,
    ) -> dict[str, Any] | None:
        for p in self.plugins:
            try:
                res = p.classify_gray_window(process_name, title, recent_titles, idle_seconds, hour)
                if res is not None:
                    return res
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.classify_gray_window 异常: {exc}")
        return None

    def dispatch_hotkey(self, reason: str) -> bool:
        for p in self.plugins:
            try:
                if p.on_hotkey_triggered(reason):
                    return True
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.on_hotkey_triggered 异常: {exc}")
        return False

    def collect_menu_items(self) -> list[PluginMenuItem]:
        items: list[PluginMenuItem] = []
        for p in self.plugins:
            try:
                items.extend(p.get_menu_items())
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.get_menu_items 异常: {exc}")
        return items

    def collect_post_accurate_actions(self) -> list[PluginPostFeedbackAction]:
        actions: list[PluginPostFeedbackAction] = []
        for p in self.plugins:
            try:
                actions.extend(p.get_post_accurate_actions())
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.get_post_accurate_actions 异常: {exc}")
        return actions

    def emit_pet_ready(self) -> None:
        for p in self.plugins:
            try:
                p.on_pet_ready()
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.on_pet_ready 异常: {exc}")

    def collect_hiss_hints(self, pred: FusionPrediction) -> list[str]:
        hints: list[str] = []
        for p in self.plugins:
            try:
                h = p.get_hiss_context_hint(pred)
                if h and h.strip():
                    hints.append(h.strip())
            except Exception as exc:
                self._log(f"插件 {p.plugin_id}.get_hiss_context_hint 异常: {exc}")
        return hints

    def unload_all(self) -> None:
        for p in reversed(self.plugins):
            try:
                p.on_unload()
            except Exception:
                pass
        self.plugins.clear()
        self._by_id.clear()
