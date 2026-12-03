"""Context awareness engine for desktop: day-period rhythm & fullscreen DND detection."""

from __future__ import annotations

import ctypes
import math
import os
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class DayPeriod(str, Enum):
    """Daily companionship rhythm periods."""

    LATE_NIGHT = "late_night"  # 23:30 - 06:00
    MORNING = "morning"        # 06:30 - 09:30
    DAYTIME = "daytime"        # 09:30 - 18:00 (and 06:00 - 06:30 quiet dawn transition)
    EVENING = "evening"        # 18:00 - 23:30


LATE_NIGHT_START_MIN = 23 * 60 + 30
LATE_NIGHT_END_MIN = 6 * 60
MORNING_START_MIN = 6 * 60 + 30
MORNING_END_MIN = 9 * 60 + 30
EVENING_START_MIN = 18 * 60

_WALK_OR_BEG_KEYS: frozenset[str] = frozenset({"walk", "walk_left", "walk_right", "beg"})

CONTEXT_BUBBLE_LINES: dict[DayPeriod, tuple[str, ...]] = {
    DayPeriod.LATE_NIGHT: (
        "夜深啦，小咪轻手轻脚陪着你，记得早点休息呀~",
        "嘘…这么晚了，小咪先窝在角落打个小盹等你",
        "熬夜辛苦啦，歇一歇眼睛再继续吧~",
    ),
    DayPeriod.MORNING: (
        "早安呀！小咪伸个大懒腰开启新一天~",
        "清晨精神满满，小咪准备好陪你啦！",
        "早安~ 今天也要顺顺利利、开开心心呀",
    ),
    DayPeriod.EVENING: (
        "傍晚啦，忙了一天辛苦咯，小咪来蹭蹭你~",
        "天色慢慢暗下来了，记得放松一下肩膀和眼睛呀~",
    ),
}

IGNORED_FULLSCREEN_CLASSES: frozenset[str] = frozenset(
    {
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
    }
)


def classify_day_period(now: datetime | None = None) -> DayPeriod:
    """Classify local time into LATE_NIGHT, MORNING, DAYTIME, or EVENING."""
    current = now if now is not None else datetime.now()
    minute_of_day = current.hour * 60 + current.minute
    if minute_of_day >= LATE_NIGHT_START_MIN or minute_of_day < LATE_NIGHT_END_MIN:
        return DayPeriod.LATE_NIGHT
    if MORNING_START_MIN <= minute_of_day < MORNING_END_MIN:
        return DayPeriod.MORNING
    if EVENING_START_MIN <= minute_of_day < LATE_NIGHT_START_MIN:
        return DayPeriod.EVENING
    return DayPeriod.DAYTIME


def adjust_behavior_weights(
    base_weights: dict[str, float],
    period: DayPeriod,
) -> dict[str, float]:
    """Return a new behavior weight map adjusted for the current DayPeriod."""
    adjusted: dict[str, float] = {}
    for state_name, raw_weight in base_weights.items():
        if isinstance(raw_weight, bool) or not isinstance(raw_weight, (int, float)):
            weight = 0.0
        else:
            numeric = float(raw_weight)
            weight = numeric if math.isfinite(numeric) and numeric > 0.0 else 0.0

        multiplier = 1.0
        if period == DayPeriod.LATE_NIGHT:
            if state_name == "sleep":
                multiplier = 2.2
            elif state_name in _WALK_OR_BEG_KEYS:
                multiplier = 0.5
        elif period == DayPeriod.MORNING:
            if state_name in _WALK_OR_BEG_KEYS:
                multiplier = 1.35

        adjusted[state_name] = weight * multiplier
    return adjusted


def pick_context_bubble(
    period: DayPeriod,
    *,
    pet_name: str = "小咪",
    rng: random.Random | None = None,
) -> str | None:
    """Pick a gentle greeting bubble for the given DayPeriod, or None during DAYTIME."""
    lines = CONTEXT_BUBBLE_LINES.get(period)
    if not lines:
        return None
    chooser = rng if rng is not None else random
    line = chooser.choice(lines)
    clean_name = pet_name.strip() if isinstance(pet_name, str) else ""
    if clean_name and clean_name != "小咪":
        return line.replace("小咪", clean_name)
    return line


@dataclass(frozen=True)
class ForegroundWindowSnapshot:
    """Minimal snapshot of the OS foreground window for fullscreen detection."""

    hwnd: int
    pid: int
    class_name: str
    visible: bool
    minimized: bool
    window_rect: tuple[int, int, int, int]
    monitor_rect: tuple[int, int, int, int]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_uint32),
    ]


_MONITOR_DEFAULTTONEAREST = 2


_WIN32_USER32: Any | None = None


def _get_win32_user32() -> Any:
    """Return a module-private user32 WinDLL instance with explicit 64-bit argtypes."""
    global _WIN32_USER32
    if _WIN32_USER32 is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = ctypes.c_void_p

        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_int

        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_int

        user32.GetWindowThreadProcessId.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        user32.GetWindowThreadProcessId.restype = ctypes.c_uint32

        user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = ctypes.c_int

        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        user32.MonitorFromWindow.restype = ctypes.c_void_p

        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = ctypes.c_int
        _WIN32_USER32 = user32
    return _WIN32_USER32


