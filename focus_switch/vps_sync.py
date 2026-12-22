"""PC 端与自托管 VPS (Focus Cloud) 双向同步客户端（HMAC-SHA256 时间戳验签）。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from cloud_server.auth import build_signed_headers
from .notes_store import IdeaNote, NotesRepository
from .vault_store import MarkdownVault


def _load_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json_file(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def sync_with_vps(
    vps_url: str,
    api_secret: str,
    notes_repo: NotesRepository,
    todos_path: Path | None = None,
    plans_path: Path | None = None,
    timeout: int = 12,
) -> tuple[bool, str]:
    """将本地灵感、ToDo 与项目计划通过 HMAC-SHA256 验签接口与自有 VPS 双向合并。"""
    base = vps_url.strip().rstrip("/")
    secret = api_secret.strip()
    if not base or not secret:
        return False, "未配置 VPS 地址 (vps_url) 或验签密钥 (FOCUS_CLOUD_API_SECRET)"

    local_notes = [asdict(n) for n in notes_repo.list_notes(include_deleted=True)]
    local_todos = _load_json_file(todos_path, []) if todos_path else []
    if not isinstance(local_todos, list):
        local_todos = []

    local_plans: dict[str, Any] | None = None
    if plans_path and plans_path.exists():
        raw_plans = _load_json_file(plans_path, None)
        if isinstance(raw_plans, dict):
            local_plans = dict(raw_plans)
            if not local_plans.get("updated_at"):
                mtime = datetime.fromtimestamp(plans_path.stat().st_mtime).isoformat(timespec="seconds")
                local_plans["updated_at"] = mtime

    req_payload: dict[str, Any] = {
        "notes": local_notes,
        "todos": local_todos,
    }
    if local_plans is not None:
        req_payload["plans"] = local_plans

    body = json.dumps(req_payload, ensure_ascii=False).encode("utf-8")
    api_path = "/api/sync"
    headers = build_signed_headers("POST", api_path, body, secret)

    req = urllib.request.Request(f"{base}{api_path}", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            res = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:120]
        return False, f"VPS 同步被拒绝 (HTTP {exc.code}): {detail}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return False, f"连接 VPS 失败：{exc}"

    if not res.get("ok"):
        return False, f"VPS 同步异常：{res.get('error', 'unknown')}"

    # 合并服务端返回的最新笔记到本地 notes_repo
    remote_notes = res.get("notes", [])
    pulled_notes = 0
    if isinstance(remote_notes, list):
        with notes_repo._lock:  # noqa: SLF001
            cur_list = notes_repo._load_all_unlocked()  # noqa: SLF001
            cur_map: dict[str, IdeaNote] = {n.id: n for n in cur_list}
            for rn in remote_notes:
                rid = str(rn.get("id", "")).strip()
                if not rid:
                    continue
                r_upd = str(rn.get("updated_at", ""))
                loc = cur_map.get(rid)
                if loc is None or r_upd > (loc.updated_at or ""):
                    cur_map[rid] = IdeaNote(
                        id=rid,
                        title=str(rn.get("title", "未命名灵感")),
                        content=str(rn.get("content", "")),
                        project_id=str(rn.get("project_id", "")),
                        tags=list(rn.get("tags", ["inbox"])),
                        source=str(rn.get("source", "web")),
                        created_at=str(rn.get("created_at", r_upd)),
                        updated_at=r_upd,
                        deleted=bool(rn.get("deleted", False)),
                        obsidian_file=loc.obsidian_file if loc else "",
                    )
                    pulled_notes += 1
            notes_repo._save_all_unlocked(list(cur_map.values()))  # noqa: SLF001

    # 合并服务端最新 ToDo 到本地 data/todos.json
    remote_todos = res.get("todos", [])
    if todos_path and isinstance(remote_todos, list):
        _save_json_file(todos_path, remote_todos)

    # 合并服务端最新项目计划到 plans.json（仅在服务端有项目数据时覆盖）
    remote_plans = res.get("plans")
    if plans_path and isinstance(remote_plans, dict) and remote_plans.get("projects"):
        _save_json_file(plans_path, remote_plans)

    acc_n = int(res.get("accepted_notes", 0))
    acc_t = int(res.get("accepted_todos", 0))
    active_t = sum(1 for t in remote_todos if not t.get("deleted")) if isinstance(remote_todos, list) else 0
    return True, f"VPS 同步完成：上传 {acc_n} 笔记/{acc_t} 待办，拉取 {pulled_notes} 笔记（共 {active_t} 条待办）"


def sync_vault_with_vps(
    vps_url: str,
    api_secret: str,
    vault: MarkdownVault,
    timeout: int = 12,
) -> tuple[bool, str]:
    """将本地 Obsidian 风格 Markdown 文件库 (vault/) 通过 HMAC-SHA256 验签与自有 VPS 双向合并。"""
    base = vps_url.strip().rstrip("/")
    secret = api_secret.strip()
    if not base or not secret:
        return False, "未配置云端同步地址 (cloud_sync_url) 或密钥 (FOCUS_CLOUD_API_SECRET)"

    files_payload = vault.export_sync_payload()
    body = json.dumps({"files": files_payload}, ensure_ascii=False).encode("utf-8")
    api_path = "/api/vault/sync"
    headers = build_signed_headers("POST", api_path, body, secret)

    req = urllib.request.Request(f"{base}{api_path}", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            res = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:120]
        return False, f"云端验签失败 (HTTP {exc.code}): {detail}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return False, f"连接云端失败：{exc}"

    if not res.get("ok"):
        return False, f"同步异常：{res.get('error', 'unknown')}"

    remote_files = res.get("files", [])
    pulled = vault.apply_remote_files(remote_files) if isinstance(remote_files, list) else 0
    accepted = int(res.get("accepted", 0))
    return True, f"Vault 双向同步完成：上传 {accepted} 个文件，更新本地 {pulled} 个文件"
