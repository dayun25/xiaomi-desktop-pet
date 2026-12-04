"""Frameless transparent always-on-top desktop pet window for XiaoMi."""

from __future__ import annotations

import ctypes
import ctypes.util
import math
import random
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRegion,
    QShowEvent,
)
from PyQt6.QtWidgets import QWidget

from app.accessories import get_accessory_spec, paint_accessory
from app.behaviors import BehaviorDecision, BehaviorScheduler, affection_response_level
from app.config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_STATE_PATH,
    SCALE_PCT_MAX,
    SCALE_PCT_MIN,
    UserConfig,
    pct_to_scale,
    scale_to_pct,
)
from app.edge_hide import (
    ANCHOR_BOTTOM_LEFT,
    ANCHOR_BOTTOM_RIGHT,
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    CORNER_ANCHORS,
    EDGE_ANCHORS,
    EdgeHidePlacement,
    blocked_edges_for_screen,
    choose_nearest_free_anchor,
    compute_edge_hide_placement,
    compute_visible_mask_local,
    ease_in_out_cubic,
    ease_out_cubic,
    peek_tilt_degrees,
    peek_tilt_pivot_local,
    resolve_non_overlapping_side_y,
    should_snap_to_edge_on_drop,
)
from app.models import PetManifest, PetState, StateSpec
from app.mouse_chase import MouseChaseController, is_escape_key_pressed
from app.silhouette import compute_screen_body_rect, get_manifest_silhouette
from app.win_cursor_hold import WinCursorHold
from app.window_perch import (
    ExternalWindowRect,
    PerchState,
    enumerate_visible_windows,
    find_perch_candidate,
    resolve_perch_follow,
)

DRAG_THRESHOLD_PX = 6.0
GRAVITY_PX_PER_SEC2 = 1800.0
BOUNCE_RESTITUTION = 0.28
MIN_BOUNCE_SPEED = 220.0
MOTION_INTERVAL_MS = 20
DECAY_INTERVAL_MS = 5 * 60 * 1000


_MACOS_OBJC_BRIDGE: dict[str, object] | None = None
_NS_WINDOW_COLLECTION_BEHAVIOR_DEFAULT = 0
_NS_WINDOW_COLLECTION_BEHAVIOR_CAN_JOIN_ALL_SPACES = 1 << 0


def _get_macos_objc_bridge() -> dict[str, object] | None:
    """Lazily load and cache macOS Objective-C runtime bindings with explicit arm64-safe signatures."""
    global _MACOS_OBJC_BRIDGE
    if _MACOS_OBJC_BRIDGE is not None:
        return _MACOS_OBJC_BRIDGE
    try:
        lib_path = ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib"
        objc = ctypes.CDLL(lib_path)
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p

        _MACOS_OBJC_BRIDGE = {
            "sel_window": objc.sel_registerName(b"window"),
            "sel_set_has_shadow": objc.sel_registerName(b"setHasShadow:"),
            "sel_invalidate_shadow": objc.sel_registerName(b"invalidateShadow"),
            "sel_set_collection_behavior": objc.sel_registerName(b"setCollectionBehavior:"),
            "msg_get_window": ctypes.CFUNCTYPE(
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
            )(("objc_msgSend", objc)),
            "msg_set_bool": ctypes.CFUNCTYPE(
                None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool
            )(("objc_msgSend", objc)),
            "msg_void": ctypes.CFUNCTYPE(
                None, ctypes.c_void_p, ctypes.c_void_p
            )(("objc_msgSend", objc)),
            "msg_set_ulong": ctypes.CFUNCTYPE(
                None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong
            )(("objc_msgSend", objc)),
        }
        return _MACOS_OBJC_BRIDGE
    except Exception:
        return None


def _configure_macos_window(widget: QWidget, *, join_all_spaces: bool | None = None) -> None:
    """Disable native macOS NSWindow shadow (prevents stale silhouette ghosts) and tune Space behavior."""
    if sys.platform != "darwin":
        return
    if QGuiApplication.platformName().lower() != "cocoa":
        return
    bridge = _get_macos_objc_bridge()
    if bridge is None:
        return
    try:
        ns_view = int(widget.winId())
        if not ns_view:
            return
        ns_window = bridge["msg_get_window"](ns_view, bridge["sel_window"])  # type: ignore[operator]
        if not ns_window:
            return
        bridge["msg_set_bool"](ns_window, bridge["sel_set_has_shadow"], False)  # type: ignore[operator]
        bridge["msg_void"](ns_window, bridge["sel_invalidate_shadow"])  # type: ignore[operator]
        if join_all_spaces is not None:
            behavior = (
                _NS_WINDOW_COLLECTION_BEHAVIOR_CAN_JOIN_ALL_SPACES
                if join_all_spaces
                else _NS_WINDOW_COLLECTION_BEHAVIOR_DEFAULT
            )
            bridge["msg_set_ulong"](  # type: ignore[operator]
                ns_window, bridge["sel_set_collection_behavior"], behavior
            )
    except Exception:
        pass


def _default_ui_font_family() -> str:
    if sys.platform == "darwin":
        return "PingFang SC"
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    return "Sans Serif"


@dataclass
class _HeartParticle:
    x: float
    y: float
    vx: float
    vy: float
    size: float
    age: float = 0.0
    lifetime: float = 1.15
    kind: str = "pink_hearts"  # "pink_hearts" | "gold_stars" | "sakura_petals" | "rainbow_hearts" | "spark"
    color_idx: int = 0
    angle_deg: float = 0.0


@dataclass
class _HideSlideAnim:
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    duration: float
    elapsed: float = 0.0
    from_peek: float = 0.0
    to_peek: float = 0.0
    easing: str = "out"  # "out" | "in_out"
    on_complete: str = "settle"  # "settle" | "recall_walk"


class SpeechBubble(QWidget):
    """Lightweight non-focus-stealing speech bubble positioned above XiaoMi."""

    def __init__(self, always_on_top: bool = True) -> None:
        super().__init__(None)
        self._text = ""
        self._opacity = 1.0
        self._always_on_top = always_on_top

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._apply_window_flags()

        self._font = QFont(_default_ui_font_family(), 9)
        self._font.setStyleHint(QFont.StyleHint.SansSerif)

        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._start_fade)

        self._fade_timer = QTimer(self)
        self._fade_timer.setInterval(30)
        self._fade_timer.timeout.connect(self._step_fade)

    @property
    def text(self) -> str:
        return self._text

    def _apply_window_flags(self) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def _sync_macos_window(self) -> None:
        if self.isVisible():
            _configure_macos_window(self)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        _configure_macos_window(self)
        if sys.platform == "darwin":
            QTimer.singleShot(0, self._sync_macos_window)

    def set_always_on_top(self, enabled: bool) -> None:
        self._always_on_top = enabled
        was_visible = self.isVisible()
        self._apply_window_flags()
        if was_visible:
            self.show()

    def show_message(
        self,
        text: str,
        anchor_rect: QRect,
        screen_bounds: QRect,
        duration_ms: int = 3400,
    ) -> None:
        if not text:
            return
        self._text = text
        self._fade_timer.stop()
        self._hold_timer.stop()

        metrics = QFontMetrics(self._font)
        max_text_width = 230
        text_rect = metrics.boundingRect(
            0,
            0,
            max_text_width,
            200,
            int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
            text,
        )
        pad_x = 14
        pad_y = 8
        shadow_margin = 6
        width = max(72, text_rect.width() + pad_x * 2 + shadow_margin * 2)
        height = max(34, text_rect.height() + pad_y * 2 + shadow_margin * 2)
        self.resize(width, height)

        self._opacity = 1.0
        self.setWindowOpacity(1.0)
        self.reposition(anchor_rect, screen_bounds)
        self.show()
        self.update()

        hold_ms = max(400, duration_ms - 450)
        self._hold_timer.start(hold_ms)

    def reposition(self, anchor_rect: QRect, screen_bounds: QRect) -> None:
        if not self._text:
            return
        target_x = anchor_rect.center().x() - self.width() // 2
        target_y = anchor_rect.top() - self.height() + 4

        min_x = screen_bounds.left() + 4
        max_x = max(min_x, screen_bounds.right() - self.width() - 4)
        min_y = screen_bounds.top() + 4
        max_y = max(min_y, screen_bounds.bottom() - self.height() - 4)

        clamped_x = max(min_x, min(max_x, target_x))
        clamped_y = max(min_y, min(max_y, target_y))
        self.move(clamped_x, clamped_y)

    def _start_fade(self) -> None:
        self._fade_timer.start()

    def _step_fade(self) -> None:
        self._opacity = max(0.0, self._opacity - 0.08)
        self.setWindowOpacity(self._opacity)
        if self._opacity <= 0.01:
            self._fade_timer.stop()
            self.hide()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if not self._text:
            return
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        margin = 6
        box = QRectF(
            margin,
            margin,
            max(10, self.width() - margin * 2),
            max(10, self.height() - margin * 2),
        )

        # Soft subtle drop shadow layers (safe in both Windows & offscreen backends)
        for expand, alpha in ((3.0, 18), (1.5, 28)):
            shadow_rect = box.adjusted(-expand, -expand + 1.5, expand, expand + 2.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(45, 35, 30, alpha))
            painter.drawRoundedRect(shadow_rect, 12.0, 12.0)

        painter.setBrush(QColor(255, 253, 250, 240))
        painter.setPen(QPen(QColor(180, 165, 155, 110), 1.0))
        painter.drawRoundedRect(box, 11.0, 11.0)

        painter.setFont(self._font)
        painter.setPen(QColor(60, 48, 42))
        text_box = box.adjusted(10, 4, -10, -4)
        painter.drawText(
            text_box,
            int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
            self._text,
        )


