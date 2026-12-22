"""Focus Cloud VPS 服务与 PC HMAC 双向同步全链路单元测试。"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cloud_server.app import FocusCloudServer
from cloud_server.auth import AuthConfig, build_signed_headers, hash_password
from focus_switch.notes_store import NotesRepository
from focus_switch.vps_sync import sync_with_vps


class TestCloudServer(unittest.TestCase):
    def _start_test_server(self, tmp_path: Path):
        pwd_hash = hash_password("my-secret-pass-2026", iterations=20_000)
        auth_cfg = AuthConfig(
            password_hash=pwd_hash,
            api_secret="test-hmac-secret-key-999",
            max_login_failures=3,
            rate_limit_window_seconds=60,
        )
        srv = FocusCloudServer(host="127.0.0.1", port=0, data_dir=tmp_path / "cloud_data", auth_cfg=auth_cfg)
        httpd = srv.create_httpd()
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        return srv, httpd, f"http://127.0.0.1:{port}", "test-hmac-secret-key-999"

    def test_auth_login_cookie_rate_limit_and_hmac_signature(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            srv, httpd, base, secret = self._start_test_server(Path(tmp))
            try:
                # 1. 未登录访问受保护接口必须返回 401
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/api/notes", timeout=3)
                self.assertEqual(ctx.exception.code, 401)

                # 2. 连续输错密码触发 429 限流
                for _ in range(3):
                    bad = urllib.request.Request(
                        f"{base}/api/auth/login",
                        data=json.dumps({"password": "wrong"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as e:
                        urllib.request.urlopen(bad, timeout=3)
                    self.assertEqual(e.exception.code, 401)

                locked = urllib.request.Request(
                    f"{base}/api/auth/login",
                    data=json.dumps({"password": "my-secret-pass-2026"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as e429:
                    urllib.request.urlopen(locked, timeout=3)
                self.assertEqual(e429.exception.code, 429)

                # 清空限流后正确密码登录应签发 HttpOnly Cookie
                srv.auth.clear_login_failures("127.0.0.1")
                ok_req = urllib.request.Request(
                    f"{base}/api/auth/login",
                    data=json.dumps({"password": "my-secret-pass-2026"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(ok_req, timeout=3) as resp:
                    cookie_hdr = resp.headers.get("Set-Cookie", "")
                    self.assertIn("focus_session=", cookie_hdr)
                    self.assertIn("HttpOnly", cookie_hdr)
                session_cookie = cookie_hdr.split(";", 1)[0]

                # 使用签名 Cookie 创建笔记与 ToDo
                create_note = urllib.request.Request(
                    f"{base}/api/notes",
                    data=json.dumps({"title": "地铁灵感", "content": "用钢笔线条做分镜"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": session_cookie},
                    method="POST",
                )
                with urllib.request.urlopen(create_note, timeout=3) as resp:
                    created_note = json.loads(resp.read().decode("utf-8"))["note"]
                self.assertEqual(created_note["title"], "地铁灵感")

                # 篡改 Cookie 应拒绝
                tampered_req = urllib.request.Request(
                    f"{base}/api/notes",
                    headers={"Cookie": session_cookie + "tampered"},
                )
                with self.assertRaises(urllib.error.HTTPError) as etamp:
                    urllib.request.urlopen(tampered_req, timeout=3)
                self.assertEqual(etamp.exception.code, 401)

                # 过期时间戳 HMAC 签名应拒绝（防重放）
                stale_body = b"{}"
                stale_hdrs = build_signed_headers("POST", "/api/sync", stale_body, secret, timestamp=int(time.time()) - 900)
                stale_req = urllib.request.Request(f"{base}/api/sync", data=stale_body, headers=stale_hdrs, method="POST")
                with self.assertRaises(urllib.error.HTTPError) as estale:
                    urllib.request.urlopen(stale_req, timeout=3)
                self.assertEqual(estale.exception.code, 401)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_pc_vps_bidirectional_sync_and_backup_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            srv, httpd, base, secret = self._start_test_server(tmp_path)
            try:
                # 模拟手机网页端先在 VPS 写入 1 条灵感 + 1 条待办
                srv.store.create_note(title="手机端想法", content="回家画一张速写", source="web")
                t_web = srv.store.create_todo(title="买新的针管笔")

                # 模拟 PC 端已有本地笔记 + 本地 plans.json
                pc_notes = NotesRepository(tmp_path / "pc_notes.json")
                pc_notes.create_note(title="PC端笔记", content="优化桌宠 10 秒监测", source="pc")
                pc_todos = tmp_path / "pc_todos.json"
                pc_plans = tmp_path / "plans.json"
                pc_plans.write_text(
                    json.dumps(
                        {
                            "long_term_goals": [],
                            "projects": [{"id": "p1", "title": "速写打卡", "completed_steps": 5, "total_steps": 30}],
                            "today_checkin": {"date": "2026-12-21", "energy_level": "normal"},
                            "updated_at": "2026-12-21T23:00:00",
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

                # 执行 PC <-> VPS 签名双向同步
                ok, msg = sync_with_vps(
                    vps_url=base,
                    api_secret=secret,
                    notes_repo=pc_notes,
                    todos_path=pc_todos,
                    plans_path=pc_plans,
                )
                self.assertTrue(ok, msg)

                # 验证两端均拥有全部 2 条灵感 + 1 条待办 + 1 个项目
                pc_titles = {n.title for n in pc_notes.list_notes()}
                srv_titles = {n["title"] for n in srv.store.list_notes()}
                self.assertEqual(pc_titles, {"手机端想法", "PC端笔记"})
                self.assertEqual(srv_titles, {"手机端想法", "PC端笔记"})

                synced_todos = json.loads(pc_todos.read_text(encoding="utf-8"))
                self.assertEqual(len(synced_todos), 1)
                self.assertEqual(synced_todos[0]["id"], t_web["id"])
                self.assertEqual(srv.store.get_plans()["projects"][0]["completed_steps"], 5)

                # 验证备份包导出（供 Google Drive 同步）
                out_json = srv.store.export_backup_bundle(tmp_path / "backup_out")
                self.assertTrue(out_json.exists())
                self.assertTrue((tmp_path / "backup_out" / "todos_and_plans.md").exists())
                self.assertEqual(len(list((tmp_path / "backup_out" / "notes").glob("*.md"))), 2)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_pwa_assets_and_obsidian_vault_bidirectional_sync(self) -> None:
        from focus_switch.vault_store import MarkdownVault
        from focus_switch.vps_sync import sync_vault_with_vps

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            srv, httpd, base, secret = self._start_test_server(tmp_path)
            try:
                # 1. 验证 PWA Manifest、Service Worker 与手绘猫图标可正常访问
                with urllib.request.urlopen(f"{base}/manifest.webmanifest", timeout=3) as resp:
                    manifest = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(manifest["display"], "standalone")
                with urllib.request.urlopen(f"{base}/sw.js", timeout=3) as resp:
                    self.assertIn("focus-vault-pwa", resp.read().decode("utf-8"))
                with urllib.request.urlopen(f"{base}/icon-192.png", timeout=3) as resp:
                    self.assertTrue(resp.read().startswith(b"\x89PNG"))

                # 2. 手机 PWA 端（通过登录后 Cookie）操作今日文件与重命名
                login_req = urllib.request.Request(
                    f"{base}/api/auth/login",
                    data=json.dumps({"password": "my-secret-pass-2026"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(login_req, timeout=3) as resp:
                    cookie = resp.headers.get("Set-Cookie", "").split(";", 1)[0]

                today_req = urllib.request.Request(f"{base}/api/vault/file?today=2026-12-22", headers={"Cookie": cookie})
                with urllib.request.urlopen(today_req, timeout=3) as resp:
                    today_file = json.loads(resp.read().decode("utf-8"))["file"]
                self.assertEqual(today_file["path"], "每日记录/2026-12-22.md")

                put_req = urllib.request.Request(
                    f"{base}/api/vault/file",
                    data=json.dumps({"path": "灵感速记/手机随想.md", "content": "# 手机随想\n- [ ] 回家画速写\n"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie},
                    method="PUT",
                )
                with urllib.request.urlopen(put_req, timeout=3) as resp:
                    self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])

                # 3. 本地 PC Vault 新建文件 + 勾选待办，然后与 VPS 双向合并
                vault = MarkdownVault(tmp_path / "pc_vault")
                pc_note = vault.create_note_in_folder("灵感速记", "电脑灵感", "# 电脑灵感\n- [ ] 完成极简版\n")
                vault.toggle_todo_line(pc_note.path, 1)
                self.assertIn("- [x] 完成极简版", vault.read_file(pc_note.path)[0])

                ok, msg = sync_vault_with_vps(base, secret, vault)
                self.assertTrue(ok, msg)

                # 验证两端都拿到对方的 .md 文件
                self.assertTrue((tmp_path / "pc_vault" / "灵感速记" / "手机随想.md").exists())
                self.assertIsNotNone(srv.store.get_vault_file(pc_note.path))

                # 验证 Google Drive 备份包中保留完整 Obsidian 文件夹结构
                srv.store.export_backup_bundle(tmp_path / "gdrive_out")
                self.assertTrue((tmp_path / "gdrive_out" / "vault" / "灵感速记" / "手机随想.md").exists())
                self.assertTrue((tmp_path / "gdrive_out" / "vault" / "每日记录" / "2026-12-22.md").exists())

                # 验证 DELETE /api/vault/file?path=... 正常工作
                del_url = f"{base}/api/vault/file?path={urllib.parse.quote('灵感速记/手机随想.md')}"
                del_req = urllib.request.Request(del_url, headers={"Cookie": cookie}, method="DELETE")
                with urllib.request.urlopen(del_req, timeout=3) as resp:
                    self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])

                # 4. 验证三空间分区（笔记 vs 知识库）、置顶与待办分类/置顶
                for rel_p, body_txt in (
                    ("笔记/普通随记.md", "普通"),
                    ("笔记/成功罐.md", "记录成就"),
                    ("知识库/技术/Nginx反代.md", "ssl_certificate"),
                ):
                    r = urllib.request.Request(
                        f"{base}/api/vault/file",
                        data=json.dumps({"path": rel_p, "content": body_txt}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Cookie": cookie},
                        method="PUT",
                    )
                    with urllib.request.urlopen(r, timeout=3) as resp:
                        self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])

                pin_req = urllib.request.Request(
                    f"{base}/api/vault/pin",
                    data=json.dumps({"path": "笔记/成功罐.md", "pinned": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie},
                    method="POST",
                )
                with urllib.request.urlopen(pin_req, timeout=3) as resp:
                    self.assertTrue(json.loads(resp.read().decode("utf-8"))["file"]["pinned"])

                notes_tree_req = urllib.request.Request(f"{base}/api/vault/tree?space=notes", headers={"Cookie": cookie})
                with urllib.request.urlopen(notes_tree_req, timeout=3) as resp:
                    nt = json.loads(resp.read().decode("utf-8"))["tree"]
                self.assertIn("笔记", nt)
                self.assertEqual(nt["笔记"][0]["name"], "成功罐")
                self.assertTrue(nt["笔记"][0]["pinned"])
                self.assertNotIn("知识库/技术", nt)

                kb_tree_req = urllib.request.Request(f"{base}/api/vault/tree?space=kb", headers={"Cookie": cookie})
                with urllib.request.urlopen(kb_tree_req, timeout=3) as resp:
                    kt = json.loads(resp.read().decode("utf-8"))["tree"]
                self.assertIn("知识库/技术", kt)
                self.assertNotIn("笔记", kt)

                # 待办分类 + 置顶排序验证
                t1 = srv.store.create_todo(title="普通待办", category="日常", due_date="2026-12-23")
                t2 = srv.store.create_todo(title="重要置顶待办", category="工作", pinned=True)
                todos_out = srv.store.list_todos()
                self.assertEqual(todos_out[0]["id"], t2["id"])
                self.assertEqual(todos_out[0]["category"], "工作")
                self.assertEqual(todos_out[1]["category"], "日常")
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
