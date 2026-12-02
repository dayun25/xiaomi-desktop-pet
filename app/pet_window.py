"""Frameless transparent always-on-top desktop pet window for XiaoMi."""

from __future__ import annotations

import ctypes
import ctypes.util
import math
import random
import sys
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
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

from app.behaviors import BehaviorScheduler
from app.config import DEFAULT_CONFIG_PATH, DEFAULT_STATE_PATH, UserConfig
from app.models import PetManifest, PetState, StateSpec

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

        self._scale = self.config.get_pet_scale(self.pet_id, manifest.default_scale)
        self._raw_pixmaps: dict[Path, QPixmap] = {}
        self._scaled_cache: dict[tuple[str, int, float, float], QPixmap] = {}

        self._current_state_name: str = "stand"
        self._current_spec: StateSpec = self.manifest.resolve_state("stand")
        self._frame_index: int = 0
        self._repeat_remaining: int = 1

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
        avail = self._primary_screen_geometry()
        target_x = avail.right() - self.width() - self.corner_offset_x
        target_y = self._ground_y_for(avail)
        cx, cy = self._clamp_pos_to_rect(target_x, target_y, avail)
        self._dragging = False
        self._left_pressed = False
        self._set_position(cx, cy)
        self.set_state("stand")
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
        self.scheduler = BehaviorScheduler(
            available_states=manifest.states.keys(),
            pet_name=manifest.pet_name,
        )
        self.setWindowTitle(manifest.pet_name)
        self._raw_pixmaps.clear()
        self._scaled_cache.clear()
        self._resize_for_scale(keep_anchor=True)
        self.set_state(self._current_state_name if manifest.has_state(self._current_state_name) else "stand")

    def set_scale(self, scale: float) -> None:
        """Update pet rendering scale and persist config."""
        clamped = max(0.25, min(3.0, float(scale)))
        if abs(clamped - self._scale) < 1e-4:
            return
        self._scale = clamped
        self.config.set_pet_scale(self.pet_id, clamped)
        self._scaled_cache.clear()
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
        self._frame_index = 0
        self._repeat_remaining = max(1, spec.repeat)

        interval_ms = max(16, round(1000.0 / max(0.5, spec.fps)))
        self._anim_timer.start(interval_ms)

        if state_name in ("drag", "fall", "patpat", "feed", "sulk"):
            self._behavior_timer.stop()
        else:
            delay_sec = (
                autonomous_duration_sec
                if autonomous_duration_sec is not None
                else self.scheduler.rng.uniform(5.0, 10.0)
            )
            self._behavior_timer.start(max(1000, round(delay_sec * 1000)))

        if auto_return_sec is not None and auto_return_sec > 0:
            self._return_timer.start(max(100, round(auto_return_sec * 1000)))

        self._sync_motion_timer()
        if bubble_text:
            self.show_bubble(bubble_text)
        self.state_changed.emit(self._current_state_name)
        self.update()

    def _return_to_stand(self) -> None:
        if self._dragging or self._current_state_name == "fall":
            return
        self.set_state("stand")

    def _sync_motion_timer(self) -> None:
        needs_motion = (
            self._current_state_name in ("walk_left", "walk_right", "fall")
            or bool(self._hearts)
        )
        if needs_motion and not self._motion_timer.isActive():
            self._motion_timer.start()
        elif not needs_motion and self._motion_timer.isActive():
            self._motion_timer.stop()

    def _load_pixmap(self, state_spec: StateSpec, frame_index: int) -> QPixmap:
        idx = frame_index % len(state_spec.frames)
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        key = (state_spec.name, idx, round(self._scale, 3), dpr)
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

        target_w, target_h = self._target_window_size(self._scale)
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
        frame_count = len(self._current_spec.frames)
        if frame_count <= 0:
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
        """Spawn rising pink heart particles above XiaoMi's head."""
        center_x = self.width() * 0.5
        start_y = self.height() * 0.34
        for _ in range(max(1, count)):
            self._hearts.append(
                _HeartParticle(
                    x=center_x + self._fx_rng.uniform(-self.width() * 0.16, self.width() * 0.16),
                    y=start_y + self._fx_rng.uniform(-6.0, 6.0),
                    vx=self._fx_rng.uniform(-14.0, 14.0),
                    vy=self._fx_rng.uniform(-42.0, -28.0),
                    size=self._fx_rng.uniform(8.0, 12.0),
                    lifetime=self._fx_rng.uniform(0.95, 1.3),
                )
            )
        self._sync_motion_timer()
        self.update()

    def pat(self) -> None:
        """Handle a gentle head pat interaction."""
        self.pet_state.pat()
        self.save_state()
        self.pet_stats_changed.emit()
        self.spawn_hearts(count=3)
        self.set_state("patpat", bubble_text=self.scheduler.pick_line("pat"))

    def feed(self, snack_type: str = "fish") -> None:
        """Feed XiaoMi dried fish or cat treat."""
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
        self.set_state("feed", bubble_text=self.scheduler.pick_line(line_key))

    def trigger_easter_egg(self, state_name: str | None = None) -> str:
        """Trigger a specific or random real-photo easter egg posture."""
        if state_name is not None:
            chosen = state_name
            line = self.scheduler.pick_line(state_name)
        else:
            chosen, line = self.scheduler.choose_easter_egg()
        self.set_state(
            chosen,
            bubble_text=line,
            autonomous_duration_sec=self.scheduler.rng.uniform(9.0, 14.0),
        )
        return chosen

    def start_fall(self) -> None:
        """Enter gravity fall from the current window position."""
        self._fall_start_y = float(self.y())
        self._pos_x = float(self.x())
        self._pos_y = float(self.y())
        self._fall_vy = 0.0
        self._bounce_count = 0
        self.set_state("fall")

    def step_physics(self, dt: float) -> None:
        """Advance walking, gravity fall, and floating heart particles by dt seconds."""
        if dt <= 0:
            return

        avail = self._current_screen_geometry()
        ground_y = float(self._ground_y_for(avail))

        if self._current_state_name in ("walk_left", "walk_right"):
            vx = self._current_spec.move_vx
            if vx == 0.0:
                vx = -45.0 if self._current_state_name == "walk_left" else 45.0
            candidate_x = self._pos_x + vx * dt
            next_state, clamped_x = self.scheduler.resolve_walk_boundary(
                state=self._current_state_name,
                x=candidate_x,
                width=self.width(),
                min_x=avail.left(),
                max_x=avail.right() + 1,
            )
            self._set_position(clamped_x, ground_y)
            if next_state != self._current_state_name:
                remaining_ms = self._behavior_timer.remainingTime()
                remaining_sec = remaining_ms / 1000.0 if remaining_ms > 500 else 4.0
                self.set_state(next_state, autonomous_duration_sec=remaining_sec)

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

    def _on_autonomous_tick(self) -> None:
        if self._dragging or self._current_state_name in ("drag", "fall", "patpat", "feed", "sulk"):
            return
        decision = self.scheduler.next_decision(self._current_state_name, self.pet_state)
        self.set_state(
            decision.next_state,
            bubble_text=decision.bubble_text,
            autonomous_duration_sec=decision.duration_sec,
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

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._left_pressed and (event.buttons() & Qt.MouseButton.LeftButton):
            global_pos = event.globalPosition().toPoint()
            delta = global_pos - self._press_global_pos
            distance = math.hypot(delta.x(), delta.y())
            if not self._dragging and distance > DRAG_THRESHOLD_PX:
                self._dragging = True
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
                self.set_state("drag", bubble_text=bubble)

            if self._dragging:
                new_top_left = global_pos - self._drag_offset
                self._set_position(new_top_left.x(), new_top_left.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._left_pressed:
            self._left_pressed = False
            if self._dragging:
                self._dragging = False
                self.start_fall()
            elif self._suppress_next_release:
                self._suppress_next_release = False
            else:
                self.pat()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._left_pressed = False
            self._dragging = False
            self._suppress_next_release = True
            self.trigger_easter_egg()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pixmap = self._load_pixmap(self._current_spec, self._frame_index)
        if not pixmap.isNull():
            dx, dy = self._current_spec.anchor_offset
            dpr = max(1.0, float(pixmap.devicePixelRatio()))
            logical_w = round(pixmap.width() / dpr)
            logical_h = round(pixmap.height() / dpr)
            draw_x = (self.width() - logical_w) // 2 + round(dx * self._scale)
            draw_y = (self.height() - logical_h) + round(dy * self._scale)
            painter.drawPixmap(draw_x, draw_y, pixmap)

        for particle in self._hearts:
            progress = particle.age / max(0.05, particle.lifetime)
            alpha = max(0, min(255, round((1.0 - progress) * 235)))
            self._draw_heart(painter, particle.x, particle.y, particle.size, alpha)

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

    def closeEvent(self, event) -> None:  # noqa: N802
        self._anim_timer.stop()
        self._motion_timer.stop()
        self._behavior_timer.stop()
        self._return_timer.stop()
        self._decay_timer.stop()
        self.bubble.close()
        self.save_all()
        super().closeEvent(event)
