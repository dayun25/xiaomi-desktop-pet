"""Unit tests for desktop FeatherWandPhysics and FeatherWandOverlay."""

from __future__ import annotations

import math
import os
import random

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication

from app.feather_wand import (
    FeatherParticle,
    FeatherWandOverlay,
    FeatherWandPhysics,
)


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_feather_wand_physics_spring_follows_and_settles_at_target() -> None:
    phys = FeatherWandPhysics(initial_x=100.0, initial_y=200.0, rng=random.Random(1))
    assert phys.tip_pos == pytest.approx((100.0, 200.0))

    # Whip target to the right and slightly up: tip should lag initially and swing
    tip1 = phys.step(340.0, 150.0, 0.016)
    assert 100.0 < tip1[0] < 340.0
    assert phys.vx > 0.0
    assert abs(phys.angle_deg) > 0.1 or abs(phys.angular_vel) > 0.1

    # String control point should sit smoothly between rod_tip and tip
    assert phys.rod_tip_x != phys.rod_base_x
    assert phys.rod_tip_y != phys.rod_base_y
    assert math.isfinite(phys.string_ctrl_x) and math.isfinite(phys.string_ctrl_y)

    # Holding target stationary should settle tip back onto target
    for _ in range(150):
        phys.step(340.0, 150.0, 0.016)
    assert phys.tip_x == pytest.approx(340.0, abs=1.0)
    assert phys.tip_y == pytest.approx(150.0, abs=1.0)
    assert abs(phys.vx) < 2.0
    assert abs(phys.vy) < 2.0


def test_feather_wand_physics_large_dt_stability_and_stretch_cap() -> None:
    phys = FeatherWandPhysics(initial_x=0.0, initial_y=0.0, rng=random.Random(2))
    # Sudden teleport across a 4K monitor with large dt must stay finite and capped
    phys.step(2000.0, 1000.0, 0.25)
    assert math.isfinite(phys.tip_x) and math.isfinite(phys.tip_y)
    assert math.isfinite(phys.angle_deg) and abs(phys.angle_deg) <= 75.0
    assert math.hypot(phys.tip_x - 2000.0, phys.tip_y - 1000.0) <= 150.0


def test_feather_wand_physics_burst_catch_emits_5_to_6_fluff_and_fades() -> None:
    phys = FeatherWandPhysics(initial_x=400.0, initial_y=300.0, rng=random.Random(42))
    spawned = phys.burst_catch(400.0, 300.0)
    assert 5 <= len(spawned) <= 6
    assert len(phys.particles) == len(spawned)
    for part in spawned:
        assert isinstance(part, FeatherParticle)
        assert part.alpha == pytest.approx(1.0)
        assert 0.50 <= part.max_life <= 0.70
        assert part.color_index in (0, 1, 2)
        assert part.size > 0.0

    # Advance halfway (~0.30s): particles drift and fade
    for _ in range(15):
        phys.step(400.0, 300.0, 0.02)
    assert len(phys.particles) > 0
    assert all(0.0 < p.alpha < 1.0 for p in phys.particles)

    # Advance past max_life (~0.70s total): all fluff particles expire cleanly
    for _ in range(30):
        phys.step(400.0, 300.0, 0.02)
    assert phys.particles == []


def test_feather_wand_overlay_flags_lifecycle_and_offscreen_render(qapp: QApplication) -> None:
    _ = qapp
    overlay = FeatherWandOverlay(scale=1.0, rng=random.Random(7))
    flags = overlay.windowFlags()
    assert bool(flags & Qt.WindowType.FramelessWindowHint)
    assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
    assert bool(flags & Qt.WindowType.Tool)
    assert bool(flags & Qt.WindowType.WindowTransparentForInput)
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    overlay.start((500.0, 400.0))
    assert overlay.is_active is True
    tip = overlay.update_target(560.0, 380.0, 0.016)
    assert tip[0] > 500.0
    overlay.trigger_catch_burst(tip[0], tip[1])
    assert 5 <= len(overlay.physics.particles) <= 6

    # Render directly onto an offscreen transparent QImage to ensure non-empty vector paint
    canvas = QImage(overlay.width(), overlay.height(), QImage.Format.Format_RGBA8888)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    overlay.paint_wand(painter)
    painter.end()

    opaque_pixels = 0
    for y in range(0, canvas.height(), 2):
        for x in range(0, canvas.width(), 2):
            if canvas.pixelColor(x, y).alpha() > 40:
                opaque_pixels += 1
    assert opaque_pixels > 120, f"Expected rich wand rendering, found only {opaque_pixels} pixels"

    overlay.stop()
    assert overlay.is_active is False
    assert overlay.physics.particles == []
