"""Feather cat-wand spring-damper physics and translucent desktop overlay.

Provides:
- ``FeatherParticle``: lightweight fluff particle burst emitted on catch hits.
- ``FeatherWandPhysics``: pure-Python (zero Qt dependency) spring-damper physics
  simulating a wooden rod, elastic curved string, swaying feather head, and
  catch fluff particles.
- ``FeatherWandOverlay``: frameless, translucent, mouse-transparent top-level
  PyQt6 overlay rendering the wand and particles following the cursor.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QWidget

DEFAULT_SPRING_STIFFNESS = 145.0
DEFAULT_SPRING_DAMPING = 14.5
DEFAULT_ANGULAR_STIFFNESS = 115.0
DEFAULT_ANGULAR_DAMPING = 11.5
DEFAULT_MAX_STRETCH_PX = 145.0
DEFAULT_PARTICLE_LIFE_SEC = 0.60
DEFAULT_OVERLAY_SIZE_PX = 360

# Three layered feather tones: warm orange, cream white, light brown
FEATHER_PALETTE: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...] = (
    ((242, 139, 80), (214, 102, 52)),   # warm orange
    ((255, 247, 234), (226, 208, 186)),  # cream white
    ((204, 154, 108), (166, 116, 74)),   # light brown
)


@dataclass
class FeatherParticle:
    """Lightweight fluff particle spawned when a cat catches the feather head."""

    x: float
    y: float
    vx: float
    vy: float
    alpha: float
    life: float
    max_life: float
    color_index: int
    size: float
    rotation_deg: float = 0.0


class FeatherWandPhysics:
    """Pure-math spring-damper physics for the feather cat wand (no Qt dependency).

    The feather tip settles at ``(target_x, target_y)`` at rest so cat hit tests
    align cleanly with the pointer, while quick pointer motion whips the tip
    along an elastic string with underdamped sway and angular swing.
    """

    def __init__(
        self,
        *,
        initial_x: float = 0.0,
        initial_y: float = 0.0,
        scale: float = 1.0,
        stiffness: float = DEFAULT_SPRING_STIFFNESS,
        damping: float = DEFAULT_SPRING_DAMPING,
        rng: random.Random | None = None,
    ) -> None:
        self._scale = max(0.4, float(scale))
        self._stiffness = max(10.0, float(stiffness))
        self._damping = max(1.0, float(damping))
        self._rng = rng if rng is not None else random.Random()

        self.target_x: float = float(initial_x)
        self.target_y: float = float(initial_y)
        self.tip_x: float = float(initial_x)
        self.tip_y: float = float(initial_y)
        self.vx: float = 0.0
        self.vy: float = 0.0
        self.angle_deg: float = 0.0
        self.angular_vel: float = 0.0

        self.rod_tip_x: float = 0.0
        self.rod_tip_y: float = 0.0
        self.rod_base_x: float = 0.0
        self.rod_base_y: float = 0.0
        self.string_ctrl_x: float = 0.0
        self.string_ctrl_y: float = 0.0

        self.particles: list[FeatherParticle] = []
        self._recompute_rod_and_string()

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def tip_pos(self) -> tuple[float, float]:
        return (self.tip_x, self.tip_y)

    @property
    def rod_tip_pos(self) -> tuple[float, float]:
        return (self.rod_tip_x, self.rod_tip_y)

    @property
    def rod_base_pos(self) -> tuple[float, float]:
        return (self.rod_base_x, self.rod_base_y)

    @property
    def string_ctrl_pos(self) -> tuple[float, float]:
        return (self.string_ctrl_x, self.string_ctrl_y)

    def reset(self, x: float, y: float) -> None:
        """Snap wand and feather tip to ``(x, y)`` with zero velocity."""
        fx, fy = float(x), float(y)
        self.target_x = fx
        self.target_y = fy
        self.tip_x = fx
        self.tip_y = fy
        self.vx = 0.0
        self.vy = 0.0
        self.angle_deg = 0.0
        self.angular_vel = 0.0
        self.particles.clear()
        self._recompute_rod_and_string()

    def _recompute_rod_and_string(self) -> None:
        s = self._scale
        # Subtle rod flex reacting to feather velocity
        flex_x = max(-8.0 * s, min(8.0 * s, -self.vx * 0.006))
        flex_y = max(-6.0 * s, min(6.0 * s, -self.vy * 0.005))

        self.rod_tip_x = self.target_x + 14.0 * s + flex_x
        self.rod_tip_y = self.target_y - 38.0 * s + flex_y
        self.rod_base_x = self.target_x + 82.0 * s
        self.rod_base_y = self.target_y - 84.0 * s

        mid_x = 0.5 * (self.rod_tip_x + self.tip_x)
        mid_y = 0.5 * (self.rod_tip_y + self.tip_y)
        span = math.hypot(self.tip_x - self.rod_tip_x, self.tip_y - self.rod_tip_y)
        rest_len = 46.0 * s
        slack = max(0.0, rest_len - span) * 0.36
        bow_x = max(-28.0 * s, min(28.0 * s, -self.vx * 0.020))
        bow_y = max(-18.0 * s, min(26.0 * s, 9.0 * s + slack - self.vy * 0.012))

        self.string_ctrl_x = mid_x + bow_x
        self.string_ctrl_y = mid_y + bow_y

    def step(self, target_x: float, target_y: float, dt: float) -> tuple[float, float]:
        """Advance spring-damper physics and fluff particles by ``dt`` seconds."""
        self.target_x = float(target_x)
        self.target_y = float(target_y)
        raw_dt = float(dt)
        if raw_dt <= 0.0:
            self._recompute_rod_and_string()
            return self.tip_pos

        # Sub-step large dt values to guarantee unconditional spring stability.
        total_dt = min(raw_dt, 0.12)
        substeps = max(1, int(math.ceil(total_dt / 0.016)))
        sub_dt = total_dt / substeps
        max_stretch = DEFAULT_MAX_STRETCH_PX * self._scale

        for _ in range(substeps):
            dx = self.target_x - self.tip_x
            dy = self.target_y - self.tip_y
            ax = dx * self._stiffness - self.vx * self._damping
            ay = dy * self._stiffness - self.vy * self._damping

            self.vx += ax * sub_dt
            self.vy += ay * sub_dt
            self.tip_x += self.vx * sub_dt
            self.tip_y += self.vy * sub_dt

            # Constrain extreme stretch on sudden pointer teleports.
            off_x = self.tip_x - self.target_x
            off_y = self.tip_y - self.target_y
            dist = math.hypot(off_x, off_y)
            if dist > max_stretch:
                ratio = max_stretch / dist
                self.tip_x = self.target_x + off_x * ratio
                self.tip_y = self.target_y + off_y * ratio
                self.vx *= 0.65
                self.vy *= 0.65

            # Angular swing driven by string tilt + lateral velocity.
            rod_tip_x = self.target_x + 14.0 * self._scale
            rod_tip_y = self.target_y - 38.0 * self._scale
            rel_x = self.tip_x - rod_tip_x
            rel_y = max(12.0 * self._scale, self.tip_y - rod_tip_y)
            sway_target = math.degrees(math.atan2(rel_x, rel_y)) * 0.78 - self.vx * 0.032
            sway_target = max(-68.0, min(68.0, sway_target))

            ang_acc = (
                (sway_target - self.angle_deg) * DEFAULT_ANGULAR_STIFFNESS
                - self.angular_vel * DEFAULT_ANGULAR_DAMPING
            )
            self.angular_vel += ang_acc * sub_dt
            self.angle_deg = max(-75.0, min(75.0, self.angle_deg + self.angular_vel * sub_dt))

        self._step_particles(total_dt)
        self._recompute_rod_and_string()
        return self.tip_pos

    def _step_particles(self, dt: float) -> None:
        if not self.particles or dt <= 0.0:
            return
        drag = math.exp(-3.2 * dt)
        gravity = 95.0 * self._scale
        alive: list[FeatherParticle] = []
        for p in self.particles:
            p.life += dt
            if p.life >= p.max_life:
                continue
            p.vx *= drag
            p.vy = p.vy * drag + gravity * dt
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.rotation_deg += (p.vx * 0.35) * dt
            p.alpha = max(0.0, min(1.0, 1.0 - p.life / p.max_life))
            alive.append(p)
        self.particles = alive

    def burst_catch(self, x: float, y: float, *, count: int | None = None) -> list[FeatherParticle]:
        """Emit 5~6 lightweight fluff particles on catch impact (~0.6s fade-out)."""
        n = int(count) if count is not None else self._rng.randint(5, 6)
        n = max(1, min(12, n))
        s = self._scale
        spawned: list[FeatherParticle] = []
        base_angle = self._rng.uniform(0.0, math.tau)
        for i in range(n):
            theta = base_angle + (math.tau * i / n) + self._rng.uniform(-0.28, 0.28)
            speed = self._rng.uniform(46.0, 112.0) * s
            max_life = self._rng.uniform(0.54, 0.66)
            particle = FeatherParticle(
                x=float(x) + self._rng.uniform(-5.0, 5.0) * s,
                y=float(y) + self._rng.uniform(-5.0, 5.0) * s,
                vx=math.cos(theta) * speed,
                vy=math.sin(theta) * speed - 36.0 * s,
                alpha=1.0,
                life=0.0,
                max_life=max_life,
                color_index=i % len(FEATHER_PALETTE),
                size=self._rng.uniform(4.8, 7.6) * s,
                rotation_deg=self._rng.uniform(-45.0, 45.0),
            )
            self.particles.append(particle)
            spawned.append(particle)
        return spawned


class FeatherWandOverlay(QWidget):
    """Frameless, translucent, mouse-transparent desktop overlay for the feather wand."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        scale: float = 1.0,
        overlay_size_px: int = DEFAULT_OVERLAY_SIZE_PX,
        rng: random.Random | None = None,
    ) -> None:
        super().__init__(parent)
        self._overlay_size = max(180, int(overlay_size_px))
        self._physics = FeatherWandPhysics(scale=scale, rng=rng)
        self._active: bool = False
        self._origin_x: float = 0.0
        self._origin_y: float = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(self._overlay_size, self._overlay_size)

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def physics(self) -> FeatherWandPhysics:
        return self._physics

    @property
    def tip_pos(self) -> tuple[float, float]:
        return self._physics.tip_pos

    def _recenter_window(self, global_x: float, global_y: float) -> None:
        half = self._overlay_size * 0.5
        self._origin_x = float(global_x) - half
        self._origin_y = float(global_y) - half
        self.move(round(self._origin_x), round(self._origin_y))

    def start(self, initial_pos: tuple[float, float] | QPointF | None = None) -> None:
        """Show the wand overlay and anchor it at ``initial_pos``."""
        if isinstance(initial_pos, QPointF):
            ix, iy = float(initial_pos.x()), float(initial_pos.y())
        elif initial_pos is not None:
            ix, iy = float(initial_pos[0]), float(initial_pos[1])
        else:
            ix, iy = self._physics.target_x, self._physics.target_y

        self._physics.reset(ix, iy)
        self._active = True
        self._recenter_window(ix, iy)
        self.show()
        self.raise_()
        self.update()

    def update_target(self, x: float, y: float, dt: float) -> tuple[float, float]:
        """Update wand target coordinate, advance spring physics, and repaint."""
        if not self._active:
            self.start((x, y))
            return self._physics.tip_pos
        tip = self._physics.step(x, y, dt)
        self._recenter_window(x, y)
        self.update()
        return tip

    def trigger_catch_burst(self, x: float, y: float) -> None:
        """Burst lightweight fluff particles at global catch coordinate ``(x, y)``."""
        self._physics.burst_catch(x, y)
        if self._active:
            self.update()

    def stop(self) -> None:
        """Hide the wand overlay and clear active state/particles."""
        self._active = False
        self._physics.particles.clear()
        self.hide()

    def _to_local(self, gx: float, gy: float) -> QPointF:
        return QPointF(gx - self._origin_x, gy - self._origin_y)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        _ = event
        if not self._active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.paint_wand(painter)
        painter.end()

    def paint_wand(self, painter: QPainter) -> None:
        """Paint wooden rod, elastic string, layered feathers, metallic bell, and fluff."""
        p = self._physics
        s = p.scale

        rod_base = self._to_local(p.rod_base_x, p.rod_base_y)
        rod_tip = self._to_local(p.rod_tip_x, p.rod_tip_y)
        ctrl = self._to_local(p.string_ctrl_x, p.string_ctrl_y)
        tip = self._to_local(p.tip_x, p.tip_y)

        # 1. Elastic curved string
        string_path = QPainterPath()
        string_path.moveTo(rod_tip)
        string_path.quadTo(ctrl, tip)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                QColor(235, 224, 206, 220),
                max(1.4, 1.8 * s),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawPath(string_path)

        # 2. Slender wooden rod (warm gradient + soft shadow + handle cap)
        painter.setPen(
            QPen(
                QColor(48, 30, 18, 60),
                max(4.0, 5.2 * s),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawLine(QPointF(rod_base.x() + 1.2 * s, rod_base.y() + 1.6 * s), QPointF(rod_tip.x() + 1.0 * s, rod_tip.y() + 1.4 * s))

        rod_grad = QLinearGradient(rod_base, rod_tip)
        rod_grad.setColorAt(0.0, QColor(146, 94, 52, 248))
        rod_grad.setColorAt(0.55, QColor(196, 142, 88, 250))
        rod_grad.setColorAt(1.0, QColor(224, 178, 126, 245))
        painter.setPen(
            QPen(
                rod_grad,
                max(3.2, 4.0 * s),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawLine(rod_base, rod_tip)

        # Crisp highlight along upper edge of wooden rod
        painter.setPen(
            QPen(
                QColor(255, 238, 212, 130),
                max(1.0, 1.2 * s),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawLine(
            QPointF(rod_base.x() - 0.6 * s, rod_base.y() - 0.8 * s),
            QPointF(rod_tip.x() - 0.5 * s, rod_tip.y() - 0.7 * s),
        )

        # Small cord-tie collar at rod tip
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(218, 122, 82, 245))
        painter.drawEllipse(rod_tip, 2.8 * s, 2.8 * s)

        # 3. Three layered feathers attached at `tip` and rotated by `angle_deg`
        painter.save()
        painter.translate(tip)
        painter.rotate(p.angle_deg)

        feather_specs = (
            (-24.0, 2, 25.0 * s, 9.2 * s),  # back-left light brown
            (22.0, 0, 27.0 * s, 9.8 * s),   # back-right warm orange
            (-2.0, 1, 29.0 * s, 10.6 * s),  # front-center cream white
        )
        for rot_deg, palette_idx, length, width in feather_specs:
            self._draw_single_feather(painter, rot_deg, palette_idx, length, width, s)

        # 4. Metallic gold bell with specular highlight at knot
        bell_r = 4.6 * s
        bell_grad = QRadialGradient(QPointF(-1.4 * s, -1.5 * s), bell_r * 1.45)
        bell_grad.setColorAt(0.0, QColor(255, 250, 214, 255))
        bell_grad.setColorAt(0.45, QColor(244, 194, 78, 255))
        bell_grad.setColorAt(1.0, QColor(186, 128, 34, 255))
        painter.setPen(QPen(QColor(138, 92, 24, 220), max(0.9, 1.1 * s)))
        painter.setBrush(bell_grad)
        painter.drawEllipse(QPointF(0.0, 0.0), bell_r, bell_r)

        # Bell bottom chime slit
        painter.setPen(QPen(QColor(110, 68, 16, 200), max(1.0, 1.2 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(-2.1 * s, 2.0 * s), QPointF(2.1 * s, 2.0 * s))
        # Specular highlight glint
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 254, 240, 235))
        painter.drawEllipse(QPointF(-1.5 * s, -1.6 * s), 1.4 * s, 1.1 * s)
        painter.restore()

        # 5. Lightweight fluff particles on catch impact
        for part in p.particles:
            alpha_int = max(0, min(255, round(part.alpha * 235)))
            if alpha_int <= 4:
                continue
            main_rgb, _edge_rgb = FEATHER_PALETTE[part.color_index % len(FEATHER_PALETTE)]
            loc = self._to_local(part.x, part.y)
            painter.save()
            painter.translate(loc)
            painter.rotate(part.rotation_deg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(main_rgb[0], main_rgb[1], main_rgb[2], alpha_int))
            painter.drawEllipse(QRectF(-part.size * 0.72, -part.size * 0.36, part.size * 1.44, part.size * 0.72))
            painter.restore()

    @staticmethod
    def _draw_single_feather(
        painter: QPainter,
        angle_deg: float,
        palette_idx: int,
        length: float,
        width: float,
        scale: float,
    ) -> None:
        main_rgb, edge_rgb = FEATHER_PALETTE[palette_idx % len(FEATHER_PALETTE)]
        painter.save()
        painter.rotate(angle_deg)

        plume = QPainterPath()
        plume.moveTo(0.0, 0.0)
        plume.cubicTo(
            -width * 0.85,
            length * 0.28,
            -width * 0.72,
            length * 0.78,
            0.0,
            length,
        )
        plume.cubicTo(
            width * 0.72,
            length * 0.78,
            width * 0.85,
            length * 0.28,
            0.0,
            0.0,
        )
        plume.closeSubpath()

        grad = QLinearGradient(QPointF(0.0, 0.0), QPointF(0.0, length))
        grad.setColorAt(0.0, QColor(main_rgb[0], main_rgb[1], main_rgb[2], 245))
        grad.setColorAt(0.75, QColor(main_rgb[0], main_rgb[1], main_rgb[2], 235))
        grad.setColorAt(1.0, QColor(edge_rgb[0], edge_rgb[1], edge_rgb[2], 225))

        painter.setPen(QPen(QColor(edge_rgb[0], edge_rgb[1], edge_rgb[2], 180), max(0.8, 1.0 * scale)))
        painter.setBrush(grad)
        painter.drawPath(plume)

        # Central feather quill spine
        painter.setPen(
            QPen(
                QColor(255, 250, 242, 165),
                max(0.8, 1.0 * scale),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawLine(QPointF(0.0, 1.5 * scale), QPointF(0.0, length * 0.86))
        painter.restore()
