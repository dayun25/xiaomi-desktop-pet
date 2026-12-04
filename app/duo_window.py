"""Plan 2 Combined Duo Easter Overlay (`DuoSceneWindow`) and duo manifest loader."""

from __future__ import annotations

import json
import math
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from PyQt6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPixmap,
    QPolygonF,
    QShowEvent,
    QTransform,
)
from PyQt6.QtWidgets import QWidget

from app.pet_window import _configure_macos_window
from app.social_anchors import (
    DUO_MAX_SCALE_RATIO,
    DUO_MIN_SCALE_RATIO,
    SplitScaleMeshSpec,
    compute_split_scale_mesh,
)

FX_INTERVAL_MS = 33
DEFAULT_DUO_CANVAS_SIZE: tuple[int, int] = (420, 256)
DEFAULT_DUO_FPS: float = 6.0
DEFAULT_DUO_DURATION_SEC: float = 4.0


@dataclass(frozen=True)
class DuoSceneSpec:
    """Single combined duo animation scene resolved from assets/duo/manifest.json."""

    name: str
    label: str
    frames: tuple[Path, ...]
    fps: float = DEFAULT_DUO_FPS
    loop: bool = True
    duration_sec: float = DEFAULT_DUO_DURATION_SEC
    hearts: bool = False
    display_scale: float = 1.0


@dataclass(frozen=True)
class DuoManifest:
    """Parsed assets/duo/manifest.json with strict scale-ratio bounds."""

    version: int
    canvas_size: tuple[int, int]
    min_scale_ratio: float
    max_scale_ratio: float
    scenes: dict[str, DuoSceneSpec]
    duo_dir: Path
    shared_bowl: Path | None = None

    def has_scene(self, scene_key: str) -> bool:
        return scene_key in self.scenes

    def get_scene(self, scene_key: str) -> DuoSceneSpec | None:
        return self.scenes.get(scene_key)

    def available_scene_keys(self) -> tuple[str, ...]:
        return tuple(self.scenes.keys())


@dataclass
class _DuoHeartParticle:
    x: float
    y: float
    vx: float
    vy: float
    age: float = 0.0
    lifetime: float = 1.25
    size: float = 11.0


