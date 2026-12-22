"""基于 Python 内置 SQLite 的轻量云端存储：统一管理灵感想法（Notes）、日常 ToDo 与项目计划（Plans）。"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return (cleaned[:64] if cleaned else "未命名灵感")


class CloudStore:
    """线程安全 SQLite 仓库：支持 Web 端直接读写 + PC 端按 updated_at 双向合并 + 导出可读备份包。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    project_id TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '["inbox"]',
                    source TEXT NOT NULL DEFAULT 'web',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_notes_updated ON notes (updated_at DESC);

                CREATE TABLE IF NOT EXISTS todos (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    due_date TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '未分类',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    project_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_todos_updated ON todos (updated_at DESC);

                CREATE TABLE IF NOT EXISTS plans_state (
                    key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vault_files (
                    path TEXT PRIMARY KEY,
                    content TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_vault_updated ON vault_files (updated_at DESC);
                """
            )
            # 平滑迁移已有 SQLite 数据库（不丢失任何历史数据）
            todo_cols = {r["name"] for r in conn.execute("PRAGMA table_info(todos)").fetchall()}
            if "category" not in todo_cols:
                conn.execute("ALTER TABLE todos ADD COLUMN category TEXT NOT NULL DEFAULT '未分类'")
            if "pinned" not in todo_cols:
                conn.execute("ALTER TABLE todos ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            vault_cols = {r["name"] for r in conn.execute("PRAGMA table_info(vault_files)").fetchall()}
            if "pinned" not in vault_cols:
                conn.execute("ALTER TABLE vault_files ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")

    # ---------------- Notes CRUD ---------------- #
    @staticmethod
    def _row_to_note(row: sqlite3.Row) -> dict[str, Any]:
        try:
            tags = json.loads(row["tags_json"])
        except Exception:
            tags = ["inbox"]
        return {
            "id": row["id"],
            "title": row["title"],
            "content": row["content"],
            "project_id": row["project_id"],
            "tags": tags,
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deleted": bool(row["deleted"]),
        }

    def list_notes(self, query: str = "", include_deleted: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            sql = "SELECT * FROM notes"
            if not include_deleted:
                sql += " WHERE deleted = 0"
            sql += " ORDER BY updated_at DESC"
            rows = [self._row_to_note(r) for r in conn.execute(sql).fetchall()]
        q = query.strip().lower()
        if q:
            rows = [r for r in rows if q in r["title"].lower() or q in r["content"].lower()]
        return rows

    def create_note(
        self,
        title: str,
        content: str,
        project_id: str = "",
        tags: list[str] | None = None,
        source: str = "web",
        note_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        clean_title = (title or "").strip()
        if not clean_title:
            first_line = next((ln.strip() for ln in (content or "").splitlines() if ln.strip()), "")
            clean_title = (first_line[:24] if first_line else f"灵感_{datetime.now().strftime('%m%d_%H%M')}")
        nid = note_id or f"note_{uuid.uuid4().hex[:12]}"
        tag_list = list(tags) if tags else ["inbox"]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notes (id, title, content, project_id, tags_json, source, created_at, updated_at, deleted)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (nid, clean_title, (content or "").strip(), project_id.strip(), json.dumps(tag_list, ensure_ascii=False), source, now, now),
            )
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
        return self._row_to_note(row)

    def update_note(
        self,
        note_id: str,
        title: str | None = None,
        content: str | None = None,
        project_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted = 0", (note_id,)).fetchone()
            if cur is None:
                return None
            new_title = (title.strip() if title is not None and title.strip() else cur["title"])
            new_content = content.strip() if content is not None else cur["content"]
            new_proj = project_id.strip() if project_id is not None else cur["project_id"]
            new_tags = json.dumps(list(tags), ensure_ascii=False) if tags is not None else cur["tags_json"]
            conn.execute(
                """
                UPDATE notes
                SET title = ?, content = ?, project_id = ?, tags_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_content, new_proj, new_tags, now, note_id),
            )
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return self._row_to_note(row)

    def delete_note(self, note_id: str) -> bool:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            res = conn.execute(
                "UPDATE notes SET deleted = 1, updated_at = ? WHERE id = ? AND deleted = 0",
                (now, note_id),
            )
            return res.rowcount > 0

    # ---------------- ToDos CRUD ---------------- #
    @staticmethod
    def _row_to_todo(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "title": row["title"],
            "done": bool(row["done"]),
            "note": row["note"],
            "due_date": row["due_date"],
            "category": str(row["category"]) if "category" in keys and row["category"] else "未分类",
            "pinned": bool(row["pinned"]) if "pinned" in keys else False,
            "project_id": row["project_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deleted": bool(row["deleted"]),
        }

    def list_todos(self, include_deleted: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            sql = "SELECT * FROM todos"
            if not include_deleted:
                sql += " WHERE deleted = 0"
            sql += " ORDER BY done ASC, pinned DESC, CASE WHEN due_date='' THEN 1 ELSE 0 END ASC, due_date ASC, updated_at DESC"
            return [self._row_to_todo(r) for r in conn.execute(sql).fetchall()]

    def create_todo(
        self,
        title: str,
        note: str = "",
        due_date: str = "",
        category: str = "未分类",
        pinned: bool = False,
        project_id: str = "",
        todo_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        tid = todo_id or f"todo_{uuid.uuid4().hex[:12]}"
        clean_title = (title or "").strip() or "未命名待办"
        clean_cat = (category or "").strip() or "未分类"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO todos (id, title, done, note, due_date, category, pinned, project_id, created_at, updated_at, deleted)
                VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    tid,
                    clean_title,
                    (note or "").strip(),
                    (due_date or "").strip(),
                    clean_cat,
                    1 if pinned else 0,
                    (project_id or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM todos WHERE id = ?", (tid,)).fetchone()
        return self._row_to_todo(row)

    def update_todo(
        self,
        todo_id: str,
        title: str | None = None,
        done: bool | None = None,
        note: str | None = None,
        due_date: str | None = None,
        category: str | None = None,
        pinned: bool | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute("SELECT * FROM todos WHERE id = ? AND deleted = 0", (todo_id,)).fetchone()
            if cur is None:
                return None
            new_title = (title.strip() if title is not None and title.strip() else cur["title"])
            new_done = int(bool(done)) if done is not None else cur["done"]
            new_note = note.strip() if note is not None else cur["note"]
            new_due = due_date.strip() if due_date is not None else cur["due_date"]
            new_cat = (category.strip() or "未分类") if category is not None else (cur["category"] or "未分类")
            new_pin = int(bool(pinned)) if pinned is not None else int(cur["pinned"])
            new_proj = project_id.strip() if project_id is not None else cur["project_id"]
            conn.execute(
                """
                UPDATE todos
                SET title = ?, done = ?, note = ?, due_date = ?, category = ?, pinned = ?, project_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_done, new_note, new_due, new_cat, new_pin, new_proj, now, todo_id),
            )
            row = conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        return self._row_to_todo(row)

    def delete_todo(self, todo_id: str) -> bool:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            res = conn.execute(
                "UPDATE todos SET deleted = 1, updated_at = ? WHERE id = ? AND deleted = 0",
                (now, todo_id),
            )
            return res.rowcount > 0

    # ---------------- Plans & Projects ---------------- #
    def get_plans(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT payload_json, updated_at FROM plans_state WHERE key = 'main'").fetchone()
        if row is None:
            return {"long_term_goals": [], "projects": [], "today_checkin": {}, "updated_at": ""}
        data = json.loads(row["payload_json"])
        data["updated_at"] = row["updated_at"]
        return data

    def save_plans(self, plans: dict[str, Any], updated_at: str | None = None) -> dict[str, Any]:
        ts = updated_at or _now_iso()
        clean = {
            "long_term_goals": list(plans.get("long_term_goals", [])),
            "projects": list(plans.get("projects", [])),
            "today_checkin": dict(plans.get("today_checkin", {})),
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO plans_state (key, payload_json, updated_at)
                VALUES ('main', ?, ?)
                ON CONFLICT(key) DO UPDATE SET payload_json = excluded.payload_json, updated_at = excluded.updated_at
                """,
                (json.dumps(clean, ensure_ascii=False), ts),
            )
        clean["updated_at"] = ts
        return clean

    def bump_project(self, project_id: str, delta: int = 1) -> dict[str, Any] | None:
        plans = self.get_plans()
        today_str = datetime.now().strftime("%Y-%m-%d")
        for proj in plans.get("projects", []):
            if proj.get("id") == project_id:
                total = max(1, int(proj.get("total_steps", 1)))
                cur = int(proj.get("completed_steps", 0))
                new_val = max(0, min(total, cur + delta))
                proj["completed_steps"] = new_val
                proj["last_touched_date"] = today_str
                proj["status"] = "done" if new_val >= total else "active"
                self.save_plans(plans)
                return proj
        return None

    # ---------------- Bidirectional Merge for PC Sync ---------------- #
    def sync_merge(
        self,
        client_notes: list[dict[str, Any]] | None = None,
        client_todos: list[dict[str, Any]] | None = None,
        client_plans: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """按 updated_at 双向合并（最新时间戳胜出，兼容软删除），返回合并后的全量最新状态。"""
        merged_notes_cnt = 0
        merged_todos_cnt = 0

        with self._lock, self._connect() as conn:
            if client_notes:
                for cn in client_notes:
                    nid = str(cn.get("id", "")).strip()
                    if not nid:
                        continue
                    c_upd = str(cn.get("updated_at") or _now_iso())
                    cur = conn.execute("SELECT updated_at FROM notes WHERE id = ?", (nid,)).fetchone()
                    if cur is None or c_upd > str(cur["updated_at"]):
                        conn.execute(
                            """
                            INSERT INTO notes (id, title, content, project_id, tags_json, source, created_at, updated_at, deleted)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                title = excluded.title,
                                content = excluded.content,
                                project_id = excluded.project_id,
                                tags_json = excluded.tags_json,
                                source = excluded.source,
                                updated_at = excluded.updated_at,
                                deleted = excluded.deleted
                            """,
                            (
                                nid,
                                str(cn.get("title", "未命名灵感")),
                                str(cn.get("content", "")),
                                str(cn.get("project_id", "")),
                                json.dumps(list(cn.get("tags", ["inbox"])), ensure_ascii=False),
                                str(cn.get("source", "pc")),
                                str(cn.get("created_at") or c_upd),
                                c_upd,
                                1 if cn.get("deleted") else 0,
                            ),
                        )
                        merged_notes_cnt += 1

            if client_todos:
                for ct in client_todos:
                    tid = str(ct.get("id", "")).strip()
                    if not tid:
                        continue
                    c_upd = str(ct.get("updated_at") or _now_iso())
                    cur = conn.execute("SELECT updated_at FROM todos WHERE id = ?", (tid,)).fetchone()
                    if cur is None or c_upd > str(cur["updated_at"]):
                        conn.execute(
                            """
                            INSERT INTO todos (id, title, done, note, due_date, project_id, created_at, updated_at, deleted)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                title = excluded.title,
                                done = excluded.done,
                                note = excluded.note,
                                due_date = excluded.due_date,
                                project_id = excluded.project_id,
                                updated_at = excluded.updated_at,
                                deleted = excluded.deleted
                            """,
                            (
                                tid,
                                str(ct.get("title", "未命名待办")),
                                1 if ct.get("done") else 0,
                                str(ct.get("note", "")),
                                str(ct.get("due_date", "")),
                                str(ct.get("project_id", "")),
                                str(ct.get("created_at") or c_upd),
                                c_upd,
                                1 if ct.get("deleted") else 0,
                            ),
                        )
                        merged_todos_cnt += 1

            if client_plans and isinstance(client_plans, dict):
                c_plan_upd = str(client_plans.get("updated_at") or _now_iso())
                cur_p = conn.execute("SELECT updated_at FROM plans_state WHERE key = 'main'").fetchone()
                if cur_p is None or c_plan_upd > str(cur_p["updated_at"]):
                    clean_p = {
                        "long_term_goals": list(client_plans.get("long_term_goals", [])),
                        "projects": list(client_plans.get("projects", [])),
                        "today_checkin": dict(client_plans.get("today_checkin", {})),
                    }
                    conn.execute(
                        """
                        INSERT INTO plans_state (key, payload_json, updated_at)
                        VALUES ('main', ?, ?)
                        ON CONFLICT(key) DO UPDATE SET payload_json = excluded.payload_json, updated_at = excluded.updated_at
                        """,
                        (json.dumps(clean_p, ensure_ascii=False), c_plan_upd),
                    )

        return {
            "synced_at": _now_iso(),
            "accepted_notes": merged_notes_cnt,
            "accepted_todos": merged_todos_cnt,
            "notes": self.list_notes(include_deleted=True),
            "todos": self.list_todos(include_deleted=True),
            "plans": self.get_plans(),
        }

    # ---------------- Obsidian-Style Markdown Vault API ---------------- #
    @staticmethod
    def normalize_vault_path(rel_path: str) -> str:
        parts = [p for p in str(rel_path or "").replace("\\", "/").split("/") if p and p not in (".", "..")]
        if not parts:
            raise ValueError("文件路径不能为空")
        joined = "/".join(parts)
        if not joined.lower().endswith(".md"):
            joined += ".md"
        return joined

    def ensure_today_vault_file(self, day_str: str | None = None) -> dict[str, Any]:
        day = day_str or datetime.now().strftime("%Y-%m-%d")
        path = f"每日记录/{day}.md"
        cur = self.get_vault_file(path)
        if cur is not None:
            return cur
        template = f"# {day} 今日记录\n\n## 今日 ToDo（只放 1~3 件最重要的）\n- [ ] \n\n## 随手记录\n"
        return self.save_vault_file(path, template)

    def ensure_default_vault_files(self) -> None:
        if self.get_vault_file("待办清单/todo.md") is None:
            self.save_vault_file("待办清单/todo.md", "# 待办清单\n\n- [ ] 写下今天最重要的一件小事\n")

    def list_vault_tree(self, query: str = "", space: str = "") -> dict[str, list[dict[str, Any]]]:
        self.ensure_default_vault_files()
        q = query.strip().lower()
        sp = space.strip().lower()
        tree: dict[str, list[dict[str, Any]]] = {}
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT path, content, pinned, updated_at FROM vault_files WHERE deleted = 0 ORDER BY pinned DESC, updated_at DESC"
            ).fetchall()
        for r in rows:
            path = str(r["path"])
            content = str(r["content"])
            pinned = bool(r["pinned"])
            top_dir = path.split("/", 1)[0] if "/" in path else "笔记"
            is_kb = top_dir == "知识库"
            if sp == "kb" and not is_kb:
                continue
            if sp == "notes" and (is_kb or top_dir == "待办清单"):
                continue
            folder = path.rsplit("/", 1)[0] if "/" in path else "根目录"
            name = path.rsplit("/", 1)[-1].removesuffix(".md")
            if q and q not in path.lower() and q not in content.lower():
                continue
            tree.setdefault(folder, []).append(
                {
                    "path": path,
                    "folder": folder,
                    "space": "kb" if is_kb else "notes",
                    "name": name,
                    "pinned": pinned,
                    "updated_at": str(r["updated_at"]),
                    "preview": " ".join(content.split())[:60],
                }
            )
        for folder, items in tree.items():
            if folder == "每日记录":
                items.sort(key=lambda x: (not x["pinned"], x["name"]), reverse=False)
                # 置顶优先，其余按日期倒序
                pinned_items = [x for x in items if x["pinned"]]
                normal_items = sorted([x for x in items if not x["pinned"]], key=lambda x: x["name"], reverse=True)
                tree[folder] = pinned_items + normal_items
            else:
                items.sort(key=lambda x: (0 if x["pinned"] else 1, "" if x["pinned"] else x["updated_at"]))
                pinned_items = sorted([x for x in items if x["pinned"]], key=lambda x: x["updated_at"], reverse=True)
                normal_items = sorted([x for x in items if not x["pinned"]], key=lambda x: x["updated_at"], reverse=True)
                tree[folder] = pinned_items + normal_items
        return tree

    def get_vault_file(self, rel_path: str) -> dict[str, Any] | None:
        norm = self.normalize_vault_path(rel_path)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT path, content, pinned, updated_at FROM vault_files WHERE path = ? AND deleted = 0",
                (norm,),
            ).fetchone()
        if row is None:
            return None
        folder = norm.rsplit("/", 1)[0] if "/" in norm else "根目录"
        name = norm.rsplit("/", 1)[-1].removesuffix(".md")
        return {
            "path": norm,
            "folder": folder,
            "space": "kb" if norm.startswith("知识库/") else "notes",
            "name": name,
            "content": str(row["content"]),
            "pinned": bool(row["pinned"]),
            "updated_at": str(row["updated_at"]),
        }

    def save_vault_file(
        self,
        rel_path: str,
        content: str,
        updated_at: str | None = None,
        pinned: bool | None = None,
    ) -> dict[str, Any]:
        norm = self.normalize_vault_path(rel_path)
        ts = updated_at or _now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute("SELECT pinned FROM vault_files WHERE path = ?", (norm,)).fetchone()
            pin_val = int(bool(pinned)) if pinned is not None else (int(cur["pinned"]) if cur is not None else 0)
            conn.execute(
                """
                INSERT INTO vault_files (path, content, pinned, updated_at, deleted)
                VALUES (?, ?, ?, ?, 0)
                ON CONFLICT(path) DO UPDATE SET
                    content = excluded.content,
                    pinned = excluded.pinned,
                    updated_at = excluded.updated_at,
                    deleted = 0
                """,
                (norm, content, pin_val, ts),
            )
        folder = norm.rsplit("/", 1)[0] if "/" in norm else "根目录"
        name = norm.rsplit("/", 1)[-1].removesuffix(".md")
        return {
            "path": norm,
            "folder": folder,
            "space": "kb" if norm.startswith("知识库/") else "notes",
            "name": name,
            "content": content,
            "pinned": bool(pin_val),
            "updated_at": ts,
        }

    def set_vault_pinned(self, rel_path: str, pinned: bool) -> dict[str, Any] | None:
        norm = self.normalize_vault_path(rel_path)
        ts = _now_iso()
        with self._lock, self._connect() as conn:
            res = conn.execute(
                "UPDATE vault_files SET pinned = ?, updated_at = ? WHERE path = ? AND deleted = 0",
                (1 if pinned else 0, ts, norm),
            )
            if res.rowcount == 0:
                return None
        return self.get_vault_file(norm)

    def rename_vault_file(self, old_path: str, new_path: str) -> dict[str, Any] | None:
        old_norm = self.normalize_vault_path(old_path)
        new_norm = self.normalize_vault_path(new_path)
        ts = _now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "SELECT content, pinned FROM vault_files WHERE path = ? AND deleted = 0", (old_norm,)
            ).fetchone()
            if cur is None:
                return None
            content = str(cur["content"])
            pin_val = int(cur["pinned"])
            if new_norm != old_norm:
                conn.execute("UPDATE vault_files SET deleted = 1, updated_at = ? WHERE path = ?", (ts, old_norm))
                conn.execute(
                    """
                    INSERT INTO vault_files (path, content, pinned, updated_at, deleted)
                    VALUES (?, ?, ?, ?, 0)
                    ON CONFLICT(path) DO UPDATE SET
                        content = excluded.content,
                        pinned = excluded.pinned,
                        updated_at = excluded.updated_at,
                        deleted = 0
                    """,
                    (new_norm, content, pin_val, ts),
                )
        folder = new_norm.rsplit("/", 1)[0] if "/" in new_norm else "根目录"
        name = new_norm.rsplit("/", 1)[-1].removesuffix(".md")
        return {
            "path": new_norm,
            "folder": folder,
            "space": "kb" if new_norm.startswith("知识库/") else "notes",
            "name": name,
            "content": content,
            "pinned": bool(pin_val),
            "updated_at": ts,
        }

    def delete_vault_file(self, rel_path: str) -> bool:
        norm = self.normalize_vault_path(rel_path)
        ts = _now_iso()
        with self._lock, self._connect() as conn:
            res = conn.execute("UPDATE vault_files SET deleted = 1, updated_at = ? WHERE path = ? AND deleted = 0", (ts, norm))
            return res.rowcount > 0

    def sync_vault_files(self, client_files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        accepted = 0
        with self._lock, self._connect() as conn:
            for cf in client_files or []:
                raw_p = str(cf.get("path", "")).strip()
                if not raw_p:
                    continue
                try:
                    norm = self.normalize_vault_path(raw_p)
                except ValueError:
                    continue
                c_upd = str(cf.get("updated_at") or _now_iso())
                c_del = 1 if cf.get("deleted") else 0
                c_content = "" if c_del else str(cf.get("content", ""))
                cur = conn.execute("SELECT updated_at FROM vault_files WHERE path = ?", (norm,)).fetchone()
                if cur is None or c_upd > str(cur["updated_at"]):
                    conn.execute(
                        """
                        INSERT INTO vault_files (path, content, updated_at, deleted)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            content = excluded.content,
                            updated_at = excluded.updated_at,
                            deleted = excluded.deleted
                        """,
                        (norm, c_content, c_upd, c_del),
                    )
                    accepted += 1
            all_rows = conn.execute("SELECT path, content, updated_at, deleted FROM vault_files ORDER BY path ASC").fetchall()
        files_out = [
            {
                "path": str(r["path"]),
                "content": str(r["content"]),
                "updated_at": str(r["updated_at"]),
                "deleted": bool(r["deleted"]),
            }
            for r in all_rows
        ]
        return {"synced_at": _now_iso(), "accepted": accepted, "files": files_out}

    # ---------------- Export Readable Backup Bundle (for Google Drive) ---------------- #
    def export_backup_bundle(self, out_dir: Path) -> Path:
        """导出完整 JSON 快照 + 人类可读的 Markdown 文件，便于同步至 Google Drive。"""
        out_dir.mkdir(parents=True, exist_ok=True)
        notes = self.list_notes(include_deleted=False)
        todos = self.list_todos(include_deleted=False)
        plans = self.get_plans()

        bundle = {
            "exported_at": _now_iso(),
            "notes": notes,
            "todos": todos,
            "plans": plans,
        }
        json_path = out_dir / "focus_cloud_backup.json"
        json_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")

        # 同步生成简洁可读的 Markdown 备份（不绑 Obsidian，但随时可在 Google Drive 直接预览）
        md_lines = [f"# Focus Cloud 待办与项目进度（{bundle['exported_at']}）", "", "## 待办清单 (ToDo)"]
        for t in todos:
            box = "x" if t["done"] else " "
            due = f" (截止 {t['due_date']})" if t["due_date"] else ""
            md_lines.append(f"- [{box}] {t['title']}{due}")
        if not todos:
            md_lines.append("- （暂无待办）")
        md_lines.extend(["", "## 短期项目进度"])
        for p in plans.get("projects", []):
            md_lines.append(
                f"- {p.get('title', '')}: {p.get('completed_steps', 0)}/{p.get('total_steps', 1)} 步"
            )
        (out_dir / "todos_and_plans.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

        notes_dir = out_dir / "notes"
        notes_dir.mkdir(parents=True, exist_ok=True)
        active_files: set[str] = set()
        for n in notes:
            fname = f"{_safe_filename(n['title'])}_{n['id'][-4:]}.md"
            active_files.add(fname)
            md_body = (
                f"# {n['title']}\n\n"
                f"> 更新时间：{n['updated_at']}\n\n"
                f"{n['content']}\n"
            )
            (notes_dir / fname).write_text(md_body, encoding="utf-8")
        for old_md in notes_dir.glob("*.md"):
            if old_md.name not in active_files:
                try:
                    old_md.unlink()
                except OSError:
                    pass

        # 导出 Obsidian 风格 vault 目录树，便于 Google Drive 直接按文件夹查看与同步
        vault_dir = out_dir / "vault"
        vault_dir.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as conn:
            v_rows = conn.execute("SELECT path, content FROM vault_files WHERE deleted = 0").fetchall()
        active_vault_paths: set[Path] = set()
        for vr in v_rows:
            rel_p = str(vr["path"])
            target = (vault_dir / rel_p).resolve()
            if str(target).startswith(str(vault_dir.resolve())):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(vr["content"]), encoding="utf-8")
                active_vault_paths.add(target)
        for existing in vault_dir.rglob("*.md"):
            if existing.resolve() not in active_vault_paths:
                try:
                    existing.unlink()
                except OSError:
                    pass

        return json_path
