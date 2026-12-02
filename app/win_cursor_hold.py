"""Safe Win32 ClipCursor wrapper with DPI coordinate mapping and cross-platform fallback.

Implements Block 04 (Windows 短时按住) for the mouse-chase mini-game:
- Constrains the system cursor hotspot to a 1x1 physical pixel rectangle during the brief hold.
- Skips confinement if another application has already confined the cursor.
- Releases confinement idempotently on every exit path, context-manager exit, GC, and atexit.
"""

from __future__ import annotations

import atexit
import ctypes
import math
import os
import sys
import weakref
from typing import Protocol, runtime_checkable

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_long),
        ("y", ctypes.c_long),
    ]


@runtime_checkable
class Win32CursorBackend(Protocol):
    """Minimal injectable Win32 cursor API surface for real and mocked backends."""

    def clip_cursor(self, rect: tuple[int, int, int, int] | None) -> bool:
        """Confine cursor to physical (left, top, right, bottom) or release with None."""
        ...

    def get_clip_cursor(self) -> tuple[int, int, int, int] | None:
        """Return current physical clip rectangle (left, top, right, bottom)."""
        ...

    def get_cursor_pos(self) -> tuple[int, int] | None:
        """Return current physical cursor position (x, y)."""
        ...

    def get_virtual_screen_rect(self) -> tuple[int, int, int, int] | None:
        """Return virtual desktop physical bounds (left, top, right, bottom)."""
        ...