class PetWindow(QWidget):
    """Frameless transparent always-on-top window rendering XiaoMi."""

    state_changed = pyqtSignal(str)
    pet_stats_changed = pyqtSignal()
    context_menu_requested = pyqtSignal(QPoint)
    visibility_changed = pyqtSignal(bool)
    scale_changed = pyqtSignal(int)
    drag_started = pyqtSignal()
    fed = pyqtSignal(str)
    patted = pyqtSignal()
    begged = pyqtSignal()
    user_interacted = pyqtSignal(str)
    hide_state_changed = pyqtSignal(str)
    mouse_game_finished = pyqtSignal(str)

    def __init__(
        self,
        manifest: PetManifest,
        config: UserConfig | None = None,
        pet_state: PetState | None = None,
        scheduler: BehaviorScheduler | None = None,
        config_path: Path = DEFAULT_CONFIG_PATH,
        state_path: Path = DEFAULT_STATE_PATH,
        *,
        pet_id: str = "xiaomi",
        corner_offset_x: int = 32,
    ) -> None:
        super().__init__(None)
        self.pet_id = pet_id.strip() or "xiaomi"
        self.corner_offset_x = max(16, int(corner_offset_x))
        self.manifest = manifest
        self.config = config if config is not None else UserConfig(scale=manifest.default_scale)
        self.pet_state = pet_state if pet_state is not None else PetState()
        self.scheduler = (
            scheduler
            if scheduler is not None
            else BehaviorScheduler(
                available_states=manifest.states.keys(),
                pet_name=manifest.pet_name,
            )
        )
        self.config_path = Path(config_path)
        self.state_path = Path(state_path)

        self._scale_pct: int = self.config.get_pet_scale_pct(self.pet_id, manifest.default_scale)
        self._scale: float = pct_to_scale(self._scale_pct)
        self._raw_pixmaps: dict[Path, QPixmap] = {}
        self._scaled_cache: dict[tuple[str, int, int, float], QPixmap] = {}

        self._current_state_name: str = "stand"
        self._current_spec: StateSpec = self.manifest.resolve_state("stand")
        self._frame_index: int = 0
        self._repeat_remaining: int = 1

        # Block 00 autonomous scheduling state
        self._autonomous_expiry_at: float = float("inf")
        self._autonomous_paused: bool = False
        self._autonomous_walk_target_x: float | None = None

        # Block 01/02 social override state (single physics update path)
        self._social_override_active: bool = False
        self._social_override_state: str | None = None
        self._social_override_speed: float = 0.0
        self._social_override_target_x: float | None = None
        self._social_pending_grounded_stop: bool = False
        self._social_pending_resume_autonomous: bool = False
        self._social_facing_flip: bool = False
        self._duo_temporarily_hidden: bool = False

        # Block 06 edge/corner hide state & smooth transition animation
        self._hide_anchor: str | None = None
        self._hide_target_y: int | None = None
        self._is_peeking: bool = False
        self._last_hide_placement: EdgeHidePlacement | None = None
        self._hide_approach_phase: str = ""  # "" | "walking" | "sliding" | "recall_sliding" | "recall_walking"
        self._hide_walk_target_x: float | None = None
        self._hide_slide_anim: _HideSlideAnim | None = None
        self._peek_progress: float = 0.0
        self._recall_walk_target_x: float | None = None
        self._recall_walk_dir: str = ""

        # v1.4.0 UX: click-through, fade animations, accessory overlay, window-top perching, same-side stacking
        self._click_through: bool = not bool(self.config.touch_interactive)
        self._fade_anim: QPropertyAnimation | None = None
        self._fade_token: int = 0
        self._accessory_id: str = self.config.get_pet_accessory_id(self.pet_id)
        self._perch_state: PerchState | None = None
        self._exclude_hwnds_provider: Callable[[], Collection[int]] | None = None
        self._external_windows_provider: Callable[[], Sequence[ExternalWindowRect]] | None = None
        self._side_occupied_ranges_provider: Callable[[str], Sequence[tuple[int, int]]] | None = None
        self._external_chase_driver: bool = False

        # Block 07 low-disturbance mode state
        self._low_disturbance: bool = bool(self.config.low_disturbance_mode)
        self._dnd_anchor: str | None = None
        self._pending_dnd_settle: bool = False

        # Block 03/04 mouse-chase mini-game & cursor hold
        walk_metrics = get_manifest_silhouette(self.manifest, "walk_right")
        self._cursor_hold = WinCursorHold(enabled=True)
        self._escape_key_poller = is_escape_key_pressed
        self.mouse_chase = MouseChaseController(
            self,
            cursor_hold=self._cursor_hold,
            on_finished=self._on_mouse_chase_finished,
            paw_anchor_frac=walk_metrics.paw_anchor_frac,
        )

        # Gesture & physics state
        self._left_pressed = False
        self._dragging = False
        self._suppress_next_release = False
        self._press_global_pos = QPoint()
        self._drag_offset = QPoint()
        self._pos_x: float = 0.0
        self._pos_y: float = 0.0
        self._fall_start_y: float = 0.0
        self._fall_vy: float = 0.0
        self._bounce_count: int = 0

        # Floating heart particles
        self._hearts: list[_HeartParticle] = []
        self._fx_rng = random.Random()

        # Window setup (set translucent attribute before applying flags / creating native window)
        self.setWindowTitle(self.manifest.pet_name)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._apply_window_flags()
        self.setMouseTracking(True)

        self.bubble = SpeechBubble(always_on_top=self.config.always_on_top)

        # Timers
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self.advance_frame)

        self._motion_timer = QTimer(self)
        self._motion_timer.setInterval(MOTION_INTERVAL_MS)
        self._motion_timer.timeout.connect(self._on_motion_tick)

        self._behavior_timer = QTimer(self)
        self._behavior_timer.setSingleShot(True)
        self._behavior_timer.timeout.connect(self._on_autonomous_tick)

        self._return_timer = QTimer(self)
        self._return_timer.setSingleShot(True)
        self._return_timer.timeout.connect(self._return_to_stand)

        self._social_stop_timer = QTimer(self)
        self._social_stop_timer.setSingleShot(True)
        self._social_stop_timer.timeout.connect(self._finish_grounded_social_stop)

        self._peek_timer = QTimer(self)
        self._peek_timer.setSingleShot(True)
        self._peek_timer.timeout.connect(self._on_auto_peek_timeout)

        self._peek_tuck_timer = QTimer(self)
        self._peek_tuck_timer.setSingleShot(True)
        self._peek_tuck_timer.timeout.connect(self.tuck_back_to_edge)

        self._dnd_return_timer = QTimer(self)
        self._dnd_return_timer.setSingleShot(True)
        self._dnd_return_timer.timeout.connect(self._settle_for_low_disturbance)

        self._perch_timer = QTimer(self)
        self._perch_timer.setInterval(66)  # ~15 Hz window-top follow polling
        self._perch_timer.timeout.connect(self._on_perch_follow_tick)

        self._decay_timer = QTimer(self)
        self._decay_timer.setInterval(DECAY_INTERVAL_MS)
        self._decay_timer.timeout.connect(self._on_decay_tick)
        self._decay_timer.start()

        # Initial sizing, positioning, and animation start (defer show() to caller)
        self._resize_for_scale(keep_anchor=False)
        self._restore_initial_position()
        self.set_state("stand")

    @property
    def current_state(self) -> str:
        return self._current_state_name

    @property
    def current_spec(self) -> StateSpec:
        return self._current_spec

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def scale_pct(self) -> int:
        return self._scale_pct

    @property
    def hearts_count(self) -> int:
        return len(self._hearts)

    @property
    def is_dragging(self) -> bool:
        return self._dragging

    @property
    def hide_anchor(self) -> str | None:
        return self._hide_anchor

    @property
    def is_edge_hidden(self) -> bool:
        return self._hide_anchor in EDGE_ANCHORS

    @property
    def is_corner_hidden(self) -> bool:
        return self._hide_anchor in CORNER_ANCHORS

    @property
    def is_peeking(self) -> bool:
        return self._is_peeking

    @property
    def peek_progress(self) -> float:
        return self._peek_progress

    def current_peek_tilt_degrees(self) -> float:
        if self._hide_anchor not in EDGE_ANCHORS or self._peek_progress <= 0.0:
            return 0.0
        return peek_tilt_degrees(self._hide_anchor, self._peek_progress)

    @property
    def is_in_mouse_game(self) -> bool:
        return self.mouse_chase.is_active

    @property
    def low_disturbance_mode(self) -> bool:
        return self._low_disturbance

    @property
    def autonomous_expiry_at(self) -> float:
        return self._autonomous_expiry_at

    @property
    def social_facing_flip(self) -> bool:
        return self._social_facing_flip

    def set_social_facing_flip(self, flip_x: bool) -> None:
        """Mirror the drawn cat sprite horizontally for Plan 1 face-to-face social scenes."""
        flag = bool(flip_x)
        if self._social_facing_flip != flag:
            self._social_facing_flip = flag
            self.update()

    @property
    def is_duo_hidden(self) -> bool:
        return self._duo_temporarily_hidden

    @property
    def is_click_through(self) -> bool:
        return self._click_through

    @property
    def accessory_id(self) -> str:
        return self._accessory_id

    @property
    def perch_state(self) -> PerchState | None:
        return self._perch_state

    @property
    def is_perched(self) -> bool:
        return self._perch_state is not None

    def set_accessory(self, accessory_id: str, *, persist: bool = True) -> str:
        """Set the active vector sticker accessory for this cat and repaint."""
        resolved = get_accessory_spec(accessory_id).id
        self._accessory_id = resolved
        if persist:
            self.config.set_pet_accessory_id(self.pet_id, resolved)
            self.save_config()
        self.update()
        return resolved

    def set_click_through(self, enabled: bool) -> None:
        """Toggle OS-level click-through (`WindowTransparentForInput`) safely."""
        new_value = bool(enabled)
        has_flag = bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        if self._click_through == new_value and has_flag == new_value:
            return
        self._click_through = new_value
        was_visible = self.isVisible()
        current_opacity = float(self.windowOpacity())
        self._apply_window_flags()
        if was_visible:
            self.setWindowOpacity(current_opacity)
            self.show()

    def _cancel_fade_animation(self) -> None:
        """Cancel any active opacity animation and invalidate pending callbacks."""
        self._fade_token += 1
        anim = self._fade_anim
        self._fade_anim = None
        if anim is not None:
            try:
                anim.finished.disconnect()
            except (TypeError, RuntimeError):
                pass
            anim.stop()
            anim.deleteLater()

    def fade_in(self, duration_ms: int = 150) -> None:
        """Smoothly fade window opacity to 1.0 over `duration_ms` (offscreen-safe)."""
        self._cancel_fade_animation()
        token = self._fade_token
        dur = max(0, int(duration_ms))

        if dur == 0:
            self.setWindowOpacity(1.0)
            if not self.isVisible():
                self.show()
            return

        current_opacity = max(0.0, min(1.0, float(self.windowOpacity())))
        if self.isVisible() and current_opacity < 0.99:
            start_val = current_opacity
        else:
            start_val = 0.0
            self.setWindowOpacity(0.0)
            if not self.isVisible():
                self.show()

        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(dur)
        anim.setStartValue(start_val)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _on_done() -> None:
            if token != self._fade_token:
                return
            self._fade_anim = None
            self.setWindowOpacity(1.0)

        anim.finished.connect(_on_done)
        self._fade_anim = anim
        anim.start()

    def fade_out(
        self,
        duration_ms: int = 150,
        on_finished: Callable[[], None] | None = None,
    ) -> None:
        """Smoothly fade window opacity to 0.0, hide window, then invoke `on_finished`."""
        self._cancel_fade_animation()
        token = self._fade_token
        dur = max(0, int(duration_ms))

        def _complete() -> None:
            if token != self._fade_token:
                return
            self._fade_anim = None
            self.hide()
            self.setWindowOpacity(1.0)
            if on_finished is not None:
                on_finished()

        current_opacity = max(0.0, min(1.0, float(self.windowOpacity())))
        if dur == 0 or not self.isVisible() or current_opacity <= 0.01:
            _complete()
            return

        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(dur)
        anim.setStartValue(current_opacity)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.InCubic)
        anim.finished.connect(_complete)
        self._fade_anim = anim
        anim.start()

    def set_duo_hidden(self, hidden: bool, *, fade_duration_ms: int = 0) -> None:
        """Temporarily hide or restore this solo window for a Plan 2 combined Duo Easter scene.

        Does NOT modify `config.is_pet_visible(pet_id)` and does NOT emit `visibility_changed`.
        """
        flag = bool(hidden)
        dur = max(0, int(fade_duration_ms))
        if flag:
            self._duo_temporarily_hidden = True
            self.clear_perch_state()
            self._dragging = False
            self._left_pressed = False
            self._social_facing_flip = False
            self.pause_autonomous_behavior()
            if self.bubble.isVisible():
                self.bubble.hide()
            if dur > 0:
                self.fade_out(dur)
            else:
                self._cancel_fade_animation()
                self.hide()
                self.setWindowOpacity(1.0)
        else:
            self._duo_temporarily_hidden = False
            if self.config.is_pet_visible(self.pet_id, default=True) and self._scale_pct > 0:
                if dur > 0:
                    self.fade_in(dur)
                else:
                    self._cancel_fade_animation()
                    self.setWindowOpacity(1.0)
                    self.show()
                if not self._low_disturbance:
                    self.resume_autonomous_behavior()
                self._sync_motion_timer()

    def _apply_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
        if sys.platform != "darwin":
            flags |= Qt.WindowType.Tool
        if self.config.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self._click_through:
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)

    def _sync_macos_window(self) -> None:
        if self.isVisible():
            _configure_macos_window(self, join_all_spaces=self.config.always_on_top)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        _configure_macos_window(self, join_all_spaces=self.config.always_on_top)
        if sys.platform == "darwin":
            QTimer.singleShot(0, self._sync_macos_window)
        if not self._is_autonomous_blocked() and not self._behavior_timer.isActive():
            self._schedule_autonomous_timer(
                self.scheduler.sample_duration(self._current_state_name)
            )

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._behavior_timer.stop()
        self._autonomous_expiry_at = float("inf")
        self._peek_timer.stop()
        self._peek_tuck_timer.stop()
        self.mouse_chase.handle_hidden()
        super().hideEvent(event)

    def _target_window_size(self, scale: float) -> tuple[int, int]:
        base_w, base_h = self.manifest.canvas_size
        if scale <= 0.0:
            return (1, 1)
        return (
            max(1, round(base_w * scale)),
            max(1, round(base_h * scale)),
        )

    def render_size(self, spec: StateSpec | None = None) -> tuple[int, int]:
        """Return exact logical draw size for the given state (decoupled from OS min window size)."""
        if self._scale_pct <= 0 or self._scale <= 0.0:
            return (0, 0)
        resolved = spec if spec is not None else self._current_spec
        return self._target_window_size(self._scale * resolved.display_scale)

    def _draw_rect_for_spec(self, spec: StateSpec) -> tuple[int, int, int, int]:
        logical_w, logical_h = self.render_size(spec)
        dx, dy = spec.anchor_offset
        draw_x = (self.width() - logical_w) // 2 + round(dx * self._scale)
        top = self.height() - logical_h
        if spec.name in ("drag", "fall"):
            top //= 2
        draw_y = top + round(dy * self._scale)
        return (draw_x, draw_y, logical_w, logical_h)

    def _pose_window_size(self, spec: StateSpec) -> tuple[int, int]:
        effective = self._scale if self._scale > 0.0 else self.manifest.default_scale
        return self._target_window_size(effective * max(1.0, spec.display_scale))

    def _resize_for_scale(self, keep_anchor: bool) -> None:
        old_w, old_h = self.width(), self.height()
        old_bottom_center_x = self.x() + old_w / 2.0
        old_bottom_y = self.y() + old_h
        preserve_drag_grip = (
            keep_anchor
            and self._dragging
            and self._current_state_name in ("drag", "fall")
            and old_w > 0
            and old_h > 0
        )
        grip_global_x = self.x() + self._drag_offset.x()
        grip_global_y = self.y() + self._drag_offset.y()
        grip_rx = self._drag_offset.x() / float(max(1, old_w))
        grip_ry = self._drag_offset.y() / float(max(1, old_h))

        new_w, new_h = self._pose_window_size(self._current_spec)
        self.setFixedSize(new_w, new_h)

        if preserve_drag_grip:
            self._drag_offset = QPoint(round(new_w * grip_rx), round(new_h * grip_ry))
            self._set_position(
                grip_global_x - self._drag_offset.x(),
                grip_global_y - self._drag_offset.y(),
            )
            return

        if keep_anchor and old_w > 0 and old_h > 0:
            avail = self._current_screen_geometry()
            new_x = round(old_bottom_center_x - new_w / 2.0)
            new_y = round(old_bottom_y - new_h)
            clamped_x, clamped_y = self._clamp_pos_to_rect(new_x, new_y, avail)
            self._set_position(clamped_x, clamped_y)

    def _current_screen_obj(self):
        center = QPoint(self.x() + self.width() // 2, self.y() + self.height() // 2)
        screen = QGuiApplication.screenAt(center)
        if screen is None:
            screen = self.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        return screen

    def _current_screen_geometry(self) -> QRect:
        screen = self._current_screen_obj()
        if screen is None:
            return QRect(0, 0, 1280, 720)
        return screen.availableGeometry()

    def _all_screen_full_geometries(self) -> list[tuple[int, int, int, int]]:
        screens = QGuiApplication.screens()
        if not screens:
            avail = self._current_screen_geometry()
            return [(avail.left(), avail.top(), avail.width(), avail.height())]
        return [
            (g.left(), g.top(), g.width(), g.height())
            for g in (s.geometry() for s in screens)
        ]

    def _blocked_edges(self) -> set[str]:
        screen = self._current_screen_obj()
        if screen is None:
            return set()
        g = screen.geometry()
        return blocked_edges_for_screen(
            (g.left(), g.top(), g.width(), g.height()),
            self._all_screen_full_geometries(),
        )

    def screen_key(self) -> tuple[str, int, int, int, int]:
        """Return a stable identifier for the screen currently hosting this pet."""
        screen = self._current_screen_obj()
        if screen is not None:
            g = screen.geometry()
            return (screen.name(), g.left(), g.top(), g.width(), g.height())
        avail = self._current_screen_geometry()
        return ("default", avail.left(), avail.top(), avail.width(), avail.height())

    def visible_body_bounds(self) -> tuple[float, float, float, float]:
        """Return visible cat body silhouette bounds (left, top, right, bottom) in screen space."""
        metrics = get_manifest_silhouette(self.manifest, self._current_state_name)
        draw_x, draw_y, draw_w, draw_h = self._draw_rect_for_spec(self._current_spec)
        return compute_screen_body_rect(
            self._pos_x,
            self._pos_y,
            float(draw_x),
            float(draw_y),
            float(draw_w),
            float(draw_h),
            metrics,
        )

    def estimated_head_width_px(self) -> float:
        """Return scale-aware estimated cat head width in logical pixels."""
        metrics = get_manifest_silhouette(self.manifest, self._current_state_name)
        draw_w, _ = self.render_size(self._current_spec)
        return max(1.0, metrics.head_width_frac * float(max(1, draw_w)))

    def _primary_screen_geometry(self) -> QRect:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return self._current_screen_geometry()
        return screen.availableGeometry()

    def _ground_y_for(self, bounds: QRect) -> int:
        return bounds.bottom() - self.height() + 1

    def _clamp_pos_to_rect(self, x: int, y: int, bounds: QRect) -> tuple[int, int]:
        min_x = bounds.left()
        max_x = max(min_x, bounds.right() - self.width() + 1)
        min_y = bounds.top()
        max_y = max(min_y, self._ground_y_for(bounds))
        return (
            max(min_x, min(max_x, x)),
            max(min_y, min(max_y, y)),
        )

    def _set_position(self, x: float, y: float) -> None:
        self._pos_x = float(x)
        self._pos_y = float(y)
        target_x = round(self._pos_x)
        target_y = round(self._pos_y)
        if target_x != self.x() or target_y != self.y():
            self.move(target_x, target_y)
        if self.bubble.isVisible():
            self.bubble.reposition(self.geometry(), self._current_screen_geometry())

    def _restore_initial_position(self) -> None:
        saved = self.config.get_pet_last_pos(self.pet_id)
        if saved is not None:
            target = QPoint(saved[0] + self.width() // 2, saved[1] + self.height() // 2)
            screen = QGuiApplication.screenAt(target)
            if screen is not None:
                avail = screen.availableGeometry()
                cx, cy = self._clamp_pos_to_rect(saved[0], saved[1], avail)
                self._set_position(cx, cy)
                return
        self.recall_to_corner(announce=False, present=False)

    def recall_to_corner(self, announce: bool = True, *, present: bool = True) -> None:
        """Move pet to the bottom-right area above the primary taskbar."""
        self.clear_perch_state()
        self._dragging = False
        self._left_pressed = False
        self._clear_hide_state(persist=True, emit=True)
        self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
        self.stop_mouse_chase("cancelled")
        self.set_state("stand")
        avail = self._primary_screen_geometry()
        target_x = avail.right() - self.width() - self.corner_offset_x
        target_y = self._ground_y_for(avail)
        cx, cy = self._clamp_pos_to_rect(target_x, target_y, avail)
        self._set_position(cx, cy)
        if present:
            self.set_pet_visible(True, persist=False)
            if self._scale_pct > 0:
                self.raise_()
        self._persist_position()
        if announce:
            self.show_bubble(self.scheduler.pick_line("recall"))

    def set_pet_visible(self, visible: bool, *, persist: bool = True) -> None:
        """Show or hide this pet window and optionally persist visibility."""
        target = bool(visible)
        self._duo_temporarily_hidden = False
        if persist:
            self.config.set_pet_visible(self.pet_id, target)
            self.save_config()
        if target:
            if self._scale_pct > 0:
                self.show()
                self.raise_()
                if not self._is_autonomous_blocked() and not self._behavior_timer.isActive():
                    self._schedule_autonomous_timer(
                        self.scheduler.sample_duration(self._current_state_name)
                    )
            else:
                self.hide()
        else:
            self.clear_perch_state()
            self._cancel_fade_animation()
            self._dragging = False
            self._left_pressed = False
            self._social_facing_flip = False
            self._cancel_hide_transition()
            self.mouse_chase.handle_hidden()
            self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
            self._behavior_timer.stop()
            self._autonomous_expiry_at = float("inf")
            self._peek_timer.stop()
            self._peek_tuck_timer.stop()
            if self.bubble.isVisible():
                self.bubble.hide()
            self.hide()
        self.visibility_changed.emit(target)

    def reload_manifest(self, manifest: PetManifest) -> None:
        """Hot-reload sprite frames and metadata from an updated PetManifest."""
        self.manifest = manifest
        self.scheduler = BehaviorScheduler(
            available_states=manifest.states.keys(),
            pet_name=manifest.pet_name,
        )
        self.setWindowTitle(manifest.pet_name)
        self._raw_pixmaps.clear()
        self._scaled_cache.clear()
        walk_metrics = get_manifest_silhouette(self.manifest, "walk_right")
        self.mouse_chase._paw_anchor_frac = walk_metrics.paw_anchor_frac
        self.mouse_chase._paw_cache.clear()
        self._resize_for_scale(keep_anchor=True)
        self.set_state(
            self._current_state_name if manifest.has_state(self._current_state_name) else "stand"
        )
        if self._hide_anchor is not None:
            self._reapply_hide_placement()

    def set_scale_pct(self, pct: int, *, persist: bool = True) -> int:
        """Update integer scale percentage (0..200, step 1%) and optionally persist."""
        clamped_pct = max(SCALE_PCT_MIN, min(SCALE_PCT_MAX, int(round(float(pct)))))
        new_scale = pct_to_scale(clamped_pct)
        if clamped_pct == self._scale_pct:
            if persist:
                self.config.set_pet_scale_pct(self.pet_id, clamped_pct)
                self.save_config()
            return clamped_pct

        prev_pct = self._scale_pct
        self._scale_pct = clamped_pct
        self._scale = new_scale
        if persist:
            self.config.set_pet_scale_pct(self.pet_id, clamped_pct)
            self.save_config()
        self._scaled_cache.clear()

        if clamped_pct == 0:
            self.clear_perch_state()
            self._duo_temporarily_hidden = False
            self._social_facing_flip = False
            self.mouse_chase.handle_scale_changed(0.0)
            self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
            self._dragging = False
            self._left_pressed = False
            self._clear_hide_state(persist=False, emit=True)
            self._behavior_timer.stop()
            self._autonomous_expiry_at = float("inf")
            if self.bubble.isVisible():
                self.bubble.hide()
            self.hide()
        else:
            self._resize_for_scale(keep_anchor=True)
            if self._hide_anchor is not None:
                self.finish_hide_transition_immediately()
            if prev_pct == 0:
                if self.config.is_pet_visible(self.pet_id, default=True):
                    self.show()
                    self.raise_()
                    if not self._is_autonomous_blocked() and not self._behavior_timer.isActive():
                        self._schedule_autonomous_timer(
                            self.scheduler.sample_duration(self._current_state_name)
                        )
            if persist and self._hide_anchor is None:
                self._persist_position()
            self.update()

        self.scale_changed.emit(clamped_pct)
        return clamped_pct

    def set_scale(self, scale: float) -> None:
        """Update pet rendering scale (0.0..2.0) via unified integer percentage path."""
        self.set_scale_pct(scale_to_pct(scale), persist=True)

    def set_always_on_top(self, enabled: bool) -> None:
        """Toggle always-on-top window flag and persist config."""
        self.config.always_on_top = bool(enabled)
        was_visible = self.isVisible()
        self._apply_window_flags()
        self.bubble.set_always_on_top(self.config.always_on_top)
        if was_visible:
            self.show()
        self.save_config()

    def _is_autonomous_blocked(self) -> bool:
        return (
            self._autonomous_paused
            or self._duo_temporarily_hidden
            or self._scale_pct <= 0
            or self._dragging
            or self._current_state_name in ("drag", "fall", "patpat", "feed", "sulk")
            or self.mouse_chase.is_active
            or self._social_override_active
            or self._social_pending_grounded_stop
            or self._low_disturbance
            or self._hide_anchor is not None
            or bool(self._hide_approach_phase)
            or self._perch_state is not None
        )

    def _schedule_autonomous_timer(self, duration_sec: float) -> None:
        if self._is_autonomous_blocked() or not self.isVisible():
            self._behavior_timer.stop()
            self._autonomous_expiry_at = float("inf")
            return
        dur = max(0.05, float(duration_sec))
        self._autonomous_expiry_at = self.scheduler.compute_next_expiry(dur)
        self._behavior_timer.start(max(50, round(dur * 1000)))

    def pause_autonomous_behavior(self) -> None:
        """Pause autonomous behavior decisions (used by social/game/hide/DND)."""
        self._autonomous_paused = True
        self._autonomous_walk_target_x = None
        self._behavior_timer.stop()
        self._autonomous_expiry_at = float("inf")

    def resume_autonomous_behavior(self) -> None:
        """Resume autonomous behavior scheduling if no other mode blocks it."""
        self._autonomous_paused = False
        if self._is_autonomous_blocked() or not self.isVisible():
            return
        self._schedule_autonomous_timer(
            self.scheduler.sample_duration(self._current_state_name)
        )

    # Aliases expected by MouseChaseController
    pause_autonomous = pause_autonomous_behavior
    resume_autonomous = resume_autonomous_behavior

    # ------------------------------------------------------------------
    # Block 01/02: Social Override Hooks (single physics update)
    # ------------------------------------------------------------------

    def set_social_walk_override(
        self,
        state_name: str,
        speed_px_per_sec: float,
        target_x: float | None = None,
    ) -> None:
        """Delegate walking velocity/direction to SocialCoordinator via step_physics."""
        self._cancel_recall_transition()
        self._social_stop_timer.stop()
        self._social_pending_grounded_stop = False
        self._social_pending_resume_autonomous = False
        self._social_override_active = True
        self._social_override_state = state_name
        self._social_override_speed = max(0.0, float(speed_px_per_sec))
        self._social_override_target_x = float(target_x) if target_x is not None else None
        self._autonomous_walk_target_x = None
        self._behavior_timer.stop()
        self._autonomous_expiry_at = float("inf")
        if self._current_state_name != state_name:
            self.set_state(state_name)
        self._sync_motion_timer()

    def clear_social_override(
        self,
        *,
        wait_grounded_frame: bool = False,
        resume_autonomous: bool = True,
    ) -> None:
        """Stop social walk override immediately or after at most 1 grounded walk frame (~91ms)."""
        if self._social_facing_flip:
            self._social_facing_flip = False
            self.update()
        if (
            wait_grounded_frame
            and self._social_override_active
            and self._current_state_name in ("walk_left", "walk_right")
        ):
            self._social_override_active = False
            self._social_override_state = None
            self._social_override_speed = 0.0
            self._social_override_target_x = None
            self._social_pending_grounded_stop = True
            self._social_pending_resume_autonomous = bool(resume_autonomous)
            max_wait_ms = min(95, max(16, round(1000.0 / max(1.0, self._current_spec.fps))))
            self._social_stop_timer.start(max_wait_ms)
            self._sync_motion_timer()
            return

        was_override = self._social_override_active or self._social_pending_grounded_stop
        self._social_stop_timer.stop()
        self._social_override_active = False
        self._social_override_state = None
        self._social_override_speed = 0.0
        self._social_override_target_x = None
        self._social_pending_grounded_stop = False
        self._social_pending_resume_autonomous = False

        if was_override and self._current_state_name in ("walk_left", "walk_right"):
            self.set_state("stand")
        if resume_autonomous:
            self.resume_autonomous_behavior()
        self._sync_motion_timer()

    def _finish_grounded_social_stop(self) -> None:
        if not self._social_pending_grounded_stop:
            return
        resume = self._social_pending_resume_autonomous
        self._social_pending_grounded_stop = False
        self._social_pending_resume_autonomous = False
        self._social_stop_timer.stop()
        if self._current_state_name in ("walk_left", "walk_right"):
            self.set_state("stand")
        if resume:
            self.resume_autonomous_behavior()
        self._sync_motion_timer()

    # ------------------------------------------------------------------
    # Block 06: Edge & Corner Hiding
    # ------------------------------------------------------------------

    def _default_nearest_anchor(self, *, prefer_corner: bool = True) -> str:
        avail = self._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        return choose_nearest_free_anchor(
            self.x() + self.width() * 0.5,
            self.y() + self.height() * 0.5,
            avail_tuple,
            occupied_anchors=(),
            blocked_edges=self._blocked_edges(),
            prefer_corner=prefer_corner,
        )

    def _edge_hide_state_for(self, anchor: str) -> tuple[str, bool]:
        """Return (state_name, uses_dedicated_peek_sprite) for an edge or corner anchor."""
        if anchor in CORNER_ANCHORS:
            state = (
                "sleep"
                if self.manifest.has_state("sleep")
                else ("easter_sploot" if self.manifest.has_state("easter_sploot") else "stand")
            )
            return (state, False)
        dedicated = "edge_peek_right" if anchor == ANCHOR_LEFT_EDGE else "edge_peek_left"
        if self.manifest.has_state(dedicated):
            return (dedicated, True)
        return ("stand", False)

    def _cancel_hide_transition(self) -> None:
        self._hide_approach_phase = ""
        self._hide_walk_target_x = None
        self._hide_slide_anim = None
        self._recall_walk_target_x = None
        self._recall_walk_dir = ""

    def _cancel_recall_transition(self) -> None:
        if self._hide_approach_phase in ("recall_sliding", "recall_walking"):
            self._cancel_hide_transition()
            self._peek_progress = 0.0

    def _clear_hide_state(self, *, persist: bool, emit: bool) -> None:
        had_anchor = self._hide_anchor is not None
        self._hide_anchor = None
        self._hide_target_y = None
        self._is_peeking = False
        self._peek_progress = 0.0
        self._last_hide_placement = None
        self._cancel_hide_transition()
        self._peek_timer.stop()
        self._peek_tuck_timer.stop()
        self.clearMask()
        if persist:
            self.config.set_pet_hide_anchor(self.pet_id, None)
        if emit and had_anchor:
            self.hide_state_changed.emit("")

    def _resolve_side_y_for_anchor(
        self,
        anchor: str,
        preferred_y: int,
        win_h: int,
    ) -> int:
        avail = self._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        occupied: Sequence[tuple[int, int]] = ()
        if self._side_occupied_ranges_provider is not None:
            try:
                occupied = self._side_occupied_ranges_provider(anchor)
            except Exception:
                occupied = ()
        return resolve_non_overlapping_side_y(
            preferred_y,
            win_h,
            avail_tuple,
            occupied,
        )

    def _compute_hide_placement_for(
        self,
        anchor: str,
        *,
        peek: bool,
        state_name: str,
        use_dedicated: bool,
        current_window_y: int | None = None,
        win_size: tuple[int, int] | None = None,
    ) -> EdgeHidePlacement:
        avail = self._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        if win_size is None:
            w, h = self.width(), self.height()
        else:
            w, h = win_size
        metrics = get_manifest_silhouette(self.manifest, state_name)
        spec = self.manifest.states.get(state_name, self._current_spec)
        logical_w, logical_h = self.render_size(spec)
        draw_rect: tuple[float, float, float, float] | None = None
        if logical_w > 0 and logical_h > 0:
            off_x, off_y = spec.anchor_offset
            draw_x = (w - logical_w) // 2 + round(off_x * self._scale)
            top = h - logical_h
            if spec.name in ("drag", "fall"):
                top //= 2
            draw_y = top + round(off_y * self._scale)
            draw_rect = (float(draw_x), float(draw_y), float(logical_w), float(logical_h))
        return compute_edge_hide_placement(
            anchor,
            avail_rect=avail_tuple,
            win_w=w,
            win_h=h,
            body_metrics=metrics,
            hide_fraction=0.5,
            peek=peek,
            current_window_y=current_window_y if anchor in EDGE_ANCHORS else None,
            use_dedicated_peek_sprite=use_dedicated,
            draw_rect=draw_rect,
        )

    def _current_peek_tilt_pivot(
        self,
        draw_x: int,
        draw_y: int,
        draw_w: int,
        draw_h: int,
    ) -> tuple[float, float]:
        use_dedicated = self._current_state_name.startswith("edge_peek_")
        metrics = (
            get_manifest_silhouette(self.manifest, self._current_state_name)
            if use_dedicated
            else None
        )
        return peek_tilt_pivot_local(
            self._hide_anchor,
            draw_x=float(draw_x),
            draw_y=float(draw_y),
            draw_w=float(draw_w),
            draw_h=float(draw_h),
            body_metrics=metrics,
            use_dedicated_peek_sprite=use_dedicated,
        )

    def _update_hide_mask_for_current_pos(self) -> None:
        if self._hide_anchor is None or self._scale_pct <= 0:
            return
        avail = self._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        metrics = get_manifest_silhouette(self.manifest, self._current_state_name)
        draw_x, draw_y, draw_w, draw_h = self._draw_rect_for_spec(self._current_spec)
        tilt_deg = self.current_peek_tilt_degrees()
        pivot = self._current_peek_tilt_pivot(draw_x, draw_y, draw_w, draw_h)
        visible_rect_local, _ = compute_visible_mask_local(
            win_x=self._pos_x,
            win_y=self._pos_y,
            win_w=self.width(),
            win_h=self.height(),
            avail_rect=avail_tuple,
            body_metrics=metrics,
            tilt_degrees=tilt_deg,
            pivot_local=pivot,
            draw_rect=(float(draw_x), float(draw_y), float(draw_w), float(draw_h)),
        )
        self.setMask(QRegion(*visible_rect_local))

    def _reapply_hide_placement(self) -> EdgeHidePlacement | None:
        if self._hide_anchor is None or self._scale_pct <= 0:
            return None
        target_state, use_dedicated = self._edge_hide_state_for(self._hide_anchor)
        side_y = (
            self._hide_target_y
            if (self._hide_anchor in EDGE_ANCHORS and self._hide_target_y is not None)
            else (self.y() if self._hide_anchor in EDGE_ANCHORS else None)
        )
        placement = self._compute_hide_placement_for(
            self._hide_anchor,
            peek=self._is_peeking,
            state_name=target_state,
            use_dedicated=use_dedicated,
            current_window_y=side_y,
        )
        self._set_position(placement.window_x, placement.window_y)
        self.setMask(QRegion(*placement.visible_rect_local))
        self._last_hide_placement = placement
        return placement

    def finish_hide_transition_immediately(self) -> None:
        """Complete any in-flight edge-hide walk/slide or recall transition instantaneously."""
        if self._hide_anchor is not None:
            self._cancel_hide_transition()
            target_state, _ = self._edge_hide_state_for(self._hide_anchor)
            if self._current_state_name != target_state:
                self.set_state(target_state)
            self._peek_progress = 1.0 if (self._is_peeking and self._hide_anchor in EDGE_ANCHORS) else 0.0
            self._reapply_hide_placement()
            self._sync_motion_timer()
            self.update()
            return

        if self._hide_approach_phase in ("recall_sliding", "recall_walking"):
            avail = self._current_screen_geometry()
            ground_y = self._ground_y_for(avail)
            target_x = (
                self._recall_walk_target_x
                if self._recall_walk_target_x is not None
                else float(self._pos_x)
            )
            self._cancel_hide_transition()
            self._peek_progress = 0.0
            cx, cy = self._clamp_pos_to_rect(round(target_x), ground_y, avail)
            self._set_position(cx, cy)
            self._persist_position()
            self.set_state("stand")
            if self._low_disturbance:
                self._dnd_return_timer.start(2200)
            else:
                self.resume_autonomous_behavior()
            self._sync_motion_timer()
            self.update()

    def hide_at_anchor(
        self,
        anchor: str,
        *,
        persist: bool = True,
        low_disturbance: bool = False,
        animate: bool = True,
        preferred_y: int | None = None,
    ) -> EdgeHidePlacement:
        """Tuck cat onto the given screen edge or corner with smooth walk/slide and tight mask."""
        self.clear_perch_state()
        if self.mouse_chase.is_active:
            self.stop_mouse_chase("hidden")
        self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
        self._cancel_hide_transition()
        self._dragging = False
        self._left_pressed = False
        self._autonomous_walk_target_x = None
        self._dnd_return_timer.stop()

        self._hide_anchor = anchor
        self._is_peeking = False
        self._peek_progress = 0.0
        self._peek_tuck_timer.stop()

        target_state, use_dedicated = self._edge_hide_state_for(anchor)
        target_spec = self.manifest.resolve_state(target_state)
        target_size = (
            self._pose_window_size(target_spec)
            if self._scale_pct > 0
            else (self.width(), self.height())
        )
        if anchor in EDGE_ANCHORS:
            base_y = int(preferred_y) if preferred_y is not None else self.y()
            resolved_side_y: int | None = self._resolve_side_y_for_anchor(
                anchor,
                base_y,
                target_size[1],
            )
            self._hide_target_y = resolved_side_y
        else:
            resolved_side_y = None
            self._hide_target_y = None

        placement = self._compute_hide_placement_for(
            anchor,
            peek=False,
            state_name=target_state,
            use_dedicated=use_dedicated,
            current_window_y=resolved_side_y,
            win_size=target_size,
        )

        if not animate or self._scale_pct <= 0 or not self.isVisible():
            self.set_state(target_state)
            reapplied = self._reapply_hide_placement()
            if reapplied is not None:
                placement = reapplied
        else:
            avail = self._current_screen_geometry()
            if anchor in (ANCHOR_LEFT_EDGE, ANCHOR_BOTTOM_LEFT):
                edge_stage_x = float(avail.left())
                walk_dir = "walk_left"
                dist_to_edge = max(0.0, self._pos_x - edge_stage_x)
            else:
                edge_stage_x = float(max(avail.left(), avail.right() + 1 - self.width()))
                walk_dir = "walk_right"
                dist_to_edge = max(0.0, edge_stage_x - self._pos_x)

            if dist_to_edge > 40.0:
                self._hide_approach_phase = "walking"
                self._hide_walk_target_x = edge_stage_x
                self._last_hide_placement = placement
                self.set_state(walk_dir)
                self._sync_motion_timer()
            else:
                self._hide_approach_phase = "sliding"
                self.set_state(target_state)
                placement = self._compute_hide_placement_for(
                    anchor,
                    peek=False,
                    state_name=target_state,
                    use_dedicated=use_dedicated,
                    current_window_y=resolved_side_y,
                )
                self._last_hide_placement = placement
                self._hide_slide_anim = _HideSlideAnim(
                    start_x=self._pos_x,
                    start_y=self._pos_y,
                    end_x=float(placement.window_x),
                    end_y=float(placement.window_y),
                    duration=0.22,
                    from_peek=0.0,
                    to_peek=0.0,
                    easing="out",
                    on_complete="settle",
                )
                self._update_hide_mask_for_current_pos()
                self._sync_motion_timer()

        if persist:
            self.config.set_pet_hide_anchor(self.pet_id, anchor)
            self.save_config()

        if anchor in EDGE_ANCHORS and not low_disturbance and not self._low_disturbance:
            self._peek_timer.start(round(self.scheduler.rng.uniform(12.0, 24.0) * 1000))
        else:
            self._peek_timer.stop()

        self.hide_state_changed.emit(anchor)
        return placement

    def peek_from_edge(
        self,
        *,
        auto_tuck_ms: int = 2400,
        animate: bool = True,
    ) -> EdgeHidePlacement | None:
        """Peek out smoothly from a hidden screen edge (disabled in low-disturbance mode)."""
        if self._hide_anchor not in EDGE_ANCHORS or self._low_disturbance or self._scale_pct <= 0:
            return None
        if self._hide_approach_phase == "walking":
            self.finish_hide_transition_immediately()

        self._is_peeking = True
        target_state, use_dedicated = self._edge_hide_state_for(self._hide_anchor)
        if self._current_state_name != target_state:
            self._hide_approach_phase = "sliding" if animate else ""
            self.set_state(target_state)

        placement = self._compute_hide_placement_for(
            self._hide_anchor,
            peek=True,
            state_name=target_state,
            use_dedicated=use_dedicated,
            current_window_y=self.y(),
        )
        self._last_hide_placement = placement

        if not animate or not self.isVisible():
            self._cancel_hide_transition()
            self._peek_progress = 1.0
            self._set_position(placement.window_x, placement.window_y)
            self.setMask(QRegion(*placement.visible_rect_local))
            self.update()
        else:
            self._hide_approach_phase = "sliding"
            self._hide_walk_target_x = None
            self._hide_slide_anim = _HideSlideAnim(
                start_x=self._pos_x,
                start_y=self._pos_y,
                end_x=float(placement.window_x),
                end_y=float(placement.window_y),
                duration=0.22,
                from_peek=self._peek_progress,
                to_peek=1.0,
                easing="out",
                on_complete="settle",
            )
            self._update_hide_mask_for_current_pos()
            self._sync_motion_timer()

        if auto_tuck_ms > 0:
            self._peek_tuck_timer.start(auto_tuck_ms)
        return placement

    def tuck_back_to_edge(self, *, animate: bool = True) -> EdgeHidePlacement | None:
        """Tuck back smoothly to half-hidden edge position after peeking."""
        if self._hide_anchor not in EDGE_ANCHORS or self._scale_pct <= 0:
            return None
        self._is_peeking = False
        self._peek_tuck_timer.stop()

        target_state, use_dedicated = self._edge_hide_state_for(self._hide_anchor)
        placement = self._compute_hide_placement_for(
            self._hide_anchor,
            peek=False,
            state_name=target_state,
            use_dedicated=use_dedicated,
            current_window_y=self.y(),
        )
        self._last_hide_placement = placement

        if not animate or not self.isVisible():
            self._cancel_hide_transition()
            self._peek_progress = 0.0
            self._set_position(placement.window_x, placement.window_y)
            self.setMask(QRegion(*placement.visible_rect_local))
            self.update()
        else:
            self._hide_approach_phase = "sliding"
            self._hide_walk_target_x = None
            self._hide_slide_anim = _HideSlideAnim(
                start_x=self._pos_x,
                start_y=self._pos_y,
                end_x=float(placement.window_x),
                end_y=float(placement.window_y),
                duration=0.22,
                from_peek=self._peek_progress,
                to_peek=0.0,
                easing="in_out",
                on_complete="settle",
            )
            self._update_hide_mask_for_current_pos()
            self._sync_motion_timer()

        if not self._low_disturbance:
            self._peek_timer.start(round(self.scheduler.rng.uniform(12.0, 24.0) * 1000))
        return placement

    def _on_auto_peek_timeout(self) -> None:
        if self._hide_anchor in EDGE_ANCHORS and not self._low_disturbance and self.isVisible():
            self.peek_from_edge(auto_tuck_ms=2400)

    def recall_from_hide(
        self,
        *,
        emit_interaction: bool = True,
        animate: bool = True,
    ) -> None:
        """Recall cat from edge/corner hiding back onto the desktop with optional smooth step-out."""
        if self._hide_anchor is None:
            return
        anchor = self._hide_anchor
        prev_peek = self._peek_progress
        self._clear_hide_state(persist=True, emit=False)

        avail = self._current_screen_geometry()
        ground_y = self._ground_y_for(avail)
        walk_step_px = 72
        if anchor in (ANCHOR_LEFT_EDGE, ANCHOR_BOTTOM_LEFT):
            slide_out_x = avail.left() + 8
            instant_x = avail.left() + 24
            final_x = avail.left() + 24 + walk_step_px
            walk_dir = "walk_right"
        else:
            slide_out_x = avail.right() - self.width() - 8
            instant_x = avail.right() - self.width() - 24
            final_x = avail.right() - self.width() - 24 - walk_step_px
            walk_dir = "walk_left"

        slide_cx, slide_cy = self._clamp_pos_to_rect(slide_out_x, ground_y, avail)
        instant_cx, instant_cy = self._clamp_pos_to_rect(instant_x, ground_y, avail)
        final_cx, final_cy = self._clamp_pos_to_rect(final_x, ground_y, avail)

        self.hide_state_changed.emit("")
        if emit_interaction:
            self.user_interacted.emit("recall")

        if not animate or self._low_disturbance or not self.isVisible() or self._scale_pct <= 0:
            self._set_position(instant_cx, instant_cy)
            self._persist_position()
            self.set_state("stand")
            if self._low_disturbance:
                self._dnd_return_timer.start(2200)
            else:
                self.resume_autonomous_behavior()
            return

        self._recall_walk_target_x = float(final_cx)
        self._recall_walk_dir = walk_dir
        partially_offscreen = (
            self._pos_x < float(avail.left())
            or (self._pos_x + self.width()) > float(avail.right() + 1)
        )
        if partially_offscreen:
            self._hide_approach_phase = "recall_sliding"
            self._hide_slide_anim = _HideSlideAnim(
                start_x=self._pos_x,
                start_y=self._pos_y,
                end_x=float(slide_cx),
                end_y=float(slide_cy),
                duration=0.18,
                from_peek=prev_peek,
                to_peek=0.0,
                easing="out",
                on_complete="recall_walk",
            )
        else:
            self._hide_approach_phase = "recall_walking"
            self.set_state(walk_dir)
        self._sync_motion_timer()

    def reposition_for_screen_change(self) -> None:
        """Recompute edge/corner placement or clamp position after screen geometry changes."""
        if self._scale_pct <= 0:
            return
        if self._hide_anchor is not None:
            self.finish_hide_transition_immediately()
        else:
            avail = self._current_screen_geometry()
            cx, cy = self._clamp_pos_to_rect(self.x(), self.y(), avail)
            self._set_position(cx, cy)

    # ------------------------------------------------------------------
    # Block 07: Low-Disturbance Mode
    # ------------------------------------------------------------------

    def _settle_for_low_disturbance(
        self,
        *,
        landed: bool = False,
        animate: bool = True,
    ) -> None:
        if not self._low_disturbance or self._scale_pct <= 0 or not self.isVisible():
            return
        if self._dragging or (not landed and self._current_state_name == "fall"):
            self._pending_dnd_settle = True
            return
        self._pending_dnd_settle = False
        anchor = self._dnd_anchor or self._hide_anchor or self._default_nearest_anchor(prefer_corner=True)
        self._dnd_anchor = anchor
        self.hide_at_anchor(anchor, persist=False, low_disturbance=True, animate=animate)

    def set_low_disturbance_mode(
        self,
        enabled: bool,
        *,
        settle_anchor: str | None = None,
        animate: bool = True,
    ) -> None:
        """Toggle low-disturbance mode on this pet window."""
        flag = bool(enabled)
        self._low_disturbance = flag
        if flag:
            self.clear_perch_state()
            self._social_facing_flip = False
            self.mouse_chase.handle_low_disturbance_changed(True)
            self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
            self._cancel_hide_transition()
            self._peek_timer.stop()
            self._peek_tuck_timer.stop()
            self._dnd_return_timer.stop()
            self._is_peeking = False
            self._peek_progress = 0.0
            self._hearts.clear()
            self._behavior_timer.stop()
            self._autonomous_expiry_at = float("inf")
            self._autonomous_walk_target_x = None
            if settle_anchor is not None:
                self._dnd_anchor = settle_anchor

            if self._scale_pct <= 0 or not self.isVisible():
                self._pending_dnd_settle = False
                self._sync_motion_timer()
                self.update()
                return

            if self._dragging or self._current_state_name == "fall":
                self._pending_dnd_settle = True
            else:
                self._settle_for_low_disturbance(animate=animate)
            self._sync_motion_timer()
            self.update()
        else:
            self._pending_dnd_settle = False
            self._dnd_return_timer.stop()
            self._dnd_anchor = None
            if self._hide_anchor is not None:
                self._clear_hide_state(persist=False, emit=True)
                avail = self._current_screen_geometry()
                cx, cy = self._clamp_pos_to_rect(self.x(), self.y(), avail)
                self._set_position(cx, cy)
                self.set_state("stand")
            if self.isVisible() and self._scale_pct > 0:
                self.resume_autonomous_behavior()
            self._sync_motion_timer()

    # ------------------------------------------------------------------
    # Block 03 & 04: Mouse Chase Mini-Game
    # ------------------------------------------------------------------

    def start_mouse_chase(self) -> tuple[bool, str | None]:
        """Start the mouse-chase mini-game on this cat."""
        if self._low_disturbance:
            return (False, "低打扰模式已开启，请先关闭低打扰模式再玩追鼠标小游戏。")
        if self._scale_pct <= 0:
            return (False, "当前体型为 0%，请先调大体型再玩追鼠标小游戏。")
        if not self.isVisible():
            return (False, "当前猫咪已隐藏，请先显示到桌面再玩追鼠标小游戏。")
        self.clear_perch_state()
        if self._hide_anchor is not None:
            self.recall_from_hide(emit_interaction=False, animate=False)
        self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
        ok = self.mouse_chase.start()
        if ok:
            self.user_interacted.emit("mouse_game")
            self._sync_motion_timer()
            return (True, None)
        return (False, "当前无法开始追鼠标小游戏。")

    def stop_mouse_chase(self, reason: str = "user_stopped") -> None:
        """Stop an active mouse-chase game and release any cursor hold."""
        if self.mouse_chase.is_active:
            self.mouse_chase.stop(reason)
        self._sync_motion_timer()

    def _on_mouse_chase_finished(self, reason: str) -> None:
        self._sync_motion_timer()
        self.mouse_game_finished.emit(reason)

    def step_mouse_chase(
        self,
        dt: float,
        cursor_global_pos: tuple[float, float] | None = None,
        *,
        window_is_foreground: bool | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Advance one mouse-chase simulation step."""
        if cursor_global_pos is None:
            cpos = QCursor.pos()
            cursor_global_pos = (float(cpos.x()), float(cpos.y()))
        avail = self._current_screen_geometry()
        avail_rect = (avail.left(), avail.top(), avail.width(), avail.height())
        screen = self._current_screen_obj()
        if screen is not None:
            sg = screen.geometry()
            screen_geom = (sg.left(), sg.top(), sg.width(), sg.height())
            dpr = float(screen.devicePixelRatio())
        else:
            screen_geom = avail_rect
            dpr = float(self.devicePixelRatioF())
        is_fg = self.isActiveWindow() if window_is_foreground is None else bool(window_is_foreground)
        result = self.mouse_chase.step(
            dt,
            cursor_global_pos,
            avail_rect=avail_rect,
            screen_dpr=dpr,
            window_is_foreground=is_fg,
            now=now,
            screen_geom=screen_geom,
        )
        self._sync_motion_timer()
        return result

    def set_state(
        self,
        state_name: str,
        *,
        auto_return_sec: float | None = None,
        bubble_text: str | None = None,
        autonomous_duration_sec: float | None = None,
    ) -> None:
        """Switch XiaoMi to the requested state (with safe fallback resolution)."""
        self._return_timer.stop()
        spec = self.manifest.resolve_state(state_name)
        self._current_state_name = state_name
        self._current_spec = spec
        if state_name not in ("walk_left", "walk_right"):
            self._autonomous_walk_target_x = None
        if self._scale_pct > 0 and self._pose_window_size(spec) != (self.width(), self.height()):
            self._resize_for_scale(keep_anchor=True)
            if self._hide_anchor is not None and not self._hide_approach_phase:
                self._reapply_hide_placement()
        self._frame_index = 0
        self._repeat_remaining = max(1, spec.repeat)

        interval_ms = max(16, round(1000.0 / max(0.5, spec.fps)))
        self._anim_timer.start(interval_ms)

        if self._is_autonomous_blocked() or not self.isVisible():
            self._behavior_timer.stop()
            self._autonomous_expiry_at = float("inf")
        else:
            delay_sec = (
                autonomous_duration_sec
                if autonomous_duration_sec is not None
                else self.scheduler.sample_duration(state_name)
            )
            self._schedule_autonomous_timer(delay_sec)

        if auto_return_sec is not None and auto_return_sec > 0:
            self._return_timer.start(max(100, round(auto_return_sec * 1000)))

        self._sync_motion_timer()
        if bubble_text:
            self.show_bubble(bubble_text)
        self.state_changed.emit(self._current_state_name)
        if self._current_state_name == "beg":
            self.begged.emit()
        self.update()

    def _return_to_stand(self) -> None:
        if self._dragging or self._current_state_name == "fall":
            return
        if self._low_disturbance:
            self._settle_for_low_disturbance()
            return
        self.set_state("stand")

    def _sync_motion_timer(self) -> None:
        needs_motion = (
            self._current_state_name in ("walk_left", "walk_right", "fall")
            or bool(self._hearts)
            or self._social_override_active
            or (self.mouse_chase.is_active and not self._external_chase_driver)
            or bool(self._hide_approach_phase)
            or self._hide_slide_anim is not None
        )
        if needs_motion and not self._motion_timer.isActive():
            self._motion_timer.start()
        elif not needs_motion and self._motion_timer.isActive():
            self._motion_timer.stop()

    def _load_pixmap(self, state_spec: StateSpec, frame_index: int) -> QPixmap:
        if self._scale_pct <= 0:
            return QPixmap()
        idx = frame_index % len(state_spec.frames)
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        key = (state_spec.name, idx, self._scale_pct, dpr)
        cached = self._scaled_cache.get(key)
        if cached is not None:
            return cached

        frame_path = state_spec.frames[idx]
        raw = self._raw_pixmaps.get(frame_path)
        if raw is None:
            raw = QPixmap(str(frame_path))
            self._raw_pixmaps[frame_path] = raw

        if raw.isNull():
            return raw

        target_w, target_h = self._target_window_size(self._scale * state_spec.display_scale)
        phys_w = max(1, round(target_w * dpr))
        phys_h = max(1, round(target_h * dpr))
        scaled = raw.scaled(
            phys_w,
            phys_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        self._scaled_cache[key] = scaled
        return scaled

    def advance_frame(self) -> None:
        """Advance sprite animation by one frame; auto-return on finite animations."""
        if self._social_pending_grounded_stop:
            self._finish_grounded_social_stop()
            return

        frame_count = len(self._current_spec.frames)
        if frame_count <= 0:
            return
        if self.mouse_chase.is_active and self.mouse_chase.override_frame_index(frame_count) is not None:
            return

        next_index = self._frame_index + 1
        if next_index >= frame_count:
            if self._current_spec.loop:
                self._frame_index = 0
            else:
                self._repeat_remaining -= 1
                if self._repeat_remaining <= 0:
                    # Wait for explicit auto_return_sec if active (e.g. 2s sulk)
                    if not self._return_timer.isActive():
                        if self._low_disturbance:
                            self._settle_for_low_disturbance()
                        elif self._hide_anchor is not None:
                            target_state, _ = self._edge_hide_state_for(self._hide_anchor)
                            self.set_state(target_state)
                            self._reapply_hide_placement()
                        else:
                            self.set_state("stand")
                        return
                    self._frame_index = frame_count - 1
                else:
                    self._frame_index = 0
        else:
            self._frame_index = next_index

        self.update()

    def show_bubble(self, text: str, duration_ms: int = 3400) -> None:
        """Floating speech bubbles are disabled per user preference."""
        _ = (text, duration_ms)
        if self.bubble.isVisible():
            self.bubble.hide()

    def spawn_hearts(self, count: int = 3) -> None:
        """Spawn rising interaction FX particles around the cat (respects selected FX style)."""
        if self._low_disturbance or self._scale_pct <= 0:
            return
        fx_style = getattr(self.config, "interaction_fx", "pink_hearts") or "pink_hearts"
        center_x = self.width() * 0.5
        start_y = self.height() * 0.34
        for idx in range(max(1, count)):
            self._hearts.append(
                _HeartParticle(
                    x=center_x + self._fx_rng.uniform(-self.width() * 0.18, self.width() * 0.18),
                    y=start_y + self._fx_rng.uniform(-8.0, 6.0),
                    vx=self._fx_rng.uniform(-16.0, 16.0),
                    vy=self._fx_rng.uniform(-44.0, -26.0),
                    size=self._fx_rng.uniform(8.5, 13.0),
                    lifetime=self._fx_rng.uniform(0.95, 1.35),
                    kind=fx_style,
                    color_idx=self._fx_rng.randint(0, 5) if fx_style == "rainbow_hearts" else idx,
                    angle_deg=self._fx_rng.uniform(-35.0, 35.0),
                )
            )
        self._sync_motion_timer()
        self.update()

    def spawn_sparks(self, count: int = 4) -> None:
        """Spawn playful amber/pink 4-point paw-clash sparkles during sparring."""
        if self._low_disturbance or self._scale_pct <= 0:
            return
        front_x = self.width() * (0.28 if self._facing_flip else 0.72)
        mid_y = self.height() * 0.52
        for _ in range(max(1, count)):
            self._hearts.append(
                _HeartParticle(
                    x=front_x + self._fx_rng.uniform(-self.width() * 0.12, self.width() * 0.12),
                    y=mid_y + self._fx_rng.uniform(-self.height() * 0.14, self.height() * 0.08),
                    vx=self._fx_rng.uniform(-38.0, 38.0),
                    vy=self._fx_rng.uniform(-54.0, -18.0),
                    size=self._fx_rng.uniform(8.0, 13.0),
                    lifetime=self._fx_rng.uniform(0.45, 0.72),
                    kind="spark",
                )
            )
        self._sync_motion_timer()
        self.update()

    def exit_hide_for_interaction(self) -> None:
        """Exit edge/corner hide clipping cleanly before playing a full-body interaction pose."""
        if self._hide_anchor is not None:
            self.recall_from_hide(emit_interaction=False, animate=False)

    def pat(self) -> None:
        """Handle a gentle head pat interaction."""
        self.exit_hide_for_interaction()
        self._cancel_hide_transition()
        self.pet_state.pat()
        self.save_state()
        self.pet_stats_changed.emit()
        self.user_interacted.emit("pat")
        heart_count = 2 + affection_response_level(self.pet_state)
        self.spawn_hearts(count=heart_count)
        self.set_state("patpat", bubble_text=self.scheduler.pick_line("pat"))
        self.patted.emit()

    def feed(self, snack_type: str = "fish") -> None:
        """Feed XiaoMi dried fish or cat treat."""
        self.exit_hide_for_interaction()
        self._cancel_recall_transition()
        if snack_type == "treat":
            amount = 26
            line_key = "feed_treat"
        elif snack_type == "cucumber":
            amount = 14
            line_key = "feed_cucumber"
        else:
            amount = 18
            line_key = "feed_fish"
        self.pet_state.feed(amount=amount)
        self.save_state()
        self.pet_stats_changed.emit()
        self.spawn_hearts(count=2)
        self.set_state("feed", bubble_text=self.scheduler.pick_line(line_key))
        self.fed.emit(snack_type)
        self.user_interacted.emit("feed")

    def trigger_easter_egg(self, state_name: str | None = None) -> str:
        """Trigger a specific or random real-photo easter egg posture."""
        self.exit_hide_for_interaction()
        self._cancel_recall_transition()
        if state_name is not None:
            chosen = state_name
            line = self.scheduler.pick_line(state_name)
        else:
            chosen, line = self.scheduler.choose_easter_egg()
        self.user_interacted.emit("easter")
        self.set_state(
            chosen,
            bubble_text=line,
            autonomous_duration_sec=self.scheduler.sample_duration(chosen),
        )
        return chosen

    def start_fall(self) -> None:
        """Enter gravity fall from the current window position."""
        self.clear_perch_state()
        self._cancel_recall_transition()
        self.set_state("fall")
        self._fall_start_y = float(self.y())
        self._pos_x = float(self.x())
        self._pos_y = float(self.y())
        self._fall_vy = 0.0
        self._bounce_count = 0

    # ------------------------------------------------------------------
    # v1.4.0: External Window-Top Perching
    # ------------------------------------------------------------------

    def _collect_exclude_hwnds(self) -> set[int]:
        excluded: set[int] = set()
        try:
            excluded.add(int(self.winId()))
        except Exception:
            pass
        try:
            excluded.add(int(self.bubble.winId()))
        except Exception:
            pass
        if self._exclude_hwnds_provider is not None:
            try:
                for hwnd in self._exclude_hwnds_provider():
                    excluded.add(int(hwnd))
            except Exception:
                pass
        return excluded

    def _win32_rect_to_logical(self, rect: ExternalWindowRect) -> ExternalWindowRect:
        """Convert Win32 physical pixel coordinates into Qt logical DIPs on HiDPI displays."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        dpr = max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0
        if abs(dpr - 1.0) < 0.01:
            return rect
        return ExternalWindowRect(
            hwnd=rect.hwnd,
            title=rect.title,
            left=round(rect.left / dpr),
            top=round(rect.top / dpr),
            right=round(rect.right / dpr),
            bottom=round(rect.bottom / dpr),
        )

    def _query_external_windows(self) -> list[ExternalWindowRect]:
        windows = enumerate_visible_windows(
            exclude_hwnds=self._collect_exclude_hwnds(),
            window_provider=self._external_windows_provider,
        )
        if self._external_windows_provider is None and sys.platform == "win32":
            return [self._win32_rect_to_logical(w) for w in windows]
        return windows

    def clear_perch_state(self) -> None:
        """Stop following an external window top edge."""
        self._perch_timer.stop()
        self._perch_state = None

    def try_perch_on_drop(
        self,
        *,
        windows: Sequence[ExternalWindowRect] | None = None,
    ) -> bool:
        """Try to land on an external window top edge right after a drag drop."""
        if (
            not bool(self.config.window_perch_enabled)
            or self._low_disturbance
            or self._scale_pct <= 0
            or self._hide_anchor is not None
        ):
            return False

        avail = self._current_screen_geometry()
        visible_windows = (
            list(windows) if windows is not None else self._query_external_windows()
        )
        if not visible_windows:
            return False

        candidate = find_perch_candidate(
            float(self.x()),
            float(self.y()),
            self.width(),
            self.height(),
            visible_windows,
            exclude_hwnds=self._collect_exclude_hwnds(),
            screen_rect=avail,
        )
        if candidate is None:
            return False

        self._pending_dnd_settle = False
        self._cancel_recall_transition()
        self._perch_state = PerchState.from_candidate(
            candidate,
            pet_w=self.width(),
            pet_h=self.height(),
        )
        self.set_state("stand")
        # Align feet cleanly onto target window top edge after switching from drag -> stand size.
        win_rect = candidate.window
        perch_w = self.width()
        perch_h = self.height()
        if win_rect.width >= perch_w:
            perch_x = max(win_rect.left, min(win_rect.right - perch_w, candidate.perch_x))
        else:
            perch_x = round(win_rect.left + (win_rect.width - perch_w) * 0.5)
        perch_y = int(win_rect.top) - perch_h
        self._perch_state = PerchState(
            hwnd=int(win_rect.hwnd),
            offset_x=int(perch_x) - int(win_rect.left),
            pet_w=perch_w,
            pet_h=perch_h,
            title=win_rect.title,
            last_window_rect=win_rect,
        )
        self._set_position(perch_x, perch_y)
        self._perch_timer.start()
        return True

    def step_perch_follow(
        self,
        *,
        windows: Sequence[ExternalWindowRect] | None = None,
    ) -> bool:
        """Synchronize perched window position (~15Hz); fall back to ground if target disappears."""
        if self._perch_state is None:
            self._perch_timer.stop()
            return False

        if not bool(self.config.window_perch_enabled):
            self.clear_perch_state()
            self.start_fall()
            return False

        if (
            not self.isVisible()
            or self._dragging
            or self._hide_anchor is not None
            or self.mouse_chase.is_active
            or self._low_disturbance
            or self._duo_temporarily_hidden
        ):
            self.clear_perch_state()
            return False

        self._perch_state.pet_w = max(1, self.width())
        self._perch_state.pet_h = max(1, self.height())
        avail = self._current_screen_geometry()
        current_windows = (
            list(windows) if windows is not None else self._query_external_windows()
        )
        next_pos = resolve_perch_follow(self._perch_state, current_windows, avail)
        if next_pos is None:
            self.clear_perch_state()
            self.start_fall()
            return False

        nx, ny = next_pos
        self._set_position(nx, ny)
        return True

    def _on_perch_follow_tick(self) -> None:
        self.step_perch_follow()

    def _step_hide_transition(self, dt: float, avail: QRect, ground_y: float) -> bool:
        """Advance smooth walk-to-edge, slide-in, peek/tuck, and recall animations."""
        phase = self._hide_approach_phase
        if not phase and self._hide_slide_anim is None:
            return False

        if phase == "walking" and self._hide_anchor is not None:
            target_x = self._hide_walk_target_x
            if target_x is None:
                self.finish_hide_transition_immediately()
                return True
            base_speed = abs(float(self._current_spec.move_vx)) if self._current_spec.move_vx else 45.0
            walk_speed = max(110.0, base_speed * 2.2)
            diff = target_x - self._pos_x
            step = walk_speed * dt
            if abs(diff) <= step + 1.0:
                self._set_position(target_x, ground_y)
                anchor = self._hide_anchor
                target_state, use_dedicated = self._edge_hide_state_for(anchor)
                self._hide_approach_phase = "sliding"
                self._hide_walk_target_x = None
                self.set_state(target_state)
                placement = self._compute_hide_placement_for(
                    anchor,
                    peek=self._is_peeking,
                    state_name=target_state,
                    use_dedicated=use_dedicated,
                    current_window_y=(
                        self._hide_target_y
                        if (anchor in EDGE_ANCHORS and self._hide_target_y is not None)
                        else (round(ground_y) if anchor in EDGE_ANCHORS else None)
                    ),
                )
                self._last_hide_placement = placement
                self._hide_slide_anim = _HideSlideAnim(
                    start_x=self._pos_x,
                    start_y=self._pos_y,
                    end_x=float(placement.window_x),
                    end_y=float(placement.window_y),
                    duration=0.26,
                    from_peek=0.0,
                    to_peek=1.0 if self._is_peeking else 0.0,
                    easing="out",
                    on_complete="settle",
                )
                self._update_hide_mask_for_current_pos()
            else:
                direction = 1.0 if diff > 0 else -1.0
                self._set_position(self._pos_x + direction * step, ground_y)
            return True

        if self._hide_slide_anim is not None:
            anim = self._hide_slide_anim
            anim.elapsed += dt
            raw_t = 1.0 if anim.duration <= 1e-6 else min(1.0, anim.elapsed / anim.duration)
            eased = ease_in_out_cubic(raw_t) if anim.easing == "in_out" else ease_out_cubic(raw_t)
            nx = anim.start_x + (anim.end_x - anim.start_x) * eased
            ny = anim.start_y + (anim.end_y - anim.start_y) * eased
            self._peek_progress = anim.from_peek + (anim.to_peek - anim.from_peek) * eased
            self._set_position(nx, ny)

            if self._hide_anchor is not None:
                self._update_hide_mask_for_current_pos()
            self.update()

            if raw_t >= 1.0 - 1e-6:
                self._hide_slide_anim = None
                self._peek_progress = anim.to_peek
                if anim.on_complete == "recall_walk":
                    self._hide_approach_phase = "recall_walking"
                    walk_dir = self._recall_walk_dir or "walk_right"
                    self.set_state(walk_dir)
                else:
                    self._hide_approach_phase = ""
                    if self._hide_anchor is not None:
                        self._reapply_hide_placement()
            return True

        if phase == "recall_walking":
            target_x = self._recall_walk_target_x
            if target_x is None:
                self._cancel_hide_transition()
                self.set_state("stand")
                self.resume_autonomous_behavior()
                return True
            base_speed = abs(float(self._current_spec.move_vx)) if self._current_spec.move_vx else 45.0
            walk_speed = max(72.0, base_speed * 1.4)
            diff = target_x - self._pos_x
            step = walk_speed * dt
            if abs(diff) <= step + 1.0:
                cx, cy = self._clamp_pos_to_rect(round(target_x), round(ground_y), avail)
                self._cancel_hide_transition()
                self._peek_progress = 0.0
                self._set_position(cx, cy)
                self._persist_position()
                self.set_state("stand")
                if self._low_disturbance:
                    self._dnd_return_timer.start(2200)
                else:
                    self.resume_autonomous_behavior()
            else:
                direction = 1.0 if diff > 0 else -1.0
                min_x = float(avail.left())
                max_x = float(max(avail.left(), avail.right() + 1 - self.width()))
                nx = max(min_x, min(max_x, self._pos_x + direction * step))
                self._set_position(nx, ground_y)
            return True

        return False

    def step_physics(self, dt: float) -> None:
        """Advance mouse chase, hide transitions, social/autonomous walking, gravity fall, and hearts."""
        if dt <= 0:
            return

        avail = self._current_screen_geometry()
        ground_y = float(self._ground_y_for(avail))

        if self.mouse_chase.is_active:
            if not self._external_chase_driver:
                if self._escape_key_poller():
                    self.stop_mouse_chase("escape")
                    return
                self.step_mouse_chase(dt)
        elif self._step_hide_transition(dt, avail, ground_y):
            pass
        elif self._current_state_name == "fall":
            self._fall_vy += GRAVITY_PX_PER_SEC2 * dt
            next_y = self._pos_y + self._fall_vy * dt

            if next_y >= ground_y:
                self._pos_y = ground_y
                if self._bounce_count == 0 and self._fall_vy > MIN_BOUNCE_SPEED:
                    self._fall_vy = -self._fall_vy * BOUNCE_RESTITUTION
                    self._bounce_count = 1
                    self._set_position(self._pos_x, self._pos_y)
                else:
                    self._fall_vy = 0.0
                    clamped_x, clamped_y = self._clamp_pos_to_rect(
                        round(self._pos_x), round(ground_y), avail
                    )
                    self._set_position(clamped_x, clamped_y)
                    self._persist_position()

                    if self._low_disturbance and self._pending_dnd_settle:
                        self._settle_for_low_disturbance(landed=True)
                    else:
                        drop_distance = max(0.0, float(clamped_y) - self._fall_start_y)
                        if self.scheduler.should_sulk_after_fall(drop_distance):
                            self.set_state(
                                "sulk",
                                auto_return_sec=2.0,
                                bubble_text=self.scheduler.pick_line("sulk"),
                            )
                        else:
                            bubble = (
                                self.scheduler.pick_line("fall")
                                if drop_distance > 80.0
                                else None
                            )
                            self.set_state("stand", bubble_text=bubble)
            else:
                self._set_position(self._pos_x, next_y)
        elif self._social_override_active and self._current_state_name in ("walk_left", "walk_right"):
            direction = -1.0 if self._current_state_name == "walk_left" else 1.0
            candidate_x = self._pos_x + direction * self._social_override_speed * dt
            if self._social_override_target_x is not None:
                if direction < 0 and candidate_x < self._social_override_target_x:
                    candidate_x = self._social_override_target_x
                elif direction > 0 and candidate_x > self._social_override_target_x:
                    candidate_x = self._social_override_target_x
            min_x = float(avail.left())
            max_x = float(max(avail.left(), avail.right() + 1 - self.width()))
            clamped_x = max(min_x, min(max_x, candidate_x))
            self._set_position(clamped_x, ground_y)
        elif not self._social_pending_grounded_stop and self._current_state_name in ("walk_left", "walk_right"):
            vx = self._current_spec.move_vx
            if vx == 0.0:
                vx = -45.0 if self._current_state_name == "walk_left" else 45.0
            candidate_x = self._pos_x + vx * dt
            reached_target = False
            if self._autonomous_walk_target_x is not None:
                if vx < 0 and candidate_x <= self._autonomous_walk_target_x:
                    candidate_x = self._autonomous_walk_target_x
                    reached_target = True
                elif vx > 0 and candidate_x >= self._autonomous_walk_target_x:
                    candidate_x = self._autonomous_walk_target_x
                    reached_target = True

            if reached_target:
                min_x = float(avail.left())
                max_x = float(max(avail.left(), avail.right() + 1 - self.width()))
                clamped_x = max(min_x, min(max_x, candidate_x))
                self._set_position(clamped_x, ground_y)
                self._autonomous_walk_target_x = None
                decision = self.scheduler.next_decision(
                    self._current_state_name,
                    self.pet_state,
                    min_x=float(avail.left()),
                    max_x=float(avail.right() + 1),
                    current_x=clamped_x,
                    width=float(self.width()),
                )
                self.set_state(
                    decision.next_state,
                    bubble_text=decision.bubble_text,
                    autonomous_duration_sec=decision.duration_sec,
                )
            else:
                next_state, clamped_x = self.scheduler.resolve_walk_edge_arrival(
                    state=self._current_state_name,
                    x=candidate_x,
                    width=float(self.width()),
                    min_x=float(avail.left()),
                    max_x=float(avail.right() + 1),
                    rng=self.scheduler.rng,
                    available_states=self.manifest.states.keys(),
                )
                self._set_position(clamped_x, ground_y)
                if next_state != self._current_state_name:
                    self._autonomous_walk_target_x = None
                    self.set_state(
                        next_state,
                        autonomous_duration_sec=self.scheduler.sample_duration(next_state),
                    )

        if self._hearts:
            alive: list[_HeartParticle] = []
            for p in self._hearts:
                p.age += dt
                if p.age < p.lifetime:
                    p.x += p.vx * dt
                    p.y += p.vy * dt
                    alive.append(p)
            self._hearts = alive
            self.update()

        self._sync_motion_timer()

    def _on_motion_tick(self) -> None:
        self.step_physics(MOTION_INTERVAL_MS / 1000.0)

    def check_autonomous_due(self, now: float | None = None) -> BehaviorDecision | None:
        """Execute at most ONE autonomous decision if now >= autonomous_expiry_at."""
        if self._is_autonomous_blocked() or not self.isVisible():
            return None
        avail = self._current_screen_geometry()
        walk_speed = abs(float(self._current_spec.move_vx)) if self._current_spec.move_vx else 45.0
        decision, next_expiry = self.scheduler.consume_if_due(
            self._current_state_name,
            self.pet_state,
            self._autonomous_expiry_at,
            now=now,
            min_x=float(avail.left()),
            max_x=float(avail.right() + 1),
            current_x=float(self._pos_x),
            width=float(self.width()),
            walk_speed_px_s=walk_speed,
        )
        if decision is None:
            return None

        self._apply_autonomous_decision(decision, next_expiry)
        return decision

    def _apply_autonomous_decision(self, decision: BehaviorDecision, next_expiry: float) -> None:
        if decision.extend_current and decision.next_state == self._current_state_name:
            # Keep original animation continuous: do NOT reset _frame_index or restart _anim_timer.
            self._autonomous_expiry_at = next_expiry
            self._behavior_timer.start(max(50, round(decision.duration_sec * 1000)))
            return

        self.set_state(
            decision.next_state,
            bubble_text=decision.bubble_text,
            autonomous_duration_sec=decision.duration_sec,
        )
        self._autonomous_expiry_at = next_expiry
        if decision.next_state in ("walk_left", "walk_right"):
            self._autonomous_walk_target_x = decision.target_x

    def _on_autonomous_tick(self, now: float | None = None) -> BehaviorDecision | None:
        if self._is_autonomous_blocked() or not self.isVisible():
            return None
        if now is None:
            current_t = self.scheduler.clock()
            if math.isfinite(self._autonomous_expiry_at) and current_t < self._autonomous_expiry_at - 0.05:
                rem_ms = max(50, round((self._autonomous_expiry_at - current_t) * 1000))
                self._behavior_timer.start(rem_ms)
                return None
            effective_now = (
                max(current_t, self._autonomous_expiry_at)
                if math.isfinite(self._autonomous_expiry_at)
                else current_t
            )
            if not math.isfinite(self._autonomous_expiry_at):
                self._autonomous_expiry_at = effective_now
            return self.check_autonomous_due(now=effective_now)
        return self.check_autonomous_due(now=now)

    def _on_decay_tick(self) -> None:
        self.pet_state.tick_decay()
        self.save_state()
        self.pet_stats_changed.emit()

    def standing_window_position(self) -> list[int]:
        # Startup restores the standing pose. Save the same bottom-centre in its coordinates.
        w, h = self._pose_window_size(self.manifest.resolve_state("stand"))
        return [self.x() + round((self.width() - w) / 2), self.y() + self.height() - h]

    def _persist_position(self) -> None:
        self.config.set_pet_last_pos(self.pet_id, self.standing_window_position())
        self.save_config()

    def save_config(self) -> None:
        try:
            self.config.save(self.config_path)
        except OSError:
            pass

    def save_state(self) -> None:
        try:
            self.pet_state.save(self.state_path)
        except OSError:
            pass

    def save_all(self) -> None:
        self._persist_position()
        self.save_state()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.mouse_chase.should_swallow_mouse_event():
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if sys.platform == "darwin" and bool(
                event.modifiers() & Qt.KeyboardModifier.MetaModifier
            ):
                self.context_menu_requested.emit(event.globalPosition().toPoint())
                event.accept()
                return
            global_pos = event.globalPosition().toPoint()
            self._left_pressed = True
            self._dragging = False
            self.set_social_facing_flip(False)
            self._press_global_pos = global_pos
            self._drag_offset = global_pos - self.frameGeometry().topLeft()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._left_pressed and (event.buttons() & Qt.MouseButton.LeftButton):
            global_pos = event.globalPosition().toPoint()
            delta = global_pos - self._press_global_pos
            distance = math.hypot(delta.x(), delta.y())
            if not self._dragging and distance > DRAG_THRESHOLD_PX:
                self._dragging = True
                self.clear_perch_state()
                self._cancel_hide_transition()
                if self._hide_anchor is not None:
                    self._clear_hide_state(persist=True, emit=True)
                self.mouse_chase.handle_drag_started()
                self.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
                if self._low_disturbance:
                    self._pending_dnd_settle = True
                self.drag_started.emit()
                self.user_interacted.emit("drag")
                bubble = (
                    self.scheduler.pick_line("drag")
                    if self.scheduler.rng.random() < 0.45
                    else None
                )
                self.set_state("drag", bubble_text=bubble)
                # Use the hanging pose's window to put the scruff under the cursor.
                self._drag_offset = QPoint(
                    round(self.width() * 0.5),
                    round(self.height() * 0.28),
                )

            if self._dragging:
                new_top_left = global_pos - self._drag_offset
                self._set_position(new_top_left.x(), new_top_left.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.mouse_chase.should_swallow_mouse_event():
            self._left_pressed = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._left_pressed:
            self._left_pressed = False
            if self._dragging:
                self._dragging = False
                self._cancel_hide_transition()
                avail = self._current_screen_geometry()
                avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
                metrics = get_manifest_silhouette(self.manifest, self._current_state_name)
                snap_anchor = should_snap_to_edge_on_drop(
                    float(self.x()),
                    float(self.width()),
                    metrics,
                    avail_tuple,
                    blocked_edges=self._blocked_edges(),
                )
                if snap_anchor is not None:
                    self._pending_dnd_settle = False
                    self.hide_at_anchor(
                        snap_anchor,
                        persist=not self._low_disturbance,
                        low_disturbance=self._low_disturbance,
                        preferred_y=self.y(),
                    )
                    self.user_interacted.emit("hide_edge")
                elif self.try_perch_on_drop():
                    pass
                else:
                    self.start_fall()
            elif self._suppress_next_release:
                self._suppress_next_release = False
            elif self._hide_anchor is not None:
                self.recall_from_hide(emit_interaction=True)
            else:
                self.pat()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.mouse_chase.should_swallow_mouse_event():
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = False
            self._dragging = False
            self._suppress_next_release = True
            if self._hide_anchor is not None:
                self.recall_from_hide(emit_interaction=True)
            else:
                self.trigger_easter_egg()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def enterEvent(self, event: QEnterEvent | QEvent) -> None:  # noqa: N802
        if self._hide_anchor in EDGE_ANCHORS and not self._low_disturbance:
            self.peek_from_edge(auto_tuck_ms=3500)
        if isinstance(event, QEnterEvent):
            super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hide_anchor in EDGE_ANCHORS and self._is_peeking and not self._low_disturbance:
            self._peek_tuck_timer.start(450)
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self.mouse_chase.handle_key_press(event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        if event.type() == QEvent.Type.WindowDeactivate:
            self.mouse_chase.handle_focus_loss()
        super().changeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self._scale_pct > 0:
            override_idx = (
                self.mouse_chase.override_frame_index(len(self._current_spec.frames))
                if self.mouse_chase.is_active
                else None
            )
            pixmap = self._load_pixmap(
                self._current_spec,
                self._frame_index if override_idx is None else override_idx,
            )
            if not pixmap.isNull():
                draw_x, draw_y, draw_w, draw_h = self._draw_rect_for_spec(self._current_spec)
                tilt_deg = self.current_peek_tilt_degrees()
                chase_sx, chase_sy, chase_rot = (
                    self.mouse_chase.visual_transform()
                    if self.mouse_chase.is_active
                    else (1.0, 1.0, 0.0)
                )
                has_chase_xform = (
                    abs(chase_sx - 1.0) > 1e-3
                    or abs(chase_sy - 1.0) > 1e-3
                    or abs(chase_rot) > 1e-3
                )
                flip_cat = self._social_facing_flip and not self._current_state_name.startswith(
                    ("edge_peek_", "walk_", "pounce_")
                )
                if flip_cat or abs(tilt_deg) > 1e-3 or has_chase_xform:
                    painter.save()
                    if flip_cat:
                        painter.translate(float(self.width()), 0.0)
                        painter.scale(-1.0, 1.0)
                    if abs(tilt_deg) > 1e-3:
                        cx, cy = self._current_peek_tilt_pivot(draw_x, draw_y, draw_w, draw_h)
                        painter.translate(cx, cy)
                        painter.rotate(tilt_deg)
                        painter.translate(-cx, -cy)
                    if has_chase_xform:
                        anchor_x = draw_x + draw_w * 0.5
                        anchor_y = draw_y + draw_h
                        painter.translate(anchor_x, anchor_y)
                        if abs(chase_rot) > 1e-3:
                            painter.rotate(chase_rot)
                        if abs(chase_sx - 1.0) > 1e-3 or abs(chase_sy - 1.0) > 1e-3:
                            painter.scale(chase_sx, chase_sy)
                        painter.translate(-anchor_x, -anchor_y)
                    painter.drawPixmap(draw_x, draw_y, pixmap)
                    painter.restore()
                else:
                    painter.drawPixmap(draw_x, draw_y, pixmap)

                # Face-overlapping vector sticker accessories are intentionally retired in v1.4.4
                # in favor of non-occluding floating interaction FX particles.

            if self.mouse_chase.is_active:
                self.mouse_chase.paint_overlay(painter)

        for particle in self._hearts:
            progress = particle.age / max(0.05, particle.lifetime)
            alpha = max(0, min(255, round((1.0 - progress) * 235)))
            if particle.kind in ("spark", "gold_stars"):
                self._draw_spark(painter, particle.x, particle.y, particle.size, alpha)
            elif particle.kind == "sakura_petals":
                self._draw_petal(
                    painter,
                    particle.x,
                    particle.y,
                    particle.size,
                    alpha,
                    particle.angle_deg + progress * 48.0,
                )
            elif particle.kind == "rainbow_hearts":
                rainbow = (
                    (248, 128, 146),
                    (255, 168, 102),
                    (247, 206, 86),
                    (118, 206, 152),
                    (114, 182, 245),
                    (184, 142, 238),
                )
                rgb = rainbow[particle.color_idx % len(rainbow)]
                self._draw_heart(painter, particle.x, particle.y, particle.size, alpha, rgb=rgb)
            else:
                self._draw_heart(painter, particle.x, particle.y, particle.size, alpha)

    @staticmethod
    def _draw_petal(
        painter: QPainter,
        cx: float,
        cy: float,
        size: float,
        alpha: int,
        angle_deg: float,
    ) -> None:
        r = size * 0.56
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(angle_deg)
        path = QPainterPath()
        path.moveTo(0.0, -r)
        path.cubicTo(r * 0.85, -r * 0.55, r * 0.80, r * 0.65, 0.0, r)
        path.cubicTo(-r * 0.80, r * 0.65, -r * 0.85, -r * 0.55, 0.0, -r)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 183, 197, alpha))
        painter.drawPath(path)
        painter.restore()

    @staticmethod
    def _draw_spark(painter: QPainter, cx: float, cy: float, size: float, alpha: int) -> None:
        r = size * 0.58
        inner = r * 0.30
        path = QPainterPath()
        path.moveTo(cx, cy - r)
        path.lineTo(cx + inner, cy - inner)
        path.lineTo(cx + r, cy)
        path.lineTo(cx + inner, cy + inner)
        path.lineTo(cx, cy + r)
        path.lineTo(cx - inner, cy + inner)
        path.lineTo(cx - r, cy)
        path.lineTo(cx - inner, cy - inner)
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 198, 72, alpha))
        painter.drawPath(path)

    @staticmethod
    def _draw_heart(
        painter: QPainter,
        cx: float,
        cy: float,
        size: float,
        alpha: int,
        *,
        rgb: tuple[int, int, int] = (248, 128, 146),
    ) -> None:
        s = size * 0.5
        path = QPainterPath()
        path.moveTo(cx, cy + s * 0.75)
        path.cubicTo(cx - s * 1.4, cy - s * 0.1, cx - s * 0.9, cy - s * 1.15, cx, cy - s * 0.35)
        path.cubicTo(cx + s * 0.9, cy - s * 1.15, cx + s * 1.4, cy - s * 0.1, cx, cy + s * 0.75)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(rgb[0], rgb[1], rgb[2], alpha))
        painter.drawPath(path)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._cancel_fade_animation()
        self.clear_perch_state()
        self.mouse_chase.handle_window_closed()
        self._anim_timer.stop()
        self._motion_timer.stop()
        self._behavior_timer.stop()
        self._return_timer.stop()
        self._social_stop_timer.stop()
        self._peek_timer.stop()
        self._peek_tuck_timer.stop()
        self._dnd_return_timer.stop()
        self._decay_timer.stop()
        self.bubble.close()
        self.save_all()
        super().closeEvent(event)
