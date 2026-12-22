"""结构化行为时间线存储（本地离线优先 JSONL，供复盘规划插件与云端同步插件消费）。"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


class BehaviorEventStore:
    """追加写入标准化行为事件，支持按时间筛选（复盘）和游标增量读取（云端同步）。"""

    def __init__(self, events_path: Path, device_id: str = "pc-windows") -> None:
        self.events_path = events_path
        self.device_id = device_id
        self._lock = threading.Lock()

    def append(
        self,
        event_type: str,
        payload: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = (now or datetime.now()).isoformat(timespec="seconds")
        record: dict[str, Any] = {
            "event_id": uuid.uuid4().hex,
            "ts": ts,
            "date": ts[:10],
            "hour": int(ts[11:13]),
            "device_id": self.device_id,
            "event_type": event_type,  # "snapshot" | "hiss" | "feedback" | "break_session"
            **payload,
        }
        with self._lock:
            self.events_path.parent.mkdir(parents=True, exist_ok=True)
            with self.events_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def append_compact(
        self,
        event_type: str,
        payload: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """写入精简行为事件（仅保留核心与所选字段，去掉冗余键以将日体积控制在几十 KB 内）。"""
        ts = (now or datetime.now()).isoformat(timespec="seconds")
        record: dict[str, Any] = {
            "ts": ts,
            "event_type": event_type,
        }
        for key, value in payload.items():
            if value is None or value == "" or value == [] or value == {}:
                continue
            record[key] = value
        with self._lock:
            self.events_path.parent.mkdir(parents=True, exist_ok=True)
            with self.events_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        return record

    def read_all(self) -> list[dict[str, Any]]:
        if not self.events_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        with self._lock:
            for line in self.events_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return rows

    def read_by_dates(self, date_prefix_set: set[str]) -> list[dict[str, Any]]:
        return [
            r
            for r in self.read_all()
            if (str(r.get("date") or str(r.get("ts", ""))[:10])) in date_prefix_set
        ]

    def read_from_offset(self, line_offset: int) -> tuple[list[dict[str, Any]], int]:
        """按行游标增量读取未同步事件，返回 (新事件列表, 最新总行数)。"""
        all_rows = self.read_all()
        if line_offset < 0 or line_offset > len(all_rows):
            line_offset = 0
        return all_rows[line_offset:], len(all_rows)