def _parse_int_pair(value: Any, default: tuple[int, int]) -> tuple[int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        a, b = value
        if (
            not isinstance(a, bool)
            and not isinstance(b, bool)
            and isinstance(a, (int, float))
            and isinstance(b, (int, float))
            and math.isfinite(float(a))
            and math.isfinite(float(b))
        ):
            return (max(32, int(a)), max(32, int(b)))
    return default


def _parse_positive_float(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    val = float(value)
    if not math.isfinite(val) or val <= 0.0:
        return default
    return val


def _resolve_duo_frame(duo_dir: Path, assets_dir: Path, raw_rel: Any) -> Path | None:
    if not isinstance(raw_rel, str) or not raw_rel.strip():
        return None
    posix_path = PurePosixPath(raw_rel.replace("\\", "/"))
    cand = duo_dir.joinpath(*posix_path.parts)
    if cand.is_file():
        return cand
    alt = assets_dir.joinpath(*posix_path.parts)
    if alt.is_file():
        return alt
    return None


def load_duo_manifest(assets_dir: Path) -> DuoManifest | None:
    """Load `<assets_dir>/duo/manifest.json` gracefully; return None if absent or invalid."""
    root = Path(assets_dir)
    duo_dir = root / "duo"
    manifest_path = duo_dir / "manifest.json"
    if not manifest_path.is_file():
        return None

    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    raw_version = data.get("version", 1)
    version = int(raw_version) if not isinstance(raw_version, bool) and isinstance(raw_version, int) else 1
    canvas_size = _parse_int_pair(data.get("canvas_size"), DEFAULT_DUO_CANVAS_SIZE)
    min_ratio = _parse_positive_float(data.get("min_scale_ratio"), DUO_MIN_SCALE_RATIO)
    max_ratio = _parse_positive_float(data.get("max_scale_ratio"), DUO_MAX_SCALE_RATIO)
    if max_ratio < min_ratio:
        min_ratio, max_ratio = DUO_MIN_SCALE_RATIO, DUO_MAX_SCALE_RATIO

    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, dict) or not raw_scenes:
        return None

    parsed_scenes: dict[str, DuoSceneSpec] = {}
    for scene_key, entry in raw_scenes.items():
        if not isinstance(scene_key, str) or not isinstance(entry, dict):
            continue
        raw_frames = entry.get("frames")
        if not isinstance(raw_frames, list):
            continue
        frames: list[Path] = []
        for item in raw_frames:
            resolved = _resolve_duo_frame(duo_dir, root, item)
            if resolved is not None:
                frames.append(resolved)
        if not frames:
            continue

        label_raw = entry.get("label")
        label = label_raw.strip() if isinstance(label_raw, str) and label_raw.strip() else scene_key
        fps = _parse_positive_float(entry.get("fps"), DEFAULT_DUO_FPS)
        loop = entry.get("loop") if isinstance(entry.get("loop"), bool) else True
        duration_sec = _parse_positive_float(entry.get("duration_sec"), DEFAULT_DUO_DURATION_SEC)
        hearts_raw = entry.get("hearts")
        hearts = bool(hearts_raw) if isinstance(hearts_raw, bool) else (scene_key == "duo_groom")

        parsed_scenes[scene_key] = DuoSceneSpec(
            name=scene_key,
            label=label,
            frames=tuple(frames),
            fps=fps,
            loop=loop,
            duration_sec=duration_sec,
            hearts=hearts,
            display_scale=_parse_positive_float(entry.get("display_scale"), 1.0),
        )

    if not parsed_scenes:
        return None

    shared_bowl = _resolve_duo_frame(duo_dir, root, data.get("shared_bowl"))
    return DuoManifest(
        version=version,
        canvas_size=canvas_size,
        min_scale_ratio=min_ratio,
        max_scale_ratio=max_ratio,
        scenes=parsed_scenes,
        duo_dir=duo_dir.resolve(),
        shared_bowl=shared_bowl,
    )


class DuoSceneWindow(QWidget):
    """Frameless translucent overlay window playing a combined two-cat Easter egg scene."""

    scene_finished = pyqtSignal(str)

    def __init__(
        self,
        manifest: DuoManifest,
        *,
        always_on_top: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.manifest = manifest
        self._always_on_top: bool = bool(always_on_top)
        self._click_through: bool = False
        self._active: bool = False
        self._fading_out: bool = False
        self._active_spec: DuoSceneSpec | None = None
        self._active_scale: float = 1.0
        self._active_mesh: SplitScaleMeshSpec | None = None
        self._prop_active: bool = False
        self._prop_pixmap_path: Path | None = None
        self._frame_index: int = 0
        self._fade_anim: QPropertyAnimation | None = None
        self._fade_token: int = 0

        self._raw_pixmaps: dict[Path, QPixmap] = {}
        self._scaled_cache: dict[tuple[Any, ...], QPixmap] = {}
        self._hearts: list[_DuoHeartParticle] = []
        self._fx_rng = random.Random()

        self.setWindowTitle("双猫互动彩蛋")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._apply_window_flags()

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._advance_frame)

        self._finish_timer = QTimer(self)
        self._finish_timer.setSingleShot(True)
        self._finish_timer.timeout.connect(lambda: self.stop_scene("completed"))

        self._fx_timer = QTimer(self)
        self._fx_timer.setInterval(FX_INTERVAL_MS)
        self._fx_timer.timeout.connect(self._step_fx)

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def active_scene_key(self) -> str | None:
        return self._active_spec.name if self._active_spec is not None else None

    @property
    def active_scale(self) -> float:
        return self._active_scale

    @property
    def hearts_count(self) -> int:
        return len(self._hearts)

    @property
    def is_click_through(self) -> bool:
        return self._click_through

    def _apply_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
        if sys.platform != "darwin":
            flags |= Qt.WindowType.Tool
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self._click_through or self._prop_active:
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)

    def _sync_macos_window(self) -> None:
        if self.isVisible():
            _configure_macos_window(self, join_all_spaces=self._always_on_top)

    def set_always_on_top(self, enabled: bool) -> None:
        self._always_on_top = bool(enabled)
        was_visible = self.isVisible()
        self._apply_window_flags()
        if was_visible:
            self.show()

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
        """Smoothly fade window opacity to 1.0 over `duration_ms`."""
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
        """Smoothly fade window opacity to 0.0, hide the window, then invoke `on_finished`."""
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

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        _configure_macos_window(self, join_all_spaces=self._always_on_top)
        if sys.platform == "darwin":
            QTimer.singleShot(0, self._sync_macos_window)

    @staticmethod
    def _warp_pixmap_with_mesh(raw: QPixmap, mesh: SplitScaleMeshSpec, dpr: float) -> QPixmap:
        """Render bottom-anchored split-scale column quads onto a crisp HiDPI QPixmap."""
        target_w = max(1, round(mesh.win_w * dpr))
        target_h = max(1, round(mesh.win_h * dpr))
        img = QImage(target_w, target_h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        rw = float(raw.width())
        rh = float(raw.height())
        if rw <= 0.0 or rh <= 0.0:
            pm = QPixmap.fromImage(img)
            pm.setDevicePixelRatio(dpr)
            return pm

        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        cols = mesh.columns
        for i in range(len(cols) - 1):
            c0 = cols[i]
            c1 = cols[i + 1]
            sx0 = c0.u * rw
            sx1 = c1.u * rw
            if sx1 - sx0 <= 1e-4 or c1.x - c0.x <= 1e-4:
                continue
            src_poly = QPolygonF(
                [
                    QPointF(sx0, 0.0),
                    QPointF(sx1, 0.0),
                    QPointF(sx1, rh),
                    QPointF(sx0, rh),
                ]
            )
            # 0.35px overlap on interior right edge prevents subpixel seam hairlines.
            pad_r = 0.35 if i < len(cols) - 2 else 0.0
            dx0 = c0.x * dpr
            dx1 = c1.x * dpr + pad_r
            dst_poly = QPolygonF(
                [
                    QPointF(dx0, c0.y_top * dpr),
                    QPointF(dx1, c1.y_top * dpr),
                    QPointF(dx1, c1.y_bot * dpr),
                    QPointF(dx0, c0.y_bot * dpr),
                ]
            )
            tx = QTransform()
            if not QTransform.quadToQuad(src_poly, dst_poly, tx):
                continue
            clip_path = QPainterPath()
            clip_path.addPolygon(dst_poly)
            painter.save()
            painter.setClipPath(clip_path)
            painter.setTransform(tx, False)
            painter.drawPixmap(QRectF(0.0, 0.0, rw, rh), raw, QRectF(0.0, 0.0, rw, rh))
            painter.restore()

        painter.end()
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        return pm

    def _load_pixmap(self, spec: DuoSceneSpec, frame_index: int) -> QPixmap:
        idx = frame_index % len(spec.frames)
        frame_path = spec.frames[idx]
        win_w = max(1, self.width())
        win_h = max(1, self.height())
        dpr = max(1.0, float(self.devicePixelRatioF()))
        mesh = self._active_mesh
        rel_l = round(mesh.rel_left, 3) if mesh is not None else 1.0
        rel_r = round(mesh.rel_right, 3) if mesh is not None else 1.0
        cache_key = (spec.name, idx, win_w, win_h, round(dpr, 2), rel_l, rel_r)
        cached = self._scaled_cache.get(cache_key)
        if cached is not None:
            return cached

        raw = self._raw_pixmaps.get(frame_path)
        if raw is None:
            raw = QPixmap(str(frame_path))
            self._raw_pixmaps[frame_path] = raw
        if raw.isNull():
            return raw

        if mesh is not None and not mesh.is_identity:
            scaled = self._warp_pixmap_with_mesh(raw, mesh, dpr)
        else:
            target_w = max(1, round(win_w * dpr))
            target_h = max(1, round(win_h * dpr))
            scaled = raw.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            scaled.setDevicePixelRatio(dpr)
        if len(self._scaled_cache) >= 64:
            self._scaled_cache.clear()
        self._scaled_cache[cache_key] = scaled
        return scaled

    def _spawn_hearts(self, count: int = 3) -> None:
        cx = self.width() * 0.5
        cy = self.height() * 0.28
        for _ in range(max(1, int(count))):
            self._hearts.append(
                _DuoHeartParticle(
                    x=cx + self._fx_rng.uniform(-self.width() * 0.14, self.width() * 0.14),
                    y=cy + self._fx_rng.uniform(-10.0, 12.0),
                    vx=self._fx_rng.uniform(-14.0, 14.0),
                    vy=self._fx_rng.uniform(-44.0, -24.0),
                    lifetime=self._fx_rng.uniform(0.95, 1.45),
                    size=self._fx_rng.uniform(9.5, 13.5),
                )
            )
        if self._hearts and not self._fx_timer.isActive():
            self._fx_timer.start()

    def start_scene(
        self,
        scene_key: str,
        *,
        center_x: float,
        ground_y: int,
        scale: float,
        avail_rect: QRect,
        duration_sec: float = DEFAULT_DUO_DURATION_SEC,
        initial_opacity: float = 1.0,
        left_scale_pct: int | None = None,
        right_scale_pct: int | None = None,
    ) -> bool:
        """Start playing a combined duo scene centered at `center_x` on `ground_y`."""
        spec = self.manifest.get_scene(scene_key)
        if spec is None or not math.isfinite(scale) or scale <= 0.0:
            return False

        canvas_w, canvas_h = self.manifest.canvas_size
        effective_scale = float(scale) * spec.display_scale
        base_w = max(32.0, canvas_w * effective_scale)
        base_h = max(32.0, canvas_h * effective_scale)
        mesh = compute_split_scale_mesh(
            base_w,
            base_h,
            left_scale_pct,
            right_scale_pct,
            center_plateau_half=0.11 if scene_key == "duo_meal" else 0.0,
        )
        win_w = mesh.win_w
        win_h = mesh.win_h

        self._cancel_fade_animation()
        self._anim_timer.stop()
        self._finish_timer.stop()
        self._fx_timer.stop()
        self._hearts.clear()

        if self._prop_active:
            self._prop_active = False
            self._prop_pixmap_path = None
            self._apply_window_flags()

        self._active = True
        self._fading_out = False
        self._active_spec = spec
        self._active_scale = float(scale)
        self._active_mesh = mesh
        self._frame_index = 0

        self.setFixedSize(win_w, win_h)

        min_x = avail_rect.left()
        max_x = max(min_x, avail_rect.right() - win_w + 1)
        raw_x = round(float(center_x) - win_w * 0.5)
        pos_x = max(min_x, min(max_x, raw_x))

        min_y = avail_rect.top()
        max_y = max(min_y, avail_rect.bottom() - win_h + 1)
        raw_y = round(int(ground_y) - win_h)
        pos_y = max(min_y, min(max_y, raw_y))

        self.move(pos_x, pos_y)

        if len(spec.frames) > 1:
            interval_ms = max(40, round(1000.0 / max(1.0, spec.fps)))
            self._anim_timer.start(interval_ms)

        dur = max(0.1, float(duration_sec if duration_sec > 0 else spec.duration_sec))
        self._finish_timer.start(round(dur * 1000.0))

        if spec.hearts:
            self._spawn_hearts(count=3)

        self.setWindowOpacity(max(0.0, min(1.0, float(initial_opacity))))
        self.show()
        self.raise_()
        self.update()
        return True

    def begin_fade_out(
        self,
        duration_ms: int = 150,
        on_finished: Callable[[], None] | None = None,
    ) -> None:
        """Stop timers and smoothly fade out while keeping the last frame rendered."""
        self._active = False
        self._fading_out = True
        self._anim_timer.stop()
        self._finish_timer.stop()
        self._fx_timer.stop()
        self._hearts.clear()

        def _cleanup() -> None:
            self._fading_out = False
            self._active_spec = None
            self._active_mesh = None
            if on_finished is not None:
                on_finished()

        self.fade_out(duration_ms, on_finished=_cleanup)

    def show_prop(
        self,
        pixmap_path: Path,
        *,
        center_x: float,
        ground_y: int,
        width_px: int,
        avail_rect: QRect,
        duration_sec: float = 6.0,
    ) -> bool:
        """Show a lightweight click-through floor prop (e.g. shared ceramic bowl) when no duo scene runs."""
        if self._active or self._fading_out:
            return False
        path = Path(pixmap_path)
        if not path.is_file():
            return False
        raw = self._raw_pixmaps.get(path)
        if raw is None:
            raw = QPixmap(str(path))
            self._raw_pixmaps[path] = raw
        if raw.isNull() or raw.width() <= 0 or raw.height() <= 0:
            return False

        prop_w = max(24, int(width_px))
        prop_h = max(18, round(prop_w * (raw.height() / raw.width())))
        self._cancel_fade_animation()
        self._anim_timer.stop()
        self._finish_timer.stop()
        self._fx_timer.stop()
        self._hearts.clear()

        was_prop = self._prop_active
        self._prop_active = True
        self._prop_pixmap_path = path
        if not was_prop:
            self._apply_window_flags()

        self.setFixedSize(prop_w, prop_h)
        min_x = avail_rect.left()
        max_x = max(min_x, avail_rect.right() - prop_w + 1)
        pos_x = max(min_x, min(max_x, round(float(center_x) - prop_w * 0.5)))
        min_y = avail_rect.top()
        max_y = max(min_y, avail_rect.bottom() - prop_h + 1)
        pos_y = max(min_y, min(max_y, round(int(ground_y) - prop_h)))
        self.move(pos_x, pos_y)
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self.update()
        if duration_sec > 0:
            self._finish_timer.start(round(float(duration_sec) * 1000.0))
        return True

    def hide_prop(self) -> None:
        """Hide active floor prop without touching duo scene state."""
        if not self._prop_active:
            return
        self._prop_active = False
        self._prop_pixmap_path = None
        if not self._active and not self._fading_out:
            self._finish_timer.stop()
            self.hide()
            self._apply_window_flags()

    @property
    def is_prop_active(self) -> bool:
        return self._prop_active

    def stop_scene(self, reason: str = "completed") -> None:
        """Stop playback immediately, hide the overlay, and emit `scene_finished(reason)`."""
        if self._prop_active and not self._active:
            self.hide_prop()
            return
        was_active = self._active
        self._active = False
        self._fading_out = False
        self._active_spec = None
        self._active_mesh = None
        self._prop_active = False
        self._prop_pixmap_path = None
        self._cancel_fade_animation()
        self._anim_timer.stop()
        self._finish_timer.stop()
        self._fx_timer.stop()
        self._hearts.clear()
        self.hide()
        self.setWindowOpacity(1.0)
        if was_active:
            self.scene_finished.emit(str(reason or "completed"))

    def _advance_frame(self) -> None:
        spec = self._active_spec
        if not self._active or spec is None or not spec.frames:
            self._anim_timer.stop()
            return
        if self._frame_index + 1 < len(spec.frames):
            self._frame_index += 1
        elif spec.loop:
            self._frame_index = 0
        else:
            self._anim_timer.stop()
        if spec.hearts and self._frame_index == 0 and len(self._hearts) < 3:
            self._spawn_hearts(count=2)
        self.update()

    def _step_fx(self) -> None:
        if not self._hearts:
            self._fx_timer.stop()
            return
        dt = FX_INTERVAL_MS / 1000.0
        alive: list[_DuoHeartParticle] = []
        for p in self._hearts:
            p.age += dt
            if p.age < p.lifetime:
                p.x += p.vx * dt
                p.y += p.vy * dt
                alive.append(p)
        self._hearts = alive
        if not self._hearts:
            self._fx_timer.stop()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Any click, drag attempt, or right-click immediately hands control back to solo cats."""
        self.stop_scene("user_interrupted")
        event.accept()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        spec = self._active_spec
        if (self._active or self._fading_out) and spec is not None and spec.frames:
            pixmap = self._load_pixmap(spec, self._frame_index)
            if not pixmap.isNull():
                dpr = max(1.0, float(pixmap.devicePixelRatio()))
                logical_w = round(pixmap.width() / dpr)
                logical_h = round(pixmap.height() / dpr)
                draw_x = (self.width() - logical_w) // 2
                draw_y = self.height() - logical_h
                painter.drawPixmap(draw_x, draw_y, pixmap)
        elif self._prop_active and self._prop_pixmap_path is not None:
            raw_prop = self._raw_pixmaps.get(self._prop_pixmap_path)
            if raw_prop is not None and not raw_prop.isNull():
                painter.drawPixmap(self.rect(), raw_prop, raw_prop.rect())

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
        self._cancel_fade_animation()
        self._anim_timer.stop()
        self._finish_timer.stop()
        self._fx_timer.stop()
        self._hearts.clear()
        self._active = False
        super().closeEvent(event)
