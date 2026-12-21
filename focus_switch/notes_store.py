"""灵感速记与多端同步核心存储（支持改标题、直接输出到 Obsidian Vault、有道云文本导入与云端双向合并）。"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


def sanitize_filename(title: str, fallback: str = "未命名灵感") -> str:
    """将笔记标题清洗为 Windows / Obsidian 安全文件名。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (title or "").strip())
    cleaned = cleaned.strip(". ")
    return (cleaned[:80] or fallback)


@dataclass
class IdeaNote:
    id: str
    title: str
    content: str
    project_id: str = ""
    tags: list[str] = field(default_factory=lambda: ["inbox", "inspiration"])
    source: str = "pc"  # "pc" | "mobile" | "youdao"
    created_at: str = ""
    updated_at: str = ""
    deleted: bool = False
    obsidian_file: str = ""


class NotesRepository:
    """线程安全的本地 JSON 灵感库 + Obsidian Markdown 实时/一键落地 + 云端双向同步。"""

    def __init__(self, store_path: Path, obsidian_inbox_dir: Path | None = None) -> None:
        self.store_path = store_path
        self.obsidian_inbox_dir = obsidian_inbox_dir
        self._lock = threading.Lock()

    def _now_iso(self) -> str:
        return datetime.now().isoformat(timespec="seconds")

    def _load_all_unlocked(self) -> list[IdeaNote]:
        if not self.store_path.exists():
            return []
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            items = raw.get("notes", []) if isinstance(raw, dict) else raw
            return [
                IdeaNote(
                    id=str(it["id"]),
                    title=str(it.get("title", "未命名灵感")),
                    content=str(it.get("content", "")),
                    project_id=str(it.get("project_id", "")),
                    tags=list(it.get("tags", ["inbox", "inspiration"])),
                    source=str(it.get("source", "pc")),
                    created_at=str(it.get("created_at", "")),
                    updated_at=str(it.get("updated_at", "")),
                    deleted=bool(it.get("deleted", False)),
                    obsidian_file=str(it.get("obsidian_file", "")),
                )
                for it in items
            ]
        except Exception:
            return []

    def _save_all_unlocked(self, notes: list[IdeaNote]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"notes": [asdict(n) for n in notes], "updated_at": self._now_iso()}
        self.store_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def list_notes(self, query: str = "", include_deleted: bool = False) -> list[IdeaNote]:
        q = query.strip().lower()
        with self._lock:
            notes = self._load_all_unlocked()
        result = [
            n
            for n in notes
            if (include_deleted or not n.deleted)
            and (not q or q in n.title.lower() or q in n.content.lower())
        ]
        result.sort(key=lambda n: n.updated_at or n.created_at, reverse=True)
        return result

    def get_note(self, note_id: str) -> IdeaNote | None:
        with self._lock:
            for n in self._load_all_unlocked():
                if n.id == note_id and not n.deleted:
                    return n
        return None

    def create_note(
        self,
        title: str,
        content: str = "",
        project_id: str = "",
        source: str = "pc",
        tags: list[str] | None = None,
        auto_export_obsidian: bool = True,
    ) -> IdeaNote:
        now = self._now_iso()
        clean_title = title.strip() or f"灵感_{datetime.now().strftime('%m%d_%H%M')}"
        note = IdeaNote(
            id=uuid.uuid4().hex[:12],
            title=clean_title,
            content=content,
            project_id=project_id.strip(),
            tags=list(tags) if tags is not None else ["inbox", "inspiration"],
            source=source,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            notes = self._load_all_unlocked()
            notes.append(note)
            if auto_export_obsidian and self.obsidian_inbox_dir:
                self._export_single_unlocked(note)
            self._save_all_unlocked(notes)
        return note

    def update_note(
        self,
        note_id: str,
        title: str | None = None,
        content: str | None = None,
        project_id: str | None = None,
        auto_export_obsidian: bool = True,
    ) -> IdeaNote | None:
        """修改标题、正文或关联项目；若标题改变，自动同步重命名 Obsidian 中的对应 .md 文件。"""
        with self._lock:
            notes = self._load_all_unlocked()
            target: IdeaNote | None = None
            for n in notes:
                if n.id == note_id and not n.deleted:
                    target = n
                    break
            if target is None:
                return None

            if title is not None:
                target.title = title.strip() or target.title
            if content is not None:
                target.content = content
            if project_id is not None:
                target.project_id = project_id.strip()
            target.updated_at = self._now_iso()

            if auto_export_obsidian and self.obsidian_inbox_dir:
                self._export_single_unlocked(target)
            self._save_all_unlocked(notes)
            return target

    def delete_note(self, note_id: str) -> bool:
        with self._lock:
            notes = self._load_all_unlocked()
            found = False
            for n in notes:
                if n.id == note_id and not n.deleted:
                    n.deleted = True
                    n.updated_at = self._now_iso()
                    found = True
                    break
            if found:
                self._save_all_unlocked(notes)
            return found

    # ---------------- Obsidian Vault 直连落地（改标题自动重命名） ---------------- #
    def _render_obsidian_markdown(self, note: IdeaNote) -> str:
        tags_yaml = ", ".join(note.tags) if note.tags else "inbox"
        safe_title = note.title.replace('"', '\\"')
        fm_lines = [
            "---",
            f'id: "{note.id}"',
            f'title: "{safe_title}"',
            f"source: {note.source}",
            f"created: {note.created_at}",
            f"updated: {note.updated_at}",
            f"tags: [{tags_yaml}]",
        ]
        if note.project_id:
            fm_lines.append(f'project: "{note.project_id}"')
        fm_lines.extend(["---", "", f"# {note.title}", "", note.content.rstrip(), ""])
        return "\n".join(fm_lines)

    def _export_single_unlocked(self, note: IdeaNote) -> Path | None:
        if not self.obsidian_inbox_dir or note.deleted:
            return None
        inbox = self.obsidian_inbox_dir
        inbox.mkdir(parents=True, exist_ok=True)

        desired_name = f"{sanitize_filename(note.title)}.md"
        desired_path = inbox / desired_name

        # 若此前已导出过但用户改了标题，删除或重命名旧文件，避免 Obsidian 出现重复副本
        old_name = note.obsidian_file
        if old_name and old_name != desired_name:
            old_path = inbox / old_name
            if old_path.exists() and old_path.is_file():
                try:
                    if not desired_path.exists():
                        old_path.rename(desired_path)
                    else:
                        old_path.unlink()
                except OSError:
                    pass

        # 若同名文件被其他不同 ID 的笔记占用，附加短 ID 防冲突
        if desired_path.exists() and old_name != desired_name:
            try:
                existing_txt = desired_path.read_text(encoding="utf-8", errors="ignore")
                if f'id: "{note.id}"' not in existing_txt:
                    desired_name = f"{sanitize_filename(note.title)}_{note.id[:4]}.md"
                    desired_path = inbox / desired_name
            except OSError:
                pass

        desired_path.write_text(self._render_obsidian_markdown(note), encoding="utf-8")
        note.obsidian_file = desired_name
        return desired_path

    def sync_all_to_obsidian(self) -> tuple[bool, int, str]:
        if not self.obsidian_inbox_dir:
            return False, 0, "未在 config.json 配置 obsidian_inbox_dir（Obsidian 收件箱目录）"
        with self._lock:
            notes = self._load_all_unlocked()
            count = 0
            for n in notes:
                if not n.deleted:
                    if self._export_single_unlocked(n) is not None:
                        count += 1
            self._save_all_unlocked(notes)
        return True, count, f"已同步 {count} 条灵感到 Obsidian：{self.obsidian_inbox_dir}"

    # ---------------- 导入有道云旧笔记（.md / .txt） ---------------- #
    def import_folder(self, folder: Path, source: str = "youdao") -> int:
        """批量导入从有道云笔记导出的 .md / .txt 文件到统一灵感库，并同步到 Obsidian。"""
        if not folder.exists() or not folder.is_dir():
            return 0
        imported = 0
        existing_titles = {n.title for n in self.list_notes()}
        for file_path in sorted(folder.iterdir()):
            if not file_path.is_file() or file_path.suffix.lower() not in (".md", ".txt"):
                continue
            title = file_path.stem.strip()
            if not title or title in existing_titles:
                continue
            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
            self.create_note(
                title=title,
                content=content,
                source=source,
                tags=["inbox", "youdao_import"],
            )
            existing_titles.add(title)
            imported += 1
        return imported

    # ---------------- 云端双向合并（Supabase focus_notes 表） ---------------- #
    def sync_with_supabase(
        self,
        supabase_url: str,
        api_key: str,
        table: str = "focus_notes",
        timeout: int = 12,
    ) -> tuple[bool, str]:
        """按 updated_at 双向合并 PC 与手机/云端灵感笔记，并自动同步拉取的新笔记到 Obsidian。"""
        base = supabase_url.rstrip("/")
        if not base or not api_key.strip():
            return False, "未配置 Supabase 地址或密钥"

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "apikey": api_key.strip(),
            "Authorization": f"Bearer {api_key.strip()}",
        }

        # 1. 拉取云端所有笔记
        try:
            get_req = urllib.request.Request(f"{base}/rest/v1/{table}?select=*", headers=headers)
            with urllib.request.urlopen(get_req, timeout=timeout) as resp:
                remote_rows: list[dict[str, Any]] = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            return False, f"拉取云端灵感失败：{exc}"

        pulled = 0
        to_push: list[dict[str, Any]] = []

        with self._lock:
            local_list = self._load_all_unlocked()
            local_map: dict[str, IdeaNote] = {n.id: n for n in local_list}
            remote_map: dict[str, dict[str, Any]] = {str(r["id"]): r for r in remote_rows if "id" in r}

            # 合并远端更新到本地
            for rid, r in remote_map.items():
                r_upd = str(r.get("updated_at", ""))
                loc = local_map.get(rid)
                if loc is None or r_upd > (loc.updated_at or ""):
                    merged = IdeaNote(
                        id=rid,
                        title=str(r.get("title", "未命名灵感")),
                        content=str(r.get("content", "")),
                        project_id=str(r.get("project_id", "")),
                        tags=list(r.get("tags", ["inbox", "inspiration"])),
                        source=str(r.get("source", "mobile")),
                        created_at=str(r.get("created_at", r_upd)),
                        updated_at=r_upd,
                        deleted=bool(r.get("deleted", False)),
                        obsidian_file=loc.obsidian_file if loc else "",
                    )
                    local_map[rid] = merged
                    if self.obsidian_inbox_dir and not merged.deleted:
                        self._export_single_unlocked(merged)
                    pulled += 1

            # 找出本地更新的笔记推送到云端
            for lid, loc in local_map.items():
                rem = remote_map.get(lid)
                if rem is None or (loc.updated_at or "") > str(rem.get("updated_at", "")):
                    to_push.append(
                        {
                            "id": loc.id,
                            "title": loc.title,
                            "content": loc.content,
                            "project_id": loc.project_id,
                            "tags": loc.tags,
                            "source": loc.source,
                            "created_at": loc.created_at,
                            "updated_at": loc.updated_at,
                            "deleted": loc.deleted,
                        }
                    )

            self._save_all_unlocked(list(local_map.values()))

        pushed = 0
        if to_push:
            push_headers = dict(headers)
            push_headers["Prefer"] = "resolution=merge-duplicates,return=minimal"
            push_req = urllib.request.Request(
                f"{base}/rest/v1/{table}?on_conflict=id",
                data=json.dumps(to_push, ensure_ascii=False).encode("utf-8"),
                headers=push_headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(push_req, timeout=timeout) as resp:
                    if 200 <= resp.status < 300:
                        pushed = len(to_push)
            except (urllib.error.URLError, TimeoutError) as exc:
                return False, f"拉取了 {pulled} 条，但上传本地 {len(to_push)} 条失败：{exc}"

        return True, f"云端灵感同步完成：拉取 {pulled} 条 / 上传 {pushed} 条"
