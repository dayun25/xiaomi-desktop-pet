"""Frameless transparent always-on-top desktop pet window for XiaoMi."""

from __future__ import annotations

import ctypes
import ctypes.util
import math
import random
import sys
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QShowEvent,
)
from PyQt6.QtWidgets import QWidget

from app.animation_store import ClipFrameStore
from app.behaviors import BehaviorScheduler
from app.config import DEFAULT_CONFIG_PATH, DEFAULT_STATE_PATH, UserConfig
from app.models import PetManifest, PetState, StateSpec, TransitionSpec
from app.motion_graph import DIRECTED_WALKS, FALLBACK_CROSSFADE_MS, MotionGraph, TransitionStep

DRAG_THRESHOLD_PX = 6.0
GRAVITY_PX_PER_SEC2 = 1800.0
BOUNCE_RESTITUTION = 0.28
MIN_BOUNCE_SPEED = 220.0
MOTION_INTERVAL_MS = 20
DECAY_INTERVAL_MS = 5 * 60 * 1000

LOOP_CLOSE_TIMEOUT_MS = 180
SQUASH_DURATION_MS = 180.0
SQUASH_MAX_AMPLITUDE = 0.06
WALK_SPEED_RAMP_SEC = 0.25

MICRO_LOOK_INTERVAL_MS = 50
MICRO_LOOK_MAX_ANGLE_DEG = 3.2
MICRO_LOOK_MAX_OFFSET_PX = 3.0
MICRO_LOOK_BREATH_AMPLITUDE = 0.012
MICRO_LOOK_BREATH_PERIOD_SEC = 4.2
MICRO_LOOK_STATES: frozenset[str] = frozenset(
    {
        "stand",
        "edge_peek_left",
        "edge_peek_right",
        "easter_sploot",
        "easter_belly",
        "easter_pillow",
    }
)

EDGE_HIDE_STATES: frozenset[str] = frozenset({"edge_hide_left", "edge_hide_right"})
EDGE_PEEK_STATES: frozenset[str] = frozenset({"edge_peek_left", "edge_peek_right"})
EDGE_STATES: frozenset[str] = EDGE_HIDE_STATES | EDGE_PEEK_STATES
EDGE_HIDE_FRACTION = 0.52
EDGE_HIDE_MAX_FRACTION = 0.56
EDGE_PEEK_FRACTION = 0.26
EDGE_PEEK_MAX_FRACTION = 0.30
EDGE_SNAP_MARGIN_PX = 24
EDGE_SLIDE_SPEED_PX_PER_SEC = 480.0
SOCIAL_SLIDE_SPEED_PX_PER_SEC = 180.0
EDGE_HOVER_COOLDOWN_SEC = 1.5
SLEEP_ZZZ_INTERVAL_MS = 6000
FORCE_INTERRUPT_STATES: frozenset[str] = frozenset({"drag", "fall", "patpat", "feed", "sulk"})
SUPPORTED_PARTICLE_KINDS: tuple[str, ...] = ("heart", "zzz", "note", "question", "anger")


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
class _SymbolParticle:
    x: float
    y: float
    vx: float
    vy: float
    size: float
    kind: str = "heart"
    age: float = 0.0
    lifetime: float = 1.15


