# Focus Switch · 开源精简桌宠（行为监控与预测 + 插件化扩展 + 云端复盘分析）

**MIT 开源协议** · 零强制第三方依赖 · 面向个人行为复盘与自我修正。

## 设计原则：精简核心 + 插件按需补充

- **桌宠核心极度精简（`focus_switch/`）**：
  1. 透明悬浮小橘猫（仅保留情绪动画、猫哈气反馈训练气泡与基础状态面板）。
  2. **双端行为监控**：PC 主要鼠标操作的意识活动区 + 后台游戏/可见直播窗口 + Android 局域网实时上报（精准捕捉「电脑看直播 + 手机刷推特」）。
  3. **可训练在线预测器**：每次猫哈气你点「准 / 不准 / 短暂放松」，立即落盘结构化时间线 `data/behavior_events.jsonl` 并更新个人权重。
- **多余功能全部通过开源插件按需挂载（`plugins/`）**：
  在 `config.json` 的 `plugins.enabled` 里增删插件 ID 即可自由组合（开发自己的插件请看 [PLUGIN_DEV.md](PLUGIN_DEV.md)）：
  - `daily_planner`：**每日预期管理与项目进度评估插件**（打破“下班太累打不开微软 To Do”的路径依赖：启动桌宠自动用 15 秒温和提问当前精力、展示长期方向与短期项目进度条、一键 `+1 步` 打卡、免打开 App 拉取微软 To Do，并在猫哈气时温柔提醒今日预期）。
  - `idea_inbox`：**灵感速记 & Obsidian 多端同步插件**（与 `daily_planner` 共用同一个**并集双 Tab 窗口**：极简记录文本、随时修改标题自动同步重命名 Obsidian `.md` 文件、一键导入有道云旧 `.md/.txt` 笔记、并支持手机局域网双 Tab 网页 `http://<PC_IP>:8765/notes` + Supabase 云端双向合并）。
  - `review_planner`：**行为复盘与下一步规划插件**（一键生成今日/近 7 天 Markdown 复盘报告：小时高危分布、跨屏诱因 Top 5、预测准确率、长短期项目进度评估、行为修正建议与明日最小行动表）。
  - `cloud_sync`：**云端存储与分析同步插件**（离线优先游标增量同步至 **Supabase Postgres** 或自定义 Webhook，支持一键导出 CSV 供 Excel/Pandas/DuckDB 分析）。
  - `environment_break`：**一键环境切换插件**（可选：清场进程 + 壁纸遮障 + 轻音乐 + 后台 `next_step.txt` + Android 勿扰）。
  - `ai_semantic`：**AI 灰区语义判别插件**（可选：接入 DeepSeek / OpenAI / 本地 Ollama 区分 B站/YouTube 学习与娱乐）。

---

## 一、Windows 快速启动（3 分钟）

1. 安装 **Python 3.10+**（核心零外部依赖；如用本地 JPG 壁纸插件可选 `pip install pillow`）。
2. **体验各项入口**：
   - 双击 **`测试_猫哈气训练.bat`**：体验桌宠猫哈气与反馈训练。
   - 双击 **`今日预期与进度.bat`** 或 **`灵感速记.bat`**：打开「今日预期/项目 ToDo + 灵感速记 → Obsidian」并集双 Tab 窗口（在 `config.json` 填入 `idea_inbox.obsidian_inbox_dir` 即可保存自动同步 Obsidian，改标题自动重命名文件）。
3. **日常常驻运行**：
   - 带调试日志：`启动_后台守护_调试日志.bat`
   - 静默无黑框：`启动_后台守护.bat`（可放入 `Win+R` → `shell:startup` 开机自启；每天首次启动会自动弹 15 秒轻量预期提问）
4. **手机端零安装多端记录**：
   - 双击桌宠打开监测面板，用 Android 浏览器打开最底部的 **`手机双Tab速记网页`**（`http://<PC_IP>:8765/notes?token=...`）并添加到主屏幕，即可在手机上直接记灵感、改标题、给项目点 `+1 步`，实时同步电脑与 Obsidian！
