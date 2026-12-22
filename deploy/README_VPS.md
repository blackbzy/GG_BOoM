# VPS 部署指南：GitHub Actions 自动部署 + 自有域名 PWA + Google Drive 备份

`cloud_server/` 仅依赖 **Python 3.10+ 标准库 + SQLite**，无需安装任何第三方 pip 包，在最低配 512MB 内存 VPS 上即可常驻运行。

---

## 方式一：通过 GitHub Actions 自动部署（推荐，配一次以后 `git push` 自动上线）

### 1. 生成密码哈希与 API 验签密钥（本地或 VPS 跑一次）
```bash
python -m cloud_server --hash-password
```
会输出 `FOCUS_CLOUD_PASSWORD_HASH` 和 `FOCUS_CLOUD_API_SECRET`。

### 2. 在 GitHub 仓库配置 Secrets
打开仓库 `Settings` → `Secrets and variables` → `Actions` → `New repository secret`：

| Secret 名称 | 必填 | 说明 |
|---|---|---|
| `VPS_HOST` | 必填 | VPS 公网 IP 或域名 |
| `VPS_USER` | 必填 | SSH 登录用户名（如 `root` 或 `ubuntu`） |
| `VPS_SSH_KEY` | 必填 | 用于免密登录 VPS 的 SSH 私钥全文 |
| `VPS_PORT` | 可选 | SSH 端口，默认 `22` |
| `VPS_APP_DIR` | 可选 | 部署目录，默认 `/opt/gg_boom` |
| `FOCUS_CLOUD_PASSWORD_HASH` | 必填* | 网页/PWA 登录密码哈希（由 `--hash-password` 生成） |
| `FOCUS_CLOUD_PASSWORD` | 可选* | 若不想用哈希，可直接填明文密码（与上一项二选一） |
| `FOCUS_CLOUD_API_SECRET` | 必填 | 64 位随机密钥（PC 端 HMAC 双向同步与 Cookie 签名共用） |
| `FOCUS_CLOUD_SESSION_DAYS` | 可选 | 网页登录免密天数，默认 `14` |
| `FOCUS_GDRIVE_RCLONE_REMOTE` | 可选 | rclone 远端路径（如 `gdrive:GG_BOOM_Backup`，推荐） |
| `FOCUS_GDRIVE_CLIENT_ID` | 可选 | 原生 Google Drive API 模式用（与 rclone 二选一） |
| `FOCUS_GDRIVE_CLIENT_SECRET` | 可选 | 原生 Google Drive API 模式用 |
| `FOCUS_GDRIVE_REFRESH_TOKEN` | 可选 | 原生 Google Drive API 模式用 |
| `FOCUS_GDRIVE_FOLDER_ID` | 可选 | 原生 Google Drive API 目标文件夹 ID |

配置完后，在 GitHub 仓库 `Actions` 页点一次 **Run workflow**（或之后每次 `git push` 到 `main`），工作流会自动：
1. 跑完全部单元测试；
2. 拉取最新代码到 `/opt/gg_boom`；
3. 以 `600` 权限写入 `/opt/gg_boom/.env.cloud`；
4. 自动重启 `focus-cloud` 服务并验证 `/api/health`。

### 3. VPS 首次一次性初始化（systemd + 域名 HTTPS）
首次在 VPS 上注册一次守护服务并配好域名反代即可（以后都由 GitHub Actions 自动更新）：
```bash
sudo cp /opt/gg_boom/deploy/focus-cloud.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now focus-cloud
sudo systemctl status focus-cloud
```
- **Caddy（自动申请 HTTPS，最省心）**：参考 `deploy/Caddyfile.example` 替换成你的域名后 `sudo systemctl reload caddy`。
- **Nginx**：参考 `deploy/nginx.conf.example` 配置 certbot 证书后 `sudo nginx -s reload`。

---

## 方式二：安装到手机桌面 & 接通电脑双向同步

1. **手机安装 PWA App**：手机浏览器打开 `https://notes.你的域名` → 输入密码登录 → 点顶栏 **「📲 安装 App」**（或浏览器「添加到主屏幕」）。
2. **电脑接通双向同步**：
   - 在 Windows 环境变量中设置 `FOCUS_CLOUD_API_SECRET`（与 GitHub Secret 一致）。
   - 在 `config.json` 中填入 `"cloud_sync_url": "https://notes.你的域名"`。
   - 双击桌边手绘猫打开本地 `vault/` 窗口，点右上角 **「☁️ 同步云端」** 即可完成 PC ↔ VPS 双向合并！