class _DefaultWin32Backend:
    """Real ctypes user32 backend with explicit argument and return types."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Win32 cursor backend is only available on Windows")
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        user32.ClipCursor.argtypes = [ctypes.POINTER(_RECT)]
        user32.ClipCursor.restype = ctypes.c_int

        user32.GetClipCursor.argtypes = [ctypes.POINTER(_RECT)]
        user32.GetClipCursor.restype = ctypes.c_int

        user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        user32.GetCursorPos.restype = ctypes.c_int

        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int

        self._user32 = user32

    def clip_cursor(self, rect: tuple[int, int, int, int] | None) -> bool:
        if rect is None:
            return bool(self._user32.ClipCursor(None))
        left, top, right, bottom = (int(v) for v in rect)
        native_rect = _RECT(left, top, right, bottom)
        return bool(self._user32.ClipCursor(ctypes.byref(native_rect)))

    def get_clip_cursor(self) -> tuple[int, int, int, int] | None:
        native_rect = _RECT()
        if not self._user32.GetClipCursor(ctypes.byref(native_rect)):
            return None
        return (
            int(native_rect.left),
            int(native_rect.top),
            int(native_rect.right),
            int(native_rect.bottom),
        )

    def get_cursor_pos(self) -> tuple[int, int] | None:
        native_point = _POINT()
        if not self._user32.GetCursorPos(ctypes.byref(native_point)):
            return None
        return (int(native_point.x), int(native_point.y))

    def get_virtual_screen_rect(self) -> tuple[int, int, int, int] | None:
        vx = int(self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        vy = int(self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        vw = int(self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = int(self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if vw <= 0 or vh <= 0:
            return None
        return (vx, vy, vx + vw, vy + vh)


def _is_headless_qt_platform() -> bool:
    env_platform = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if env_platform in ("offscreen", "minimal", "minimalegl"):
        return True
    try:
        from PyQt6.QtGui import QGuiApplication

        if QGuiApplication.instance() is not None:
            if QGuiApplication.platformName().strip().lower() in ("offscreen", "minimal", "minimalegl"):
                return True
    except Exception:
        pass
    return False


def is_windows_cursor_hold_supported(
    backend: Win32CursorBackend | None = None,
    *,
    allow_offscreen: bool = False,
) -> bool:
    """Return True when cursor confinement is supported on this platform/backend.

    Returns True on ``win32`` when ``user32`` exposes ``ClipCursor``, ``GetClipCursor``,
    and ``GetCursorPos`` (and Qt is not running in offscreen headless mode unless
    ``allow_offscreen=True`` or an explicit backend is injected).
    """
    if backend is not None:
        return all(
            callable(getattr(backend, name, None))
            for name in ("clip_cursor", "get_clip_cursor", "get_cursor_pos", "get_virtual_screen_rect")
        )
    if sys.platform != "win32":
        return False
    if not allow_offscreen and _is_headless_qt_platform():
        return False
    try:
        user32 = getattr(ctypes, "windll", None)
        if user32 is None:
            return False
        u32 = user32.user32
        return all(
            hasattr(u32, fn)
            for fn in ("ClipCursor", "GetClipCursor", "GetCursorPos", "GetSystemMetrics")
        )
    except Exception:
        return False


def qt_logical_to_win32_physical(
    logical_x: int,
    logical_y: int,
    screen_geom: tuple[int, int, int, int],
    dpr: float,
    native_origin: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """Convert Qt logical screen coordinates to Win32 physical pixel coordinates.

    Parameters
    ----------
    logical_x, logical_y:
        Global Qt logical coordinates (for example from ``QCursor.pos()``).
    screen_geom:
        Target screen logical rectangle ``(x, y, width, height)`` from ``screen.geometry()``.
    dpr:
        Device pixel ratio for that screen (e.g. ``1.0``, ``1.25``, ``1.5``, ``2.0``).
    native_origin:
        Optional physical screen origin ``(px0, py0)``. On Qt6 Windows,
        ``screen.geometry().topLeft()`` already holds the monitor's native physical origin,
        so omitting ``native_origin`` defaults to ``(screen_geom[0], screen_geom[1])``.
    """
    sx, sy, _sw, _sh = screen_geom
    scale = float(dpr)
    if not math.isfinite(scale) or scale <= 0.0:
        scale = 1.0

    origin_x, origin_y = native_origin if native_origin is not None else (sx, sy)
    phys_x = round(origin_x + (float(logical_x) - float(sx)) * scale)
    phys_y = round(origin_y + (float(logical_y) - float(sy)) * scale)
    return (int(phys_x), int(phys_y))


def is_cursor_already_confined(
    clip_rect: tuple[int, int, int, int],
    virtual_desktop_rect: tuple[int, int, int, int],
    tolerance_px: int = 4,
) -> bool:
    """Return True if another application has already confined the cursor.

    Compares ``GetClipCursor`` against the full virtual desktop bounds. If any side
    of ``clip_rect`` is pulled inward by more than ``tolerance_px``, the cursor is
    already confined by another app and we must not overwrite its clip region.
    """
    cl, ct, cr, cb = (int(v) for v in clip_rect)
    vl, vt, vr, vb = (int(v) for v in virtual_desktop_rect)
    if vr <= vl or vb <= vt:
        return False
    if cr <= cl or cb <= ct:
        return True
    tol = max(0, int(tolerance_px))
    unconfined = (
        cl <= vl + tol
        and ct <= vt + tol
        and cr >= vr - tol
        and cb >= vb - tol
    )
    return not unconfined


_ACTIVE_HOLDS: weakref.WeakSet[WinCursorHold] = weakref.WeakSet()
_ATEXIT_REGISTERED = False


def _release_all_active_holds() -> None:
    for holder in list(_ACTIVE_HOLDS):
        try:
            holder.release()
        except Exception:
            pass


def _ensure_atexit_failsafe() -> None:
    global _ATEXIT_REGISTERED
    if not _ATEXIT_REGISTERED:
        atexit.register(_release_all_active_holds)
        _ATEXIT_REGISTERED = True


class WinCursorHold:
    """Short-lived, failsafe Windows cursor pin using Win32 ``ClipCursor``.

    Pins the cursor hotspot to a 1x1 physical pixel rectangle only while the pet
    game is actively holding a caught cursor in the foreground, and always releases
    back to ``ClipCursor(None)`` on release, context exit, GC, or interpreter exit.
    """

    def __init__(
        self,
        *,
        backend: Win32CursorBackend | None = None,
        enabled: bool = True,
        allow_offscreen: bool = False,
        cursor_pos_tolerance_px: int = 32,
    ) -> None:
        self._backend: Win32CursorBackend | None = backend
        self._enabled: bool = bool(enabled)
        self._allow_offscreen: bool = bool(allow_offscreen)
        self._cursor_pos_tolerance_px: int = max(1, int(cursor_pos_tolerance_px))
        self._is_holding: bool = False
        self._held_physical_pos: tuple[int, int] | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = bool(value)
        if not self._enabled and self._is_holding:
            self.release()

    @property
    def is_holding(self) -> bool:
        return self._is_holding

    @property
    def held_physical_pos(self) -> tuple[int, int] | None:
        return self._held_physical_pos

    @property
    def is_supported(self) -> bool:
        return is_windows_cursor_hold_supported(
            self._backend,
            allow_offscreen=self._allow_offscreen,
        )

    def _resolve_backend(self) -> Win32CursorBackend | None:
        if self._backend is not None:
            return self._backend
        if not is_windows_cursor_hold_supported(allow_offscreen=self._allow_offscreen):
            return None
        try:
            self._backend = _DefaultWin32Backend()
            return self._backend
        except Exception:
            return None

    def acquire_at(
        self,
        logical_x: int,
        logical_y: int,
        *,
        screen_geom: tuple[int, int, int, int] | None = None,
        dpr: float = 1.0,
        native_origin: tuple[int, int] | None = None,
        window_is_foreground: bool = True,
        use_current_cursor_pos: bool = True,
    ) -> bool:
        """Pin the system cursor to a 1x1 physical rect at the caught hotspot."""
        if not self._enabled or not window_is_foreground:
            return False

        backend = self._resolve_backend()
        if backend is None:
            return False

        # Never overwrite an existing clip set by another application (game, VM, RDP, etc.).
        if not self._is_holding:
            try:
                clip_rect = backend.get_clip_cursor()
                virtual_rect = backend.get_virtual_screen_rect()
            except Exception:
                return False
            if (
                clip_rect is not None
                and virtual_rect is not None
                and is_cursor_already_confined(clip_rect, virtual_rect)
            ):
                return False

        scale = float(dpr) if math.isfinite(float(dpr)) and float(dpr) > 0.0 else 1.0
        if screen_geom is not None:
            conv_x, conv_y = qt_logical_to_win32_physical(
                logical_x,
                logical_y,
                screen_geom,
                scale,
                native_origin=native_origin,
            )
        else:
            conv_x = round(float(logical_x) * scale)
            conv_y = round(float(logical_y) * scale)

        px, py = conv_x, conv_y
        if use_current_cursor_pos:
            try:
                current_pos = backend.get_cursor_pos()
            except Exception:
                current_pos = None
            if current_pos is not None:
                tol = max(self._cursor_pos_tolerance_px, round(24.0 * max(1.0, scale)))
                if math.hypot(current_pos[0] - conv_x, current_pos[1] - conv_y) <= tol:
                    px, py = int(current_pos[0]), int(current_pos[1])

        _ensure_atexit_failsafe()
        try:
            ok = bool(backend.clip_cursor((px, py, px + 1, py + 1)))
        except Exception:
            return False

        if not ok:
            return False

        self._is_holding = True
        self._held_physical_pos = (px, py)
        _ACTIVE_HOLDS.add(self)
        return True

    def release(self) -> None:
        """Idempotently release any active cursor confinement."""
        was_holding = self._is_holding
        self._is_holding = False
        self._held_physical_pos = None
        _ACTIVE_HOLDS.discard(self)
        if not was_holding:
            return
        if self._backend is not None:
            try:
                self._backend.clip_cursor(None)
            except Exception:
                pass

    def __enter__(self) -> WinCursorHold:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()

    def __del__(self) -> None:
        try:
            self.release()
        except Exception:
            pass
