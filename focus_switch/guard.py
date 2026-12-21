"""冷却期进程守护模块：防止脱离环境 10 秒后又手贱点开游戏/启动器。"""

from __future__ import annotations

import threading
import time
from typing import Callable

from . import win_bridge


class CooldownGuard:
    """在指定冷却时长内持续拦截黑名单进程重新启动。"""

    def __init__(
        self,
        blocked_processes: list[str],
        poll_seconds: float = 2.0,
        killer: Callable[[list[str]], list[str]] | None = None,
    ) -> None:
        self.blocked_processes = list(blocked_processes)
        self.poll_seconds = poll_seconds
        self._killer = killer or win_bridge.kill_processes
        self._lock = threading.Lock()
        self._until_ts: float = 0.0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.total_blocked_restarts: int = 0

    def activate(self, duration_minutes: float) -> None:
        """开启或延长冷却守护时长。"""
        with self._lock:
            target = time.time() + max(0.0, duration_minutes) * 60.0
            if target > self._until_ts:
                self._until_ts = target
            if self._thread is None or not self._thread.is_alive():
                self._stop_event.clear()
                self._thread = threading.Thread(
                    target=self._loop, daemon=True, name="CooldownGuard"
                )
                self._thread.start()

    def remaining_seconds(self) -> int:
        with self._lock:
            return max(0, int(self._until_ts - time.time()))

    def is_active(self) -> bool:
        return self.remaining_seconds() > 0

    def deactivate(self) -> None:
        with self._lock:
            self._until_ts = 0.0

    def stop(self) -> None:
        self.deactivate()
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            if self.is_active():
                killed = self._killer(self.blocked_processes)
                if killed:
                    self.total_blocked_restarts += len(killed)
            self._stop_event.wait(self.poll_seconds)