@dataclass(frozen=True)
class _PendingStateRequest:
    state_name: str
    auto_return_sec: float | None = None
    bubble_text: str | None = None
    autonomous_duration_sec: float | None = None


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
    pat_triggered = pyqtSignal()
    feed_triggered = pyqtSignal(str)
    drag_started = pyqtSignal()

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
                duration_scale=self.config.state_duration_scale,
                edge_hide_enabled=self.config.edge_hide_enabled,
            )
        )
        self.config_path = Path(config_path)
        self.state_path = Path(state_path)

        self._scale = self.config.get_pet_scale(self.pet_id, manifest.default_scale)
        self._frame_store = ClipFrameStore(manifest, max_cached_clips=4)
        self._motion_graph = MotionGraph.from_manifest(manifest)

        self._current_state_name: str = "stand"
        self._facing_left = False
        self._current_spec: StateSpec = self.manifest.resolve_state("stand")
        self._frame_index: int = 0
        self._repeat_remaining: int = 1

        # Transition queue & fallback visual polish state
        self._transition_queue: deque[TransitionStep] = deque()
        self._active_transition_step: TransitionStep | None = None
        self._transition_frame_index: int = 0
        self._transition_frame_count: int = 0
        self._pending_target_request: _PendingStateRequest | None = None
        self._pending_loop_close: _PendingStateRequest | None = None

        self._crossfade_from_pixmap: QPixmap | None = None
        self._crossfade_from_anchor: tuple[float, float] = (0, 0)
        self._crossfade_elapsed_ms: float = 0.0
        self._crossfade_duration_ms: float = 0.0

        self._squash_elapsed_ms: float = 0.0
        self._squash_duration_ms: float = 0.0
        self._walk_elapsed_sec: float = 0.0
        self._last_walk_direction: str | None = None

        # Light 2.5D micro-look state (Zero-ML)
        self._look_target: QPointF | None = None
        self._micro_angle_deg: float = 0.0
        self._micro_offset_x: float = 0.0
        self._micro_offset_y: float = 0.0
        self._micro_breath_scale: float = 1.0
        self._breath_phase: float = 0.0

        # Edge hiding & Corner Cozy state
        self._slide_target_x: float | None = None
        self._slide_target_y: float | None = None
        self._slide_speed: float = EDGE_SLIDE_SPEED_PX_PER_SEC
        self._last_hover_peek_ts: float = -10.0
        self._pending_corner_state: str | None = None
        self._pending_corner_duration_sec: float | None = None
        self._pending_corner_bubble: str | None = None
        self._corner_target_x: float | None = None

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

        # Floating vector symbol particles (heart / question / extensible for Block 03)
        self._hearts: list[_SymbolParticle] = []
        self._fx_rng = random.Random()

        # Window setup (set translucent attribute before applying flags / creating native window)
        self.setWindowTitle(self.manifest.pet_name)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._apply_window_flags()
        self.setMouseTracking(True)

        self.bubble = SpeechBubble(always_on_top=self.config.always_on_top)

        # Timers
        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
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

        self._loop_close_timer = QTimer(self)
        self._loop_close_timer.setSingleShot(True)
        self._loop_close_timer.timeout.connect(self._on_loop_close_timeout)

        self._micro_look_timer = QTimer(self)
        self._micro_look_timer.setInterval(MICRO_LOOK_INTERVAL_MS)
        self._micro_look_timer.timeout.connect(self._on_micro_look_tick)

        self._edge_peek_timer = QTimer(self)
        self._edge_peek_timer.setSingleShot(True)
        self._edge_peek_timer.timeout.connect(self._on_edge_peek_timer)

        self._edge_peek_return_timer = QTimer(self)
        self._edge_peek_return_timer.setSingleShot(True)
        self._edge_peek_return_timer.timeout.connect(self._on_edge_peek_return_timeout)

        self._sleep_zzz_timer = QTimer(self)
        self._sleep_zzz_timer.setInterval(SLEEP_ZZZ_INTERVAL_MS)
        self._sleep_zzz_timer.timeout.connect(self._on_sleep_zzz_tick)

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
    def hearts_count(self) -> int:
        return len(self._hearts)

    @property
    def active_particle_kinds(self) -> list[str]:
        return [p.kind for p in self._hearts]

    @property
    def frame_store(self) -> ClipFrameStore:
        return self._frame_store

    @property
    def motion_graph(self) -> MotionGraph:
        return self._motion_graph

    @property
    def is_transitioning(self) -> bool:
        return self._active_transition_step is not None or bool(self._transition_queue)

    @property
    def active_transition_step(self) -> TransitionStep | None:
        return self._active_transition_step

    @property
    def pending_target_state(self) -> str | None:
        if self._pending_target_request is not None:
            return self._pending_target_request.state_name
        return None

    @property
    def is_waiting_loop_close(self) -> bool:
        return self._pending_loop_close is not None

    @property
    def is_crossfading(self) -> bool:
        return self._crossfade_from_pixmap is not None and self._crossfade_duration_ms > 0.0

    @property
    def crossfade_progress(self) -> float:
        if not self.is_crossfading:
            return 1.0
        return max(0.0, min(1.0, self._crossfade_elapsed_ms / max(1.0, self._crossfade_duration_ms)))

    @property
    def squash_stretch_scale(self) -> tuple[float, float]:
        if self._squash_duration_ms <= 0.0:
            return (1.0, 1.0)
        t = max(0.0, min(1.0, self._squash_elapsed_ms / max(1.0, self._squash_duration_ms)))
        pulse = math.sin(t * math.pi) * SQUASH_MAX_AMPLITUDE
        return (1.0 + pulse, 1.0 - pulse)

    @property
    def micro_look_state(self) -> tuple[float, float, float, float]:
        return (
            self._micro_angle_deg,
            self._micro_offset_x,
            self._micro_offset_y,
            self._micro_breath_scale,
        )

    @property
    def look_target(self) -> QPointF | None:
        return QPointF(self._look_target) if self._look_target is not None else None

    @property
    def is_edge_hidden(self) -> bool:
        return self._current_state_name in EDGE_STATES

    @property
    def is_dragging(self) -> bool:
        return self._dragging

    @property
    def is_sliding(self) -> bool:
        return self._slide_target_x is not None or self._slide_target_y is not None

    def center_global_pos(self) -> QPointF:
        """Return the window center in global screen coordinates."""
        return QPointF(self.x() + self.width() * 0.5, self.y() + self.height() * 0.5)

    def _apply_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
        if sys.platform != "darwin":
            flags |= Qt.WindowType.Tool
        if self.config.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def _sync_macos_window(self) -> None:
        if self.isVisible():
            _configure_macos_window(self, join_all_spaces=self.config.always_on_top)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        _configure_macos_window(self, join_all_spaces=self.config.always_on_top)
        if sys.platform == "darwin":
            QTimer.singleShot(0, self._sync_macos_window)
        self._sync_micro_look_timer()
        self._sync_sleep_zzz_timer()

    def _target_window_size(self, scale: float) -> tuple[int, int]:
        base_w, base_h = self.manifest.canvas_size
        return (
            max(32, round(base_w * scale)),
            max(32, round(base_h * scale)),
        )

    def _resize_for_scale(self, keep_anchor: bool) -> None:
        old_w, old_h = self.width(), self.height()
        old_bottom_center_x = self.x() + old_w / 2.0
        old_bottom_y = self.y() + old_h

        new_w, new_h = self._target_window_size(self._scale)
        self.setFixedSize(new_w, new_h)

        if keep_anchor and old_w > 0 and old_h > 0:
            avail = self._current_screen_geometry()
            new_x = round(old_bottom_center_x - new_w / 2.0)
            new_y = round(old_bottom_y - new_h)
            clamped_x, clamped_y = self._clamp_pos_to_rect(new_x, new_y, avail)
            self._set_position(clamped_x, clamped_y)

    def _current_screen_geometry(self) -> QRect:
        center = QPoint(self.x() + self.width() // 2, self.y() + self.height() // 2)
        screen = QGuiApplication.screenAt(center)
        if screen is None:
            screen = self.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1280, 720)
        return screen.availableGeometry()

    def _primary_screen_geometry(self) -> QRect:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return self._current_screen_geometry()
        return screen.availableGeometry()

    def _ground_y_for(self, bounds: QRect) -> int:
        return bounds.bottom() - self.height() + 1

    def _edge_target_x(self, state_name: str, bounds: QRect) -> float:
        w = self.width()
        if state_name == "edge_hide_left":
            return float(bounds.left() - round(w * EDGE_HIDE_FRACTION))
        if state_name == "edge_hide_right":
            return float(bounds.right() + 1 - w + round(w * EDGE_HIDE_FRACTION))
        if state_name == "edge_peek_left":
            return float(bounds.left() - round(w * EDGE_PEEK_FRACTION))
        if state_name == "edge_peek_right":
            return float(bounds.right() + 1 - w + round(w * EDGE_PEEK_FRACTION))
        return float(bounds.left())

    def _clamp_pos_to_rect(
        self,
        x: int,
        y: int,
        bounds: QRect,
        *,
        state_name: str | None = None,
    ) -> tuple[int, int]:
        active = state_name if state_name is not None else self._current_state_name
        min_x = bounds.left()
        max_x = max(min_x, bounds.right() - self.width() + 1)
        if active == "edge_hide_left":
            min_x = bounds.left() - round(self.width() * EDGE_HIDE_MAX_FRACTION)
        elif active == "edge_hide_right":
            max_x = bounds.right() + 1 - self.width() + round(self.width() * EDGE_HIDE_MAX_FRACTION)
        elif active == "edge_peek_left":
            min_x = bounds.left() - round(self.width() * EDGE_PEEK_MAX_FRACTION)
        elif active == "edge_peek_right":
            max_x = bounds.right() + 1 - self.width() + round(self.width() * EDGE_PEEK_MAX_FRACTION)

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
        self._stop_edge_timers()
        self._clear_slide_target()
        self._clear_corner_plan()
        avail = self._primary_screen_geometry()
        target_x = avail.right() - self.width() - self.corner_offset_x
        target_y = self._ground_y_for(avail)
        cx, cy = self._clamp_pos_to_rect(target_x, target_y, avail, state_name="stand")
        self._dragging = False
        self._left_pressed = False
        self._set_position(cx, cy)
        self.set_state("stand", interrupt=True)
        if present:
            self.set_pet_visible(True, persist=False)
            self.raise_()
        self._persist_position()
        if announce:
            self.show_bubble(self.scheduler.pick_line("recall"))

    def set_pet_visible(self, visible: bool, *, persist: bool = True) -> None:
        """Show or hide this pet window and optionally persist visibility."""
        target = bool(visible)
        if target:
            self.show()
            self.raise_()
        else:
            self._dragging = False
            self._left_pressed = False
            self._micro_look_timer.stop()
            self._sleep_zzz_timer.stop()
            self.cancel_social_override()
            if self.bubble.isVisible():
                self.bubble.hide()
            self.hide()
        if persist:
            self.config.set_pet_visible(self.pet_id, target)
            self.save_config()
        self.visibility_changed.emit(target)

    def reload_manifest(self, manifest: PetManifest) -> None:
        """Hot-reload sprite frames and metadata from an updated PetManifest."""
        self.manifest = manifest
        self._frame_store.set_manifest(manifest)
        self._motion_graph = MotionGraph.from_manifest(manifest)
        self.scheduler = BehaviorScheduler(
            available_states=manifest.states.keys(),
            pet_name=manifest.pet_name,
            duration_scale=self.config.state_duration_scale,
            edge_hide_enabled=self.config.edge_hide_enabled,
        )
        self._cancel_pending_loop_close()
        self._clear_transition_queue()
        self._clear_crossfade()
        self._clear_corner_plan()
        self.setWindowTitle(manifest.pet_name)
        self._resize_for_scale(keep_anchor=True)
        self.set_state(
            self._current_state_name if manifest.has_state(self._current_state_name) else "stand",
            interrupt=True,
        )

    def set_scale(self, scale: float) -> None:
        """Update pet rendering scale and persist config."""
        clamped = max(0.25, min(3.0, float(scale)))
        if abs(clamped - self._scale) < 1e-4:
            return
        self._scale = clamped
        self.config.set_pet_scale(self.pet_id, clamped)
        self._frame_store.clear()
        self._clear_crossfade()
        self._resize_for_scale(keep_anchor=True)
        self._persist_position()
        self.update()

    def set_always_on_top(self, enabled: bool) -> None:
        """Toggle always-on-top window flag and persist config."""
        self.config.always_on_top = bool(enabled)
        was_visible = self.isVisible()
        self._apply_window_flags()
        self.bubble.set_always_on_top(self.config.always_on_top)
        if was_visible:
            self.show()
        self.save_config()

    def set_micro_look_enabled(self, enabled: bool, *, persist: bool = True) -> None:
        """Toggle light 2.5D gaze/posture micro-drive and optionally persist config."""
        self.config.micro_look_enabled = bool(enabled)
        if persist:
            self.save_config()
        self._sync_micro_look_timer()
        self.update()

    def set_edge_hide_enabled(self, enabled: bool, *, persist: bool = True) -> None:
        """Toggle autonomous/drag screen-edge hiding preference."""
        self.config.edge_hide_enabled = bool(enabled)
        self.scheduler.set_edge_hide_enabled(bool(enabled))
        if persist:
            self.save_config()

    def set_look_target(self, point: QPointF | None) -> None:
        """Override 2.5D gaze target with a global point (e.g. companion cat); None uses cursor."""
        self._look_target = QPointF(point) if point is not None else None

    def start_social_slide(self, target_x: float, target_y: float | None = None) -> None:
        """Smoothly slide pet to a safe-zone coordinate for social choreography or anti-overlap."""
        if self._dragging or self.is_edge_hidden or self._current_state_name == "fall":
            return
        if abs(self._pos_x - self.x()) > 1.5 or abs(self._pos_y - self.y()) > 1.5:
            self._pos_x = float(self.x())
            self._pos_y = float(self.y())
        avail = self._current_screen_geometry()
        raw_y = round(target_y) if target_y is not None else round(self._pos_y)
        clamped_x, clamped_y = self._clamp_pos_to_rect(
            round(target_x), raw_y, avail, state_name="stand"
        )
        self._slide_speed = SOCIAL_SLIDE_SPEED_PX_PER_SEC
        self._slide_target_x = float(clamped_x)
        self._slide_target_y = float(clamped_y) if target_y is not None else None
        self._sync_motion_timer()

    def cancel_social_override(self) -> None:
        """Clear any active social gaze override and smooth slide target."""
        self.set_look_target(None)
        self._clear_slide_target()
        self._sync_motion_timer()
        self.update()

    def _sync_sleep_zzz_timer(self) -> None:
        should_run = (
            self.isVisible()
            and self._current_state_name == "sleep"
            and not self._dragging
            and not self.is_transitioning
        )
        if should_run and not self._sleep_zzz_timer.isActive():
            self._sleep_zzz_timer.start()
        elif not should_run and self._sleep_zzz_timer.isActive():
            self._sleep_zzz_timer.stop()

    def _on_sleep_zzz_tick(self) -> None:
        if self.isVisible() and self._current_state_name == "sleep" and not self._dragging:
            self.spawn_symbol_particle("zzz", count=1)
        else:
            self._sync_sleep_zzz_timer()

    def _sync_micro_look_timer(self) -> None:
        has_nonzero = (
            abs(self._micro_angle_deg) > 1e-4
            or abs(self._micro_offset_x) > 1e-4
            or abs(self._micro_offset_y) > 1e-4
            or abs(self._micro_breath_scale - 1.0) > 1e-4
        )
        should_run = self.isVisible() and (bool(self.config.micro_look_enabled) or has_nonzero)
        if should_run and not self._micro_look_timer.isActive():
            self._micro_look_timer.start()
        elif not should_run and self._micro_look_timer.isActive():
            self._micro_look_timer.stop()

    def _on_micro_look_tick(self) -> None:
        self.step_micro_look(MICRO_LOOK_INTERVAL_MS / 1000.0)
        self._sync_micro_look_timer()

    def step_micro_look(
        self,
        dt: float,
        cursor_global_pos: QPointF | None = None,
    ) -> tuple[float, float, float, float]:
        """Advance light 2.5D micro-look filter by `dt` seconds and return (angle, ox, oy, breath)."""
        if dt <= 0.0:
            return self.micro_look_state

        active = (
            bool(self.config.micro_look_enabled)
            and not self._dragging
            and not self.is_transitioning
            and (self._current_state_name in MICRO_LOOK_STATES or (
                self._look_target is not None and self._current_state_name in {"patpat", "feed", "sulk"}
            ))
        )
        alpha = 1.0 - math.exp(-dt / 0.18)

        if active:
            if self._look_target is not None:
                target_pt = self._look_target
            elif cursor_global_pos is not None:
                target_pt = cursor_global_pos
            else:
                cur = QCursor.pos()
                target_pt = QPointF(float(cur.x()), float(cur.y()))

            ax, ay = self._pose_face_anchor((0.5, 0.38))
            pivot_global_x = self.x() + self.width() * ax
            pivot_global_y = self.y() + self.height() * ay

            dx = target_pt.x() - pivot_global_x
            dy = target_pt.y() - pivot_global_y
            nx = math.tanh(dx / 280.0)
            ny = math.tanh(dy / 240.0)

            target_angle = max(
                -MICRO_LOOK_MAX_ANGLE_DEG,
                min(MICRO_LOOK_MAX_ANGLE_DEG, nx * MICRO_LOOK_MAX_ANGLE_DEG),
            )
            target_ox = max(
                -MICRO_LOOK_MAX_OFFSET_PX,
                min(MICRO_LOOK_MAX_OFFSET_PX, nx * MICRO_LOOK_MAX_OFFSET_PX),
            )
            target_oy = max(
                -MICRO_LOOK_MAX_OFFSET_PX,
                min(MICRO_LOOK_MAX_OFFSET_PX, ny * MICRO_LOOK_MAX_OFFSET_PX),
            )
            self._breath_phase = (
                self._breath_phase + dt * (2.0 * math.pi / MICRO_LOOK_BREATH_PERIOD_SEC)
            ) % (2.0 * math.pi)
            target_breath = 1.0 + math.sin(self._breath_phase) * MICRO_LOOK_BREATH_AMPLITUDE
        else:
            target_angle = 0.0
            target_ox = 0.0
            target_oy = 0.0
            target_breath = 1.0

        self._micro_angle_deg += (target_angle - self._micro_angle_deg) * alpha
        self._micro_offset_x += (target_ox - self._micro_offset_x) * alpha
        self._micro_offset_y += (target_oy - self._micro_offset_y) * alpha
        self._micro_breath_scale += (target_breath - self._micro_breath_scale) * alpha

        if not active:
            if abs(self._micro_angle_deg) < 1e-3:
                self._micro_angle_deg = 0.0
            if abs(self._micro_offset_x) < 1e-3:
                self._micro_offset_x = 0.0
            if abs(self._micro_offset_y) < 1e-3:
                self._micro_offset_y = 0.0
            if abs(self._micro_breath_scale - 1.0) < 1e-4:
                self._micro_breath_scale = 1.0

        self._micro_angle_deg = max(
            -MICRO_LOOK_MAX_ANGLE_DEG, min(MICRO_LOOK_MAX_ANGLE_DEG, self._micro_angle_deg)
        )
        self._micro_offset_x = max(
            -MICRO_LOOK_MAX_OFFSET_PX, min(MICRO_LOOK_MAX_OFFSET_PX, self._micro_offset_x)
        )
        self._micro_offset_y = max(
            -MICRO_LOOK_MAX_OFFSET_PX, min(MICRO_LOOK_MAX_OFFSET_PX, self._micro_offset_y)
        )
        self._micro_breath_scale = max(
            1.0 - MICRO_LOOK_BREATH_AMPLITUDE,
            min(1.0 + MICRO_LOOK_BREATH_AMPLITUDE, self._micro_breath_scale),
        )

        self.update()
        return self.micro_look_state

    def _cancel_pending_loop_close(self) -> None:
        self._pending_loop_close = None
        if self._loop_close_timer.isActive():
            self._loop_close_timer.stop()

    def _clear_transition_queue(self) -> None:
        self._transition_queue.clear()
        self._active_transition_step = None
        self._transition_frame_index = 0
        self._transition_frame_count = 0
        self._pending_target_request = None

    def _clear_crossfade(self) -> None:
        self._crossfade_from_pixmap = None
        self._crossfade_elapsed_ms = 0.0
        self._crossfade_duration_ms = 0.0

    def _trigger_squash_stretch(self) -> None:
        self._squash_elapsed_ms = 0.0
        self._squash_duration_ms = SQUASH_DURATION_MS

    def _clear_slide_target(self) -> None:
        self._slide_target_x = None
        self._slide_target_y = None
        self._slide_speed = EDGE_SLIDE_SPEED_PX_PER_SEC

    def _clear_corner_plan(self) -> None:
        self._pending_corner_state = None
        self._pending_corner_duration_sec = None
        self._pending_corner_bubble = None
        self._corner_target_x = None

    def _stop_edge_timers(self) -> None:
        if self._edge_peek_timer.isActive():
            self._edge_peek_timer.stop()
        if self._edge_peek_return_timer.isActive():
            self._edge_peek_return_timer.stop()

    def _capture_current_frame(self) -> tuple[QPixmap, tuple[float, float]]:
        if self._active_transition_step is not None:
            step = self._active_transition_step
            pm = self._load_clip_pixmap(
                step.spec,
                self._transition_frame_index,
                reverse=step.reverse,
                mirror=step.mirror,
            )
            start = self.manifest.resolve_state(step.from_state).anchor_offset
            end = self.manifest.resolve_state(step.to_state).anchor_offset
            # A single-frame edge shows its source anchor before committing the destination.
            t = self._transition_frame_index / max(1, self._transition_frame_count - 1)
            return pm, (
                start[0] + (end[0] - start[0]) * t,
                start[1] + (end[1] - start[1]) * t,
            )
        pm = self._load_pixmap(self._current_spec, self._frame_index)
        return pm, self._current_spec.anchor_offset

    def _on_loop_close_timeout(self) -> None:
        req = self._pending_loop_close
        if req is None:
            return
        self._pending_loop_close = None
        self._begin_state_transition(req, interrupt=False)

    def _activate_next_transition_step(self) -> None:
        if not self._transition_queue:
            self._active_transition_step = None
            return
        step = self._transition_queue.popleft()
        self._active_transition_step = step
        self._transition_frame_index = 0
        self._transition_frame_count = max(1, self._frame_store.frame_count(step.spec))
        interval_ms = max(16, round(1000.0 / max(0.5, step.spec.fps)))
        self._anim_timer.start(interval_ms)
        self.update()

    def _begin_state_transition(self, req: _PendingStateRequest, *, interrupt: bool) -> None:
        prev_state = self._current_state_name
        route = self._motion_graph.find_route(prev_state, req.state_name, facing_left=self._facing_left)
        if prev_state == "fall" and req.state_name == "sulk" and not route.steps:
            landing = self._motion_graph.find_route("fall", "stand", facing_left=self._facing_left)
            if landing.steps:
                route = landing

        if route.has_transitions:
            self._play_transition_steps(req, route.steps)
            return

        if (req.state_name in DIRECTED_WALKS and self._facing_left != (req.state_name == "walk_left")
                and prev_state != "stand"):
            # A feed/pat (or another unconnected pose) first settles onto the same-facing
            # seat. Its authored rise and turn then lead into the requested gait.
            standing = self._motion_graph.find_route("stand", req.state_name, facing_left=self._facing_left)
            if standing.steps:
                snapshot = self._capture_current_frame()
                self._transition_queue = deque(standing.steps)
                self._pending_target_request = req
                self._commit_state(
                    _PendingStateRequest("stand"),
                    crossfade_ms=self._motion_graph.find_route(prev_state, "stand").crossfade_ms,
                    snapshot=snapshot,
                )
                if self._transition_queue and not self.is_crossfading:
                    self._activate_next_transition_step()
                return

        snapshot = self._capture_current_frame() if route.use_crossfade else None
        apply_squash = route.use_crossfade and prev_state != req.state_name
        self._commit_state(
            req,
            crossfade_ms=route.crossfade_ms if route.use_crossfade else 0,
            apply_squash=apply_squash,
            snapshot=snapshot,
        )

    def _play_transition_steps(self, req: _PendingStateRequest, steps: tuple[TransitionStep, ...]) -> None:
        self._return_timer.stop()
        self._behavior_timer.stop()
        self._clear_crossfade()
        self._transition_queue = deque(steps)
        self._pending_target_request = req
        self._activate_next_transition_step()
        self._sync_motion_timer()

    def face_social_partner(self, partner_x: float) -> None:
        """Finish an in-place turn and sit before the greeting, when turn footage exists."""
        direction = "walk_right" if partner_x > self.center_global_pos().x() else "walk_left"
        previous = self._last_walk_direction
        if previous and previous != direction:
            approach = self.motion_graph.find_route(self.current_state, previous, facing_left=self._facing_left)
            turn = self.motion_graph.find_route(previous, direction)
            sit = self.motion_graph.find_route(direction, "stand")
            if (self.current_state == previous or approach.steps) and len(turn.steps) == 1 and sit.steps:
                self._play_transition_steps(
                    _PendingStateRequest(state_name="stand"), approach.steps + turn.steps + sit.steps
                )
                return
        if self.current_state != "stand":
            self.set_state("stand")

    def _commit_state(
        self,
        req: _PendingStateRequest,
        *,
        crossfade_ms: int = 0,
        apply_squash: bool = False,
        snapshot: tuple[QPixmap, tuple[float, float]] | None = None,
    ) -> None:
        prev_state = self._current_state_name
        state_name = req.state_name

        self._return_timer.stop()
        spec = self.manifest.resolve_state(state_name)
        self._current_state_name = state_name
        self._current_spec = spec
        self._frame_index = 0
        self._repeat_remaining = max(1, spec.repeat)

        if state_name in ("walk_left", "walk_right"):
            self._facing_left = state_name == "walk_left"
            self._last_walk_direction = state_name
            self._walk_elapsed_sec = 0.0

        if prev_state in EDGE_STATES and state_name not in EDGE_STATES:
            self._stop_edge_timers()
            self._clear_slide_target()
            if not self._dragging:
                avail = self._current_screen_geometry()
                cx, cy = self._clamp_pos_to_rect(
                    round(self._pos_x), round(self._pos_y), avail, state_name=state_name
                )
                self._set_position(cx, cy)

        if crossfade_ms > 0 and snapshot is not None and not snapshot[0].isNull():
            self._crossfade_from_pixmap, self._crossfade_from_anchor = snapshot
            self._crossfade_elapsed_ms = 0.0
            self._crossfade_duration_ms = float(crossfade_ms)
        else:
            self._clear_crossfade()

        if apply_squash:
            self._trigger_squash_stretch()

        interval_ms = max(16, round(1000.0 / max(0.5, spec.fps)))
        self._anim_timer.start(interval_ms)

        if state_name in FORCE_INTERRUPT_STATES or self._transition_queue:
            self._behavior_timer.stop()
        elif not (prev_state in EDGE_STATES and state_name in EDGE_STATES
                  and req.autonomous_duration_sec is None):
            # Hide and peek share the original dwell timer.
            delay_sec = (
                req.autonomous_duration_sec
                if req.autonomous_duration_sec is not None
                else self.scheduler.sample_state_duration(
                    state_name, is_hungry=self.pet_state.hunger < 35
                )
            )
            self._behavior_timer.start(max(100, round(delay_sec * 1000)))

        if req.auto_return_sec is not None and req.auto_return_sec > 0:
            self._return_timer.start(max(100, round(req.auto_return_sec * 1000)))

        self._sync_motion_timer()
        self._sync_micro_look_timer()
        self._sync_sleep_zzz_timer()
        if req.bubble_text:
            self.show_bubble(req.bubble_text)
        self.state_changed.emit(self._current_state_name)
        self.update()

    def set_state(
        self,
        state_name: str,
        *,
        auto_return_sec: float | None = None,
        bubble_text: str | None = None,
        autonomous_duration_sec: float | None = None,
        interrupt: bool = True,
    ) -> None:
        """Switch pet to the requested state via MotionGraph transitions or crossfade fallback."""
        req = _PendingStateRequest(
            state_name=state_name,
            auto_return_sec=auto_return_sec,
            bubble_text=bubble_text,
            autonomous_duration_sec=autonomous_duration_sec,
        )

        if interrupt:
            self._cancel_pending_loop_close()
            if state_name not in ("walk_left", "walk_right"):
                self._clear_corner_plan()

        if self._transition_queue and self._active_transition_step is None:
            if not interrupt:
                return
            self._clear_transition_queue()
        if self._active_transition_step is not None:
            if interrupt:
                if state_name in DIRECTED_WALKS:
                    # Finish this physical edge before redirecting a walk. Cutting a
                    # turn halfway and committing an opposite gait would flip the cat.
                    if self.pending_target_state != state_name:
                        self._transition_queue.clear()
                    self._pending_target_request = req
                    return
                if (
                    self._active_transition_step.interruptible
                    or state_name in FORCE_INTERRUPT_STATES
                ):
                    snapshot = self._capture_current_frame()
                    step = self._active_transition_step
                    past_midpoint = self._transition_frame_index * 2 > self._transition_frame_count - 1
                    self._facing_left = step.ends_left if past_midpoint else step.starts_left
                    self._clear_transition_queue()
                    self._commit_state(
                        req,
                        crossfade_ms=FALLBACK_CROSSFADE_MS,
                        apply_squash=True,
                        snapshot=snapshot,
                    )
                    return
                self._transition_queue.clear()
                self._pending_target_request = req
                return
            return

        if (
            not interrupt
            and state_name != self._current_state_name
            and self._current_spec.loop
            and self._frame_index > 0
            and self._frame_store.frame_count(self._current_spec) > 1
        ):
            self._pending_loop_close = req
            self._loop_close_timer.start(LOOP_CLOSE_TIMEOUT_MS)
            return

        self._begin_state_transition(req, interrupt=interrupt)

    def _return_to_stand(self) -> None:
        if self._dragging or self._current_state_name == "fall":
            return
        self.set_state("stand")

    def _sync_motion_timer(self) -> None:
        needs_motion = (
            (self._current_state_name in ("walk_left", "walk_right") and not self.is_transitioning)
            or (self._current_state_name == "fall" and not self.is_transitioning)
            or bool(self._hearts)
            or self.is_crossfading
            or self._squash_duration_ms > 0.0
            or self._slide_target_x is not None
            or self._slide_target_y is not None
        )
        if needs_motion and not self._motion_timer.isActive():
            self._motion_timer.start()
        elif not needs_motion and self._motion_timer.isActive():
            self._motion_timer.stop()

    def _load_clip_pixmap(
        self,
        spec: StateSpec | TransitionSpec,
        frame_index: int,
        *,
        reverse: bool = False,
        mirror: bool = False,
    ) -> QPixmap:
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        target_w, target_h = self._target_window_size(self._scale)
        phys_w = max(1, round(target_w * dpr))
        phys_h = max(1, round(target_h * dpr))
        pixmap = self._frame_store.get_pixmap(
            spec,
            frame_index,
            (phys_w, phys_h),
            reverse=reverse,
            mirror=mirror,
        )
        if pixmap.isNull():
            return pixmap
        if abs(pixmap.devicePixelRatio() - dpr) > 1e-4:
            pixmap = QPixmap(pixmap)
            pixmap.setDevicePixelRatio(dpr)
        return pixmap

    def _load_pixmap(self, state_spec: StateSpec, frame_index: int) -> QPixmap:
        # walk_left already gets its own orientation from the state manifest.
        return self._load_clip_pixmap(state_spec, frame_index, mirror=self._reflect_pose(state_spec))

    def _reflect_pose(self, state_spec: StateSpec) -> bool:
        return bool(self.manifest.transitions) and self._facing_left and state_spec.name not in DIRECTED_WALKS

    def _pose_face_anchor(self, default: tuple[float, float]) -> tuple[float, float]:
        x, y = self._current_spec.face_anchor or default
        return (1.0 - x if self._reflect_pose(self._current_spec) else x), y

    def advance_frame(self) -> None:
        """Advance active transition step or sprite animation by one frame."""
        if self._active_transition_step is not None:
            next_idx = self._transition_frame_index + 1
            if next_idx < self._transition_frame_count:
                self._transition_frame_index = next_idx
                self.update()
                return

            finished_step = self._active_transition_step
            self._facing_left = finished_step.ends_left
            if finished_step.to_state in ("walk_left", "walk_right"):
                self._last_walk_direction = finished_step.to_state
            if self._transition_queue:
                self._current_state_name = finished_step.to_state
                self._activate_next_transition_step()
                return

            self._active_transition_step = None
            req = self._pending_target_request
            self._pending_target_request = None
            if req is not None and req.state_name != finished_step.to_state:
                self._current_state_name = finished_step.to_state
                self._current_spec = self.manifest.resolve_state(finished_step.to_state)
                self._frame_index = 0
                self._begin_state_transition(req, interrupt=True)
            else:
                self._commit_state(req or _PendingStateRequest(state_name=finished_step.to_state))
            return

        if self._transition_queue:
            return  # Keep frame zero at the seat until the blend into this hub completes.
        frame_count = self._frame_store.frame_count(self._current_spec)
        if frame_count <= 0:
            return

        next_index = self._frame_index + 1
        if next_index >= frame_count:
            if self._current_spec.loop:
                self._frame_index = 0
                if self._pending_loop_close is not None:
                    req = self._pending_loop_close
                    self._cancel_pending_loop_close()
                    self._begin_state_transition(req, interrupt=False)
                    return
            else:
                self._repeat_remaining -= 1
                if self._repeat_remaining <= 0:
                    # Wait for explicit auto_return_sec if active (e.g. 2s sulk)
                    if not self._return_timer.isActive():
                        self.set_state("stand")
                        return
                    self._frame_index = frame_count - 1
                else:
                    self._frame_index = 0
        else:
            self._frame_index = next_index

        self.update()

    def enter_edge_hide(self, side: str | None = None, *, smooth: bool = False) -> str:
        """Tuck pet partially off the left or right screen edge (48%-56% hidden)."""
        avail = self._current_screen_geometry()
        if side not in ("left", "right"):
            center_x = self.x() + self.width() * 0.5
            dist_left = abs(center_x - avail.left())
            dist_right = abs(avail.right() - center_x)
            chosen_side = "left" if dist_left <= dist_right else "right"
        else:
            chosen_side = side

        state_name = "edge_hide_left" if chosen_side == "left" else "edge_hide_right"
        self._dragging = False
        self._left_pressed = False
        self._clear_corner_plan()
        self._stop_edge_timers()

        target_x = self._edge_target_x(state_name, avail)
        ground_y = self._ground_y_for(avail)
        target_y = float(max(avail.top(), min(ground_y, round(self._pos_y))))

        duration_sec = self.scheduler.edge_hide_duration_sec()
        self.set_state(state_name, autonomous_duration_sec=duration_sec, interrupt=True)

        if smooth:
            self._slide_speed = EDGE_SLIDE_SPEED_PX_PER_SEC
            self._slide_target_x = target_x
            self._slide_target_y = target_y
            self._sync_motion_timer()
        else:
            self._clear_slide_target()
            self._set_position(target_x, target_y)
            self._trigger_squash_stretch()
            self._sync_motion_timer()

        self._edge_peek_timer.start(max(100, round(self.scheduler.edge_peek_interval_sec() * 1000)))
        self.update()
        return state_name

    def exit_edge_hide(self, *, spawn_hearts: bool = True) -> None:
        """Pop pet back into the desktop safe zone from edge-hide/peek state."""
        was_left = self._current_state_name in ("edge_hide_left", "edge_peek_left")
        avail = self._current_screen_geometry()
        safe_margin = 24
        if was_left:
            safe_x = avail.left() + safe_margin
        else:
            safe_x = avail.right() + 1 - self.width() - safe_margin
        safe_y = self._ground_y_for(avail)
        cx, cy = self._clamp_pos_to_rect(safe_x, safe_y, avail, state_name="stand")

        self._stop_edge_timers()
        self._clear_slide_target()
        self._clear_corner_plan()
        self._set_position(cx, cy)
        self.set_state("stand", interrupt=True)
        self._trigger_squash_stretch()
        self._sync_motion_timer()
        if spawn_hearts:
            self.spawn_symbol_particle("heart", count=3)
        self._persist_position()

    def _trigger_edge_peek(self, *, spawn_question: bool = False) -> None:
        if self._current_state_name not in EDGE_HIDE_STATES:
            return
        avail = self._current_screen_geometry()
        if self._edge_peek_timer.isActive():
            self._edge_peek_timer.stop()

        peek_state = (
            "edge_peek_left" if self._current_state_name == "edge_hide_left" else "edge_peek_right"
        )
        peek_x = self._edge_target_x(peek_state, avail)
        target_y = float(max(avail.top(), min(self._ground_y_for(avail), round(self._pos_y))))

        self.set_state(peek_state)
        self._clear_slide_target()
        self._set_position(peek_x, target_y)
        self._trigger_squash_stretch()
        if spawn_question:
            self.spawn_symbol_particle("question", count=1)
        self._edge_peek_return_timer.start(
            max(100, round(self.scheduler.edge_peek_duration_sec() * 1000))
        )
        self._sync_motion_timer()

    def _on_edge_peek_timer(self) -> None:
        if self._current_state_name in EDGE_HIDE_STATES:
            self._trigger_edge_peek(spawn_question=False)

    def _on_edge_peek_return_timeout(self) -> None:
        if self._current_state_name not in EDGE_PEEK_STATES:
            return
        avail = self._current_screen_geometry()
        hide_state = (
            "edge_hide_left" if self._current_state_name == "edge_peek_left" else "edge_hide_right"
        )
        hide_x = self._edge_target_x(hide_state, avail)
        target_y = float(max(avail.top(), min(self._ground_y_for(avail), round(self._pos_y))))

        self.set_state(hide_state)
        self._clear_slide_target()
        self._set_position(hide_x, target_y)
        self._edge_peek_timer.start(max(100, round(self.scheduler.edge_peek_interval_sec() * 1000)))

    def handle_edge_hover(self) -> bool:
        """Handle mouse hovering over the exposed edge-hidden pet body (peek + `?` particle)."""
        if self._current_state_name not in EDGE_HIDE_STATES:
            return False
        now = time.monotonic()
        if now - self._last_hover_peek_ts < EDGE_HOVER_COOLDOWN_SEC:
            return False
        self._last_hover_peek_ts = now
        self._trigger_edge_peek(spawn_question=True)
        return True

    def _detect_edge_snap_side(self) -> str | None:
        if not self.config.edge_hide_enabled:
            return None
        avail = self._current_screen_geometry()
        dist_left = self.x() - avail.left()
        dist_right = avail.right() - (self.x() + self.width() - 1)
        if dist_left <= EDGE_SNAP_MARGIN_PX:
            return "left"
        if dist_right <= EDGE_SNAP_MARGIN_PX:
            return "right"
        return None

    def show_bubble(self, text: str, duration_ms: int = 3400) -> None:
        """Floating speech bubbles are disabled per user preference."""
        _ = (text, duration_ms)
        if self.bubble.isVisible():
            self.bubble.hide()

    def spawn_symbol_particle(self, kind: str = "heart", count: int = 1) -> None:
        """Spawn rising vector symbol particles (`heart`, `zzz`, `note`, `question`, `anger`)."""
        raw_kind = kind.strip().lower() if isinstance(kind, str) and kind.strip() else "heart"
        normalized_kind = raw_kind if raw_kind in SUPPORTED_PARTICLE_KINDS else "heart"
        center_x = self.width() * 0.5
        if self._current_state_name in ("edge_hide_left", "edge_peek_left"):
            center_x = self.width() * 0.72
        elif self._current_state_name in ("edge_hide_right", "edge_peek_right"):
            center_x = self.width() * 0.28
        start_y = self.height() * 0.34
        for _ in range(max(1, int(count))):
            if normalized_kind == "zzz":
                vx = self._fx_rng.uniform(-6.0, 12.0)
                vy = self._fx_rng.uniform(-24.0, -15.0)
                size = self._fx_rng.uniform(11.0, 15.0)
                lifetime = self._fx_rng.uniform(1.35, 1.85)
            elif normalized_kind == "note":
                vx = self._fx_rng.uniform(-16.0, 16.0)
                vy = self._fx_rng.uniform(-38.0, -24.0)
                size = self._fx_rng.uniform(10.0, 14.0)
                lifetime = self._fx_rng.uniform(1.0, 1.4)
            elif normalized_kind == "anger":
                vx = self._fx_rng.uniform(-12.0, 12.0)
                vy = self._fx_rng.uniform(-34.0, -20.0)
                size = self._fx_rng.uniform(11.0, 15.0)
                lifetime = self._fx_rng.uniform(0.9, 1.25)
            else:
                vx = self._fx_rng.uniform(-14.0, 14.0)
                vy = self._fx_rng.uniform(-42.0, -28.0)
                size = self._fx_rng.uniform(9.0, 13.0)
                lifetime = self._fx_rng.uniform(0.95, 1.3)
            self._hearts.append(
                _SymbolParticle(
                    x=center_x + self._fx_rng.uniform(-self.width() * 0.14, self.width() * 0.14),
                    y=start_y + self._fx_rng.uniform(-6.0, 6.0),
                    vx=vx,
                    vy=vy,
                    size=size,
                    kind=normalized_kind,
                    lifetime=lifetime,
                )
            )
        self._sync_motion_timer()
        self.update()

    def spawn_hearts(self, count: int = 3) -> None:
        """Spawn rising pink heart particles above XiaoMi's head."""
        self.spawn_symbol_particle("heart", count=count)

    def pat(self) -> None:
        """Handle a gentle head pat interaction."""
        self._clear_slide_target()
        self.pet_state.pat()
        self.save_state()
        self.pet_stats_changed.emit()
        self.spawn_hearts(count=3)
        self.set_state(
            "patpat", auto_return_sec=self.scheduler.sample_state_duration("patpat"),
            bubble_text=self.scheduler.pick_line("pat"),
        )
        self.pat_triggered.emit()

    def feed(self, snack_type: str = "fish") -> None:
        """Feed XiaoMi dried fish or cat treat."""
        self._clear_slide_target()
        if snack_type == "treat":
            amount = 26
            line_key = "feed_treat"
        else:
            amount = 18
            line_key = "feed_fish"
        self.pet_state.feed(amount=amount)
        self.save_state()
        self.pet_stats_changed.emit()
        self.spawn_hearts(count=2)
        self.set_state(
            "feed", auto_return_sec=self.scheduler.sample_state_duration("feed"),
            bubble_text=self.scheduler.pick_line(line_key),
        )
        self.feed_triggered.emit(snack_type)

    def trigger_easter_egg(self, state_name: str | None = None) -> str:
        """Trigger a specific or random real-photo easter egg posture."""
        self._clear_slide_target()
        if state_name is not None:
            chosen = state_name
            line = self.scheduler.pick_line(state_name)
        else:
            chosen, line = self.scheduler.choose_easter_egg()
        self.set_state(
            chosen,
            bubble_text=line,
            autonomous_duration_sec=self.scheduler.sample_state_duration(chosen),
        )
        return chosen

    def start_fall(self) -> None:
        """Enter gravity fall from the current window position."""
        self.cancel_social_override()
        self._fall_start_y = float(self.y())
        self._pos_x = float(self.x())
        self._pos_y = float(self.y())
        self._fall_vy = 0.0
        self._bounce_count = 0
        self.set_state("fall")

    def step_physics(self, dt: float) -> None:
        """Advance walking, gravity fall, crossfade/squash polish, sliding, and particles."""
        if dt <= 0:
            return

        needs_repaint = False
        if self.is_crossfading:
            self._crossfade_elapsed_ms += dt * 1000.0
            if self._crossfade_elapsed_ms >= self._crossfade_duration_ms:
                self._clear_crossfade()
                if self._transition_queue and self._active_transition_step is None:
                    self._activate_next_transition_step()
            needs_repaint = True

        if self._squash_duration_ms > 0.0:
            self._squash_elapsed_ms += dt * 1000.0
            if self._squash_elapsed_ms >= self._squash_duration_ms:
                self._squash_elapsed_ms = 0.0
                self._squash_duration_ms = 0.0
            needs_repaint = True

        sliding = self._slide_target_x is not None or self._slide_target_y is not None
        if sliding:
            if abs(self._pos_x - self.x()) > 1.5 or abs(self._pos_y - self.y()) > 1.5:
                self._pos_x = float(self.x())
                self._pos_y = float(self.y())
            step_dist = max(1.0, self._slide_speed) * dt
            nx = self._pos_x
            ny = self._pos_y
            done_x = True
            done_y = True
            if self._slide_target_x is not None:
                diff_x = self._slide_target_x - self._pos_x
                if abs(diff_x) <= step_dist:
                    nx = self._slide_target_x
                else:
                    nx = self._pos_x + math.copysign(step_dist, diff_x)
                    done_x = False
            if self._slide_target_y is not None:
                diff_y = self._slide_target_y - self._pos_y
                if abs(diff_y) <= step_dist:
                    ny = self._slide_target_y
                else:
                    ny = self._pos_y + math.copysign(step_dist, diff_y)
                    done_y = False
            self._set_position(nx, ny)
            if done_x and done_y and self._current_state_name not in ("walk_left", "walk_right"):
                self._clear_slide_target()

        avail = self._current_screen_geometry()
        ground_y = float(self._ground_y_for(avail))

        if (self._current_state_name in ("walk_left", "walk_right") and not self.is_transitioning
                and not self.is_waiting_loop_close and not self._dragging and not sliding):
            base_vx = self._current_spec.move_vx
            if base_vx == 0.0:
                base_vx = -45.0 if self._current_state_name == "walk_left" else 45.0

            self._walk_elapsed_sec += dt
            u = min(1.0, self._walk_elapsed_sec / WALK_SPEED_RAMP_SEC)
            ramp_in = 0.2 + 0.8 * (u * u * (3.0 - 2.0 * u))
            ramp_out = 1.0
            if self._corner_target_x is not None:
                dist_corner = abs(self._corner_target_x - self._pos_x)
                if dist_corner < 24.0:
                    ramp_out = max(0.25, dist_corner / 24.0)
            elif self._behavior_timer.isActive():
                rem_ms = self._behavior_timer.remainingTime()
                if 0 <= rem_ms < round(WALK_SPEED_RAMP_SEC * 1000):
                    ramp_out = max(0.2, rem_ms / (WALK_SPEED_RAMP_SEC * 1000.0))

            vx = base_vx * ramp_in * ramp_out
            candidate_x = self._pos_x + vx * dt

            if self._corner_target_x is not None and self._pending_corner_state is not None:
                arrived = (
                    self._current_state_name == "walk_left"
                    and candidate_x <= self._corner_target_x + 2.0
                ) or (
                    self._current_state_name == "walk_right"
                    and candidate_x >= self._corner_target_x - 2.0
                )
                if arrived:
                    target_x = self._corner_target_x
                    pending_state = self._pending_corner_state
                    pending_dur = self._pending_corner_duration_sec
                    pending_bubble = self._pending_corner_bubble
                    self._clear_corner_plan()
                    self._set_position(target_x, ground_y)
                    self.set_state(
                        pending_state,
                        bubble_text=pending_bubble,
                        autonomous_duration_sec=pending_dur,
                        interrupt=False,
                    )
                else:
                    self._set_position(candidate_x, ground_y)
            else:
                next_state, clamped_x = self.scheduler.resolve_walk_boundary(
                    state=self._current_state_name,
                    x=candidate_x,
                    width=self.width(),
                    min_x=avail.left(),
                    max_x=avail.right() + 1,
                    allow_edge_hide=bool(
                        self.config.edge_hide_enabled and self.scheduler.edge_hide_enabled
                    ),
                    rng=self.scheduler.rng,
                )
                self._set_position(clamped_x, ground_y)
                if next_state in EDGE_HIDE_STATES:
                    side = "left" if next_state == "edge_hide_left" else "right"
                    self.enter_edge_hide(side, smooth=True)
                elif next_state != self._current_state_name:
                    remaining_ms = self._behavior_timer.remainingTime()
                    remaining_sec = (
                        remaining_ms / 1000.0
                        if remaining_ms > 500
                        else self.scheduler.sample_state_duration(next_state)
                    )
                    self.set_state(next_state, autonomous_duration_sec=remaining_sec, interrupt=False)

        elif self._current_state_name == "fall" and not self.is_transitioning:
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
                        round(self._pos_x), round(ground_y), avail, state_name="stand"
                    )
                    self._set_position(clamped_x, clamped_y)
                    self._persist_position()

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

        if self._hearts:
            alive: list[_SymbolParticle] = []
            for p in self._hearts:
                p.age += dt
                if p.age < p.lifetime:
                    p.x += p.vx * dt
                    p.y += p.vy * dt
                    alive.append(p)
            self._hearts = alive
            needs_repaint = True

        if needs_repaint:
            self.update()

        self._sync_motion_timer()

    def _on_motion_tick(self) -> None:
        self.step_physics(MOTION_INTERVAL_MS / 1000.0)

    def _on_autonomous_tick(self) -> None:
        if self._dragging or self._current_state_name in FORCE_INTERRUPT_STATES:
            return
        if self._current_state_name in EDGE_STATES:
            self.exit_edge_hide(spawn_hearts=False)
            return
        decision = self.scheduler.next_decision(self._current_state_name, self.pet_state)
        avail = self._current_screen_geometry()
        corner_plan = self.scheduler.plan_corner_cozy(
            decision.next_state,
            self._pos_x,
            self.width(),
            avail.left(),
            avail.right() + 1,
        )
        if corner_plan is not None:
            walk_state, corner_target_x = corner_plan
            self._pending_corner_state = decision.next_state
            self._pending_corner_duration_sec = decision.duration_sec
            self._pending_corner_bubble = decision.bubble_text
            self._corner_target_x = corner_target_x
            walk_budget = max(12.0, abs(corner_target_x - self._pos_x) / 30.0 + 4.0)
            self.set_state(
                walk_state,
                autonomous_duration_sec=walk_budget,
                interrupt=False,
            )
            return

        self.set_state(
            decision.next_state,
            bubble_text=decision.bubble_text,
            autonomous_duration_sec=decision.duration_sec,
            interrupt=False,
        )

    def _on_decay_tick(self) -> None:
        self.pet_state.tick_decay()
        self.save_state()
        self.pet_stats_changed.emit()

    def _persist_position(self) -> None:
        self.config.set_pet_last_pos(self.pet_id, [self.x(), self.y()])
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
        self.config.set_pet_last_pos(self.pet_id, [self.x(), self.y()])
        self.save_config()
        self.save_state()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._suppress_next_release = False
            if sys.platform == "darwin" and bool(
                event.modifiers() & Qt.KeyboardModifier.MetaModifier
            ):
                self.context_menu_requested.emit(event.globalPosition().toPoint())
                event.accept()
                return
            global_pos = event.globalPosition().toPoint()
            self._left_pressed = True
            self._dragging = False
            self._press_global_pos = global_pos
            self._drag_offset = global_pos - self.frameGeometry().topLeft()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        super().enterEvent(event)
        if not self._dragging and self._current_state_name in EDGE_HIDE_STATES:
            self.handle_edge_hover()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._left_pressed and (event.buttons() & Qt.MouseButton.LeftButton):
            global_pos = event.globalPosition().toPoint()
            delta = global_pos - self._press_global_pos
            distance = math.hypot(delta.x(), delta.y())
            if not self._dragging and distance > DRAG_THRESHOLD_PX:
                self._dragging = True
                self._stop_edge_timers()
                self.cancel_social_override()
                self._clear_corner_plan()
                # Snap drag anchor to XiaoMi's scruff / upper chest (center-x, 28% y)
                # so the lifted cat always hangs cleanly under the cursor.
                self._drag_offset = QPoint(
                    round(self.width() * 0.5),
                    round(self.height() * 0.28),
                )
                bubble = (
                    self.scheduler.pick_line("drag")
                    if self.scheduler.rng.random() < 0.45
                    else None
                )
                self.set_state("drag", bubble_text=bubble, interrupt=True)
                self.drag_started.emit()

            if self._dragging:
                new_top_left = global_pos - self._drag_offset
                self._set_position(new_top_left.x(), new_top_left.y())
            event.accept()
            return

        if not self._left_pressed and not self._dragging and self._current_state_name in EDGE_HIDE_STATES:
            self.handle_edge_hover()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._left_pressed:
            self._left_pressed = False
            if self._dragging:
                self._dragging = False
                snap_side = self._detect_edge_snap_side()
                if snap_side is not None:
                    self.enter_edge_hide(snap_side, smooth=False)
                else:
                    self.start_fall()
            elif self._suppress_next_release:
                self._suppress_next_release = False
            elif self._current_state_name in EDGE_STATES:
                self.exit_edge_hide(spawn_hearts=True)
            else:
                self.pat()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = True
            self._press_global_pos = event.globalPosition().toPoint()
            self._dragging = False
            self._suppress_next_release = True
            self.trigger_easter_egg()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _draw_anchored_pixmap(
        self,
        painter: QPainter,
        pixmap: QPixmap,
        anchor_offset: tuple[float, float],
    ) -> None:
        if pixmap.isNull():
            return
        dx, dy = anchor_offset
        dpr = max(1.0, float(pixmap.devicePixelRatio()))
        logical_w = round(pixmap.width() / dpr)
        logical_h = round(pixmap.height() / dpr)
        draw_x = (self.width() - logical_w) // 2 + round(dx * self._scale)
        draw_y = (self.height() - logical_h) + round(dy * self._scale)
        painter.drawPixmap(draw_x, draw_y, pixmap)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pixmap, anchor_offset = self._capture_current_frame()

        painter.save()
        sx, sy = self.squash_stretch_scale
        if abs(sx - 1.0) > 1e-4 or abs(sy - 1.0) > 1e-4:
            foot_x = self.width() * 0.5
            foot_y = float(self.height())
            painter.translate(foot_x, foot_y)
            painter.scale(sx, sy)
            painter.translate(-foot_x, -foot_y)

        angle_deg, ox, oy, breath = self.micro_look_state
        if (
            abs(angle_deg) > 1e-4
            or abs(ox) > 1e-4
            or abs(oy) > 1e-4
            or abs(breath - 1.0) > 1e-4
        ):
            anchor_x, anchor_y = self._pose_face_anchor((0.5, 1.0))
            pivot_x = self.width() * anchor_x
            pivot_y = self.height() * anchor_y
            painter.translate(ox, oy)
            painter.translate(pivot_x, pivot_y)
            painter.rotate(angle_deg)
            painter.scale(breath, breath)
            painter.translate(-pivot_x, -pivot_y)

        if self.is_crossfading and self._crossfade_from_pixmap is not None:
            t = self.crossfade_progress
            alpha_new = t * t * (3.0 - 2.0 * t)
            alpha_old = 1.0 - alpha_new
            if alpha_old > 0.01:
                painter.setOpacity(alpha_old)
                self._draw_anchored_pixmap(
                    painter, self._crossfade_from_pixmap, self._crossfade_from_anchor
                )
            painter.setOpacity(alpha_new)
            self._draw_anchored_pixmap(painter, pixmap, anchor_offset)
            painter.setOpacity(1.0)
        else:
            self._draw_anchored_pixmap(painter, pixmap, anchor_offset)
        painter.restore()

        for particle in self._hearts:
            progress = particle.age / max(0.05, particle.lifetime)
            alpha = max(0, min(255, round((1.0 - progress) * 235)))
            self._draw_symbol_particle(painter, particle.kind, particle.x, particle.y, particle.size, alpha)

    @classmethod
    def _draw_symbol_particle(
        cls,
        painter: QPainter,
        kind: str,
        cx: float,
        cy: float,
        size: float,
        alpha: int,
    ) -> None:
        if kind == "question":
            cls._draw_question(painter, cx, cy, size, alpha)
        elif kind == "zzz":
            cls._draw_zzz(painter, cx, cy, size, alpha)
        elif kind == "note":
            cls._draw_note(painter, cx, cy, size, alpha)
        elif kind == "anger":
            cls._draw_anger(painter, cx, cy, size, alpha)
        else:
            cls._draw_heart(painter, cx, cy, size, alpha)

    @staticmethod
    def _draw_heart(painter: QPainter, cx: float, cy: float, size: float, alpha: int) -> None:
        s = size * 0.5
        path = QPainterPath()
        path.moveTo(cx, cy + s * 0.75)
        path.cubicTo(cx - s * 1.4, cy - s * 0.1, cx - s * 0.9, cy - s * 1.15, cx, cy - s * 0.35)
        path.cubicTo(cx + s * 0.9, cy - s * 1.15, cx + s * 1.4, cy - s * 0.1, cx, cy + s * 0.75)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(248, 128, 146, alpha))
        painter.drawPath(path)

    @staticmethod
    def _draw_zzz(painter: QPainter, cx: float, cy: float, size: float, alpha: int) -> None:
        """Draw three staggered soft light-blue/lavender-gray vector 'Z' polylines."""
        tiers = (
            (-0.42, 0.34, 0.26, 0.78),
            (0.0, 0.0, 0.34, 0.90),
            (0.46, -0.36, 0.42, 1.0),
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for ox, oy, scale_f, alpha_mul in tiers:
            zx = cx + ox * size
            zy = cy + oy * size
            half_w = size * scale_f * 0.55
            half_h = size * scale_f * 0.52
            path = QPainterPath()
            path.moveTo(zx - half_w, zy - half_h)
            path.lineTo(zx + half_w, zy - half_h)
            path.lineTo(zx - half_w, zy + half_h)
            path.lineTo(zx + half_w, zy + half_h)
            tier_alpha = max(0, min(255, round(alpha * alpha_mul)))
            pen = QPen(QColor(138, 166, 222, tier_alpha), max(1.4, size * scale_f * 0.28))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(path)

    @staticmethod
    def _draw_note(painter: QPainter, cx: float, cy: float, size: float, alpha: int) -> None:
        """Draw a warm teal eighth-note vector symbol (oval notehead + stem + flag)."""
        s = size * 0.5
        color = QColor(62, 184, 176, alpha)
        head_cx = cx - s * 0.22
        head_cy = cy + s * 0.45
        head_rx = max(2.2, s * 0.44)
        head_ry = max(1.6, s * 0.31)

        painter.save()
        painter.translate(head_cx, head_cy)
        painter.rotate(-22.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(0.0, 0.0), head_rx, head_ry)
        painter.restore()

        stem_x = head_cx + head_rx * 0.78
        stem_bottom_y = head_cy - head_ry * 0.15
        stem_top_y = cy - s * 0.85

        pen = QPen(color, max(1.7, size * 0.15))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        flag = QPainterPath()
        flag.moveTo(stem_x, stem_bottom_y)
        flag.lineTo(stem_x, stem_top_y)
        flag.cubicTo(
            stem_x + s * 0.78,
            stem_top_y + s * 0.18,
            stem_x + s * 0.85,
            stem_top_y + s * 0.78,
            stem_x + s * 0.30,
            stem_top_y + s * 1.02,
        )
        painter.drawPath(flag)

    @staticmethod
    def _draw_question(painter: QPainter, cx: float, cy: float, size: float, alpha: int) -> None:
        s = size * 0.5
        path = QPainterPath()
        path.moveTo(cx - s * 0.45, cy - s * 0.35)
        path.cubicTo(
            cx - s * 0.45,
            cy - s * 1.05,
            cx + s * 0.55,
            cy - s * 1.05,
            cx + s * 0.50,
            cy - s * 0.35,
        )
        path.cubicTo(
            cx + s * 0.45,
            cy + s * 0.05,
            cx,
            cy + s * 0.05,
            cx,
            cy + s * 0.42,
        )
        pen = QPen(QColor(242, 168, 52, alpha), max(1.8, size * 0.18))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(242, 168, 52, alpha))
        dot_r = max(1.2, size * 0.11)
        painter.drawEllipse(QPointF(cx, cy + s * 0.85), dot_r, dot_r)

    @staticmethod
    def _draw_anger(painter: QPainter, cx: float, cy: float, size: float, alpha: int) -> None:
        """Draw a bright red classic 4-way curved cross anger vein symbol."""
        r = size * 0.52
        pen = QPen(QColor(238, 68, 74, alpha), max(1.8, size * 0.16))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for sx, sy in ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)):
            arc = QPainterPath()
            arc.moveTo(cx + sx * r * 0.88, cy + sy * r * 0.24)
            arc.quadTo(
                cx + sx * r * 0.18,
                cy + sy * r * 0.18,
                cx + sx * r * 0.24,
                cy + sy * r * 0.88,
            )
            painter.drawPath(arc)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._anim_timer.stop()
        self._motion_timer.stop()
        self._behavior_timer.stop()
        self._return_timer.stop()
        self._loop_close_timer.stop()
        self._micro_look_timer.stop()
        self._edge_peek_timer.stop()
        self._edge_peek_return_timer.stop()
        self._sleep_zzz_timer.stop()
        self._decay_timer.stop()
        self.bubble.close()
        self.save_all()
        super().closeEvent(event)
