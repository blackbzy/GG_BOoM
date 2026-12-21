# 开源插件开发指南（Focus Switch Plugin SDK）

Focus Switch 采用 **精简桌宠微内核 + 可插拔开源插件** 架构。你可以把任意一个 `.py` 文件放进 `plugins/` 目录，并在 `config.json` 的 `plugins.enabled` 中加入它的 `plugin_id` 即可生效。

## 20 行写一个自定义插件

在 `plugins/` 新建 `my_custom_plugin.py`：

```python
from focus_switch.plugin_sdk import FocusPlugin, PluginContext, PluginMenuItem


class MyHabitPlugin(FocusPlugin):
    plugin_id = "my_habit"
    name = "我的自定义习惯插件"
    version = "0.1.0"
    description = "当猫哈气时做点自定义提醒"

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        ctx.log("我的自定义插件已加载")

    def on_hiss(self, pred) -> None:
        # 桌宠判定沉迷并哈气时自动回调
        if self.ctx:
            self.ctx.log(f"捕获哈气：{pred.context_summary} ({pred.probability:.2f})")

    def get_menu_items(self) -> list[PluginMenuItem]:
        return [
            PluginMenuItem(
                label="✨ 我的快捷菜单",
                callback=lambda: self.ctx.show_toast("你好，这是来自插件的气泡！") if self.ctx else None,
            )
        ]
```

## 可覆写的生命周期钩子（`FocusPlugin`）
- `on_load(ctx)` / `on_unload()`：加载与退出清理。
- `on_behavior_event(event)`：每条写入时间线的事件（`snapshot` / `hiss` / `feedback` / `break_session`）都会触发，适合做自定义云端存储或推送。
- `on_prediction(pred)`：每次双端混合预测完成时触发。
- `on_hiss(pred)`：桌宠触发猫哈气提示时触发。
- `on_feedback(pred, feedback, stats, record)`：用户点击「准 / 不准 / 短暂放松」后触发。
- `classify_gray_window(proc, title, recent_titles, idle_sec, hour)`：接管灰区浏览器/视频标题语义识别（例如接入自定义本地 LLM）。
- `on_hotkey_triggered(reason)`：响应全局快捷键（返回 `True` 表示已处理）。
- `get_menu_items()`：向精简桌宠右键菜单注入自定义入口。
- `get_post_accurate_actions()`：用户确认「准，在沉迷」后，在气泡下方注入快捷后续按钮。

## 官方内置插件参考
1. `plugins/review_planner.py`：行为复盘与下一步行动规划（Markdown 报告）。
2. `plugins/cloud_sync.py`：离线优先增量同步到 Supabase Postgres / Webhook + CSV 导出。
3. `plugins/environment_break.py`：一键清场 + 壁纸遮障 + 轻音乐 + 后台最小行动文本 + Android 勿扰。
4. `plugins/ai_semantic.py`：OpenAI / DeepSeek / Ollama 灰区语义判别。
