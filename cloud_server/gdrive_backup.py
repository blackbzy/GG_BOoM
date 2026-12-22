"""Google Drive 自动/手动备份桥接模块（支持 rclone 或原生 Google Drive REST API）。

环境变量配置（二选一）：
1. rclone 模式（VPS 最推荐，2 分钟完成授权）：
   FOCUS_GDRIVE_RCLONE_REMOTE=gdrive:GG_BOOM_Backup
2. Google Drive API OAuth Refresh Token 模式（零外部工具，纯 Python 标准库）：
   FOCUS_GDRIVE_CLIENT_ID=...
   FOCUS_GDRIVE_CLIENT_SECRET=...
   FOCUS_GDRIVE_REFRESH_TOKEN=...
   FOCUS_GDRIVE_FOLDER_ID=...   # 可选，放入指定 Google Drive 文件夹
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .storage import CloudStore


class GoogleDriveBackup:
    def __init__(self, store: CloudStore, staging_dir: Path) -> None:
        self.store = store
        self.staging_dir = staging_dir
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self.last_status: str = "尚未备份"
        self.last_ok: bool | None = None

        self.rclone_remote = os.environ.get("FOCUS_GDRIVE_RCLONE_REMOTE", "").strip()
        self.client_id = os.environ.get("FOCUS_GDRIVE_CLIENT_ID", "").strip()
        self.client_secret = os.environ.get("FOCUS_GDRIVE_CLIENT_SECRET", "").strip()
        self.refresh_token = os.environ.get("FOCUS_GDRIVE_REFRESH_TOKEN", "").strip()
        self.folder_id = os.environ.get("FOCUS_GDRIVE_FOLDER_ID", "").strip()
        self.debounce_seconds = max(5, int(os.environ.get("FOCUS_GDRIVE_DEBOUNCE_SEC", "20") or "20"))

    def mode(self) -> str:
        if self.rclone_remote:
            return "rclone"
        if self.client_id and self.client_secret and self.refresh_token:
            return "gdrive_api"
        return "disabled"

    def is_enabled(self) -> bool:
        return self.mode() != "disabled"

    def schedule_debounced_backup(self) -> None:
        """数据变动后防抖延迟触发 Google Drive 备份，避免频繁写云端。"""
        if not self.is_enabled():
            return
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_seconds, self.backup_now)
            self._timer.daemon = True
            self._timer.start()

    def backup_now(self) -> tuple[bool, str]:
        with self._lock:
            json_path = self.store.export_backup_bundle(self.staging_dir)
            m = self.mode()
            if m == "disabled":
                msg = f"未配置 Google Drive 环境变量（已生成本地备份：{json_path.name}）"
                self.last_ok = False
                self.last_status = msg
                return False, msg

            if m == "rclone":
                ok, msg = self._sync_via_rclone()
            else:
                ok, msg = self._upload_via_gdrive_api(json_path)

            self.last_ok = ok
            self.last_status = msg
            return ok, msg

    def _sync_via_rclone(self) -> tuple[bool, str]:
        rclone_bin = shutil.which("rclone")
        if not rclone_bin:
            return False, "未找到 rclone 命令，请在 VPS 上先安装 rclone"
        try:
            proc = subprocess.run(
                [rclone_bin, "sync", str(self.staging_dir), self.rclone_remote],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            if proc.returncode == 0:
                return True, f"已通过 rclone 同步至 Google Drive ({self.rclone_remote})"
            err = (proc.stderr or proc.stdout or "").strip()[:160]
            return False, f"rclone 同步失败：{err}"
        except Exception as exc:
            return False, f"rclone 执行异常：{exc}"

    def _fetch_access_token(self) -> str:
        body = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        token = str(data.get("access_token", "")).strip()
        if not token:
            raise RuntimeError("未能获取 Google OAuth access_token")
        return token

    def _upload_via_gdrive_api(self, json_path: Path) -> tuple[bool, str]:
        try:
            access_token = self._fetch_access_token()
            auth_hdr = {"Authorization": f"Bearer {access_token}"}

            # 查询是否已有同名备份文件，有则原地覆盖更新（不产生重复副本）
            q_parts = ["name = 'focus_cloud_backup.json'", "trashed = false"]
            if self.folder_id:
                q_parts.append(f"'{self.folder_id}' in parents")
            query = urllib.parse.quote(" and ".join(q_parts))
            list_url = f"https://www.googleapis.com/drive/v3/files?q={query}&fields=files(id,name)&pageSize=1"
            list_req = urllib.request.Request(list_url, headers=auth_hdr)
            with urllib.request.urlopen(list_req, timeout=15) as resp:
                files = json.loads(resp.read().decode("utf-8")).get("files", [])

            raw_bytes = json_path.read_bytes()
            if files:
                file_id = files[0]["id"]
                up_url = f"https://www.googleapis.com/upload/drive/v3/files/{file_id}?uploadType=media"
                up_req = urllib.request.Request(
                    up_url,
                    data=raw_bytes,
                    headers={**auth_hdr, "Content-Type": "application/json; charset=utf-8"},
                    method="PATCH",
                )
                with urllib.request.urlopen(up_req, timeout=20) as resp:
                    if 200 <= resp.status < 300:
                        return True, "已原地更新 Google Drive 备份 (focus_cloud_backup.json)"
                    return False, f"Google Drive 更新返回 HTTP {resp.status}"

            # 首次创建：multipart upload
            boundary = "focus_cloud_boundary_7f3a"
            meta: dict[str, object] = {"name": "focus_cloud_backup.json"}
            if self.folder_id:
                meta["parents"] = [self.folder_id]
            meta_bytes = json.dumps(meta, ensure_ascii=False).encode("utf-8")
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            ).encode("utf-8") + meta_bytes + (
                f"\r\n--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            ).encode("utf-8") + raw_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

            create_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
            create_req = urllib.request.Request(
                create_url,
                data=body,
                headers={**auth_hdr, "Content-Type": f"multipart/related; boundary={boundary}"},
                method="POST",
            )
            with urllib.request.urlopen(create_req, timeout=20) as resp:
                if 200 <= resp.status < 300:
                    return True, "已首次上传备份至 Google Drive (focus_cloud_backup.json)"
                return False, f"Google Drive 创建返回 HTTP {resp.status}"
        except (urllib.error.URLError, TimeoutError, RuntimeError, OSError) as exc:
            return False, f"Google Drive API 备份失败：{exc}"