5. **命令行快捷入口**：
   ```powershell
   python -m focus_switch --checkin        # 打开并集窗口（Tab 1: 今日预期/项目）
   python -m focus_switch --notes          # 打开并集窗口（Tab 2: 灵感速记 -> Obsidian）
   python -m focus_switch --review 1       # 今日复盘与下一步规划
   python -m focus_switch --sync-cloud     # 立即增量同步到云端
   python -m focus_switch --export-csv     # 导出 CSV 本地分析
   ```

---

## 二、云端存储与数据分析配置（推荐免费开源 Supabase Postgres）

使用云端存储后，你可以随时在网页端用 SQL / 图表复盘数周的行为趋势、跨屏诱因和模型准确率变化，而且本地与云端采用**离线优先游标同步**（断网不丢数据、重传幂等去重）。

### 3 步接入 Supabase（个人免费额度极充足）
1. 在 [Supabase](https://supabase.com/) 创建一个免费项目，打开 **SQL Editor**，粘贴并执行本仓库自带的 [`sql/supabase_schema.sql`](sql/supabase_schema.sql)（自动建表并创建 3 个复盘分析视图：`v_hourly_addiction_heatmap`、`v_cross_screen_triggers`、`v_model_precision_daily`）。
2. 在 Windows 环境变量中设置密钥（避免把私钥写进代码或提交到 Git）：
   - `FOCUS_SUPABASE_KEY` = 你的 Supabase Project `service_role` 或配置好 RLS 的 `anon` key。
3. 在 `config.json` 中开启 `cloud_sync`：
   ```json
   "cloud_sync": {
     "enabled": true,
     "backend": "supabase",
     "supabase_url": "https://<你的项目ID>.supabase.co",
     "supabase_key_env": "FOCUS_SUPABASE_KEY",
     "supabase_table": "focus_behavior_events",
     "sync_interval_seconds": 60
   }
   ```
   > 也支持自建服务端：把 `"backend"` 改为 `"webhook"` 并填写 `"webhook_url"`，即可批量接收 `{"events": [...]}`。

---

## 三、Android 双端融合配置（MacroDroid，免费）

### 1. Android → PC 实时上报（用于混合计算，解决一边看直播一边刷推特）
双击桌宠打开监测面板，复制底部的局域网上报地址（如 `http://192.168.1.8:8765/api/mobile/heartbeat`）与 `X-Focus-Token`（默认 `focus-cat-2026`）。

在 Android **MacroDroid** 新建一条宏：
- **触发器**：应用启动（勾选 X/Twitter、B站、抖音、小红书、微博、微信读书、游戏等）+ 每 1 分钟定时（仅亮屏）+ 屏幕关闭
- **约束条件**：连接家庭 Wi-Fi
- **动作（HTTP POST）**：
  - Header：`X-Focus-Token: focus-cat-2026`，`Content-Type: application/json`
  - 亮屏 Body：`{"app_name": "{fg_app_name}", "package_name": "{fg_app_package}", "screen_on": true}`
  - 息屏 Body：`{"app_name": "", "screen_on": false}`

### 2. PC → Android 离电脑防刷屏（可选，仅在启用 `environment_break` 插件时使用）
在 Android 安装 **ntfy** 订阅一个私密频道，填入 `config.json` 的 `android_sync.ntfy_topic` 并设为 `enabled: true`；MacroDroid 监听含 `[FOCUS:` 的通知，自动语音播报最小行动开头 + 开启勿扰。

---

## 四、极简模式裁剪示例
如果你只想保留**最纯粹的监控 + 桌宠预测训练 + 复盘 + 云端同步**（不需要壁纸遮障和 AI 接口），把 `config.json` 的 `plugins.enabled` 改成两项即可：
```json
"plugins": {
  "dir": "plugins",
  "enabled": ["review_planner", "cloud_sync"]
}
```
