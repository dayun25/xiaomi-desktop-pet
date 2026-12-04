"""Mouse-chase mini-game controller and front-paw cursor occlusion rendering.

Implements Block 03 (追鼠标与爪尖遮挡):
- Ground-level horizontal chase using the cat's real walk_left/walk_right sprites at original size.
- True 2D Euclidean paw-tip contact check (8-12 logical px) so high cursors never catch mid-air.
- Layered visual occlusion: cat body -> replacement arrow cursor -> cat front paw over arrow rear.
- Unified idempotent release path for normal completion and all interruption/abort conditions.
"""

from __future__ import annotations

import math
import os
import random
import sys
import time
from typing import Any, Callable, Sequence

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QTransform,
)

from app.models import PetManifest
from app.win_cursor_hold import WinCursorHold

DEFAULT_HIT_RADIUS_PX = 10.0
DEFAULT_HOLD_DURATION_SEC = 0.35
DEFAULT_TIMEOUT_SEC = 25.0
DEFAULT_CHASE_SPEED_PX_PER_SEC = 135.0
DEFAULT_GROUND_REACH_MARGIN_PX = 36.0
DEFAULT_CROUCH_DURATION_SEC = 0.24
DEFAULT_POUNCE_GRAVITY_PX_PER_SEC2 = 2200.0
DEFAULT_MISSED_DURATION_SEC = 0.85
DEFAULT_POUNCE_COOLDOWN_SEC = 0.35
DEFAULT_POUNCE_LAUNCH_HORIZ_FACTOR = 1.25
DEFAULT_MAX_POUNCE_HEIGHT_FACTOR = 1.35

_MIN_HIT_RADIUS_PX = 8.0
_MAX_HIT_RADIUS_PX = 14.0
_DEFAULT_PAW_ANCHOR_RIGHT = (0.74, 0.90)
_MIDAIR_POUNCE_PAW_ANCHOR_Y = 0.46


def is_escape_key_pressed() -> bool:
    """Poll OS-level Escape key state without requiring Qt window focus.

    Works globally during click-through Feather Wand & Mouse Chase play on Windows and macOS;
    returns False in headless/offscreen test environments.
    """
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            return bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
        except Exception:
            return False
    if sys.platform == "darwin":
        try:
            import ctypes
            from ctypes.util import find_library

            lib_path = find_library("ApplicationServices")
            if not lib_path:
                return False
            app_svc = ctypes.CDLL(lib_path)
            app_svc.CGEventSourceKeyState.argtypes = [ctypes.c_uint32, ctypes.c_uint16]
            app_svc.CGEventSourceKeyState.restype = ctypes.c_bool
            # kCGEventSourceStateCombinedSessionState = 1, kVK_Escape = 53
            return bool(app_svc.CGEventSourceKeyState(1, 53))
        except Exception:
            return False
    return False


def compute_paw_tip_screen_pos(
    win_x: float,
    win_y: float,
    win_w: int,
    win_h: int,
    *,
    facing_right: bool,
    scale: float,
    paw_anchor_frac: tuple[float, float] | None = None,
) -> tuple[float, float]:
    """Compute the cat's leading front paw-tip coordinate in global logical screen space.

    ``paw_anchor_frac`` is specified for ``facing_right=True`` as ``(fx, fy)`` in ``[0, 1]``
    and automatically mirrored horizontally when ``facing_right=False``.
    """
    _ = max(0.0, float(scale))
    fx_right, fy = paw_anchor_frac if paw_anchor_frac is not None else _DEFAULT_PAW_ANCHOR_RIGHT
    fx = float(fx_right) if facing_right else (1.0 - float(fx_right))
    eff_w = max(1.0, float(win_w))
    eff_h = max(1.0, float(win_h))
    return (float(win_x) + eff_w * fx, float(win_y) + eff_h * float(fy))


def euclidean_distance_2d(
    p1: tuple[float, float],
    p2: tuple[float, float],
) -> float:
    """Return true 2D Euclidean distance between two screen points."""
    return math.hypot(float(p1[0]) - float(p2[0]), float(p1[1]) - float(p2[1]))


def cursor_is_in_ground_reach(
    cursor_y: float,
    win_y: float,
    win_h: int,
    *,
    margin_above_px: float = DEFAULT_GROUND_REACH_MARGIN_PX,
) -> bool:
    """Return True if ``cursor_y`` is within the desktop ground zone reachable by the cat."""
    margin = max(0.0, float(margin_above_px))
    top_bound = float(win_y) - margin
    bottom_bound = float(win_y) + max(1.0, float(win_h)) + max(48.0, margin)
    cy = float(cursor_y)
    return top_bound <= cy <= bottom_bound


def _pick_source_image(manifest: PetManifest | None) -> QImage | None:
    if manifest is None or not getattr(manifest, "states", None):
        return None
    preferred = ("patpat", "stand", "walk_right", "walk_left")
    candidates: list[str] = [s for s in preferred if s in manifest.states]
    for name in manifest.states:
        if name not in candidates:
            candidates.append(name)

    for state_name in candidates:
        spec = manifest.states[state_name]
        for frame_path in spec.frames:
            img = QImage(str(frame_path))
            if not img.isNull():
                return img.convertToFormat(QImage.Format.Format_RGBA8888)
    return None


