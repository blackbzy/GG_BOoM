"""Windows 原生系统桥接层（零第三方依赖，纯 ctypes + 标准库实现）。

功能：
- 读取当前前台窗口进程名与标题（用于识别游戏/学习/浏览器标签页）
- 读取键鼠空闲时长（区分主动输入学习 vs 被动刷视频）
- 强杀指定娱乐进程 & 查询运行中进程
- 最小化所有窗口（露出 Wallpaper Engine 动态壁纸）
- 多显示器几何信息枚举
- 后台静默打开“下一步文本” / 前台拉起文本
- Windows 全局热键监听（RegisterHotKey，游戏内也可触发）
- 内置无弹窗音乐播放器（基于 winmm MCI，支持 MP3/WAV 循环与音量控制）
"""

from __future__ import annotations

import csv
import ctypes
import io
import os
import random
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

IS_WINDOWS = sys.platform == "win32"

# Windows 常量
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
CREATE_NO_WINDOW = 0x08000000
SW_SHOWMINNOACTIVE = 7
SW_SHOWNORMAL = 1
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_VK_MAP: dict[str, int] = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "pause": 0x13,
    "break": 0x13,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "delete": 0x2E,
}
for _i in range(1, 13):
    _VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)


@dataclass
class ActiveWindow:
    process_name: str
    title: str
    pid: int
    hwnd: int


@dataclass
class MonitorRect:
    left: int
    top: int
    width: int
    height: int


def parse_hotkey(hotkey_str: str) -> tuple[int, int]:
    """解析类似 'ctrl+alt+r' 的热键配置为 (modifiers, virtual_key)。"""
    parts = [p.strip().lower() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"无效热键配置: {hotkey_str!r}")

    modifiers = MOD_NOREPEAT
    vk = 0
    for part in parts:
        if part in ("ctrl", "control"):
            modifiers |= MOD_CONTROL
        elif part == "alt":
            modifiers |= MOD_ALT
        elif part == "shift":
            modifiers |= MOD_SHIFT
        elif part in ("win", "super", "meta"):
            modifiers |= MOD_WIN
        elif part in _VK_MAP:
            vk = _VK_MAP[part]
        else:
            raise ValueError(f"不支持的热键键名: {part!r}")

    if vk == 0:
        raise ValueError(f"热键缺少主键: {hotkey_str!r}")
    return modifiers, vk


_WIN32_INITIALIZED = False


def _ensure_win32_types() -> None:
    """为 64 位 Windows 显式声明 Win32 API 的指针/句柄签名，防止句柄截断。"""
    global _WIN32_INITIALIZED
    if _WIN32_INITIALIZED or not IS_WINDOWS:
        return
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    winmm = ctypes.windll.winmm

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND

    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int

    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL

    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND

    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND

    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short

    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL

    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t

    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL

    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL

    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE

    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    winmm.mciSendStringW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, wintypes.HANDLE]
    winmm.mciSendStringW.restype = wintypes.DWORD

    _WIN32_INITIALIZED = True


def _inspect_hwnd(hwnd: int) -> ActiveWindow:
    """根据窗口句柄提取进程名、标题与 PID。"""
    if not IS_WINDOWS or not hwnd:
        return ActiveWindow(process_name="", title="", pid=0, hwnd=0)

    _ensure_win32_types()
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    length = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(length + 1)
    if length > 0:
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
    title = title_buf.value

    pid = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

    process_name = ""
    if pid.value:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if handle:
            try:
                size = ctypes.c_ulong(1024)
                exe_buf = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, exe_buf, ctypes.byref(size)):
                    process_name = Path(exe_buf.value).name.lower()
            finally:
                kernel32.CloseHandle(handle)

    return ActiveWindow(process_name=process_name, title=title, pid=pid.value, hwnd=int(hwnd))


def get_active_window() -> ActiveWindow:
    """获取当前 Windows 前台窗口的进程名与标题。"""
    if not IS_WINDOWS:
        return ActiveWindow(process_name="", title="", pid=0, hwnd=0)
    _ensure_win32_types()
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    return _inspect_hwnd(int(hwnd)) if hwnd else ActiveWindow("", "", 0, 0)


def get_cursor_position_and_window() -> tuple[tuple[int, int], ActiveWindow]:
    """获取当前鼠标坐标及其下方的顶层软件窗口（用于判定“意识活动区”）。"""
    if not IS_WINDOWS:
        return (0, 0), ActiveWindow("", "", 0, 0)
    _ensure_win32_types()
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return (0, 0), ActiveWindow("", "", 0, 0)
    hwnd = user32.WindowFromPoint(pt)
    if hwnd:
        root_hwnd = user32.GetAncestor(hwnd, 2)  # GA_ROOT = 2
        if root_hwnd:
            hwnd = root_hwnd
    return (int(pt.x), int(pt.y)), (_inspect_hwnd(int(hwnd)) if hwnd else ActiveWindow("", "", 0, 0))


