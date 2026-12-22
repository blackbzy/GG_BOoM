"""开源插件：云端数据同步与离线分析导出（Cloud Sync & Analytics）。

特性：
- 离线优先（Offline-First）：以本地 data/behavior_events.jsonl 为准，通过行游标增量批量同步，断网不丢数据。
- 支持两种开源友好的云端后端：
  1. Supabase (免费开源 Postgres + SQL 面板)：直连 PostgREST，支持 event_id 幂等去重。
  2. Generic Webhook (自建 FastAPI / Cloudflare Workers / n8n)：标准 JSON 批量推送。
- 附带一键导出 CSV（适配 Excel / Pandas / DuckDB 本地深度分析）。
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from focus_switch.event_store import BehaviorEventStore
from focus_switch.plugin_sdk import FocusPlugin, PluginContext, PluginMenuItem


class CloudSyncPlugin(FocusPlugin):
    plugin_id = "cloud_sync"
    name = "云端同步与数据分析导出"
    version = "1.0.0"
    description = "将行为时间线与训练反馈增量同步到云端 Postgres/Webhook，并支持导出 CSV 分析。"

    def __init__(self) -> None:
        super().__init__()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sync_lock = threading.Lock()
        self._store: BehaviorEventStore | None = None
        self._cursor_path: Path | None = None
        self.last_sync_status: str = "尚未同步"

    def on_load(self, ctx: PluginContext) -> None:
        super().on_load(ctx)
        events_path = ctx.config.resolve_path(ctx.config.pet.behavior_events_file)
        self._store = BehaviorEventStore(events_path, device_id=ctx.config.device_id)
        self._cursor_path = ctx.data_dir / "cloud_sync_cursor.json"

        cfg = ctx.plugin_config
        if bool(cfg.get("enabled", False)):
            interval = max(15, int(cfg.get("sync_interval_seconds", 60)))
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._background_loop,
                args=(interval,),
                daemon=True,
                name="CloudSyncPlugin",
            )
            self._thread.start()
            ctx.log(f"[cloud_sync] 后台云端同步已启动（后端：{cfg.get('backend', 'supabase')}，周期 {interval}s）")
        else:
            ctx.log("[cloud_sync] 已加载（云端推送默认关闭，可随时右键导出 CSV 或在 config.json 启用云端同步）")

    def on_unload(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _read_cursor(self) -> int:
        if not self._cursor_path or not self._cursor_path.exists():
            return 0
        try:
            raw = json.loads(self._cursor_path.read_text(encoding="utf-8"))
            return int(raw.get("line_offset", 0))
        except Exception:
            return 0

    def _write_cursor(self, offset: int) -> None:
        if not self._cursor_path:
            return
        self._cursor_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "line_offset": offset,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._cursor_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _background_loop(self, interval: int) -> None:
        while not self._stop_event.is_set():
            self._stop_event.wait(interval)
            if self._stop_event.is_set():
                break
            self.sync_now(silent=True)

    @staticmethod
    def _to_cloud_row(ev: dict[str, Any]) -> dict[str, Any]:
        ts = str(ev.get("ts", ""))
        event_date = str(ev.get("date") or ts[:10])
        if "hour" in ev and ev["hour"] is not None:
            hour = int(ev["hour"])
        else:
            hour = int(ts[11:13]) if len(ts) >= 13 and ts[11:13].isdigit() else 0
        proc = str(ev.get("app") or ev.get("conscious_process") or "")
        title = str(ev.get("title") or ev.get("conscious_title") or "")[:180]
        event_type = str(ev.get("event_type", "snapshot"))
        event_id = str(ev.get("event_id", ""))
        if not event_id:
            event_id = hashlib.sha1(f"{ts}|{event_type}|{proc}|{title}".encode("utf-8")).hexdigest()[:32]
        sec_app = str(ev.get("second_app", ""))
        dur = ev.get("duration_s")
        summary = str(ev.get("context_summary", ""))
        if not summary:
            parts = [f"app={proc}" if proc else ""]
            if sec_app:
                parts.append(f"second={sec_app}")
            if dur:
                parts.append(f"dur={dur}s")
            summary = " | ".join(p for p in parts if p)
        return {
            "event_id": event_id,
            "ts": ts,
            "event_date": event_date,
            "hour": hour,
            "device_id": str(ev.get("device_id", "pc-windows")),
            "event_type": event_type,
            "conscious_process": proc,
            "conscious_title": title,
            "mobile_app": str(ev.get("mobile_app", "")),
            "mobile_category": str(ev.get("mobile_category", "offline")),
            "probability": float(ev.get("probability", 0.0)),
            "mood": str(ev.get("mood", "calm")),
            "feedback": str(ev.get("feedback", "")),
            "context_summary": summary[:300],
            "reasons": ev.get("reasons", []),
            "features": ev.get("features", {}),
        }

    def _push_batch(self, batch: list[dict[str, Any]]) -> tuple[bool, str]:
        assert self.ctx is not None
        cfg = self.ctx.plugin_config
        backend = str(cfg.get("backend", "supabase")).lower().strip()
        rows = [self._to_cloud_row(e) for e in batch]

        if backend == "supabase":
            base_url = str(cfg.get("supabase_url", "")).rstrip("/")
            key_env = str(cfg.get("supabase_key_env", "FOCUS_SUPABASE_KEY"))
            api_key = str(cfg.get("supabase_key", "")).strip() or os.environ.get(key_env, "").strip()
            table = str(cfg.get("supabase_table", "focus_behavior_events")).strip()
            if not base_url or not api_key:
                return False, f"未配置 supabase_url 或环境变量 {key_env}"

            url = f"{base_url}/rest/v1/{table}?on_conflict=event_id"
            headers = {
                "Content-Type": "application/json; charset=utf-8",
                "apikey": api_key,
                "Authorization": f"Bearer {api_key}",
                "Prefer": "resolution=ignore-duplicates,return=minimal",
            }
            body = json.dumps(rows, ensure_ascii=False).encode("utf-8")
        elif backend == "webhook":
            url = str(cfg.get("webhook_url", "")).strip()
            tok_env = str(cfg.get("webhook_token_env", "FOCUS_WEBHOOK_TOKEN"))
            tok = str(cfg.get("webhook_token", "")).strip() or os.environ.get(tok_env, "").strip()
            if not url:
                return False, "未配置 webhook_url"
            headers = {"Content-Type": "application/json; charset=utf-8"}
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
            body = json.dumps({"events": rows}, ensure_ascii=False).encode("utf-8")
        else:
            return False, f"不支持的云端后端: {backend}"

        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                if 200 <= resp.status < 300:
                    return True, f"成功同步 {len(rows)} 条记录"
                return False, f"HTTP 状态码 {resp.status}"
        except (urllib.error.URLError, TimeoutError) as exc:
            return False, f"网络错误: {exc}"

    def sync_now(self, silent: bool = False) -> tuple[bool, str]:
        """增量同步尚未上传的行为时间线事件到云端。"""
        if not self.ctx or not self._store:
            return False, "插件未初始化"

        with self._sync_lock:
            offset = self._read_cursor()
            pending, _total = self._store.read_from_offset(offset)
            if not pending:
                msg = "本地行为数据已是最新，无需同步"
                self.last_sync_status = msg
                if not silent:
                    self.ctx.show_toast(f"☁️ {msg}")
                return True, msg

            batch_size = max(10, int(self.ctx.plugin_config.get("batch_size", 50)))
            uploaded = 0
            cur_offset = offset
            while uploaded < len(pending):
                chunk = pending[uploaded : uploaded + batch_size]
                ok, detail = self._push_batch(chunk)
                if not ok:
                    self.last_sync_status = f"同步中断({uploaded}/{len(pending)}): {detail}"
                    if not silent:
                        self.ctx.show_toast(f"☁️ 同步失败：{detail}")
                    return False, detail
                uploaded += len(chunk)
                cur_offset += len(chunk)
                self._write_cursor(cur_offset)

            msg = f"已增量同步 {uploaded} 条行为记录到云端"
            self.last_sync_status = msg
            self.ctx.log(f"[cloud_sync] {msg}")
            if not silent:
                self.ctx.show_toast(f"☁️ {msg}")
            return True, msg

    def export_csv(self) -> Path | None:
        """导出结构化 CSV，便于直接拖进 Excel / Jupyter / DuckDB 做个人行为分析。"""
        if not self.ctx or not self._store:
            return None
        rows = self._store.read_all()
        out_dir = self.ctx.config.resolve_path(
            str(self.ctx.plugin_config.get("export_csv_dir", "reports/exports"))
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"behavior_export_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"

        fieldnames = [
            "event_id",
            "ts",
            "event_date",
            "hour",
            "device_id",
            "event_type",
            "conscious_process",
            "conscious_title",
            "mobile_app",
            "mobile_category",
            "probability",
            "mood",
            "feedback",
            "context_summary",
        ]
        with out_file.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for ev in rows:
                cloud_row = self._to_cloud_row(ev)
                writer.writerow({k: cloud_row[k] for k in fieldnames})

        self.ctx.show_toast(f"📤 已导出 {len(rows)} 条记录到 {out_file.name}")
        return out_file

    def get_menu_items(self) -> list[PluginMenuItem]:
        return [
            PluginMenuItem(
                label="☁️ 立即同步行为数据到云端",
                callback=lambda: threading.Thread(target=self.sync_now, kwargs={"silent": False}, daemon=True).start(),
            ),
            PluginMenuItem(
                label="📤 导出行为分析数据 (CSV)",
                callback=lambda: self.export_csv(),
            ),
        ]
