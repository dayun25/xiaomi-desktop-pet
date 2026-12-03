"""Window-top perching geometry and cross-platform visible-window enumeration."""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any

DEFAULT_SNAP_MARGIN_PX = 28
DEFAULT_MIN_HORIZONTAL_OVERLAP_PX = 36
DEFAULT_FULLSCREEN_TOLERANCE_PX = 4

# Windows shell/system classes that should never act as perchable application windows.
_WIN32_IGNORED_CLASSES: frozenset[str] = frozenset(
    {
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "Progman",
        "WorkerW",
        "DV2ControlHost",
        "MsgrIMEWindowClass",
        "SysShadow",
        "NotifyIconOverflowWindow",
        "TopLevelWindowForOverflowXamlIsland",
        "Windows.UI.Core.CoreWindow",
        "ForegroundStaging",
        "MultitaskingViewFrame",
    }
)

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_DWMWA_CLOAKED = 14


@dataclass(frozen=True)
class ExternalWindowRect:
    """Axis-aligned screen rectangle of a visible external top-level window."""

    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, int(self.right) - int(self.left))

    @property
    def height(self) -> int:
        return max(0, int(self.bottom) - int(self.top))

    @property
    def is_valid(self) -> bool:
        return int(self.right) > int(self.left) and int(self.bottom) > int(self.top)


@dataclass(frozen=True)
class PerchCandidate:
    """Matched external window top edge and target pet window coordinates."""

    window: ExternalWindowRect
    perch_x: int
    perch_y: int


@dataclass
class PerchState:
    """Active perching state tracked while a pet sits on an external window top edge."""

    hwnd: int
    offset_x: int
    pet_w: int
    pet_h: int
    title: str = ""
    last_window_rect: ExternalWindowRect | None = None

    @classmethod
    def from_candidate(
        cls,
        candidate: PerchCandidate,
        *,
        pet_w: int,
        pet_h: int,
    ) -> PerchState:
        """Create a PerchState anchored to the matched candidate window."""
        return cls(
            hwnd=int(candidate.window.hwnd),
            offset_x=int(candidate.perch_x) - int(candidate.window.left),
            pet_w=max(1, int(pet_w)),
            pet_h=max(1, int(pet_h)),
            title=candidate.window.title,
            last_window_rect=candidate.window,
        )


def _unpack_screen_ltrb(screen_rect: tuple[int, int, int, int] | Any) -> tuple[int, int, int, int]:
    """Convert `(x, y, w, h)` tuple or QRect-like object into `(left, top, right, bottom)`."""
    if (
        hasattr(screen_rect, "left")
        and hasattr(screen_rect, "top")
        and hasattr(screen_rect, "width")
        and hasattr(screen_rect, "height")
    ):
        left = int(screen_rect.left())
        top = int(screen_rect.top())
        width = int(screen_rect.width())
        height = int(screen_rect.height())
        return (left, top, left + width, top + height)
    sx, sy, sw, sh = screen_rect
    left = int(sx)
    top = int(sy)
    return (left, top, left + int(sw), top + int(sh))


def _clamp_perch_x(raw_x: float, pet_w: int, window: ExternalWindowRect) -> int:
    """Clamp pet x inside window horizontal span, centering if window is narrower than pet."""
    w_width = window.width
    if w_width >= pet_w:
        min_x = int(window.left)
        max_x = int(window.right) - pet_w
        return max(min_x, min(max_x, round(float(raw_x))))
    return round(float(window.left) + (w_width - pet_w) * 0.5)


def is_window_fullscreen(
    window: ExternalWindowRect,
    screen_rect: tuple[int, int, int, int] | Any,
    *,
    tolerance_px: int = DEFAULT_FULLSCREEN_TOLERANCE_PX,
) -> bool:
    """Return True if `window` covers the entire `screen_rect` within `tolerance_px`."""
    if not window.is_valid:
        return False
    s_left, s_top, s_right, s_bottom = _unpack_screen_ltrb(screen_rect)
    if s_right <= s_left or s_bottom <= s_top:
        return False
    tol = max(0, int(tolerance_px))
    return (
        window.left <= s_left + tol
        and window.top <= s_top + tol
        and window.right >= s_right - tol
        and window.bottom >= s_bottom - tol
    )


def _is_top_edge_occluded(
    target_idx: int,
    target_top: int,
    foot_center_x: float,
    windows: Sequence[ExternalWindowRect],
) -> bool:
    """Return True if a higher Z-order window covers `(foot_center_x, target_top)`."""
    for front in windows[:target_idx]:
        if not front.is_valid:
            continue
        if (
            front.left <= foot_center_x <= front.right
            and front.top <= target_top < front.bottom
        ):
            return True
    return False


