"""Focus Cloud HTTP 服务（部署在自有 VPS + 域名下，带密码登录、HMAC 验签与 Google Drive 备份）。"""

from __future__ import annotations

import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .auth import AuthConfig, AuthManager
from .gdrive_backup import GoogleDriveBackup
from .storage import CloudStore
from .web_ui import CLOUD_WEB_HTML, PWA_MANIFEST_JSON, PWA_SERVICE_WORKER_JS


class FocusCloudServer:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8787,
        data_dir: Path | None = None,
        auth_cfg: AuthConfig | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.data_dir = (data_dir or Path("cloud_data")).resolve()
        self.store = CloudStore(self.data_dir / "focus_cloud.db")
        self.auth = AuthManager(auth_cfg or AuthConfig.from_env())
        self.backup = GoogleDriveBackup(self.store, self.data_dir / "gdrive_staging")
        self._httpd: ThreadingHTTPServer | None = None

    def _build_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _client_ip(self) -> str:
                fwd = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                return fwd or str(self.client_address[0])

            def _is_https(self) -> bool:
                return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

            def _write_security_headers(self) -> None:
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")

            def _send_json(self, code: int, data: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self._write_security_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, html: str) -> None:
                body = html.encode("utf-8")
                self.send_response(200)
                self._write_security_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_bytes(self, content_type: str, body: bytes, cache_control: str = "no-cache") -> None:
                self.send_response(200)
                self._write_security_headers()
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", cache_control)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_body_bytes(self) -> bytes:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return b""
                if length <= 0:
                    return b""
                return self.rfile.read(min(length, 2 * 1024 * 1024))

            def _parse_json(self, raw: bytes) -> dict[str, Any] | None:
                try:
                    return json.loads(raw.decode("utf-8")) if raw.strip() else {}
                except Exception:
                    return None

            def _require_auth(self, method: str, path: str, body: bytes) -> bool:
                if srv.auth.is_authorized(method, path, self.headers, body):
                    return True
                self._send_json(401, {"ok": False, "error": "未登录或签名校验失败"})
                return False

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)

                if path in ("/", "/notes"):
                    self._send_html(CLOUD_WEB_HTML)
                    return
                if path == "/manifest.webmanifest":
                    self._send_bytes("application/manifest+json; charset=utf-8", PWA_MANIFEST_JSON.encode("utf-8"))
                    return
                if path == "/sw.js":
                    self._send_bytes("application/javascript; charset=utf-8", PWA_SERVICE_WORKER_JS.encode("utf-8"))
                    return
                if path in ("/icon-192.png", "/icon-512.png"):
                    size = "192" if "192" in path else "512"
                    icon_file = Path(__file__).resolve().parent.parent / "pet_assets" / "icons" / f"icon_{size}.png"
                    if icon_file.exists():
                        self._send_bytes("image/png", icon_file.read_bytes(), cache_control="public, max-age=86400")
                        return
                    self._send_json(404, {"ok": False, "error": "icon not found"})
                    return
                if path == "/api/health":
                    self._send_json(200, {"ok": True, "gdrive_mode": srv.backup.mode()})
                    return
                if path == "/api/auth/me":
                    authed = srv.auth.is_authorized("GET", path, self.headers, b"")
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "authenticated": authed,
                            "gdrive_mode": srv.backup.mode(),
                            "last_backup": srv.backup.last_status,
                        },
                    )
                    return

                if not self._require_auth("GET", path, b""):
                    return

                if path == "/api/notes":
                    q = (query.get("q", [""])[0] or "").strip()
                    self._send_json(200, {"ok": True, "notes": srv.store.list_notes(query=q)})
                    return
                if path == "/api/todos":
                    self._send_json(200, {"ok": True, "todos": srv.store.list_todos()})
                    return
                if path == "/api/plans":
                    self._send_json(200, {"ok": True, "plans": srv.store.get_plans()})
                    return
                if path == "/api/vault/tree":
                    q = (query.get("q", [""])[0] or "").strip()
                    sp = (query.get("space", [""])[0] or "").strip()
                    self._send_json(200, {"ok": True, "tree": srv.store.list_vault_tree(query=q, space=sp)})
                    return
                if path == "/api/vault/file":
                    today_arg = (query.get("today", [""])[0] or "").strip()
                    if today_arg:
                        vf = srv.store.ensure_today_vault_file(today_arg)
                        self._send_json(200, {"ok": True, "file": vf})
                        return
                    rel_p = (query.get("path", [""])[0] or "").strip()
                    if not rel_p:
                        self._send_json(400, {"ok": False, "error": "missing path"})
                        return
                    vf = srv.store.get_vault_file(rel_p)
                    if vf is None:
                        self._send_json(404, {"ok": False, "error": "file not found"})
                        return
                    self._send_json(200, {"ok": True, "file": vf})
                    return

                self._send_json(404, {"ok": False, "error": "not found"})

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                raw = self._read_body_bytes()

                if path == "/api/auth/login":
                    ip = self._client_ip()
                    if srv.auth.is_rate_limited(ip):
                        self._send_json(429, {"ok": False, "error": "尝试次数过多，请 10 分钟后再试"})
                        return
                    if not srv.auth.cfg.is_password_configured():
                        self._send_json(503, {"ok": False, "error": "服务端尚未配置登录密码环境变量"})
                        return
                    data = self._parse_json(raw)
                    pwd = str((data or {}).get("password", ""))
                    if not srv.auth.verify_password(pwd):
                        srv.auth.record_login_failure(ip)
                        self._send_json(401, {"ok": False, "error": "密码错误"})
                        return
                    srv.auth.clear_login_failures(ip)
                    tok = srv.auth.issue_session_token()
                    cookie = f"{AuthManager.COOKIE_NAME}={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={srv.auth.cfg.session_ttl_seconds}"
                    if self._is_https():
                        cookie += "; Secure"
                    self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
                    return

                if path == "/api/auth/logout":
                    cookie = f"{AuthManager.COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
                    self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
                    return

                if not self._require_auth("POST", path, raw):
                    return

                data = self._parse_json(raw)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid json"})
                    return

                if path == "/api/notes":
                    note = srv.store.create_note(
                        title=str(data.get("title", "")),
                        content=str(data.get("content", "")),
                        project_id=str(data.get("project_id", "")),
                        source=str(data.get("source", "web")),
                    )
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "note": note})
                    return

                if path == "/api/todos":
                    todo = srv.store.create_todo(
                        title=str(data.get("title", "")),
                        note=str(data.get("note", "")),
                        due_date=str(data.get("due_date", "")),
                        category=str(data.get("category", "未分类")),
                        pinned=bool(data.get("pinned", False)),
                        project_id=str(data.get("project_id", "")),
                    )
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "todo": todo})
                    return

                if path == "/api/plans/bump":
                    pid = str(data.get("project_id", ""))
                    delta = int(data.get("delta", 1))
                    updated = srv.store.bump_project(pid, delta)
                    if updated is None:
                        self._send_json(404, {"ok": False, "error": "project not found"})
                        return
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "project": updated})
                    return

                if path == "/api/sync":
                    merged = srv.store.sync_merge(
                        client_notes=data.get("notes"),
                        client_todos=data.get("todos"),
                        client_plans=data.get("plans"),
                    )
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, **merged})
                    return

                if path == "/api/backup/gdrive":
                    ok, msg = srv.backup.backup_now()
                    self._send_json(200, {"ok": ok, "message": msg, "mode": srv.backup.mode()})
                    return

                if path == "/api/vault/pin":
                    rel_p = str(data.get("path", "")).strip()
                    if not rel_p:
                        self._send_json(400, {"ok": False, "error": "missing path"})
                        return
                    updated = srv.store.set_vault_pinned(rel_p, bool(data.get("pinned", True)))
                    if updated is None:
                        self._send_json(404, {"ok": False, "error": "file not found"})
                        return
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "file": updated})
                    return

                if path == "/api/vault/rename":
                    old_p = str(data.get("old_path", "")).strip()
                    new_p = str(data.get("new_path", "")).strip()
                    if not old_p or not new_p:
                        self._send_json(400, {"ok": False, "error": "missing old_path/new_path"})
                        return
                    renamed = srv.store.rename_vault_file(old_p, new_p)
                    if renamed is None:
                        self._send_json(404, {"ok": False, "error": "file not found"})
                        return
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "file": renamed})
                    return

                if path == "/api/vault/sync":
                    merged = srv.store.sync_vault_files(client_files=data.get("files"))
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, **merged})
                    return

                self._send_json(404, {"ok": False, "error": "not found"})

            def do_PUT(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                raw = self._read_body_bytes()
                if not self._require_auth("PUT", path, raw):
                    return
                data = self._parse_json(raw)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid json"})
                    return

                if path == "/api/notes":
                    nid = str(data.get("id", "")).strip()
                    if not nid:
                        self._send_json(400, {"ok": False, "error": "missing id"})
                        return
                    updated = srv.store.update_note(
                        note_id=nid,
                        title=str(data["title"]) if "title" in data else None,
                        content=str(data["content"]) if "content" in data else None,
                        project_id=str(data["project_id"]) if "project_id" in data else None,
                    )
                    if updated is None:
                        self._send_json(404, {"ok": False, "error": "note not found"})
                        return
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "note": updated})
                    return

                if path == "/api/todos":
                    tid = str(data.get("id", "")).strip()
                    if not tid:
                        self._send_json(400, {"ok": False, "error": "missing id"})
                        return
                    updated = srv.store.update_todo(
                        todo_id=tid,
                        title=str(data["title"]) if "title" in data else None,
                        done=bool(data["done"]) if "done" in data else None,
                        note=str(data["note"]) if "note" in data else None,
                        due_date=str(data["due_date"]) if "due_date" in data else None,
                        category=str(data["category"]) if "category" in data else None,
                        pinned=bool(data["pinned"]) if "pinned" in data else None,
                        project_id=str(data["project_id"]) if "project_id" in data else None,
                    )
                    if updated is None:
                        self._send_json(404, {"ok": False, "error": "todo not found"})
                        return
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "todo": updated})
                    return

                if path == "/api/plans":
                    saved = srv.store.save_plans(data)
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "plans": saved})
                    return

                if path == "/api/vault/file":
                    rel_p = str(data.get("path", "")).strip()
                    if not rel_p:
                        self._send_json(400, {"ok": False, "error": "missing path"})
                        return
                    pin_arg = bool(data["pinned"]) if "pinned" in data else None
                    saved = srv.store.save_vault_file(rel_p, str(data.get("content", "")), pinned=pin_arg)
                    srv.backup.schedule_debounced_backup()
                    self._send_json(200, {"ok": True, "file": saved})
                    return

                self._send_json(404, {"ok": False, "error": "not found"})

            def do_DELETE(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)
                if not self._require_auth("DELETE", path, b""):
                    return
                if path == "/api/vault/file":
                    rel_p = (query.get("path", [""])[0] or "").strip()
                    if not rel_p:
                        self._send_json(400, {"ok": False, "error": "missing path"})
                        return
                    ok = srv.store.delete_vault_file(rel_p)
                    if ok:
                        srv.backup.schedule_debounced_backup()
                    self._send_json(200 if ok else 404, {"ok": ok})
                    return
                item_id = (query.get("id", [""])[0] or "").strip()
                if not item_id:
                    self._send_json(400, {"ok": False, "error": "missing id"})
                    return
                if path == "/api/notes":
                    ok = srv.store.delete_note(item_id)
                    if ok:
                        srv.backup.schedule_debounced_backup()
                    self._send_json(200 if ok else 404, {"ok": ok})
                    return
                if path == "/api/todos":
                    ok = srv.store.delete_todo(item_id)
                    if ok:
                        srv.backup.schedule_debounced_backup()
                    self._send_json(200 if ok else 404, {"ok": ok})
                    return
                self._send_json(404, {"ok": False, "error": "not found"})

        return Handler

    def create_httpd(self) -> ThreadingHTTPServer:
        self._httpd = ThreadingHTTPServer((self.host, self.port), self._build_handler())
        return self._httpd

    def serve_forever(self) -> None:
        httpd = self.create_httpd()
        if not self.auth.cfg.is_password_configured():
            print("⚠️ 警告：尚未设置 FOCUS_CLOUD_PASSWORD 或 FOCUS_CLOUD_PASSWORD_HASH，网页登录将被拒绝。", flush=True)
        print(
            f"Focus Cloud 服务已启动：http://{self.host}:{httpd.server_address[1]} "
            f"| 数据目录：{self.data_dir} | Google Drive 备份：{self.backup.mode()}",
            flush=True,
        )
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.shutdown()
            httpd.server_close()
