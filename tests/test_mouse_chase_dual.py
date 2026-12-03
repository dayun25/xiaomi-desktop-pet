"""Unit tests for MouseChaseController wand mode/extensions and DualMouseChaseCoordinator."""

from __future__ import annotations

import os
import random

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt

from app.feather_wand import FeatherWandPhysics
from app.mouse_chase import (
    DualMouseChaseCoordinator,
    MouseChaseController,
)
from app.win_cursor_hold import WinCursorHold
from tests.test_block03_04_game import FakeClock, FakePetWindow, FakeWin32Backend


def test_wand_mode_skips_cursor_blank_and_tracks_feather_tip_coordinates() -> None:
    clock = FakeClock(200.0)
    avail = (0, 0, 1920, 1040)
    ground_y = 1040.0 - 184.0
    win = FakePetWindow(x=300.0, y=ground_y, width=184, height=184, scale=0.72)
    backend = FakeWin32Backend(virtual_rect=(0, 0, 1920, 1080), cursor_pos=(500, 950))
    hold = WinCursorHold(backend=backend, enabled=True)
    catches: list[tuple[float, float]] = []

    ctrl = MouseChaseController(
        win,
        cursor_hold=hold,
        clock=clock,
        enable_real_cursor_hold=True,
        wand_mode=True,
        on_catch=lambda x, y: catches.append((x, y)),
    )
    wand = FeatherWandPhysics(initial_x=520.0, initial_y=ground_y + 184 * 0.90, rng=random.Random(1))
    assert ctrl.start() is True

    caught = False
    for _ in range(120):
        clock.advance(0.03)
        tip_x, tip_y = wand.step(520.0, ground_y + 184 * 0.90, 0.03)
        res = ctrl.step(0.03, (tip_x, tip_y), avail_rect=avail, window_is_foreground=True)
        if res["phase"] == "holding":
            caught = True
            break

    assert caught is True
    assert ctrl.catches_count == 1
    assert len(catches) == 1
    # Wand mode must NOT blank system cursor or hijack Win32 ClipCursor
    assert win.cursor_shape is None
    assert hold.is_holding is False
    assert backend.clip_calls == []


def test_dual_coordinator_assigns_non_crossing_flank_offsets_and_staggers_pounces() -> None:
    clock = FakeClock(500.0)
    avail = (0, 0, 1920, 1040)
    ground_y = 1040.0 - 184.0
    # Cat A starts on the left, Cat B starts on the right of cursor at x=800, y=500 (high)
    win_a = FakePetWindow(x=620.0, y=ground_y, width=184, height=184, scale=0.72)
    win_b = FakePetWindow(x=840.0, y=ground_y, width=184, height=184, scale=0.72)

    ctrl_a = MouseChaseController(win_a, clock=clock, enable_real_cursor_hold=False, wand_mode=True, rng=random.Random(3))
    ctrl_b = MouseChaseController(win_b, clock=clock, enable_real_cursor_hold=False, wand_mode=True, rng=random.Random(4))
    assert ctrl_a.start() is True
    assert ctrl_b.start() is True

    coord = DualMouseChaseCoordinator(
        {"xiaomi": ctrl_a, "xiaohui": ctrl_b},
        avail_rect=avail,
        rng=random.Random(9),
    )

    crouch_times: dict[str, float] = {}
    pounce_times: dict[str, float] = {}
    saw_opposite_offsets = False

    for _ in range(120):
        clock.advance(0.02)
        coord.step(800.0, 500.0, 0.02, avail_rect=avail)
        if ctrl_a.target_x_offset_px < -50.0 and ctrl_b.target_x_offset_px > 50.0:
            saw_opposite_offsets = True
        for pid, ctrl in (("xiaomi", ctrl_a), ("xiaohui", ctrl_b)):
            if ctrl.is_crouching and pid not in crouch_times:
                crouch_times[pid] = clock.now
            if ctrl.is_pouncing and pid not in pounce_times:
                pounce_times[pid] = clock.now
        if len(pounce_times) == 2:
            break

    assert saw_opposite_offsets is True
    assert ctrl_a.target_x_offset_px == pytest.approx(-0.55 * 184.0)
    assert ctrl_b.target_x_offset_px == pytest.approx(0.55 * 184.0)
    assert len(pounce_times) == 2, f"Expected both cats to launch pounces, got {pounce_times}"
    stagger_gap = abs(pounce_times["xiaomi"] - pounce_times["xiaohui"])
    assert 0.22 <= stagger_gap <= 0.65, f"Expected staggered pounce launch gap, got {stagger_gap:.3f}s"


def test_dual_coordinator_on_cat_caught_triggers_partner_pause_and_yield() -> None:
    clock = FakeClock(800.0)
    avail = (0, 0, 1920, 1040)
    ground_y = 1040.0 - 184.0
    win_a = FakePetWindow(x=620.0, y=ground_y, width=184, height=184, scale=0.72)
    win_b = FakePetWindow(x=810.0, y=ground_y, width=184, height=184, scale=0.72)

    ctrl_a = MouseChaseController(
        win_a,
        clock=clock,
        enable_real_cursor_hold=False,
        wand_mode=True,
        continuous_mode=True,
    )
    ctrl_b = MouseChaseController(
        win_b,
        clock=clock,
        enable_real_cursor_hold=False,
        wand_mode=True,
        continuous_mode=True,
    )
    assert ctrl_a.start() is True
    assert ctrl_b.start() is True

    catch_events: list[tuple[str, float, float]] = []
    coord = DualMouseChaseCoordinator(
        {"xiaomi": ctrl_a, "xiaohui": ctrl_b},
        avail_rect=avail,
        partner_catch_pause_sec=0.45,
        on_catch=lambda pid, x, y: catch_events.append((pid, x, y)),
    )

    # Put cursor right on Cat A's front paw at ground height so Cat A catches immediately
    paw_x = 620.0 + 184.0 * 0.74
    paw_y = ground_y + 184.0 * 0.90
    clock.advance(0.02)
    res_catch = coord.step(paw_x, paw_y, 0.02, avail_rect=avail)
    assert res_catch["xiaomi"]["phase"] == "holding"
    assert len(catch_events) == 1
    assert catch_events[0][0] == "xiaomi"

    # Next tick: Cat B should be in partner_pause yielding briefly
    clock.advance(0.02)
    res_next = coord.step(paw_x, paw_y, 0.02, avail_rect=avail)
    assert res_next["xiaohui"]["action"] == "partner_pause"
    assert res_next["xiaohui"]["pause_remaining_sec"] > 0.0
    assert ctrl_a.is_holding is True
    assert ctrl_a.is_airborne is False
