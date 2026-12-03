"""Unit tests for desktop context awareness engine and fullscreen DND tracker."""

from __future__ import annotations

import random
import sys
from datetime import datetime

import pytest

from app.context_awareness import (
    DayPeriod,
    ForegroundWindowSnapshot,
    FullscreenDndTracker,
    adjust_behavior_weights,
    classify_day_period,
    evaluate_fullscreen_snapshot,
    is_foreground_fullscreen,
    pick_context_bubble,
)


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (23, 29, DayPeriod.EVENING),
        (23, 30, DayPeriod.LATE_NIGHT),
        (0, 0, DayPeriod.LATE_NIGHT),
        (3, 15, DayPeriod.LATE_NIGHT),
        (5, 59, DayPeriod.LATE_NIGHT),
        (6, 0, DayPeriod.DAYTIME),
        (6, 29, DayPeriod.DAYTIME),
        (6, 30, DayPeriod.MORNING),
        (8, 0, DayPeriod.MORNING),
        (9, 29, DayPeriod.MORNING),
        (9, 30, DayPeriod.DAYTIME),
        (14, 0, DayPeriod.DAYTIME),
        (17, 59, DayPeriod.DAYTIME),
        (18, 0, DayPeriod.EVENING),
        (21, 45, DayPeriod.EVENING),
    ],
)
def test_classify_day_period_boundaries(hour: int, minute: int, expected: DayPeriod) -> None:
    dt = datetime(2026, 12, 3, hour, minute, 0)
    assert classify_day_period(dt) == expected


def test_adjust_behavior_weights_by_period() -> None:
    base = {
        "stand": 0.30,
        "sleep": 0.10,
        "walk": 0.20,
        "walk_left": 0.16,
        "walk_right": 0.16,
        "beg": 0.08,
    }
    snapshot = dict(base)

    late_night = adjust_behavior_weights(base, DayPeriod.LATE_NIGHT)
    assert base == snapshot  # original dict must not be mutated
    assert late_night["sleep"] == pytest.approx(0.22)
    assert late_night["walk"] == pytest.approx(0.10)
    assert late_night["walk_left"] == pytest.approx(0.08)
    assert late_night["walk_right"] == pytest.approx(0.08)
    assert late_night["beg"] == pytest.approx(0.04)
    assert late_night["stand"] == pytest.approx(0.30)

    morning = adjust_behavior_weights(base, DayPeriod.MORNING)
    assert morning["sleep"] == pytest.approx(0.10)
    assert morning["walk"] == pytest.approx(0.27)
    assert morning["walk_left"] == pytest.approx(0.216)
    assert morning["walk_right"] == pytest.approx(0.216)
    assert morning["beg"] == pytest.approx(0.108)

    daytime = adjust_behavior_weights(base, DayPeriod.DAYTIME)
    evening = adjust_behavior_weights(base, DayPeriod.EVENING)
    assert daytime == pytest.approx(base)
    assert evening == pytest.approx(base)


def test_adjust_behavior_weights_sanitizes_invalid_values() -> None:
    adjusted = adjust_behavior_weights(
        {"sleep": -1.0, "walk": float("nan"), "stand": True},  # type: ignore[dict-item]
        DayPeriod.LATE_NIGHT,
    )
    assert adjusted == {"sleep": 0.0, "walk": 0.0, "stand": 0.0}


def test_pick_context_bubble_returns_gentle_text_and_respects_pet_name() -> None:
    rng = random.Random(7)
    night_msg = pick_context_bubble(DayPeriod.LATE_NIGHT, pet_name="小灰", rng=rng)
    morning_msg = pick_context_bubble(DayPeriod.MORNING, pet_name="小灰", rng=rng)
    evening_msg = pick_context_bubble(DayPeriod.EVENING, pet_name="小灰", rng=rng)
    day_msg = pick_context_bubble(DayPeriod.DAYTIME, pet_name="小灰", rng=rng)

    assert isinstance(night_msg, str) and night_msg
    assert isinstance(morning_msg, str) and morning_msg
    assert isinstance(evening_msg, str) and evening_msg
    assert "小咪" not in night_msg
    assert "小咪" not in morning_msg
    assert "小咪" not in evening_msg
    assert day_msg is None