def _query_win32_foreground_snapshot() -> ForegroundWindowSnapshot | None:
    """Query Win32 foreground window geometry and monitor rect safely via ctypes."""
    if sys.platform != "win32":
        return None
    try:
        user32 = _get_win32_user32()

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        visible = bool(user32.IsWindowVisible(hwnd))
        minimized = bool(user32.IsIconic(hwnd))

        pid = ctypes.c_uint32(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        class_buf = ctypes.create_unicode_buffer(256)
        class_len = user32.GetClassNameW(hwnd, class_buf, len(class_buf))
        class_name = class_buf.value if class_len > 0 else ""

        win_rect = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(win_rect)):
            return None

        hmon = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None

        mon_info = _MONITORINFO()
        mon_info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mon_info)):
            return None

        mon_rect = mon_info.rcMonitor
        return ForegroundWindowSnapshot(
            hwnd=int(hwnd),
            pid=int(pid.value),
            class_name=class_name,
            visible=visible,
            minimized=minimized,
            window_rect=(
                int(win_rect.left),
                int(win_rect.top),
                int(win_rect.right),
                int(win_rect.bottom),
            ),
            monitor_rect=(
                int(mon_rect.left),
                int(mon_rect.top),
                int(mon_rect.right),
                int(mon_rect.bottom),
            ),
        )
    except Exception:
        return None


def evaluate_fullscreen_snapshot(
    snapshot: ForegroundWindowSnapshot | None,
    *,
    own_pid: int | None = None,
    tolerance_px: int = 2,
) -> bool:
    """Pure predicate deciding whether a foreground window snapshot is fullscreen."""
    if snapshot is None:
        return False
    if snapshot.hwnd == 0 or not snapshot.visible or snapshot.minimized:
        return False

    current_pid = os.getpid() if own_pid is None else int(own_pid)
    if snapshot.pid == current_pid:
        return False

    if snapshot.class_name in IGNORED_FULLSCREEN_CLASSES:
        return False

    wl, wt, wr, wb = snapshot.window_rect
    ml, mt, mr, mb = snapshot.monitor_rect
    if wr <= wl or wb <= wt or mr <= ml or mb <= mt:
        return False

    tol = max(0, int(tolerance_px))
    return (
        wl <= ml + tol
        and wt <= mt + tol
        and wr >= mr - tol
        and wb >= mb - tol
    )


def is_foreground_fullscreen(
    *,
    own_pid: int | None = None,
    tolerance_px: int = 2,
    snapshot_provider: Callable[[], ForegroundWindowSnapshot | None] | None = None,
) -> bool:
    """Detect whether another application currently occupies the monitor fullscreen.

    Uses Win32 user32 via ctypes on Windows (excluding own PID, desktop shell Progman/WorkerW,
    and taskbar Shell_TrayWnd). Gracefully returns False on macOS and non-Windows platforms.
    """
    if snapshot_provider is not None:
        snapshot = snapshot_provider()
        return evaluate_fullscreen_snapshot(
            snapshot,
            own_pid=own_pid,
            tolerance_px=tolerance_px,
        )

    if sys.platform != "win32":
        return False

    snapshot = _query_win32_foreground_snapshot()
    return evaluate_fullscreen_snapshot(
        snapshot,
        own_pid=own_pid,
        tolerance_px=tolerance_px,
    )


@dataclass(frozen=True)
class FullscreenDndStatus:
    """Result of one FullscreenDndTracker update tick."""

    active: bool
    entered: bool
    exited: bool
    consecutive_ticks: int


class FullscreenDndTracker:
    """Debounce state machine for fullscreen low-disturbance hiding.

    Requires `confirm_ticks` consecutive fullscreen ticks to enter DND (avoiding
    Alt-Tab flicker), and exits immediately on the first non-fullscreen tick.
    """

    def __init__(self, confirm_ticks: int = 2) -> None:
        self._confirm_ticks = max(1, int(confirm_ticks))
        self._consecutive_ticks = 0
        self._active = False

    @property
    def confirm_ticks(self) -> int:
        return self._confirm_ticks

    @property
    def active(self) -> bool:
        return self._active

    @property
    def consecutive_ticks(self) -> int:
        return self._consecutive_ticks

    def update(self, is_fullscreen: bool) -> FullscreenDndStatus:
        """Advance state machine by one detection tick."""
        was_active = self._active
        if is_fullscreen:
            self._consecutive_ticks += 1
            if self._consecutive_ticks >= self._confirm_ticks:
                self._active = True
        else:
            self._consecutive_ticks = 0
            self._active = False

        return FullscreenDndStatus(
            active=self._active,
            entered=(not was_active and self._active),
            exited=(was_active and not self._active),
            consecutive_ticks=self._consecutive_ticks,
        )

    def reset(self) -> None:
        """Clear accumulated fullscreen ticks and exit DND state."""
        self._consecutive_ticks = 0
        self._active = False