def find_perch_candidate(
    pet_x: float,
    pet_y: float,
    pet_w: int,
    pet_h: int,
    windows: Sequence[ExternalWindowRect],
    *,
    snap_margin_px: int = DEFAULT_SNAP_MARGIN_PX,
    min_horizontal_overlap_px: int = DEFAULT_MIN_HORIZONTAL_OVERLAP_PX,
    exclude_hwnds: Collection[int] = (),
    screen_rect: tuple[int, int, int, int] | Any | None = None,
) -> PerchCandidate | None:
    """Find the best external window top edge the pet can perch on.

    `windows` is expected in front-to-back Z-order. Matches when the pet's feet
    (`pet_y + pet_h`) are within `±snap_margin_px` of `window.top`, horizontal
    overlap is at least `min_horizontal_overlap_px` (capped at `pet_w` for tiny
    pets), `window.top` is below the screen top edge, and the landing spot is not
    occluded by a higher Z-order window.
    """
    w_px = max(1, int(pet_w))
    h_px = max(1, int(pet_h))
    margin = max(0, int(snap_margin_px))
    required_overlap = min(max(1, int(min_horizontal_overlap_px)), w_px)
    excluded = {int(h) for h in exclude_hwnds}

    if screen_rect is not None:
        s_left, s_top, s_right, s_bottom = _unpack_screen_ltrb(screen_rect)
        if s_right <= s_left or s_bottom <= s_top:
            return None
    else:
        s_left, s_top, s_right, s_bottom = None, 0, None, None

    pet_left = float(pet_x)
    pet_right = pet_left + float(w_px)
    pet_bottom = float(pet_y) + float(h_px)

    best_key: tuple[float, int] | None = None
    best_candidate: PerchCandidate | None = None

    for idx, win in enumerate(windows):
        if int(win.hwnd) in excluded or not win.is_valid:
            continue

        # Window top must stay strictly inside screen top edge so the perched cat
        # does not land completely off the top of the monitor (e.g. maximized windows).
        if win.top <= s_top:
            continue
        if s_bottom is not None and win.top >= s_bottom:
            continue
        if s_left is not None and s_right is not None:
            if win.right <= s_left or win.left >= s_right:
                continue

        v_dist = abs(float(win.top) - pet_bottom)
        if v_dist > margin:
            continue

        h_overlap = min(pet_right, float(win.right)) - max(pet_left, float(win.left))
        if h_overlap < required_overlap:
            continue

        perch_x = _clamp_perch_x(pet_left, w_px, win)
        perch_y = int(win.top) - h_px
        foot_center_x = float(perch_x) + w_px * 0.5

        if _is_top_edge_occluded(idx, int(win.top), foot_center_x, windows):
            continue

        key = (v_dist, idx)
        if best_key is None or key < best_key:
            best_key = key
            best_candidate = PerchCandidate(
                window=win,
                perch_x=int(perch_x),
                perch_y=int(perch_y),
            )

    return best_candidate


def resolve_perch_follow(
    state: PerchState,
    current_windows: Sequence[ExternalWindowRect],
    screen_rect: tuple[int, int, int, int] | Any,
) -> tuple[int, int] | None:
    """Resolve the next `(x, y)` while perching on `state.hwnd`, or `None` to fall back.

    Returns `None` if the perched window closed, minimized/disappeared, became
    invalid, was covered by a fullscreen or higher Z-order window, or moved
    outside `screen_rect`.
    """
    s_left, s_top, s_right, s_bottom = _unpack_screen_ltrb(screen_rect)
    if s_right <= s_left or s_bottom <= s_top:
        return None

    target_idx = -1
    target: ExternalWindowRect | None = None
    for idx, win in enumerate(current_windows):
        if int(win.hwnd) == int(state.hwnd):
            target_idx = idx
            target = win
            break

    if target is None or not target.is_valid:
        return None

    # Check if any higher Z-order window is fullscreen over this monitor.
    for front in current_windows[:target_idx]:
        if is_window_fullscreen(front, screen_rect):
            return None

    # Window top edge pushed out of screen vertically (e.g. maximized or dragged off-screen).
    if target.top <= s_top or target.top > s_bottom:
        return None
    if target.right <= s_left or target.left >= s_right:
        return None

    pet_w = max(1, int(state.pet_w))
    pet_h = max(1, int(state.pet_h))
    perch_x = _clamp_perch_x(target.left + int(state.offset_x), pet_w, target)
    perch_y = int(target.top) - pet_h

    # Ensure the perched cat itself still has horizontal presence on screen.
    if perch_x + pet_w <= s_left or perch_x >= s_right:
        return None

    # Check if another front window now covers the perched landing point.
    foot_center_x = float(perch_x) + pet_w * 0.5
    if _is_top_edge_occluded(target_idx, int(target.top), foot_center_x, current_windows):
        return None

    return (int(perch_x), int(perch_y))


class _Win32Rect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


_WIN32_USER32: Any | None = None
_WIN32_DWMAPI: Any | None = None
_WIN32_DWMAPI_LOADED = False


def _get_win32_libs() -> tuple[Any, Any | None]:
    """Return module-private Win32 WinDLL handles so argtypes never collide globally."""
    global _WIN32_USER32, _WIN32_DWMAPI, _WIN32_DWMAPI_LOADED
    if _WIN32_USER32 is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_int
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Win32Rect)]
        user32.GetWindowRect.restype = ctypes.c_int
        user32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.EnumWindows.restype = ctypes.c_int
        _WIN32_USER32 = user32

    if not _WIN32_DWMAPI_LOADED:
        _WIN32_DWMAPI_LOADED = True
        try:
            dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
            dwmapi.DwmGetWindowAttribute.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_uint32,
            ]
            dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
            _WIN32_DWMAPI = dwmapi
        except Exception:
            _WIN32_DWMAPI = None

    return _WIN32_USER32, _WIN32_DWMAPI