def _sample_fur_and_patch(image: QImage) -> tuple[QColor, QImage | None]:
    """Sample dominant lower-body/paw fur color and extract a textured fur patch."""
    w, h = image.width(), image.height()
    if w <= 0 or h <= 0:
        return QColor(152, 136, 120), None

    step_x = max(1, w // 64)
    step_y = max(1, h // 64)
    min_x, min_y = w, h
    max_x, max_y = -1, -1
    for y in range(0, h, step_y):
        for x in range(0, w, step_x):
            if image.pixelColor(x, y).alpha() > 40:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y

    if max_x < min_x or max_y < min_y:
        return QColor(152, 136, 120), None

    bbox_w = max(1, max_x - min_x + 1)
    bbox_h = max(1, max_y - min_y + 1)
    paw_y0 = min_y + int(bbox_h * 0.62)
    paw_y1 = max_y
    paw_x0 = min_x + int(bbox_w * 0.25)
    paw_x1 = min_x + int(bbox_w * 0.85)

    r_sum = g_sum = b_sum = count = 0
    best_x, best_y = (min_x + max_x) // 2, (paw_y0 + paw_y1) // 2
    for y in range(paw_y0, paw_y1 + 1, max(1, step_y)):
        for x in range(paw_x0, paw_x1 + 1, max(1, step_x)):
            c = image.pixelColor(x, y)
            if c.alpha() > 90:
                r_sum += c.red()
                g_sum += c.green()
                b_sum += c.blue()
                count += 1
                best_x, best_y = x, y

    if count == 0:
        for y in range(min_y, max_y + 1, max(1, step_y)):
            for x in range(min_x, max_x + 1, max(1, step_x)):
                c = image.pixelColor(x, y)
                if c.alpha() > 40:
                    r_sum += c.red()
                    g_sum += c.green()
                    b_sum += c.blue()
                    count += 1
                    best_x, best_y = x, y

    if count == 0:
        return QColor(152, 136, 120), None

    fur_color = QColor(r_sum // count, g_sum // count, b_sum // count, 255)

    # Crop a clean fur texture patch around the dense lower-body paw region
    patch_side = max(12, min(48, min(bbox_w, bbox_h) // 3))
    cx = max(0, min(w - patch_side, best_x - patch_side // 2))
    cy = max(0, min(h - patch_side, best_y - patch_side // 2))
    patch = image.copy(cx, cy, patch_side, patch_side)
    return fur_color, patch


def build_cat_paw_overlay_pixmap(
    manifest: PetManifest | None,
    *,
    facing_right: bool = True,
    target_size_px: int = 44,
) -> QPixmap:
    """Build an anti-aliased cat front-paw overlay sprite matching the pet's fur.

    Extracts fur color and texture from the pet's own manifest frames (preferring
    ``patpat``, ``stand``, ``walk_right``) and shapes a plump front paw with subtle
    toes and pads. Falls back gracefully on synthetic or missing frames.
    """
    size = max(16, int(target_size_px))
    source_img = _pick_source_image(manifest)
    if source_img is not None:
        fur_color, fur_patch = _sample_fur_and_patch(source_img)
    else:
        fur_color, fur_patch = QColor(152, 136, 120, 255), None

    light_fur = QColor(
        min(255, fur_color.red() + 28),
        min(255, fur_color.green() + 26),
        min(255, fur_color.blue() + 24),
        255,
    )
    dark_fur = QColor(
        max(24, int(fur_color.red() * 0.62)),
        max(24, int(fur_color.green() * 0.60)),
        max(24, int(fur_color.blue() * 0.58)),
        210,
    )
    pad_color = QColor(
        min(235, int(fur_color.red() * 0.65 + 78)),
        min(195, int(fur_color.green() * 0.55 + 56)),
        min(195, int(fur_color.blue() * 0.55 + 58)),
        170,
    )

    canvas = QImage(size, size, QImage.Format.Format_RGBA8888)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    s = float(size)

    # Paw silhouette for facing_right=True: forearm enters from lower-left,
    # plump paw head & three toes rest around (0.62*s, 0.42*s) with top edge near 0.20*s.
    paw_path = QPainterPath()
    paw_path.moveTo(0.06 * s, 0.72 * s)
    paw_path.cubicTo(0.20 * s, 0.48 * s, 0.36 * s, 0.25 * s, 0.55 * s, 0.21 * s)
    # Three gentle rounded toes along the upper-right rim
    paw_path.cubicTo(0.66 * s, 0.19 * s, 0.78 * s, 0.23 * s, 0.85 * s, 0.33 * s)
    paw_path.cubicTo(0.92 * s, 0.43 * s, 0.90 * s, 0.57 * s, 0.80 * s, 0.65 * s)
    paw_path.cubicTo(0.66 * s, 0.75 * s, 0.48 * s, 0.77 * s, 0.32 * s, 0.92 * s)
    paw_path.cubicTo(0.22 * s, 0.97 * s, 0.08 * s, 0.92 * s, 0.06 * s, 0.72 * s)
    paw_path.closeSubpath()

    # Soft contact shadow beneath the paw
    painter.save()
    painter.translate(0.02 * s, 0.04 * s)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(25, 20, 18, 65))
    painter.drawPath(paw_path)
    painter.restore()

    # Base fur gradient fill
    grad = QRadialGradient(QPointF(0.62 * s, 0.38 * s), 0.58 * s)
    grad.setColorAt(0.0, light_fur)
    grad.setColorAt(0.65, fur_color)
    grad.setColorAt(1.0, dark_fur)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(grad))
    painter.drawPath(paw_path)

    # Blend cropped fur texture from the pet's real PNG sprite inside the paw clip
    if fur_patch is not None and not fur_patch.isNull():
        painter.save()
        painter.setClipPath(paw_path)
        painter.setOpacity(0.55)
        painter.drawImage(QRectF(0.04 * s, 0.16 * s, 0.88 * s, 0.80 * s), fur_patch)
        painter.restore()

    # Subtle toe-divider lines and soft paw-pad hints
    painter.save()
    painter.setClipPath(paw_path)
    toe_pen = QPen(dark_fur, max(1.0, 0.032 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(toe_pen)
    painter.drawLine(QPointF(0.62 * s, 0.22 * s), QPointF(0.58 * s, 0.34 * s))
    painter.drawLine(QPointF(0.76 * s, 0.28 * s), QPointF(0.69 * s, 0.40 * s))
    painter.drawLine(QPointF(0.84 * s, 0.44 * s), QPointF(0.74 * s, 0.50 * s))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(pad_color)
    painter.drawEllipse(QPointF(0.54 * s, 0.54 * s), 0.08 * s, 0.065 * s)
    painter.drawEllipse(QPointF(0.72 * s, 0.48 * s), 0.045 * s, 0.038 * s)
    painter.restore()

    # Crisp anti-aliased fur rim outline
    rim_pen = QPen(dark_fur, max(1.0, 0.035 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(rim_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(paw_path)
    painter.end()

    if not facing_right:
        canvas = canvas.transformed(QTransform().scale(-1.0, 1.0))

    return QPixmap.fromImage(canvas)


def draw_replacement_arrow(
    painter: QPainter,
    hotspot_x: float,
    hotspot_y: float,
    scale: float = 1.0,
) -> None:
    """Draw a standard pointer arrow cursor with its exact tip/hotspot at ``(hotspot_x, hotspot_y)``."""
    s = max(0.5, float(scale))
    hx = float(hotspot_x)
    hy = float(hotspot_y)

    vertices = [
        (0.0, 0.0),
        (0.0, 18.0),
        (4.5, 14.0),
        (8.2, 21.5),
        (11.0, 20.1),
        (7.4, 12.8),
        (13.2, 12.8),
    ]
    arrow_poly = QPolygonF([QPointF(hx + vx * s, hy + vy * s) for vx, vy in vertices])
    shadow_poly = QPolygonF(
        [QPointF(hx + (vx + 1.0) * s, hy + (vy + 1.4) * s) for vx, vy in vertices]
    )

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 58))
    painter.drawPolygon(shadow_poly)

    outline_pen = QPen(
        QColor(24, 24, 24, 255),
        max(1.1, 1.3 * s),
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.MiterJoin,
    )
    painter.setPen(outline_pen)
    painter.setBrush(QColor(255, 255, 255, 255))
    painter.drawPolygon(arrow_poly)
    painter.restore()


def paint_paw_occlusion(
    painter: QPainter,
    *,
    local_catch_x: float,
    local_catch_y: float,
    facing_right: bool,
    paw_pixmap: QPixmap | None,
    scale: float = 1.0,
) -> None:
    """Paint caught cursor occlusion in exact spec order (after cat body).

    Layer order:
    1. Replacement arrow cursor aligned with hotspot at ``(local_catch_x, local_catch_y)``.
    2. Cat front paw positioned over the REAR half of the arrow so the arrow tip remains visible.
    """
    s = max(0.5, float(scale))
    cx = float(local_catch_x)
    cy = float(local_catch_y)

    # Layer 1: replacement arrow cursor
    draw_replacement_arrow(painter, cx, cy, scale=s)

    # Layer 2: front paw covering the arrow's rear half (y >= cy + ~9.5*s) while tip stays clear
    paw = paw_pixmap
    draw_size = 32.0 * s
    if paw is None or paw.isNull():
        paw = build_cat_paw_overlay_pixmap(
            None,
            facing_right=facing_right,
            target_size_px=max(24, round(draw_size)),
        )

    # Paw toe-center sits at (0.62, 0.42) for facing_right else (0.38, 0.42).
    # Top edge of paw inside the pixmap is around 0.20*draw_size, so placing the
    # toe-center at (cx + 9.0*s, cy + 16.5*s) puts the paw's top rim at cy + ~9.5*s,
    # completely clear of the arrow tip (cx, cy)..(cx + 4*s, cy + 8*s) while solidly
    # covering the arrow's rear wing & stem (cx + 5*s..13*s, cy + 11*s..21*s).
    toe_frac_x = 0.62 if facing_right else 0.38
    toe_frac_y = 0.42
    target_x = (cx + 9.0 * s) - toe_frac_x * draw_size
    target_y = (cy + 16.5 * s) - toe_frac_y * draw_size

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawPixmap(QRectF(target_x, target_y, draw_size, draw_size), paw, QRectF(paw.rect()))
    painter.restore()


class MouseChaseController:
    """State controller for the desktop mouse-chase mini-game.

    Works with any duck-typed ``PetWindow`` (or lightweight test fake) and an
    injectable ``WinCursorHold`` and monotonic ``clock`` for deterministic tests.
    """

    def __init__(
        self,
        window: Any,
        *,
        cursor_hold: WinCursorHold | None = None,
        clock: Callable[[], float] | None = None,
        enable_real_cursor_hold: bool = True,
        hit_radius_px: float | None = None,
        hold_duration_sec: float = DEFAULT_HOLD_DURATION_SEC,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        chase_speed_px_per_sec: float = DEFAULT_CHASE_SPEED_PX_PER_SEC,
        ground_reach_margin_px: float = DEFAULT_GROUND_REACH_MARGIN_PX,
        on_finished: Callable[[str], None] | None = None,
        on_catch: Callable[[float, float], None] | None = None,
        paw_anchor_frac: tuple[float, float] | None = None,
        rng: random.Random | None = None,
        target_x_offset_px: float = 0.0,
        pounce_stagger_delay_sec: float = 0.0,
        wand_mode: bool = False,
        continuous_mode: bool = False,
    ) -> None:
        self._window = window
        self._cursor_hold = cursor_hold
        self._clock = clock if clock is not None else time.monotonic
        self._rng = rng if rng is not None else random.Random()
        self._enable_real_cursor_hold = bool(enable_real_cursor_hold)
        self._configured_hit_radius_px = float(hit_radius_px) if hit_radius_px is not None else None
        self._hold_duration_sec = max(0.05, float(hold_duration_sec))
        self._timeout_sec = max(0.5, float(timeout_sec))
        self._chase_speed_px_per_sec = max(10.0, float(chase_speed_px_per_sec))
        self._ground_reach_margin_px = max(0.0, float(ground_reach_margin_px))
        self._on_finished = on_finished
        self._on_catch = on_catch
        self._paw_anchor_frac = paw_anchor_frac
        self._target_x_offset_px: float = float(target_x_offset_px)
        self._pounce_stagger_delay_sec: float = max(0.0, float(pounce_stagger_delay_sec))
        self._partner_pause_remaining_sec: float = 0.0
        self._partner_yield_dir: float = 0.0
        self._wand_mode: bool = bool(wand_mode)
        self._continuous_mode: bool = bool(continuous_mode)

        self._phase: str = "idle"
        self._facing_right: bool = True
        self._started_at: float = 0.0
        self._hold_started_at: float | None = None
        self._caught_global_pos: tuple[float, float] | None = None
        self._last_exit_reason: str | None = None
        self._catches_count: int = 0
        self._misses_count: int = 0
        self._cursor_blanked: bool = False
        self._paw_cache: dict[tuple[bool, int], QPixmap] = {}

        # Jump-pounce physics state
        self._crouch_started_at: float | None = None
        self._pounce_started_at: float | None = None
        self._missed_started_at: float | None = None
        self._pounce_cooldown_until: float = 0.0
        self._pounce_aim_pos: tuple[float, float] | None = None
        self._pounce_vx: float = 0.0
        self._pounce_vy: float = 0.0
        self._pounce_ground_y: float | None = None
        self._crouch_progress: float = 0.0
        self._missed_elapsed: float = 0.0
        self._caught_midair: bool = False
        self._active_pounce_style: str = ""
        self._last_pounce_style: str = ""
        self._pounce_elapsed_sec: float = 0.0
        self._pounce_total_flight_sec: float = 0.55

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def is_active(self) -> bool:
        return self._phase in ("chasing", "crouching", "pouncing", "holding", "falling", "missed")

    @property
    def is_holding(self) -> bool:
        return self._phase == "holding"

    @property
    def is_crouching(self) -> bool:
        return self._phase == "crouching"

    @property
    def is_pouncing(self) -> bool:
        return self._phase == "pouncing"

    @property
    def is_airborne(self) -> bool:
        return self._phase in ("pouncing", "falling") or (
            self._phase == "holding" and self._caught_midair
        )

    @property
    def target_x_offset_px(self) -> float:
        return self._target_x_offset_px

    @target_x_offset_px.setter
    def target_x_offset_px(self, value: float) -> None:
        self._target_x_offset_px = float(value)

    @property
    def pounce_stagger_delay_sec(self) -> float:
        return self._pounce_stagger_delay_sec

    @pounce_stagger_delay_sec.setter
    def pounce_stagger_delay_sec(self, value: float) -> None:
        self._pounce_stagger_delay_sec = max(0.0, float(value))

    @property
    def wand_mode(self) -> bool:
        return self._wand_mode

    @wand_mode.setter
    def wand_mode(self, value: bool) -> None:
        self._wand_mode = bool(value)

    @property
    def continuous_mode(self) -> bool:
        return self._continuous_mode

    @continuous_mode.setter
    def continuous_mode(self, value: bool) -> None:
        self._continuous_mode = bool(value)

    @property
    def on_catch(self) -> Callable[[float, float], None] | None:
        return self._on_catch

    @on_catch.setter
    def on_catch(self, callback: Callable[[float, float], None] | None) -> None:
        self._on_catch = callback

    def get_cat_rect(self) -> tuple[float, float, int, int]:
        """Return ``(x, y, width, height)`` of the underlying pet window."""
        return self._get_window_rect()

    def inject_pounce_stagger(self, delay_sec: float) -> None:
        """Delay this cat's next pounce launch by at least ``delay_sec`` seconds."""
        d = max(0.0, float(delay_sec))
        if d > self._pounce_stagger_delay_sec:
            self._pounce_stagger_delay_sec = d

    def react_to_partner_catch(
        self,
        pause_sec: float = 0.45,
        *,
        yield_away_from_x: float | None = None,
        now: float | None = None,
    ) -> None:
        """Briefly pause and yield when a partner cat catches the target."""
        if not self.is_active:
            return
        dur = max(0.0, float(pause_sec))
        if dur <= 0.0:
            return
        self._partner_pause_remaining_sec = max(self._partner_pause_remaining_sec, dur)
        current_time = self._now(now)
        self._pounce_cooldown_until = max(self._pounce_cooldown_until, current_time + dur)

        if self._phase == "crouching":
            self._phase = "chasing"
            self._crouch_started_at = None
            self._crouch_progress = 0.0
            self._pounce_aim_pos = None
            self._set_window_state("stand")
            self._request_repaint()
        elif self._phase == "chasing":
            self._set_window_state("stand")

        if yield_away_from_x is not None:
            wx, _wy, ww, _wh = self._get_window_rect()
            center_x = wx + ww * 0.5
            self._partner_yield_dir = -1.0 if center_x <= float(yield_away_from_x) else 1.0
        else:
            self._partner_yield_dir = 0.0

    @property
    def facing_right(self) -> bool:
        return self._facing_right

    @property
    def caught_global_pos(self) -> tuple[float, float] | None:
        return self._caught_global_pos

    @property
    def last_exit_reason(self) -> str | None:
        return self._last_exit_reason

    @property
    def catches_count(self) -> int:
        return self._catches_count

    @property
    def misses_count(self) -> int:
        return self._misses_count

    @property
    def active_pounce_style(self) -> str:
        return self._active_pounce_style

    def _is_directional_pounce_style(self, style: str | None = None) -> bool:
        s = self._active_pounce_style if style is None else style
        return s in ("pounce_leap", "pounce_reach")

    def override_frame_index(self, frame_count: int) -> int | None:
        """Return arc-synchronized frame index for multi-frame crouch/pounce progression."""
        if frame_count <= 1:
            return None
        if self._phase == "crouching" and self._is_directional_pounce_style():
            crouch_end = min(2, frame_count - 1)
            p = max(0.0, min(1.0, self._crouch_progress))
            return min(frame_count - 1, max(0, int(round(p * crouch_end))))
        if self._phase == "pouncing":
            flight_t = max(0.18, self._pounce_total_flight_sec)
            p = max(0.0, min(1.0, self._pounce_elapsed_sec / flight_t))
            if self._is_directional_pounce_style():
                start_idx = min(2, frame_count - 1)
                span = max(0, (frame_count - 1) - start_idx)
                return min(frame_count - 1, start_idx + int(round(p * span)))
            return min(frame_count - 1, int(round(p * (frame_count - 1))))
        return None

    def visual_transform(self) -> tuple[float, float, float]:
        """Return (scale_x, scale_y, rotation_deg) for lively crouch, pounce, and missed feedback."""
        dedicated = self._is_directional_pounce_style()
        if self._phase == "crouching":
            p = max(0.0, min(1.0, self._crouch_progress))
            eased = p * p
            if dedicated:
                return (1.0 + 0.06 * eased, 1.0 - 0.09 * eased, 0.0)
            return (1.0 + 0.12 * eased, 1.0 - 0.18 * eased, 0.0)
        if self._phase == "pouncing":
            raw_deg = math.degrees(math.atan2(self._pounce_vy, max(180.0, abs(self._pounce_vx))))
            if dedicated:
                clamped = max(-10.0, min(10.0, raw_deg * 0.22))
                rot = clamped if self._facing_right else -clamped
                return (0.98, 1.03, rot)
            clamped = max(-22.0, min(20.0, raw_deg * 0.42))
            rot = clamped if self._facing_right else -clamped
            return (0.95, 1.07, rot)
        if self._phase == "falling":
            return (0.97, 1.04, 0.0)
        if self._phase == "missed":
            wiggle = math.sin(self._missed_elapsed * 26.0) * 3.5 * max(
                0.0, 1.0 - self._missed_elapsed / DEFAULT_MISSED_DURATION_SEC
            )
            return (1.03, 0.96, wiggle)
        return (1.0, 1.0, 0.0)

    @property
    def enable_real_cursor_hold(self) -> bool:
        return self._enable_real_cursor_hold

    @enable_real_cursor_hold.setter
    def enable_real_cursor_hold(self, value: bool) -> None:
        self._enable_real_cursor_hold = bool(value)

    def _now(self, explicit_now: float | None) -> float:
        return float(explicit_now) if explicit_now is not None else float(self._clock())

    def _get_window_scale(self) -> float:
        raw = getattr(self._window, "scale", 1.0)
        if callable(raw):
            raw = raw()
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 1.0

    def _is_window_visible(self) -> bool:
        fn = getattr(self._window, "isVisible", None)
        if callable(fn):
            return bool(fn())
        return bool(getattr(self._window, "visible", True))

    def _is_low_disturbance_active(self) -> bool:
        direct = getattr(self._window, "low_disturbance_mode", None)
        if direct is not None:
            return bool(direct)
        config = getattr(self._window, "config", None)
        if config is not None:
            return bool(getattr(config, "low_disturbance_mode", False))
        return False

    def _get_window_rect(self) -> tuple[float, float, int, int]:
        x_val = getattr(self._window, "_pos_x", None)
        y_val = getattr(self._window, "_pos_y", None)
        if x_val is None:
            x_fn = getattr(self._window, "x", None)
            x_val = x_fn() if callable(x_fn) else 0.0
        if y_val is None:
            y_fn = getattr(self._window, "y", None)
            y_val = y_fn() if callable(y_fn) else 0.0

        w_fn = getattr(self._window, "width", None)
        h_fn = getattr(self._window, "height", None)
        w = int(w_fn()) if callable(w_fn) else int(getattr(self._window, "width", 184))
        h = int(h_fn()) if callable(h_fn) else int(getattr(self._window, "height", 184))
        return (float(x_val), float(y_val), max(1, w), max(1, h))

    def _set_window_position(self, x: float, y: float) -> None:
        setter = getattr(self._window, "_set_position", None)
        if callable(setter):
            setter(float(x), float(y))
            return
        mover = getattr(self._window, "move", None)
        if callable(mover):
            mover(round(x), round(y))

    def _set_window_state(self, state_name: str) -> None:
        current = getattr(self._window, "current_state", None)
        if current == state_name:
            return
        setter = getattr(self._window, "set_state", None)
        if callable(setter):
            setter(state_name)

    def _pause_autonomous(self) -> None:
        pause_fn = getattr(self._window, "pause_autonomous", None)
        if callable(pause_fn):
            pause_fn()
            return
        timer = getattr(self._window, "_behavior_timer", None)
        if timer is not None and callable(getattr(timer, "stop", None)):
            timer.stop()

    def _resume_autonomous(self) -> None:
        resume_fn = getattr(self._window, "resume_autonomous", None)
        if callable(resume_fn):
            resume_fn()
            return
        # On a real PetWindow, calling set_state("stand") naturally restarts _behavior_timer.
        setter = getattr(self._window, "set_state", None)
        if callable(setter):
            setter("stand")

    def _apply_blank_cursor(self) -> None:
        setter = getattr(self._window, "setCursor", None)
        if callable(setter):
            setter(Qt.CursorShape.BlankCursor)
        self._cursor_blanked = True

    def _restore_cursor(self) -> None:
        if self._cursor_blanked:
            unsetter = getattr(self._window, "unsetCursor", None)
            if callable(unsetter):
                unsetter()
            self._cursor_blanked = False

    def _request_repaint(self) -> None:
        upd = getattr(self._window, "update", None)
        if callable(upd):
            upd()

    def _spawn_catch_heart(self, count: int = 1) -> None:
        spawner = getattr(self._window, "spawn_hearts", None)
        if callable(spawner):
            try:
                spawner(count=count)
            except TypeError:
                spawner(count)

    def _available_pounce_styles(self) -> list[str]:
        manifest = getattr(self._window, "manifest", None)
        has_state = getattr(manifest, "has_state", None) if manifest is not None else None
        if not callable(has_state):
            return ["fall"]
        styles: list[str] = []
        if has_state("pounce_leap_right") and has_state("pounce_leap_left"):
            styles.append("pounce_leap")
        if has_state("pounce_reach_right") and has_state("pounce_reach_left"):
            styles.append("pounce_reach")
        if has_state("play_fight"):
            styles.append("play_fight")
        if not styles:
            styles.append("fall")
        return styles

    def _choose_pounce_style(self, dx_abs: float, dy_up: float) -> str:
        styles = self._available_pounce_styles()
        if len(styles) == 1:
            chosen = styles[0]
        else:
            steep = dx_abs < max(1.0, dy_up) * 0.45
            base_weights = (
                {"pounce_reach": 0.56, "pounce_leap": 0.34, "play_fight": 0.10}
                if steep
                else {"pounce_leap": 0.58, "pounce_reach": 0.34, "play_fight": 0.08}
            )
            weights: list[float] = []
            for s in styles:
                w = base_weights.get(s, 0.25)
                if s == self._last_pounce_style:
                    w *= 0.4
                weights.append(max(0.01, w))
            total = sum(weights)
            roll = self._rng.random() * total
            acc = 0.0
            chosen = styles[-1]
            for s, w in zip(styles, weights):
                acc += w
                if roll <= acc:
                    chosen = s
                    break
        self._active_pounce_style = chosen
        self._last_pounce_style = chosen
        return chosen

    def _pounce_pose_state(self) -> str:
        if self._is_directional_pounce_style():
            suffix = "right" if self._facing_right else "left"
            return f"{self._active_pounce_style}_{suffix}"
        if self._active_pounce_style:
            return self._active_pounce_style
        manifest = getattr(self._window, "manifest", None)
        if manifest is not None and callable(getattr(manifest, "has_state", None)):
            if manifest.has_state("play_fight"):
                return "play_fight"
            if manifest.has_state("fall"):
                return "fall"
        return "fall"

    def _missed_pose_state(self) -> str:
        manifest = getattr(self._window, "manifest", None)
        if manifest is not None and callable(getattr(manifest, "has_state", None)):
            if manifest.has_state("sulk"):
                return "sulk"
        return "sulk"

    def _pounce_hit_radius(self, scale: float) -> float:
        base = self.effective_hit_radius(scale)
        return max(base, 22.0 * max(0.65, float(scale)))

    def effective_hit_radius(self, scale: float | None = None) -> float:
        """Compute paw-tip contact radius in logical pixels (8-12px for normal sizes)."""
        if self._configured_hit_radius_px is not None:
            return max(1.0, self._configured_hit_radius_px)
        s = self._get_window_scale() if scale is None else float(scale)
        return max(_MIN_HIT_RADIUS_PX, min(_MAX_HIT_RADIUS_PX, DEFAULT_HIT_RADIUS_PX * max(0.5, s)))

    def get_paw_pixmap(self, *, facing_right: bool | None = None, target_size_px: int = 44) -> QPixmap:
        """Return a cached paw overlay pixmap for this pet's manifest and facing direction."""
        face = self._facing_right if facing_right is None else bool(facing_right)
        size = max(16, int(target_size_px))
        key = (face, size)
        cached = self._paw_cache.get(key)
        if cached is not None and not cached.isNull():
            return cached
        manifest = getattr(self._window, "manifest", None)
        pixmap = build_cat_paw_overlay_pixmap(manifest, facing_right=face, target_size_px=size)
        self._paw_cache[key] = pixmap
        return pixmap

    def local_catch_pos(self) -> tuple[float, float] | None:
        """Return the caught hotspot in window-local logical coordinates while holding."""
        if not self.is_holding or self._caught_global_pos is None:
            return None
        wx, wy, _ww, _wh = self._get_window_rect()
        return (self._caught_global_pos[0] - wx, self._caught_global_pos[1] - wy)

    def paint_overlay(self, painter: QPainter) -> None:
        """Paint the replacement arrow + paw overlay when holding, or sweat drop when missed."""
        if self._phase == "missed":
            _wx, _wy, ww, wh = self._get_window_rect()
            alpha = max(
                0,
                min(230, round((1.0 - self._missed_elapsed / DEFAULT_MISSED_DURATION_SEC) * 230)),
            )
            if alpha > 8:
                dx = ww * (0.66 if self._facing_right else 0.34)
                dy = wh * 0.24 + self._missed_elapsed * 14.0
                drop = QPainterPath()
                drop.moveTo(dx, dy - 8.0)
                drop.cubicTo(dx + 6.5, dy + 1.0, dx + 5.5, dy + 8.5, dx, dy + 8.5)
                drop.cubicTo(dx - 5.5, dy + 8.5, dx - 6.5, dy + 1.0, dx, dy - 8.0)
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(QPen(QColor(72, 134, 214, alpha), 1.4))
                painter.setBrush(QColor(156, 210, 255, alpha))
                painter.drawPath(drop)
                painter.restore()
            return
        if self._wand_mode:
            return
        local_pos = self.local_catch_pos()
        if local_pos is None:
            return
        paw = self.get_paw_pixmap(facing_right=self._facing_right)
        paint_paw_occlusion(
            painter,
            local_catch_x=local_pos[0],
            local_catch_y=local_pos[1],
            facing_right=self._facing_right,
            paw_pixmap=paw,
            scale=1.0,
        )

    def start(self, *, now: float | None = None) -> bool:
        """Start a mouse-chase round if preconditions are satisfied."""
        if self._is_low_disturbance_active():
            self._last_exit_reason = "low_disturbance_active"
            return False
        if self._get_window_scale() <= 0.0:
            self._last_exit_reason = "zero_scale"
            return False
        if not self._is_window_visible():
            self._last_exit_reason = "hidden"
            return False

        if self.is_active:
            if self._cursor_hold is not None:
                self._cursor_hold.release()
            self._restore_cursor()

        self._phase = "chasing"
        self._started_at = self._now(now)
        self._hold_started_at = None
        self._crouch_started_at = None
        self._pounce_started_at = None
        self._missed_started_at = None
        self._pounce_cooldown_until = 0.0
        self._pounce_aim_pos = None
        self._pounce_vx = 0.0
        self._pounce_vy = 0.0
        self._pounce_ground_y = None
        self._crouch_progress = 0.0
        self._missed_elapsed = 0.0
        self._caught_midair = False
        self._active_pounce_style = ""
        self._pounce_elapsed_sec = 0.0
        self._pounce_total_flight_sec = 0.55
        self._caught_global_pos = None
        self._last_exit_reason = None
        self._partner_pause_remaining_sec = 0.0
        self._partner_yield_dir = 0.0
        self._pause_autonomous()
        self._request_repaint()
        return True

    def _enter_holding(
        self,
        *,
        cx: float,
        cy: float,
        current_time: float,
        avail_rect: tuple[int, int, int, int],
        screen_geom: tuple[int, int, int, int] | None,
        screen_dpr: float,
        native_origin: tuple[int, int] | None,
        window_is_foreground: bool,
    ) -> bool:
        self._phase = "holding"
        self._hold_started_at = current_time
        self._caught_global_pos = (cx, cy)
        self._catches_count += 1

        self._set_window_state("stand")
        self._pause_autonomous()

        hold_acquired = False
        if not self._wand_mode:
            self._apply_blank_cursor()
            if self._enable_real_cursor_hold and self._cursor_hold is not None and window_is_foreground:
                hold_acquired = self._cursor_hold.acquire_at(
                    round(cx),
                    round(cy),
                    screen_geom=screen_geom if screen_geom is not None else avail_rect,
                    dpr=screen_dpr,
                    native_origin=native_origin,
                    window_is_foreground=window_is_foreground,
                )

        if self._on_catch is not None:
            self._on_catch(cx, cy)

        self._request_repaint()
        return hold_acquired

    def step(
        self,
        dt: float,
        cursor_global_pos: tuple[float, float],
        *,
        avail_rect: tuple[int, int, int, int],
        screen_dpr: float = 1.0,
        window_is_foreground: bool = True,
        now: float | None = None,
        screen_geom: tuple[int, int, int, int] | None = None,
        native_origin: tuple[int, int] | None = None,
    ) -> dict[str, Any]:
        """Advance one simulation tick of the mouse-chase state machine."""
        current_time = self._now(now)
        if self._phase == "idle":
            return {
                "phase": "idle",
                "action": "idle",
                "exit_reason": self._last_exit_reason,
            }

        # Guard live preconditions
        if self._is_low_disturbance_active():
            self.release("low_disturbance")
            return {"phase": "idle", "action": "exited", "exit_reason": "low_disturbance"}
        if self._get_window_scale() <= 0.0:
            self.release("zero_scale")
            return {"phase": "idle", "action": "exited", "exit_reason": "zero_scale"}
        if not self._is_window_visible():
            self.release("hidden")
            return {"phase": "idle", "action": "exited", "exit_reason": "hidden"}

        cx, cy = float(cursor_global_pos[0]), float(cursor_global_pos[1])
        ax, ay, aw, ah = (int(v) for v in avail_rect)
        bounds = screen_geom if screen_geom is not None else avail_rect
        bx, by, bw, bh = (int(v) for v in bounds)

        if self._phase == "holding":
            if not window_is_foreground:
                self.release("focus_loss")
                return {"phase": "idle", "action": "exited", "exit_reason": "focus_loss"}

            hold_start = self._hold_started_at if self._hold_started_at is not None else current_time
            elapsed = current_time - hold_start
            if elapsed >= self._hold_duration_sec:
                wx, wy, _ww, wh = self._get_window_rect()
                ground_y = float(ay + ah - wh)
                airborne = self._caught_midair and wy < ground_y - 4.0
                self._caught_midair = False
                self._spawn_catch_heart(count=3 if airborne else 1)
                if airborne:
                    if self._cursor_hold is not None:
                        self._cursor_hold.release()
                    self._restore_cursor()
                    self._caught_global_pos = None
                    self._hold_started_at = None
                    self._phase = "falling"
                    self._pounce_ground_y = ground_y
                    self._pounce_vy = 0.0
                    self._set_window_state("fall")
                    self._pause_autonomous()
                    self._request_repaint()
                    return {
                        "phase": "falling",
                        "action": "landing_after_catch",
                        "state": "fall",
                        "x": wx,
                        "y": wy,
                        "catches_count": self._catches_count,
                        "facing_right": self._facing_right,
                    }
                if self._continuous_mode:
                    if self._cursor_hold is not None:
                        self._cursor_hold.release()
                    self._restore_cursor()
                    self._caught_global_pos = None
                    self._hold_started_at = None
                    self._phase = "chasing"
                    self._pounce_cooldown_until = current_time + DEFAULT_POUNCE_COOLDOWN_SEC
                    self._set_window_state("stand")
                    self._pause_autonomous()
                    self._request_repaint()
                    return {
                        "phase": "chasing",
                        "action": "caught_completed",
                        "catches_count": self._catches_count,
                        "facing_right": self._facing_right,
                    }
                self.release("caught_completed")
                return {
                    "phase": "idle",
                    "action": "caught_completed",
                    "exit_reason": "caught_completed",
                    "catches_count": self._catches_count,
                }
            return {
                "phase": "holding",
                "action": "holding",
                "state": "stand",
                "caught_global_pos": self._caught_global_pos,
                "hold_remaining_sec": max(0.0, self._hold_duration_sec - elapsed),
                "facing_right": self._facing_right,
            }

        if self._phase == "falling":
            wx, wy, _ww, wh = self._get_window_rect()
            ground_y = float(ay + ah - wh)
            safe_dt = max(0.0, min(0.1, float(dt)))
            gravity = DEFAULT_POUNCE_GRAVITY_PX_PER_SEC2
            next_y = wy + self._pounce_vy * safe_dt + 0.5 * gravity * safe_dt * safe_dt
            self._pounce_vy += gravity * safe_dt
            if next_y >= ground_y:
                self._set_window_position(wx, ground_y)
                if self._continuous_mode:
                    self._pounce_vy = 0.0
                    self._pounce_ground_y = None
                    self._phase = "chasing"
                    self._pounce_cooldown_until = current_time + DEFAULT_POUNCE_COOLDOWN_SEC
                    self._set_window_state("stand")
                    self._pause_autonomous()
                    self._request_repaint()
                    return {
                        "phase": "chasing",
                        "action": "caught_completed",
                        "catches_count": self._catches_count,
                        "facing_right": self._facing_right,
                    }
                self.release("caught_completed")
                return {
                    "phase": "idle",
                    "action": "caught_completed",
                    "exit_reason": "caught_completed",
                    "catches_count": self._catches_count,
                }
            self._set_window_position(wx, next_y)
            self._request_repaint()
            return {
                "phase": "falling",
                "action": "landing_after_catch",
                "state": "fall",
                "x": wx,
                "y": next_y,
                "catches_count": self._catches_count,
                "facing_right": self._facing_right,
            }

        # Phases: chasing / crouching / pouncing / missed
        if not (bx <= cx <= bx + bw and by <= cy <= by + bh):
            self.release("left_screen")
            return {"phase": "idle", "action": "exited", "exit_reason": "left_screen"}

        if (current_time - self._started_at) > self._timeout_sec:
            self.release("timeout")
            return {"phase": "idle", "action": "exited", "exit_reason": "timeout"}

        wx, wy, ww, wh = self._get_window_rect()
        scale = self._get_window_scale()
        ground_y = float(ay + ah - wh)
        min_x = float(ax)
        max_x = max(min_x, float(ax + aw - ww))
        center_x = wx + ww * 0.5
        hit_radius = self.effective_hit_radius(scale)

        if self._phase == "missed":
            missed_start = self._missed_started_at if self._missed_started_at is not None else current_time
            elapsed = max(0.0, current_time - missed_start)
            self._missed_elapsed = elapsed
            if elapsed >= DEFAULT_MISSED_DURATION_SEC:
                self._phase = "chasing"
                self._missed_started_at = None
                self._missed_elapsed = 0.0
                self._pounce_cooldown_until = current_time + DEFAULT_POUNCE_COOLDOWN_SEC
                self._set_window_state("stand")
                self._pause_autonomous()
                self._request_repaint()
                return {
                    "phase": "chasing",
                    "action": "missed_recovered",
                    "state": "stand",
                    "x": wx,
                    "y": ground_y,
                    "misses_count": self._misses_count,
                    "facing_right": self._facing_right,
                }
            self._request_repaint()
            return {
                "phase": "missed",
                "action": "missed_sulk",
                "state": self._missed_pose_state(),
                "x": wx,
                "y": ground_y,
                "misses_count": self._misses_count,
                "missed_remaining_sec": max(0.0, DEFAULT_MISSED_DURATION_SEC - elapsed),
                "facing_right": self._facing_right,
            }

        if self._phase == "crouching":
            safe_dt_crouch = max(0.0, min(0.1, float(dt)))
            if self._pounce_stagger_delay_sec > 0.0:
                self._pounce_stagger_delay_sec = max(0.0, self._pounce_stagger_delay_sec - safe_dt_crouch)
                if self._crouch_started_at is not None:
                    self._crouch_started_at += safe_dt_crouch
            crouch_start = self._crouch_started_at if self._crouch_started_at is not None else current_time
            elapsed = max(0.0, current_time - crouch_start)
            self._crouch_progress = min(1.0, elapsed / DEFAULT_CROUCH_DURATION_SEC)
            # Track target during early crouch, then lock aim so fast player dodges succeed cleanly.
            if elapsed < DEFAULT_CROUCH_DURATION_SEC * 0.55 or self._pounce_aim_pos is None:
                self._pounce_aim_pos = (cx, cy)
                if abs(cx - center_x) > 1.0:
                    self._facing_right = cx >= center_x
            crouch_pose = self._pounce_pose_state() if self._is_directional_pounce_style() else "stand"
            self._set_window_state(crouch_pose)
            self._pause_autonomous()

            if elapsed >= DEFAULT_CROUCH_DURATION_SEC and self._pounce_stagger_delay_sec <= 0.0:
                aim_x, aim_y = self._pounce_aim_pos
                air_paw_anchor = (
                    float(self._paw_anchor_frac[0]) if self._paw_anchor_frac is not None else _DEFAULT_PAW_ANCHOR_RIGHT[0],
                    _MIDAIR_POUNCE_PAW_ANCHOR_Y,
                )
                paw_x, paw_y = compute_paw_tip_screen_pos(
                    wx,
                    ground_y,
                    ww,
                    wh,
                    facing_right=self._facing_right,
                    scale=scale,
                    paw_anchor_frac=air_paw_anchor,
                )
                gravity = DEFAULT_POUNCE_GRAVITY_PX_PER_SEC2
                apex_clearance = max(4.0, wh * 0.03)
                min_h_up = max(12.0, wh * 0.14)
                max_jump_h = max(min_h_up, wh * DEFAULT_MAX_POUNCE_HEIGHT_FACTOR)
                desired_peak_paw_y = max(float(ay) + wh * 0.12, min(paw_y, aim_y) - apex_clearance)
                h_up = max(min_h_up, min(max_jump_h, paw_y - desired_peak_paw_y))
                actual_peak_paw_y = paw_y - h_up
                vy = -math.sqrt(2.0 * gravity * h_up)
                if aim_y < actual_peak_paw_y:
                    # Target is above this cat's body-size max jump height: peak directly under target!
                    t_to_aim = -vy / gravity
                else:
                    h_down = max(8.0, aim_y - actual_peak_paw_y)
                    t_to_aim = (-vy / gravity) + math.sqrt(2.0 * h_down / gravity)
                max_vx = max(340.0, min(1100.0, wh * 5.2))
                vx = max(-max_vx, min(max_vx, (aim_x - paw_x) / max(0.16, t_to_aim)))

                self._phase = "pouncing"
                self._pounce_started_at = current_time
                self._pounce_vx = vx
                self._pounce_vy = vy
                self._pounce_ground_y = ground_y
                self._pounce_elapsed_sec = 0.0
                self._pounce_total_flight_sec = max(0.28, (-2.0 * vy) / gravity)
                self._crouch_progress = 0.0
                pose = self._pounce_pose_state()
                self._set_window_state(pose)
                self._pause_autonomous()
                self._request_repaint()
                return {
                    "phase": "pouncing",
                    "action": "pounce_launch",
                    "state": pose,
                    "pounce_style": self._active_pounce_style,
                    "x": wx,
                    "y": ground_y,
                    "aim_pos": (aim_x, aim_y),
                    "vx": vx,
                    "vy": vy,
                    "facing_right": self._facing_right,
                }

            self._request_repaint()
            return {
                "phase": "crouching",
                "action": "crouching",
                "state": crouch_pose,
                "pounce_style": self._active_pounce_style,
                "x": wx,
                "y": ground_y,
                "crouch_progress": self._crouch_progress,
                "aim_pos": self._pounce_aim_pos,
                "facing_right": self._facing_right,
            }

        if self._phase == "pouncing":
            safe_dt = max(0.0, min(0.08, float(dt)))
            self._pounce_elapsed_sec += safe_dt
            gravity = DEFAULT_POUNCE_GRAVITY_PX_PER_SEC2
            next_x = max(min_x, min(max_x, wx + self._pounce_vx * safe_dt))
            next_y = wy + self._pounce_vy * safe_dt + 0.5 * gravity * safe_dt * safe_dt
            self._pounce_vy += gravity * safe_dt

            if next_y < float(ay):
                next_y = float(ay)
                if self._pounce_vy < 0.0:
                    self._pounce_vy = 0.0

            if self._is_directional_pounce_style():
                pose = self._pounce_pose_state()
            else:
                pose = "fall" if self._pounce_vy > 110.0 else self._pounce_pose_state()
            self._set_window_state(pose)
            self._pause_autonomous()
            self._set_window_position(next_x, min(ground_y, next_y))

            air_paw_anchor = (
                float(self._paw_anchor_frac[0]) if self._paw_anchor_frac is not None else _DEFAULT_PAW_ANCHOR_RIGHT[0],
                _MIDAIR_POUNCE_PAW_ANCHOR_Y,
            )
            paw_air = compute_paw_tip_screen_pos(
                next_x,
                min(ground_y, next_y),
                ww,
                wh,
                facing_right=self._facing_right,
                scale=scale,
                paw_anchor_frac=air_paw_anchor,
            )
            dist_air = euclidean_distance_2d(paw_air, (cx, cy))
            pounce_radius = self._pounce_hit_radius(scale)
            if dist_air <= pounce_radius:
                self._caught_midair = True
                hold_acquired = self._enter_holding(
                    cx=cx,
                    cy=cy,
                    current_time=current_time,
                    avail_rect=avail_rect,
                    screen_geom=screen_geom,
                    screen_dpr=screen_dpr,
                    native_origin=native_origin,
                    window_is_foreground=window_is_foreground,
                )
                return {
                    "phase": "holding",
                    "action": "caught_midair",
                    "state": "stand",
                    "x": next_x,
                    "y": min(ground_y, next_y),
                    "paw_pos": paw_air,
                    "distance": dist_air,
                    "hit_radius": pounce_radius,
                    "caught_global_pos": self._caught_global_pos,
                    "cursor_hold_acquired": hold_acquired,
                    "facing_right": self._facing_right,
                }

            if next_y >= ground_y:
                # Dodged! Cat missed the pounce and lands sulking.
                self._set_window_position(next_x, ground_y)
                self._phase = "missed"
                self._missed_started_at = current_time
                self._missed_elapsed = 0.0
                self._misses_count += 1
                self._pounce_vx = 0.0
                self._pounce_vy = 0.0
                miss_pose = self._missed_pose_state()
                self._set_window_state(miss_pose)
                self._pause_autonomous()
                self._request_repaint()
                return {
                    "phase": "missed",
                    "action": "pounce_missed",
                    "state": miss_pose,
                    "x": next_x,
                    "y": ground_y,
                    "paw_pos": paw_air,
                    "distance": dist_air,
                    "misses_count": self._misses_count,
                    "facing_right": self._facing_right,
                }

            self._request_repaint()
            return {
                "phase": "pouncing",
                "action": "pouncing",
                "state": pose,
                "pounce_style": self._active_pounce_style,
                "x": next_x,
                "y": next_y,
                "paw_pos": paw_air,
                "distance": dist_air,
                "hit_radius": pounce_radius,
                "facing_right": self._facing_right,
            }

        # Phase == "chasing"
        safe_dt_chase = max(0.0, min(0.1, float(dt)))
        if self._pounce_stagger_delay_sec > 0.0:
            self._pounce_stagger_delay_sec = max(0.0, self._pounce_stagger_delay_sec - safe_dt_chase)

        if self._partner_pause_remaining_sec > 0.0:
            self._partner_pause_remaining_sec = max(0.0, self._partner_pause_remaining_sec - safe_dt_chase)
            if abs(cx - center_x) > 1.0:
                self._facing_right = cx >= center_x
            new_x = wx
            pose = "stand"
            if self._partner_yield_dir != 0.0 and abs(center_x - cx) < ww * 0.85:
                yield_step = self._chase_speed_px_per_sec * 0.55 * safe_dt_chase
                new_x = max(min_x, min(max_x, wx + self._partner_yield_dir * yield_step))
                if abs(new_x - wx) > 0.5:
                    pose = "walk_right" if new_x > wx else "walk_left"
            self._set_window_state(pose)
            self._pause_autonomous()
            self._set_window_position(new_x, ground_y)
            return {
                "phase": "chasing",
                "action": "partner_pause",
                "state": pose,
                "x": new_x,
                "y": ground_y,
                "pause_remaining_sec": self._partner_pause_remaining_sec,
                "facing_right": self._facing_right,
            }

        in_reach = cursor_is_in_ground_reach(
            cy, wy, wh, margin_above_px=self._ground_reach_margin_px
        )
        fx_right = self._paw_anchor_frac[0] if self._paw_anchor_frac is not None else _DEFAULT_PAW_ANCHOR_RIGHT[0]
        paw_right_x = wx + ww * fx_right
        paw_left_x = wx + ww * (1.0 - fx_right)

        if not in_reach or abs(self._target_x_offset_px) > 1e-3:
            if abs(cx - center_x) > 1.0:
                self._facing_right = cx >= center_x
        elif cx >= paw_right_x:
            self._facing_right = True
        elif cx <= paw_left_x:
            self._facing_right = False

        paw_pos = compute_paw_tip_screen_pos(
            wx,
            wy,
            ww,
            wh,
            facing_right=self._facing_right,
            scale=scale,
            paw_anchor_frac=self._paw_anchor_frac,
        )
        dist = euclidean_distance_2d(paw_pos, (cx, cy))

        if dist <= hit_radius:
            hold_acquired = self._enter_holding(
                cx=cx,
                cy=cy,
                current_time=current_time,
                avail_rect=avail_rect,
                screen_geom=screen_geom,
                screen_dpr=screen_dpr,
                native_origin=native_origin,
                window_is_foreground=window_is_foreground,
            )
            return {
                "phase": "holding",
                "action": "caught",
                "state": "stand",
                "x": wx,
                "y": wy,
                "paw_pos": paw_pos,
                "distance": dist,
                "hit_radius": hit_radius,
                "caught_global_pos": self._caught_global_pos,
                "cursor_hold_acquired": hold_acquired,
                "facing_right": self._facing_right,
            }

        if in_reach:
            if abs(self._target_x_offset_px) > 1e-3:
                flank_center = max(
                    min_x + ww * 0.5,
                    min(max_x + ww * 0.5, cx + self._target_x_offset_px),
                )
                dx_paw = flank_center - center_x
            else:
                dx_paw = cx - paw_pos[0]

            if abs(dx_paw) <= 1.5:
                self._set_window_state("stand")
                self._pause_autonomous()
                return {
                    "phase": "chasing",
                    "action": "waiting_under_cursor",
                    "state": "stand",
                    "x": wx,
                    "y": ground_y,
                    "paw_pos": paw_pos,
                    "distance": dist,
                    "hit_radius": hit_radius,
                    "facing_right": self._facing_right,
                }

            walk_state = "walk_right" if dx_paw > 0 else "walk_left"
            step_mag = min(abs(dx_paw), self._chase_speed_px_per_sec * max(0.0, float(dt)))
            candidate_x = wx + math.copysign(step_mag, dx_paw)
            new_x = max(min_x, min(max_x, candidate_x))

            self._set_window_state(walk_state)
            self._pause_autonomous()
            self._set_window_position(new_x, ground_y)

            paw_after = compute_paw_tip_screen_pos(
                new_x,
                ground_y,
                ww,
                wh,
                facing_right=self._facing_right,
                scale=scale,
                paw_anchor_frac=self._paw_anchor_frac,
            )
            dist_after = euclidean_distance_2d(paw_after, (cx, cy))
            if dist_after <= hit_radius:
                hold_acquired = self._enter_holding(
                    cx=cx,
                    cy=cy,
                    current_time=current_time,
                    avail_rect=avail_rect,
                    screen_geom=screen_geom,
                    screen_dpr=screen_dpr,
                    native_origin=native_origin,
                    window_is_foreground=window_is_foreground,
                )
                return {
                    "phase": "holding",
                    "action": "caught",
                    "state": "stand",
                    "x": new_x,
                    "y": ground_y,
                    "paw_pos": paw_after,
                    "distance": dist_after,
                    "hit_radius": hit_radius,
                    "caught_global_pos": self._caught_global_pos,
                    "cursor_hold_acquired": hold_acquired,
                    "facing_right": self._facing_right,
                }

            return {
                "phase": "chasing",
                "action": "chasing",
                "state": walk_state,
                "x": new_x,
                "y": ground_y,
                "paw_pos": paw_after,
                "distance": dist_after,
                "hit_radius": hit_radius,
                "facing_right": self._facing_right,
            }

        # Cursor is above ground reach: stalk horizontally into launch zone, then crouch & pounce!
        launch_horiz = max(ww * DEFAULT_POUNCE_LAUNCH_HORIZ_FACTOR, min(220.0, wh * 1.20))
        if abs(self._target_x_offset_px) > 1e-3:
            stalk_target_x = max(
                min_x + ww * 0.5,
                min(max_x + ww * 0.5, cx + self._target_x_offset_px),
            )
            dx_stalk = stalk_target_x - center_x
            flank_tol = max(12.0, ww * 0.25)
            needs_stalk = abs(dx_stalk) > flank_tol or abs(cx - center_x) > launch_horiz
            dx_center = dx_stalk if abs(dx_stalk) > flank_tol else (cx - center_x)
        else:
            dx_center = cx - center_x
            needs_stalk = abs(dx_center) > launch_horiz

        if needs_stalk:
            walk_state = "walk_right" if dx_center > 0 else "walk_left"
            if abs(self._target_x_offset_px) > 1e-3:
                step_cap = abs(dx_center)
            else:
                step_cap = max(0.0, abs(dx_center) - launch_horiz * 0.7)
            step_mag = min(step_cap, self._chase_speed_px_per_sec * 1.15 * max(0.0, float(dt)))
            new_x = max(min_x, min(max_x, wx + math.copysign(max(0.0, step_mag), dx_center)))
            self._set_window_state(walk_state)
            self._pause_autonomous()
            self._set_window_position(new_x, ground_y)
            return {
                "phase": "chasing",
                "action": "stalking_for_pounce",
                "state": walk_state,
                "x": new_x,
                "y": ground_y,
                "paw_pos": paw_pos,
                "distance": dist,
                "hit_radius": hit_radius,
                "facing_right": self._facing_right,
            }

        if current_time >= self._pounce_cooldown_until and self._pounce_stagger_delay_sec <= 0.0:
            self._phase = "crouching"
            self._crouch_started_at = current_time
            self._crouch_progress = 0.0
            self._pounce_aim_pos = (cx, cy)
            self._choose_pounce_style(abs(cx - center_x), max(1.0, (ground_y + wh * 0.5) - cy))
            crouch_pose = self._pounce_pose_state() if self._is_directional_pounce_style() else "stand"
            self._set_window_state(crouch_pose)
            self._pause_autonomous()
            self._request_repaint()
            return {
                "phase": "crouching",
                "action": "crouching",
                "state": crouch_pose,
                "pounce_style": self._active_pounce_style,
                "x": wx,
                "y": ground_y,
                "crouch_progress": 0.0,
                "aim_pos": self._pounce_aim_pos,
                "facing_right": self._facing_right,
            }

        self._set_window_state("stand")
        self._pause_autonomous()
        return {
            "phase": "chasing",
            "action": "waiting_stagger" if self._pounce_stagger_delay_sec > 0.0 else "waiting",
            "state": "stand",
            "x": wx,
            "y": ground_y,
            "paw_pos": paw_pos,
            "distance": dist,
            "hit_radius": hit_radius,
            "stagger_remaining_sec": self._pounce_stagger_delay_sec,
            "facing_right": self._facing_right,
        }

    def release(self, reason: str = "cancelled") -> None:
        """Unified idempotent release path used by completion and all abort triggers."""
        if self._cursor_hold is not None:
            self._cursor_hold.release()
        self._restore_cursor()

        if self._phase == "idle":
            return

        if (
            self._pounce_ground_y is not None
            and reason not in ("dragged", "hidden", "zero_scale", "window_closed")
        ):
            wx, wy, _ww, _wh = self._get_window_rect()
            if wy < self._pounce_ground_y - 2.0:
                self._set_window_position(wx, self._pounce_ground_y)

        self._phase = "idle"
        self._hold_started_at = None
        self._crouch_started_at = None
        self._pounce_started_at = None
        self._missed_started_at = None
        self._pounce_aim_pos = None
        self._pounce_vx = 0.0
        self._pounce_vy = 0.0
        self._pounce_ground_y = None
        self._crouch_progress = 0.0
        self._missed_elapsed = 0.0
        self._caught_midair = False
        self._active_pounce_style = ""
        self._pounce_elapsed_sec = 0.0
        self._pounce_total_flight_sec = 0.55
        self._pounce_stagger_delay_sec = 0.0
        self._partner_pause_remaining_sec = 0.0
        self._partner_yield_dir = 0.0
        self._caught_global_pos = None
        self._last_exit_reason = str(reason)

        if reason not in ("dragged", "hidden", "zero_scale", "window_closed"):
            self._set_window_state("stand")
        if reason not in ("dragged", "hidden", "zero_scale", "low_disturbance", "window_closed"):
            self._resume_autonomous()

        self._request_repaint()
        if self._on_finished is not None:
            self._on_finished(self._last_exit_reason)

    def stop(self, reason: str = "cancelled") -> None:
        """Alias for the unified ``release`` path."""
        self.release(reason)

    def handle_key_press(self, key: int | Qt.Key) -> bool:
        """Abort immediately on Escape while active."""
        if int(key) == int(Qt.Key.Key_Escape) and self.is_active:
            self.stop("escape")
            return True
        return False

    def handle_focus_loss(self) -> None:
        """Release cursor immediately if window loses foreground focus while holding."""
        if self.is_holding:
            self.stop("focus_loss")

    def handle_drag_started(self) -> None:
        """Exit game cleanly when the user starts dragging the pet."""
        if self.is_active:
            self.stop("dragged")

    def handle_hidden(self) -> None:
        """Exit game cleanly when the pet window is hidden."""
        if self.is_active:
            self.stop("hidden")

    def handle_scale_changed(self, scale: float) -> None:
        """Exit game cleanly when pet scale drops to 0%."""
        if self.is_active and float(scale) <= 0.0:
            self.stop("zero_scale")

    def handle_low_disturbance_changed(self, enabled: bool) -> None:
        """Exit game cleanly when low-disturbance mode is enabled."""
        if self.is_active and enabled:
            self.stop("low_disturbance")

    def handle_window_closed(self) -> None:
        """Exit game and guarantee cursor release on window close."""
        if self.is_active:
            self.stop("window_closed")
        elif self._cursor_hold is not None:
            self._cursor_hold.release()

    def should_swallow_mouse_event(self) -> bool:
        """Return True while holding so clicks are not forwarded to apps underneath."""
        return self.is_holding


class DualMouseChaseCoordinator:
    """Pure-logic coordinator for simultaneous multi-cat desktop chase & pounce.

    Assigns non-crossing left/right flanking offsets (default ``±0.55 * cat_w``),
    injects staggered pounce delays (default ``0.28~0.42s``) whenever one cat
    crouches or leaps so cats do not overlap in mid-air, and pauses/yields the
    partner cat briefly when either cat catches the target.
    """

    DEFAULT_FLANK_OFFSET_RATIO = 0.55
    DEFAULT_STAGGER_RANGE_SEC = (0.28, 0.42)
    DEFAULT_PARTNER_CATCH_PAUSE_SEC = 0.45

    def __init__(
        self,
        controllers: dict[str, MouseChaseController]
        | Sequence[tuple[str, MouseChaseController]]
        | None = None,
        *,
        flank_offset_ratio: float = DEFAULT_FLANK_OFFSET_RATIO,
        stagger_range_sec: tuple[float, float] = DEFAULT_STAGGER_RANGE_SEC,
        partner_catch_pause_sec: float = DEFAULT_PARTNER_CATCH_PAUSE_SEC,
        avail_rect: tuple[int, int, int, int] = (0, 0, 1920, 1040),
        rng: random.Random | None = None,
        on_catch: Callable[[str, float, float], None] | None = None,
    ) -> None:
        self._controllers: dict[str, MouseChaseController] = {}
        if controllers is not None:
            items = controllers.items() if isinstance(controllers, dict) else controllers
            for pet_id, ctrl in items:
                self._controllers[str(pet_id)] = ctrl

        self._flank_offset_ratio = max(0.0, float(flank_offset_ratio))
        lo, hi = float(stagger_range_sec[0]), float(stagger_range_sec[1])
        self._stagger_min_sec = max(0.0, min(lo, hi))
        self._stagger_max_sec = max(self._stagger_min_sec, max(lo, hi))
        self._partner_catch_pause_sec = max(0.0, float(partner_catch_pause_sec))
        self._default_avail_rect = avail_rect
        self._rng = rng if rng is not None else random.Random()
        self._on_catch = on_catch
        self._prev_phases: dict[str, str] = {}
        self._prev_catches: dict[str, int] = {
            pid: ctrl.catches_count for pid, ctrl in self._controllers.items()
        }

    @property
    def pet_ids(self) -> list[str]:
        return list(self._controllers.keys())

    @property
    def is_active(self) -> bool:
        return any(ctrl.is_active for ctrl in self._controllers.values())

    def add_pet(self, pet_id: str, controller: MouseChaseController) -> None:
        pid = str(pet_id)
        self._controllers[pid] = controller
        self._prev_catches[pid] = controller.catches_count
        self._prev_phases[pid] = controller.phase

    def remove_pet(self, pet_id: str) -> None:
        pid = str(pet_id)
        ctrl = self._controllers.pop(pid, None)
        if ctrl is not None:
            ctrl.target_x_offset_px = 0.0
            ctrl.pounce_stagger_delay_sec = 0.0
        self._prev_catches.pop(pid, None)
        self._prev_phases.pop(pid, None)

    def _draw_stagger_sec(self) -> float:
        if self._stagger_max_sec <= self._stagger_min_sec:
            return self._stagger_min_sec
        return self._rng.uniform(self._stagger_min_sec, self._stagger_max_sec)

    def on_cat_caught(
        self,
        pet_id: str,
        *,
        catch_x: float | None = None,
        catch_y: float | None = None,
        now: float | None = None,
    ) -> None:
        """Notify coordinator that ``pet_id`` caught the target; partner cats pause & yield."""
        catcher = self._controllers.get(str(pet_id))
        cx = catch_x
        cy = catch_y
        if catcher is not None and (cx is None or cy is None):
            pos = catcher.caught_global_pos
            if pos is not None:
                cx = pos[0] if cx is None else cx
                cy = pos[1] if cy is None else cy

        for other_id, other_ctrl in self._controllers.items():
            if other_id == str(pet_id) or not other_ctrl.is_active:
                continue
            other_ctrl.react_to_partner_catch(
                self._partner_catch_pause_sec,
                yield_away_from_x=cx,
                now=now,
            )

        if self._on_catch is not None and cx is not None and cy is not None:
            self._on_catch(str(pet_id), float(cx), float(cy))

    def _assign_flank_offsets(
        self,
        active_items: list[tuple[str, MouseChaseController]],
        cursor_x: float,
        cursor_y: float,
        avail_rect: tuple[int, int, int, int],
        avail_rects: dict[str, tuple[int, int, int, int]] | None = None,
    ) -> None:
        if len(active_items) <= 1:
            for _pid, ctrl in active_items:
                ctrl.target_x_offset_px = 0.0
            return

        rects = {pid: ctrl.get_cat_rect() for pid, ctrl in active_items}
        centers = {pid: r[0] + r[2] * 0.5 for pid, r in rects.items()}
        order_index = {pid: idx for idx, (pid, _ctrl) in enumerate(active_items)}

        # Sort left-to-right by current center X so cats never cross over unnecessarily.
        sorted_ids = sorted(
            (pid for pid, _ in active_items),
            key=lambda pid: (centers[pid], order_index[pid]),
        )

        # Check whether cursor is in ground reach (always measured from floor ground_y, not airborne y).
        def _is_ground_target(pid: str) -> bool:
            rect = avail_rects[pid] if avail_rects is not None and pid in avail_rects else avail_rect
            ground_y = float(rect[1] + rect[3] - rects[pid][3])
            return cursor_is_in_ground_reach(cursor_y, ground_y, rects[pid][3])

        any_in_ground = any(_is_ground_target(pid) for pid in sorted_ids)

        if not any_in_ground:
            # High target: assign symmetric left/right flanking offsets for opposing leap arcs.
            mid = (len(sorted_ids) - 1) * 0.5
            for idx, pid in enumerate(sorted_ids):
                ctrl = self._controllers[pid]
                cat_w = float(rects[pid][2])
                sign = -1.0 if idx < mid else (1.0 if idx > mid else 0.0)
                ctrl.target_x_offset_px = sign * self._flank_offset_ratio * cat_w
        else:
            # Ground target: closest cat strikes directly (offset 0), others flank cleanly.
            closest_pid = min(
                sorted_ids,
                key=lambda pid: (abs(centers[pid] - cursor_x), order_index[pid]),
            )
            mid = (len(sorted_ids) - 1) * 0.5
            for idx, pid in enumerate(sorted_ids):
                ctrl = self._controllers[pid]
                if pid == closest_pid:
                    ctrl.target_x_offset_px = 0.0
                else:
                    cat_w = float(rects[pid][2])
                    sign = -1.0 if idx < mid else 1.0
                    ctrl.target_x_offset_px = sign * self._flank_offset_ratio * cat_w

    def step(
        self,
        cursor_x: float,
        cursor_y: float,
        dt: float,
        *,
        avail_rect: tuple[int, int, int, int] | None = None,
        avail_rects: dict[str, tuple[int, int, int, int]] | None = None,
        screen_dpr: float = 1.0,
        window_is_foreground: bool = True,
        now: float | None = None,
        screen_geom: tuple[int, int, int, int] | None = None,
        native_origin: tuple[int, int] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Advance all active cats one tick with flank coordination and staggered pounces."""
        cx, cy = float(cursor_x), float(cursor_y)
        active_items = [
            (pid, ctrl) for pid, ctrl in self._controllers.items() if ctrl.is_active
        ]
        if not active_items:
            return {}

        effective_rect = avail_rect if avail_rect is not None else self._default_avail_rect
        self._assign_flank_offsets(active_items, cx, cy, effective_rect, avail_rects)

        # Step closer cat first so it claims the lead pounce cleanly.
        active_items.sort(
            key=lambda item: abs((item[1].get_cat_rect()[0] + item[1].get_cat_rect()[2] * 0.5) - cx)
        )

        results: dict[str, dict[str, Any]] = {}
        caught_this_tick: list[tuple[str, float, float]] = []

        for pid, ctrl in active_items:
            prev_phase = self._prev_phases.get(pid, ctrl.phase)
            prev_catches = self._prev_catches.get(pid, ctrl.catches_count)

            rect = (
                avail_rects[pid]
                if avail_rects is not None and pid in avail_rects
                else (avail_rect if avail_rect is not None else self._default_avail_rect)
            )
            res = ctrl.step(
                dt,
                (cx, cy),
                avail_rect=rect,
                screen_dpr=screen_dpr,
                window_is_foreground=window_is_foreground,
                now=now,
                screen_geom=screen_geom,
                native_origin=native_origin,
            )
            results[pid] = res

            curr_phase = ctrl.phase
            self._prev_phases[pid] = curr_phase

            # Detect transition into crouching/pouncing -> stagger sibling cats!
            entered_jump = curr_phase in ("crouching", "pouncing") and prev_phase not in (
                "crouching",
                "pouncing",
            )
            if entered_jump:
                for other_id, other_ctrl in active_items:
                    if other_id == pid or not other_ctrl.is_active:
                        continue
                    if (
                        not other_ctrl.is_airborne
                        and not other_ctrl.is_holding
                        and not other_ctrl.is_crouching
                        and other_ctrl.pounce_stagger_delay_sec <= 0.0
                    ):
                        other_ctrl.inject_pounce_stagger(self._draw_stagger_sec())

            # Detect catch event on this tick
            if ctrl.catches_count > prev_catches:
                self._prev_catches[pid] = ctrl.catches_count
                catch_pos = ctrl.caught_global_pos or (cx, cy)
                caught_this_tick.append((pid, float(catch_pos[0]), float(catch_pos[1])))

        for pid, catch_x, catch_y in caught_this_tick:
            self.on_cat_caught(pid, catch_x=catch_x, catch_y=catch_y, now=now)

        return results