def is_mouse_button_pressed() -> bool:
    """检测鼠标左键或右键当前是否处于按下状态。"""
    if not IS_WINDOWS:
        return False
    _ensure_win32_types()
    user32 = ctypes.windll.user32
    return bool((user32.GetAsyncKeyState(0x01) & 0x8000) or (user32.GetAsyncKeyState(0x02) & 0x8000))


def list_visible_windows(
    exclude_titles: set[str] | None = None,
    max_windows: int = 0,
) -> list[ActiveWindow]:
    """枚举当前屏幕上未最小化的可见顶层窗口；传入 max_windows 时达到上限立即停止以降低开销。"""
    if not IS_WINDOWS:
        return []
    _ensure_win32_types()
    user32 = ctypes.windll.user32
    excluded = exclude_titles or set()
    ignored_shell_titles = {"Program Manager", "Windows Input Experience"}
    windows: list[ActiveWindow] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam) -> bool:
        if not hwnd:
            return True
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        info = _inspect_hwnd(int(hwnd))
        if (
            info.title
            and info.title not in excluded
            and info.title not in ignored_shell_titles
            and info.process_name
        ):
            windows.append(info)
            if max_windows > 0 and len(windows) >= max_windows:
                return False
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    except Exception:
        pass
    return windows


def play_sound_effect(sound_path: Path | None) -> None:
    """播放猫哈气/提示短音效（支持 .wav，无文件时使用系统轻提示音）。"""
    if not IS_WINDOWS:
        return
    try:
        import winsound

        if sound_path and sound_path.exists() and sound_path.suffix.lower() == ".wav":
            winsound.PlaySound(str(sound_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        else:
            winsound.Beep(680, 90)
            winsound.Beep(520, 110)
    except Exception:
        pass


@dataclass
class ConsciousZoneSnapshot:
    conscious_window: ActiveWindow
    foreground_window: ActiveWindow
    mouse_moves: int
    mouse_clicks: int
    is_actively_operating: bool


class ConsciousZoneTracker:
    """以最近 25 秒内主要鼠标操作所在的窗口作为用户的“意识活动区”。

    解决痛点：副屏挂着直播/视频或后台开着游戏，但鼠标一直在 VS Code/画画软件里操作，
    或者反过来——前台停在文档上，鼠标却一直在另一侧浏览器里滚轮/点击。
    """

    def __init__(self, window_seconds: float = 25.0, ignore_titles: set[str] | None = None) -> None:
        self.window_seconds = window_seconds
        self.ignore_titles = ignore_titles or {"Focus Switch · 桌宠", "小橘守护猫"}
        self._events: list[tuple[float, ActiveWindow, float, bool, bool]] = []
        self._last_pos: tuple[int, int] | None = None
        self._last_pressed: bool = False

    def record_sample(
        self,
        now: float,
        cursor_pos: tuple[int, int],
        cursor_win: ActiveWindow,
        fg_win: ActiveWindow,
        mouse_pressed: bool,
        idle_seconds: float,
    ) -> ConsciousZoneSnapshot:
        moved = self._last_pos is not None and (
            abs(cursor_pos[0] - self._last_pos[0]) + abs(cursor_pos[1] - self._last_pos[1]) >= 8
        )
        clicked = mouse_pressed and not self._last_pressed
        self._last_pos = cursor_pos
        self._last_pressed = mouse_pressed

        # 过滤掉桌宠自身窗口，避免摸桌宠干扰判断
        target_win = cursor_win if (cursor_win.process_name and cursor_win.title not in self.ignore_titles) else fg_win
        weight = 0.0
        if clicked:
            weight = 4.0
        elif moved:
            weight = 2.0
        elif idle_seconds < 3.0 and fg_win.process_name and fg_win.title not in self.ignore_titles:
            # 正在打字但鼠标未动 -> 意识活动区以前台输入窗口为准
            target_win = fg_win
            weight = 2.2
        elif target_win.process_name:
            weight = 0.4

        if target_win.process_name and weight > 0:
            self._events.append((now, target_win, weight, moved, clicked))

        cutoff = now - self.window_seconds
        self._events = [ev for ev in self._events if ev[0] >= cutoff]

        scores: dict[str, float] = {}
        latest_win: dict[str, ActiveWindow] = {}
        total_moves = 0
        total_clicks = 0
        for _ts, win, w, is_mv, is_ck in self._events:
            key = f"{win.process_name}::{win.title}"
            scores[key] = scores.get(key, 0.0) + w
            latest_win[key] = win
            if is_mv:
                total_moves += 1
            if is_ck:
                total_clicks += 1

        if scores:
            best_key = max(scores, key=lambda k: scores[k])
            conscious = latest_win[best_key]
        else:
            conscious = fg_win

        actively_operating = (total_moves >= 2) or (total_clicks >= 1) or (idle_seconds < 15.0)
        return ConsciousZoneSnapshot(
            conscious_window=conscious,
            foreground_window=fg_win,
            mouse_moves=total_moves,
            mouse_clicks=total_clicks,
            is_actively_operating=actively_operating,
        )

    def sample_live(self) -> ConsciousZoneSnapshot:
        """直接采集当前 Windows 实时状态并返回意识活动区快照。"""
        pos, cursor_win = get_cursor_position_and_window()
        fg_win = get_active_window()
        pressed = is_mouse_button_pressed()
        idle = get_idle_seconds()
        return self.record_sample(time.time(), pos, cursor_win, fg_win, pressed, idle)


def get_idle_seconds() -> float:
    """返回距离上次键盘/鼠标操作的秒数。"""
    if not IS_WINDOWS:
        return 0.0

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    tick = ctypes.windll.kernel32.GetTickCount()
    elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def list_running_processes() -> set[str]:
    """返回当前所有运行中进程的小写镜像名集合。"""
    if not IS_WINDOWS:
        return set()
    try:
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="ignore",
            creationflags=CREATE_NO_WINDOW,
            timeout=5,
        )
        names: set[str] = set()
        for row in csv.reader(io.StringIO(completed.stdout)):
            if row and row[0]:
                names.add(row[0].strip().lower())
        return names
    except Exception:
        return set()


def kill_processes(target_names: list[str]) -> list[str]:
    """仅终止当前正在运行的目标进程，返回实际被关闭的进程名列表。"""
    if not IS_WINDOWS or not target_names:
        return []

    running = list_running_processes()
    killed: list[str] = []
    seen: set[str] = set()

    for raw_name in target_names:
        norm = raw_name.strip().lower()
        if not norm or norm in seen or norm not in running:
            continue
        seen.add(norm)
        try:
            res = subprocess.run(
                ["taskkill", "/F", "/T", "/IM", raw_name.strip()],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                timeout=5,
            )
            if res.returncode == 0:
                killed.append(raw_name.strip())
        except Exception:
            continue
    return killed


def minimize_all_windows() -> None:
    """最小化桌面上的常规窗口，露出壁纸软件（如 Wallpaper Engine）。"""
    if not IS_WINDOWS:
        return
    try:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-Command",
                "(New-Object -ComObject Shell.Application).MinimizeAll()",
            ],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
            timeout=5,
        )
    except Exception:
        pass


