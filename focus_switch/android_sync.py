"""PC → Android 联动推送模块（基于免费开源的 ntfy + MacroDroid）。

使用 ntfy JSON API 发送 UTF-8 中文通知，并在正文首行附带结构化指令前缀：
  [FOCUS:BREAK:5]    -> 电脑进入强制休息，手机同步静默 5 分钟
  [FOCUS:OFFLINE:25] -> 用户切去离电脑行动（画画/阅读），手机自动开勿扰+屏蔽刷屏 App
  [FOCUS:STUDY:25]   -> 回电脑学习，手机保持专注免打扰
  [FOCUS:SLEEP:15]   -> 今晚收工，手机切入睡眠勿扰模式
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import AndroidSyncConfig, MicroAction


@dataclass
class SyncPayload:
    topic: str
    title: str
    message: str
    tags: list[str]
    priority: int = 4


class AndroidSyncClient:
    def __init__(self, cfg: AndroidSyncConfig) -> None:
        self.cfg = cfg

    def is_ready(self) -> bool:
        return (
            self.cfg.enabled
            and bool(self.cfg.ntfy_topic)
            and self.cfg.ntfy_topic != "replace-with-your-private-topic"
        )

    def build_break_payload(self, break_minutes: float, reason: str) -> SyncPayload:
        mins = max(1, int(round(break_minutes)))
        msg = (
            f"[FOCUS:BREAK:{mins}]\n"
            f"电脑已强制切入休息模式（{mins} 分钟）。\n"
            f"触发原因：{reason}\n"
            f"请把手机放一边，起身喝口水、活动肩颈。"
        )
        return SyncPayload(
            topic=self.cfg.ntfy_topic,
            title="🌿 电脑已切换休息环境",
            message=msg,
            tags=["leaves", "hourglass"],
            priority=4,
        )

    def build_action_payload(self, action: MicroAction) -> SyncPayload:
        tag_code = {
            "focus_offline": "OFFLINE",
            "focus_study": "STUDY",
            "sleep_dnd": "SLEEP",
        }.get(action.android_mode, "OFFLINE")

        msg = (
            f"[FOCUS:{tag_code}:{action.duration_minutes}]\n"
            f"最小行动（只开个头）：{action.first_step}\n"
            f"提示：{action.after_tip}"
        )
        emoji_tags = {
            "OFFLINE": ["art", "book"],
            "STUDY": ["laptop", "dart"],
            "SLEEP": ["crescent_moon", "zzz"],
        }.get(tag_code, ["sparkles"])

        return SyncPayload(
            topic=self.cfg.ntfy_topic,
            title=f"下一步：{action.title}",
            message=msg,
            tags=emoji_tags,
            priority=4,
        )

    def send(self, payload: SyncPayload, timeout: int = 8) -> tuple[bool, str]:
        if not self.is_ready():
            return False, "Android 联动未开启（可在 config.json 中填入 ntfy_topic 启用）"

        body = {
            "topic": payload.topic,
            "title": payload.title,
            "message": payload.message,
            "tags": payload.tags,
            "priority": payload.priority,
        }
        req = urllib.request.Request(
            self.cfg.ntfy_server,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return True, "已同步推送至 Android 手机（专注勿扰已触发）"
                return False, f"Android 推送返回状态码 {resp.status}"
        except (urllib.error.URLError, TimeoutError) as exc:
            return False, f"Android 推送失败（网络异常：{exc}）"

    def notify_break_start(self, break_minutes: float, reason: str) -> tuple[bool, str]:
        if not self.cfg.send_on_break_start:
            return False, ""
        return self.send(self.build_break_payload(break_minutes, reason))

    def notify_action_selected(self, action: MicroAction) -> tuple[bool, str]:
        if not self.cfg.send_on_micro_action_selected:
            return False, ""
        return self.send(self.build_action_payload(action))