def _enumerate_windows_win32(
    exclude_hwnds: Collection[int] = (),
    *,
    exclude_pid: int | None = None,
) -> list[ExternalWindowRect]:
    """Enumerate visible, non-minimized, non-cloaked Win32 windows in Z-order."""
    if sys.platform != "win32":
        return []

    try:
        user32, dwmapi = _get_win32_libs()
    except Exception:
        return []

    excluded = {int(h) for h in exclude_hwnds}
    own_pid = os.getpid() if exclude_pid is None else int(exclude_pid)
    results: list[ExternalWindowRect] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _callback(hwnd_val: int, _lparam: int) -> bool:
        try:
            hwnd = int(hwnd_val)
            if not hwnd or hwnd in excluded:
                return True
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.IsIconic(hwnd):
                return True

            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if own_pid and int(pid.value) == own_pid:
                return True

            ex_style = int(user32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
            if (ex_style & _WS_EX_TOOLWINDOW) and not (ex_style & _WS_EX_APPWINDOW):
                return True

            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, len(class_buf))
            class_name = class_buf.value
            if class_name in _WIN32_IGNORED_CLASSES:
                return True

            if dwmapi is not None:
                cloaked = ctypes.c_int(0)
                hr = dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    _DWMWA_CLOAKED,
                    ctypes.byref(cloaked),
                    ctypes.sizeof(cloaked),
                )
                if hr == 0 and cloaked.value != 0:
                    return True

            title_len = int(user32.GetWindowTextLengthW(hwnd))
            if title_len <= 0:
                return True
            title_buf = ctypes.create_unicode_buffer(title_len + 1)
            user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
            title = title_buf.value.strip()
            if not title:
                return True

            rect = _Win32Rect()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            if rect.right <= rect.left or rect.bottom <= rect.top:
                return True

            results.append(
                ExternalWindowRect(
                    hwnd=hwnd,
                    title=title,
                    left=int(rect.left),
                    top=int(rect.top),
                    right=int(rect.right),
                    bottom=int(rect.bottom),
                )
            )
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(enum_proc_type(_callback), 0)
    except Exception:
        return []
    return results


def _enumerate_windows_macos(
    exclude_hwnds: Collection[int] = (),
    *,
    exclude_pid: int | None = None,
) -> list[ExternalWindowRect]:
    """Best-effort macOS visible-window enumeration via Quartz if installed."""
    if sys.platform != "darwin":
        return []
    try:
        import Quartz  # type: ignore[import-not-found]
    except Exception:
        return []

    excluded = {int(h) for h in exclude_hwnds}
    own_pid = os.getpid() if exclude_pid is None else int(exclude_pid)
    results: list[ExternalWindowRect] = []
    try:
        options = (
            Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements
        )
        info_list = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
        for entry in info_list:
            layer = int(entry.get("kCGWindowLayer", -1))
            if layer != 0:
                continue
            owner_pid = int(entry.get("kCGWindowOwnerPID", 0))
            if own_pid and owner_pid == own_pid:
                continue
            win_id = int(entry.get("kCGWindowNumber", 0))
            if not win_id or win_id in excluded:
                continue
            bounds = entry.get("kCGWindowBounds") or {}
            x = int(round(float(bounds.get("X", 0))))
            y = int(round(float(bounds.get("Y", 0))))
            w = int(round(float(bounds.get("Width", 0))))
            h = int(round(float(bounds.get("Height", 0))))
            if w <= 0 or h <= 0:
                continue
            title = str(entry.get("kCGWindowName") or entry.get("kCGWindowOwnerName") or "").strip()
            results.append(
                ExternalWindowRect(
                    hwnd=win_id,
                    title=title,
                    left=x,
                    top=y,
                    right=x + w,
                    bottom=y + h,
                )
            )
    except Exception:
        return []
    return results


def enumerate_visible_windows(
    exclude_hwnds: Collection[int] = (),
    *,
    window_provider: Callable[[], Sequence[ExternalWindowRect]] | None = None,
) -> list[ExternalWindowRect]:
    """Enumerate visible external windows in front-to-back Z-order.

    Accepts an optional `window_provider` callback for deterministic unit tests.
    """
    excluded = {int(h) for h in exclude_hwnds}
    if window_provider is not None:
        try:
            provided = window_provider()
        except Exception:
            return []
        return [
            win
            for win in provided
            if isinstance(win, ExternalWindowRect)
            and win.is_valid
            and int(win.hwnd) not in excluded
        ]

    try:
        if sys.platform == "win32":
            return _enumerate_windows_win32(exclude_hwnds=excluded)
        if sys.platform == "darwin":
            return _enumerate_windows_macos(exclude_hwnds=excluded)
    except Exception:
        return []
    return []