def turn_off_monitor() -> None:
    """立即关闭显示器（适合离电脑画画/阅读或睡前收工模式）。"""
    if not IS_WINDOWS:
        return
    _ensure_win32_types()
    HWND_BROADCAST = 0xFFFF
    WM_SYSCOMMAND = 0x0112
    SC_MONITORPOWER = 0xF170
    ctypes.windll.user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


def get_monitors() -> list[MonitorRect]:
    """获取所有显示器的坐标与分辨率，用于多屏全覆盖遮罩。"""
    if not IS_WINDOWS:
        return [MonitorRect(0, 0, 1920, 1080)]

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    monitors: list[MonitorRect] = []
    MonitorEnumProc = ctypes.WINFUNCTYPE(
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(RECT),
        ctypes.c_double,
    )

    def _callback(_hmon, _hdc, lprect, _lparam) -> int:
        r = lprect.contents
        monitors.append(MonitorRect(r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    try:
        ctypes.windll.user32.EnumDisplayMonitors(None, None, MonitorEnumProc(_callback), 0)
    except Exception:
        pass

    if not monitors:
        w = ctypes.windll.user32.GetSystemMetrics(0)
        h = ctypes.windll.user32.GetSystemMetrics(1)
        monitors.append(MonitorRect(0, 0, w, h))
    return monitors


def open_file_in_background(file_path: Path, editor: str = "notepad.exe") -> None:
    """在后台最小化打开“下一步提示”文本，不抢占当前壁纸遮罩焦点。"""
    if not IS_WINDOWS:
        return
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = SW_SHOWMINNOACTIVE
        subprocess.Popen([editor, str(file_path)], startupinfo=si)
    except Exception:
        pass


def open_file_in_foreground(file_path: Path, editor: str = "notepad.exe") -> None:
    """在前台正常打开“下一步提示”文本（用于回电脑学习模式）。"""
    if not IS_WINDOWS:
        return
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = SW_SHOWNORMAL
        subprocess.Popen([editor, str(file_path)], startupinfo=si)
    except Exception:
        try:
            os.startfile(str(file_path))  # type: ignore[attr-defined]
        except Exception:
            pass


def play_gentle_chime() -> None:
    """倒计时结束时的轻柔提示音。"""
    if not IS_WINDOWS:
        return
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


class MusicPlayer:
    """基于 Windows MCI 的内置轻量音乐播放器（支持 mp3/wav，无外部播放器弹窗）。"""

    SUPPORTED_EXTS = {".mp3", ".wav", ".wma", ".m4a"}
    ALIAS = "focus_switch_bgm"

    def __init__(self, music_dir: Path, volume: int = 65) -> None:
        self.music_dir = music_dir
        self.volume = max(0, min(100, volume))
        self._tracks: list[Path] = []
        self._index: int = 0
        self._muted: bool = False
        self._playing: bool = False
        self._lock = threading.Lock()
        self.current_track_name: str = ""

    def _mci(self, cmd: str) -> int:
        if not IS_WINDOWS:
            return 0
        _ensure_win32_types()
        return int(ctypes.windll.winmm.mciSendStringW(cmd, None, 0, None))

    def scan_tracks(self) -> list[Path]:
        if not self.music_dir.exists():
            return []
        files = [
            p
            for p in self.music_dir.iterdir()
            if p.is_file() and p.suffix.lower() in self.SUPPORTED_EXTS
        ]
        random.shuffle(files)
        self._tracks = files
        self._index = 0
        return files

    def start(self) -> str:
        """开始播放放松音乐，返回当前曲目名（若目录为空则返回空字符串）。"""
        with self._lock:
            self.scan_tracks()
            if not self._tracks:
                self.current_track_name = ""
                return ""
            return self._play_current_locked()

    def _play_current_locked(self) -> str:
        self._stop_locked()
        if not self._tracks:
            return ""
        track = self._tracks[self._index % len(self._tracks)]
        self.current_track_name = track.stem
        if IS_WINDOWS:
            safe_path = str(track.resolve())
            self._mci(f'open "{safe_path}" type mpegvideo alias {self.ALIAS}')
            vol_val = 0 if self._muted else self.volume * 10
            self._mci(f"setaudio {self.ALIAS} volume to {vol_val}")
            self._mci(f"play {self.ALIAS} repeat")
        self._playing = True
        return self.current_track_name

    def next_track(self) -> str:
        with self._lock:
            if not self._tracks:
                return ""
            self._index = (self._index + 1) % len(self._tracks)
            return self._play_current_locked()

    def toggle_mute(self) -> bool:
        with self._lock:
            self._muted = not self._muted
            if self._playing and IS_WINDOWS:
                vol_val = 0 if self._muted else self.volume * 10
                self._mci(f"setaudio {self.ALIAS} volume to {vol_val}")
            return self._muted

    def _stop_locked(self) -> None:
        if IS_WINDOWS:
            self._mci(f"stop {self.ALIAS}")
            self._mci(f"close {self.ALIAS}")
        self._playing = False

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()
            self.current_track_name = ""


class GlobalHotkeyListener:
    """Windows 全局快捷键监听器（后台独立消息循环线程）。"""

    HOTKEY_ID = 0x517A

    def __init__(self, hotkey_str: str, callback: Callable[[], None]) -> None:
        self.hotkey_str = hotkey_str
        self.modifiers, self.vk = parse_hotkey(hotkey_str)
        self.callback = callback
        self._thread: threading.Thread | None = None
        self._win_thread_id: int = 0
        self._stop_event = threading.Event()
        self.registered: bool = False

    def start(self) -> bool:
        if not IS_WINDOWS:
            return False
        ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run_loop, args=(ready,), daemon=True, name="HotkeyListener"
        )
        self._thread.start()
        ready.wait(timeout=3.0)
        return self.registered

    def _run_loop(self, ready: threading.Event) -> None:
        _ensure_win32_types()
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._win_thread_id = kernel32.GetCurrentThreadId()

        if not user32.RegisterHotKey(None, self.HOTKEY_ID, self.modifiers, self.vk):
            self.registered = False
            ready.set()
            return

        self.registered = True
        ready.set()

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint),
                ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]

        msg = MSG()
        try:
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)

    def stop(self) -> None:
        self._stop_event.set()
        if IS_WINDOWS and self._win_thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._win_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