def test_evaluate_fullscreen_snapshot_filters_shell_own_pid_and_windowed() -> None:
    monitor = (0, 0, 1920, 1080)
    base_fs = ForegroundWindowSnapshot(
        hwnd=1001,
        pid=9999,
        class_name="SDL_app",
        visible=True,
        minimized=False,
        window_rect=(0, 0, 1920, 1080),
        monitor_rect=monitor,
    )
    assert evaluate_fullscreen_snapshot(base_fs, own_pid=1234) is True

    # Slightly within 2px tolerance still counts as fullscreen
    tolerant = ForegroundWindowSnapshot(
        hwnd=1001,
        pid=9999,
        class_name="SDL_app",
        visible=True,
        minimized=False,
        window_rect=(2, 1, 1918, 1079),
        monitor_rect=monitor,
    )
    assert evaluate_fullscreen_snapshot(tolerant, own_pid=1234) is True

    # Normal windowed app
    windowed = ForegroundWindowSnapshot(
        hwnd=1002,
        pid=9999,
        class_name="Chrome_WidgetWin_1",
        visible=True,
        minimized=False,
        window_rect=(100, 100, 1500, 900),
        monitor_rect=monitor,
    )
    assert evaluate_fullscreen_snapshot(windowed, own_pid=1234) is False

    # Own process excluded
    assert evaluate_fullscreen_snapshot(base_fs, own_pid=9999) is False

    # Desktop shell & taskbar excluded
    for shell_cls in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        shell_snap = ForegroundWindowSnapshot(
            hwnd=1003,
            pid=5555,
            class_name=shell_cls,
            visible=True,
            minimized=False,
            window_rect=monitor,
            monitor_rect=monitor,
        )
        assert evaluate_fullscreen_snapshot(shell_snap, own_pid=1234) is False

    # Hidden or minimized excluded
    minimized = ForegroundWindowSnapshot(
        hwnd=1004,
        pid=9999,
        class_name="GameWindow",
        visible=True,
        minimized=True,
        window_rect=monitor,
        monitor_rect=monitor,
    )
    assert evaluate_fullscreen_snapshot(minimized, own_pid=1234) is False


def test_is_foreground_fullscreen_graceful_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    assert is_foreground_fullscreen() is False


def test_is_foreground_fullscreen_uses_injected_provider() -> None:
    fs_snap = ForegroundWindowSnapshot(
        hwnd=42,
        pid=8888,
        class_name="UnrealWindow",
        visible=True,
        minimized=False,
        window_rect=(-1920, 0, 0, 1080),
        monitor_rect=(-1920, 0, 0, 1080),
    )
    assert is_foreground_fullscreen(own_pid=1, snapshot_provider=lambda: fs_snap) is True
    assert is_foreground_fullscreen(own_pid=8888, snapshot_provider=lambda: fs_snap) is False
    assert is_foreground_fullscreen(own_pid=1, snapshot_provider=lambda: None) is False


def test_fullscreen_dnd_tracker_debounces_entry_and_exits_immediately() -> None:
    tracker = FullscreenDndTracker(confirm_ticks=2)
    assert tracker.active is False

    # Single fullscreen tick should not trigger (Alt-Tab flicker guard)
    s1 = tracker.update(True)
    assert s1.active is False
    assert s1.entered is False
    assert s1.exited is False
    assert s1.consecutive_ticks == 1

    # Flicker back to non-fullscreen resets counter
    s_flicker = tracker.update(False)
    assert s_flicker.active is False
    assert s_flicker.consecutive_ticks == 0

    # Two consecutive fullscreen ticks activate DND
    assert tracker.update(True).active is False
    s_enter = tracker.update(True)
    assert s_enter.active is True
    assert s_enter.entered is True
    assert s_enter.exited is False

    # Subsequent fullscreen tick stays active without re-firing entered
    s_stay = tracker.update(True)
    assert s_stay.active is True
    assert s_stay.entered is False
    assert s_stay.exited is False

    # First non-fullscreen tick exits immediately
    s_exit = tracker.update(False)
    assert s_exit.active is False
    assert s_exit.entered is False
    assert s_exit.exited is True
    assert s_exit.consecutive_ticks == 0

    tracker.update(True)
    tracker.update(True)
    assert tracker.active is True
    tracker.reset()
    assert tracker.active is False
    assert tracker.consecutive_ticks == 0
