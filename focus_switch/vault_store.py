"""Obsidian 风格的本地 Markdown 文件库（Vault）：每日记录 + 待办清单 + 灵感速记。

设计原则：
- 所有数据直接存储为标准人类可读 `.md` 文件（无需任何专有数据库，随时可用 Obsidian 或任意文本编辑器打开）。
- 目录清晰：
  vault/
  ├── 每日记录/YYYY-MM-DD.md
  ├── 待办清单/todo.md
  └── 灵感速记/<标题>.md
- 支持文件树浏览、全文搜索、Markdown 复选框（- [ ] / - [x]）一键勾选、安全重命名与双向同步快照。
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_FOLDERS = ("每日记录", "待办清单", "灵感速记")
_CHECKBOX_RE = re.compile(r"^(\s*[-*]\s+)\[([ xX])\](\s+.*)$")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return (cleaned[:64] if cleaned else f"笔记_{datetime.now().strftime('%m%d_%H%M')}")


def normalize_rel_path(rel_path: str) -> str:
    """规范化相对路径并防止目录穿越（一律使用正斜杠，必须以 .md 结尾）。"""
    parts = [p for p in str(rel_path or "").replace("\\", "/").split("/") if p and p not in (".", "..")]
    if not parts:
        raise ValueError("文件路径不能为空")
    joined = "/".join(parts)
    if not joined.lower().endswith(".md"):
        joined += ".md"
    return joined


@dataclass
class VaultFile:
    path: str  # 相对路径，如 "每日记录/2026-12-22.md"
    folder: str
    name: str  # 不含 .md 的显示标题
    updated_at: str
    size: int = 0


class MarkdownVault:
    """线程安全的本地 Markdown 文件夹仓库。"""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self._lock = threading.Lock()
        self._tombstones_path = self.root_dir / ".vault_deleted.json"
        self.ensure_structure()

    def ensure_structure(self) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        for folder in DEFAULT_FOLDERS:
            (self.root_dir / folder).mkdir(parents=True, exist_ok=True)
        todo_path = self.root_dir / "待办清单" / "todo.md"
        if not todo_path.exists():
            todo_path.write_text(
                "# 待办清单\n\n- [ ] 写下今天最重要的一件小事\n",
                encoding="utf-8",
            )

    def _resolve_safe(self, rel_path: str) -> tuple[str, Path]:
        norm = normalize_rel_path(rel_path)
        full = (self.root_dir / norm).resolve()
        if not str(full).startswith(str(self.root_dir)):
            raise ValueError("非法路径")
        return norm, full

    def _load_tombstones(self) -> dict[str, str]:
        if not self._tombstones_path.exists():
            return {}
        try:
            raw = json.loads(self._tombstones_path.read_text(encoding="utf-8"))
            return dict(raw) if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_tombstones(self, data: dict[str, str]) -> None:
        self._tombstones_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def today_rel_path(self, today: datetime | None = None) -> str:
        day = (today or datetime.now()).strftime("%Y-%m-%d")
        return f"每日记录/{day}.md"

    def ensure_today_note(self, today: datetime | None = None) -> str:
        """确保今日日记文件存在（打开即写，零阻力），返回相对路径。"""
        dt = today or datetime.now()
        day = dt.strftime("%Y-%m-%d")
        rel = self.today_rel_path(dt)
        with self._lock:
            _norm, full = self._resolve_safe(rel)
            if not full.exists():
                full.parent.mkdir(parents=True, exist_ok=True)
                template = (
                    f"# {day} 今日记录\n\n"
                    "## 今日 ToDo（只放 1~3 件最重要的）\n"
                    "- [ ] \n\n"
                    "## 随手记录\n"
                )
                full.write_text(template, encoding="utf-8")
        return rel

    def list_tree(self, query: str = "") -> dict[str, list[VaultFile]]:
        """返回按文件夹分组的 Markdown 文件树（类似 Obsidian 左侧栏）。"""
        self.ensure_structure()
        q = query.strip().lower()
        tree: dict[str, list[VaultFile]] = {f: [] for f in DEFAULT_FOLDERS}
        with self._lock:
            for md in sorted(self.root_dir.rglob("*.md")):
                if any(part.startswith(".") for part in md.relative_to(self.root_dir).parts):
                    continue
                rel = md.relative_to(self.root_dir).as_posix()
                folder = rel.rsplit("/", 1)[0] if "/" in rel else "根目录"
                name = md.stem
                if q:
                    matched = q in name.lower() or q in rel.lower()
                    if not matched:
                        try:
                            matched = q in md.read_text(encoding="utf-8", errors="ignore").lower()
                        except OSError:
                            matched = False
                    if not matched:
                        continue
                stat = md.stat()
                upd = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
                tree.setdefault(folder, []).append(
                    VaultFile(path=rel, folder=folder, name=name, updated_at=upd, size=stat.st_size)
                )

        # 每日记录按日期倒序，其余按修改时间倒序
        for folder, items in tree.items():
            if folder == "每日记录":
                items.sort(key=lambda x: x.name, reverse=True)
            else:
                items.sort(key=lambda x: x.updated_at, reverse=True)
        return tree

    def read_file(self, rel_path: str) -> tuple[str, str]:
        """返回 (content, updated_at)。"""
        with self._lock:
            norm, full = self._resolve_safe(rel_path)
            if not full.exists():
                raise FileNotFoundError(norm)
            content = full.read_text(encoding="utf-8")
            upd = datetime.fromtimestamp(full.stat().st_mtime).isoformat(timespec="seconds")
            return content, upd

    def write_file(self, rel_path: str, content: str) -> VaultFile:
        with self._lock:
            norm, full = self._resolve_safe(rel_path)
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")
            tombs = self._load_tombstones()
            if norm in tombs:
                tombs.pop(norm, None)
                self._save_tombstones(tombs)
            stat = full.stat()
            upd = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
            folder = norm.rsplit("/", 1)[0] if "/" in norm else "根目录"
            return VaultFile(path=norm, folder=folder, name=full.stem, updated_at=upd, size=stat.st_size)

    def create_note_in_folder(self, folder: str, title: str, content: str = "") -> VaultFile:
        safe_folder = "/".join(p for p in folder.replace("\\", "/").split("/") if p and p not in (".", "..")) or "灵感速记"
        stem = sanitize_filename(title)
        rel = f"{safe_folder}/{stem}.md"
        with self._lock:
            _n, full = self._resolve_safe(rel)
            idx = 2
            while full.exists():
                rel = f"{safe_folder}/{stem}_{idx}.md"
                _n, full = self._resolve_safe(rel)
                idx += 1
        body = content if content.strip() else f"# {title.strip() or stem}\n\n"
        return self.write_file(rel, body)

    def rename_file(self, old_rel_path: str, new_title_or_path: str) -> VaultFile:
        """修改标题自动重命名 .md 文件（保留所在目录，或支持直接传新相对路径）。"""
        with self._lock:
            old_norm, old_full = self._resolve_safe(old_rel_path)
            if not old_full.exists():
                raise FileNotFoundError(old_norm)
            if "/" in new_title_or_path or "\\" in new_title_or_path:
                new_norm, new_full = self._resolve_safe(new_title_or_path)
            else:
                folder = old_norm.rsplit("/", 1)[0] if "/" in old_norm else ""
                stem = sanitize_filename(new_title_or_path)
                target = f"{folder}/{stem}.md" if folder else f"{stem}.md"
                new_norm, new_full = self._resolve_safe(target)

            if new_norm != old_norm:
                new_full.parent.mkdir(parents=True, exist_ok=True)
                if new_full.exists():
                    stem = new_full.stem
                    idx = 2
                    while new_full.exists():
                        alt = f"{new_norm.rsplit('/', 1)[0]}/{stem}_{idx}.md" if "/" in new_norm else f"{stem}_{idx}.md"
                        new_norm, new_full = self._resolve_safe(alt)
                        idx += 1
                old_full.rename(new_full)
                tombs = self._load_tombstones()
                tombs[old_norm] = _now_iso()
                tombs.pop(new_norm, None)
                self._save_tombstones(tombs)

            stat = new_full.stat()
            upd = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
            folder = new_norm.rsplit("/", 1)[0] if "/" in new_norm else "根目录"
            return VaultFile(path=new_norm, folder=folder, name=new_full.stem, updated_at=upd, size=stat.st_size)

    def delete_file(self, rel_path: str) -> bool:
        with self._lock:
            norm, full = self._resolve_safe(rel_path)
            if not full.exists():
                return False
            full.unlink()
            tombs = self._load_tombstones()
            tombs[norm] = _now_iso()
            self._save_tombstones(tombs)
            return True

    # ---------------- Markdown 待办快捷操作 ---------------- #
    @staticmethod
    def parse_todos(content: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for idx, line in enumerate(content.splitlines()):
            m = _CHECKBOX_RE.match(line)
            if m:
                items.append(
                    {
                        "line_index": idx,
                        "done": m.group(2).lower() == "x",
                        "text": m.group(3).strip(),
                    }
                )
        return items

    def toggle_todo_line(self, rel_path: str, line_index: int) -> str:
        content, _ = self.read_file(rel_path)
        lines = content.splitlines()
        if 0 <= line_index < len(lines):
            m = _CHECKBOX_RE.match(lines[line_index])
            if m:
                new_mark = " " if m.group(2).lower() == "x" else "x"
                lines[line_index] = f"{m.group(1)}[{new_mark}]{m.group(3)}"
                updated = "\n".join(lines) + ("\n" if content.endswith("\n") else "")
                self.write_file(rel_path, updated)
                return updated
        return content

    def append_todo_item(self, rel_path: str, text: str) -> str:
        clean = text.strip()
        if not clean:
            content, _ = self.read_file(rel_path)
            return content
        content, _ = self.read_file(rel_path)
        lines = content.splitlines()
        # 优先替换空白占位行 "- [ ] "，否则插入到最后一个待办项后面
        inserted = False
        for i, ln in enumerate(lines):
            if re.match(r"^\s*-\s+\[\s\]\s*$", ln):
                lines[i] = f"- [ ] {clean}"
                inserted = True
                break
        if not inserted:
            last_todo = -1
            for i, ln in enumerate(lines):
                if _CHECKBOX_RE.match(ln):
                    last_todo = i
            if last_todo >= 0:
                lines.insert(last_todo + 1, f"- [ ] {clean}")
            else:
                if lines and lines[-1].strip():
                    lines.append("")
                lines.append(f"- [ ] {clean}")
        updated = "\n".join(lines) + "\n"
        self.write_file(rel_path, updated)
        return updated

    # ---------------- 双向同步导出 / 合并 ---------------- #
    def export_sync_payload(self) -> list[dict[str, Any]]:
        """导出所有文件与软删除记录，供与 VPS 双向合并。"""
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        with self._lock:
            for md in sorted(self.root_dir.rglob("*.md")):
                if any(part.startswith(".") for part in md.relative_to(self.root_dir).parts):
                    continue
                rel = md.relative_to(self.root_dir).as_posix()
                seen.add(rel)
                upd = datetime.fromtimestamp(md.stat().st_mtime).isoformat(timespec="seconds")
                items.append(
                    {
                        "path": rel,
                        "content": md.read_text(encoding="utf-8"),
                        "updated_at": upd,
                        "deleted": False,
                    }
                )
            for rel, del_ts in self._load_tombstones().items():
                if rel not in seen:
                    items.append({"path": rel, "content": "", "updated_at": del_ts, "deleted": True})
        return items

    def apply_remote_files(self, remote_files: list[dict[str, Any]]) -> int:
        """按 updated_at 合并云端下发的 Markdown 文件到本地目录。"""
        changed = 0
        with self._lock:
            tombs = self._load_tombstones()
            for rf in remote_files:
                raw_path = str(rf.get("path", "")).strip()
                if not raw_path:
                    continue
                try:
                    norm, full = self._resolve_safe(raw_path)
                except ValueError:
                    continue
                r_upd = str(rf.get("updated_at", ""))
                r_del = bool(rf.get("deleted", False))

                local_upd = ""
                if full.exists():
                    local_upd = datetime.fromtimestamp(full.stat().st_mtime).isoformat(timespec="seconds")
                elif norm in tombs:
                    local_upd = tombs[norm]

                if not local_upd or r_upd > local_upd:
                    if r_del:
                        if full.exists():
                            full.unlink()
                        tombs[norm] = r_upd or _now_iso()
                    else:
                        full.parent.mkdir(parents=True, exist_ok=True)
                        full.write_text(str(rf.get("content", "")), encoding="utf-8")
                        tombs.pop(norm, None)
                    changed += 1
            self._save_tombstones(tombs)
        return changed
