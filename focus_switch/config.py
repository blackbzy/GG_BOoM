"""配置与最小行动任务库加载器。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class PetConfig:
    enabled: bool = True
    name: str = "小橘守护猫"
    hiss_probability_threshold: float = 0.68
    suspicious_probability_threshold: float = 0.48
    min_trend_minutes_before_hiss: float = 4.0
    hiss_cooldown_minutes: float = 6.0
    hiss_sound_file: str = "pet_assets/hiss.wav"
    sprites_dir: str = "pet_assets/sprites"
    training_log_file: str = "data/training_feedback.jsonl"
    model_weights_file: str = "data/model_weights.json"
    behavior_events_file: str = "data/behavior_events.jsonl"
    snapshot_log_interval_seconds: int = 30
    compact_event_log: bool = True
    record_on_change_only: bool = True
    max_title_length: int = 40
    include_second_app: bool = True
    snapshot_max_flush_seconds: int = 1800


@dataclass
class MobileTelemetryConfig:
    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 8765
    auth_token: str = "focus-cat-2026"
    stale_seconds: int = 120
    entertainment_apps: list[str] = field(default_factory=list)
    learning_apps: list[str] = field(default_factory=list)


@dataclass
class DetectionConfig:
    enabled: bool = True
    poll_interval_seconds: int = 10
    lightweight_mode: bool = True
    max_visible_windows: int = 2
    addiction_trigger_minutes: float = 20.0
    late_night_start_hour: int = 23
    late_night_end_hour: int = 5
    late_night_trigger_minutes: float = 12.0
    grace_warning_seconds: int = 25
    study_exemption_minutes: int = 40
    passive_viewing_idle_seconds: int = 75
    whitelist_processes: list[str] = field(default_factory=list)
    blacklist_processes: list[str] = field(default_factory=list)
    graylist_processes: list[str] = field(default_factory=list)
    blacklist_title_keywords: list[str] = field(default_factory=list)
    whitelist_title_keywords: list[str] = field(default_factory=list)


@dataclass
class AIConfig:
    enabled: bool = True
    base_url: str = "https://api.deepseek.com/v1"
    api_key_env: str = "FOCUS_AI_API_KEY"
    api_key: str = ""
    model: str = "deepseek-chat"
    timeout_seconds: int = 12
    cache_minutes: int = 30
    min_dwell_seconds_before_ai: int = 45

    def resolve_api_key(self) -> str:
        if self.api_key and self.api_key.strip():
            return self.api_key.strip()
        if self.api_key_env:
            return os.environ.get(self.api_key_env, "").strip()
        return ""


@dataclass
class MusicConfig:
    enabled: bool = True
    folder: str = "music"
    volume: int = 65
    keep_playing_in_offline_mode: bool = True


@dataclass
class NextStepTextConfig:
    output_file: str = "next_step.txt"
    open_in_background: bool = True
    editor: str = "notepad.exe"


@dataclass
class AndroidSyncConfig:
    enabled: bool = False
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    send_on_break_start: bool = True
    send_on_micro_action_selected: bool = True


@dataclass
class AppConfig:
    base_dir: Path
    run_mode: str = "pet_train"  # "pet_train" (精简桌宠提示+训练) | "strict_auto" (自动守护)
    device_id: str = "pc-windows"
    hotkey: str = "ctrl+alt+r"
    break_duration_minutes: float = 5.0
    cooldown_guard_minutes: float = 25.0
    overlay_mode: str = "wallpaper_engine"  # "wallpaper_engine" or "image"
    wallpaper_alpha: float = 0.82
    wallpaper_folder: str = "wallpapers"
    emergency_unlock_phrase: str = "unlocknow"
    kill_processes: list[str] = field(default_factory=list)
    close_browser_on_trigger: bool = False
    browser_processes: list[str] = field(default_factory=list)
    plugins_dir: str = "plugins"
    vault_dir: str = "vault"
    cloud_sync_url: str = ""
    cloud_sync_secret_env: str = "FOCUS_CLOUD_API_SECRET"
    enabled_plugins: list[str] = field(
        default_factory=lambda: ["review_planner", "cloud_sync", "environment_break", "ai_semantic"]
    )
    plugin_configs: dict[str, dict[str, Any]] = field(default_factory=dict)
    pet: PetConfig = field(default_factory=PetConfig)
    mobile_telemetry: MobileTelemetryConfig = field(default_factory=MobileTelemetryConfig)
    detection: DetectionConfig = field(default_factory=DetectionConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    music: MusicConfig = field(default_factory=MusicConfig)
    next_step_text: NextStepTextConfig = field(default_factory=NextStepTextConfig)
    android_sync: AndroidSyncConfig = field(default_factory=AndroidSyncConfig)

    def resolve_path(self, rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        if p.is_absolute():
            return p
        return (self.base_dir / p).resolve()


@dataclass
class MicroAction:
    id: str
    title: str
    category: str
    mode: str  # "offline" | "online" | "sleep"
    duration_minutes: int
    first_step: str
    after_tip: str
    android_mode: str = "focus_offline"
    auto_screen_off_seconds: int = 0


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_config(config_path: str | Path) -> AppConfig:
    path = Path(config_path).resolve()
    raw = _load_json(path)
    base_dir = path.parent

    pet_raw = raw.get("pet", {})
    pet = PetConfig(
        enabled=bool(pet_raw.get("enabled", True)),
        name=str(pet_raw.get("name", "小橘守护猫")),
        hiss_probability_threshold=float(pet_raw.get("hiss_probability_threshold", 0.68)),
        suspicious_probability_threshold=float(pet_raw.get("suspicious_probability_threshold", 0.48)),
        min_trend_minutes_before_hiss=float(pet_raw.get("min_trend_minutes_before_hiss", 4.0)),
        hiss_cooldown_minutes=float(pet_raw.get("hiss_cooldown_minutes", 6.0)),
        hiss_sound_file=str(pet_raw.get("hiss_sound_file", "pet_assets/hiss.wav")),
        sprites_dir=str(pet_raw.get("sprites_dir", "pet_assets/sprites")),
        training_log_file=str(pet_raw.get("training_log_file", "data/training_feedback.jsonl")),
        model_weights_file=str(pet_raw.get("model_weights_file", "data/model_weights.json")),
        behavior_events_file=str(pet_raw.get("behavior_events_file", "data/behavior_events.jsonl")),
        snapshot_log_interval_seconds=int(pet_raw.get("snapshot_log_interval_seconds", 30)),
        compact_event_log=bool(pet_raw.get("compact_event_log", True)),
        record_on_change_only=bool(pet_raw.get("record_on_change_only", True)),
        max_title_length=max(10, int(pet_raw.get("max_title_length", 40))),
        include_second_app=bool(pet_raw.get("include_second_app", True)),
        snapshot_max_flush_seconds=max(60, int(pet_raw.get("snapshot_max_flush_seconds", 1800))),
    )

    mob_raw = raw.get("mobile_telemetry", {})
    mobile_telemetry = MobileTelemetryConfig(
        enabled=bool(mob_raw.get("enabled", True)),
        host=str(mob_raw.get("host", "0.0.0.0")),
        port=int(mob_raw.get("port", 8765)),
        auth_token=str(mob_raw.get("auth_token", "focus-cat-2026")),
        stale_seconds=int(mob_raw.get("stale_seconds", 120)),
        entertainment_apps=[a.lower() for a in mob_raw.get("entertainment_apps", [])],
        learning_apps=[a.lower() for a in mob_raw.get("learning_apps", [])],
    )

    det_raw = raw.get("detection", {})
    detection = DetectionConfig(
        enabled=bool(det_raw.get("enabled", True)),
        poll_interval_seconds=int(det_raw.get("poll_interval_seconds", 10)),
        lightweight_mode=bool(det_raw.get("lightweight_mode", True)),
        max_visible_windows=max(1, int(det_raw.get("max_visible_windows", 2))),
        addiction_trigger_minutes=float(det_raw.get("addiction_trigger_minutes", 20.0)),
        late_night_start_hour=int(det_raw.get("late_night_start_hour", 23)),
        late_night_end_hour=int(det_raw.get("late_night_end_hour", 5)),
        late_night_trigger_minutes=float(det_raw.get("late_night_trigger_minutes", 12.0)),
        grace_warning_seconds=int(det_raw.get("grace_warning_seconds", 25)),
        study_exemption_minutes=int(det_raw.get("study_exemption_minutes", 40)),
        passive_viewing_idle_seconds=int(det_raw.get("passive_viewing_idle_seconds", 75)),
        whitelist_processes=[p.lower() for p in det_raw.get("whitelist_processes", [])],
        blacklist_processes=[p.lower() for p in det_raw.get("blacklist_processes", [])],
        graylist_processes=[p.lower() for p in det_raw.get("graylist_processes", [])],
        blacklist_title_keywords=[k.lower() for k in det_raw.get("blacklist_title_keywords", [])],
        whitelist_title_keywords=[k.lower() for k in det_raw.get("whitelist_title_keywords", [])],
    )

    ai_raw = raw.get("ai", {})
    ai = AIConfig(
        enabled=bool(ai_raw.get("enabled", True)),
        base_url=str(ai_raw.get("base_url", "https://api.deepseek.com/v1")).rstrip("/"),
        api_key_env=str(ai_raw.get("api_key_env", "FOCUS_AI_API_KEY")),
        api_key=str(ai_raw.get("api_key", "")),
        model=str(ai_raw.get("model", "deepseek-chat")),
        timeout_seconds=int(ai_raw.get("timeout_seconds", 12)),
        cache_minutes=int(ai_raw.get("cache_minutes", 30)),
        min_dwell_seconds_before_ai=int(ai_raw.get("min_dwell_seconds_before_ai", 45)),
    )

    music_raw = raw.get("music", {})
    music = MusicConfig(
        enabled=bool(music_raw.get("enabled", True)),
        folder=str(music_raw.get("folder", "music")),
        volume=max(0, min(100, int(music_raw.get("volume", 65)))),
        keep_playing_in_offline_mode=bool(music_raw.get("keep_playing_in_offline_mode", True)),
    )

    txt_raw = raw.get("next_step_text", {})
    next_step_text = NextStepTextConfig(
        output_file=str(txt_raw.get("output_file", "next_step.txt")),
        open_in_background=bool(txt_raw.get("open_in_background", True)),
        editor=str(txt_raw.get("editor", "notepad.exe")),
    )

    android_raw = raw.get("android_sync", {})
    android_sync = AndroidSyncConfig(
        enabled=bool(android_raw.get("enabled", False)),
        ntfy_server=str(android_raw.get("ntfy_server", "https://ntfy.sh")).rstrip("/"),
        ntfy_topic=str(android_raw.get("ntfy_topic", "")).strip(),
        send_on_break_start=bool(android_raw.get("send_on_break_start", True)),
        send_on_micro_action_selected=bool(android_raw.get("send_on_micro_action_selected", True)),
    )

    plugins_raw = raw.get("plugins", {})
    enabled_plugins = list(
        plugins_raw.get(
            "enabled",
            ["daily_planner", "idea_inbox", "review_planner", "cloud_sync", "environment_break", "ai_semantic"],
        )
    )
    plugin_configs = dict(plugins_raw.get("configs", {}))

    return AppConfig(
        base_dir=base_dir,
        run_mode=str(raw.get("run_mode", "pet_train")).strip(),
        device_id=str(raw.get("device_id", "pc-windows")).strip(),
        hotkey=str(raw.get("hotkey", "ctrl+alt+r")).lower().strip(),
        break_duration_minutes=float(raw.get("break_duration_minutes", 5.0)),
        cooldown_guard_minutes=float(raw.get("cooldown_guard_minutes", 25.0)),
        overlay_mode=str(raw.get("overlay_mode", "wallpaper_engine")).strip(),
        wallpaper_alpha=max(0.25, min(1.0, float(raw.get("wallpaper_alpha", 0.82)))),
        wallpaper_folder=str(raw.get("wallpaper_folder", "wallpapers")),
        emergency_unlock_phrase=str(raw.get("emergency_unlock_phrase", "unlocknow")).lower().strip(),
        kill_processes=list(raw.get("kill_processes", [])),
        close_browser_on_trigger=bool(raw.get("close_browser_on_trigger", False)),
        browser_processes=list(raw.get("browser_processes", [])),
        plugins_dir=str(plugins_raw.get("dir", "plugins")),
        vault_dir=str(raw.get("vault_dir", "vault")),
        cloud_sync_url=str(raw.get("cloud_sync_url", "")).strip(),
        cloud_sync_secret_env=str(raw.get("cloud_sync_secret_env", "FOCUS_CLOUD_API_SECRET")).strip(),
        enabled_plugins=enabled_plugins,
        plugin_configs=plugin_configs,
        pet=pet,
        mobile_telemetry=mobile_telemetry,
        detection=detection,
        ai=ai,
        music=music,
        next_step_text=next_step_text,
        android_sync=android_sync,
    )


def load_tasks(tasks_path: str | Path) -> tuple[list[MicroAction], list[MicroAction]]:
    path = Path(tasks_path).resolve()
    raw = _load_json(path)

    def _parse(items: list[dict[str, Any]]) -> list[MicroAction]:
        result: list[MicroAction] = []
        for item in items:
            result.append(
                MicroAction(
                    id=str(item["id"]),
                    title=str(item["title"]),
                    category=str(item.get("category", "offline_creative")),
                    mode=str(item.get("mode", "offline")),
                    duration_minutes=int(item.get("duration_minutes", 25)),
                    first_step=str(item["first_step"]),
                    after_tip=str(item.get("after_tip", "")),
                    android_mode=str(item.get("android_mode", "focus_offline")),
                    auto_screen_off_seconds=int(item.get("auto_screen_off_seconds", 0)),
                )
            )
        return result

    return _parse(raw.get("custom_queue", [])), _parse(raw.get("presets", []))
