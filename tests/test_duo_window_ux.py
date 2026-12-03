"""Unit tests for `DuoSceneWindow` click-through and smooth fade-in/fade-out animations."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtWidgets import QApplication

from app.duo_window import DuoManifest, DuoSceneSpec, DuoSceneWindow


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_test_manifest(tmp_path: Path) -> DuoManifest:
    duo_dir = tmp_path / "duo"
    duo_dir.mkdir(parents=True, exist_ok=True)
    frames: list[Path] = []
    for idx in range(2):
        p = duo_dir / f"frame_{idx}.png"
        Image.new("RGBA", (384, 256), (220, 170, 120, 255)).save(p, format="PNG")
        frames.append(p)
    spec = DuoSceneSpec(
        name="duo_groom",
        label="双猫舔毛",
        frames=tuple(frames),
        fps=5.0,
        loop=True,
        duration_sec=4.0,
        hearts=True,
    )
    return DuoManifest(
        version=1,
        canvas_size=(384, 256),
        min_scale_ratio=0.85,
        max_scale_ratio=1.15,
        scenes={"duo_groom": spec},
        duo_dir=duo_dir,
    )


def _spin_events(app: QApplication, duration_ms: int) -> None:
    deadline = time.monotonic() + duration_ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()


def test_duo_window_set_click_through_toggles_flag_and_preserves_window_hints(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    win = DuoSceneWindow(_make_test_manifest(tmp_path), always_on_top=True)
    try:
        assert win.is_click_through is False
        assert not bool(win.windowFlags() & Qt.WindowType.WindowTransparentForInput)

        # Start scene so window is visible
        assert win.start_scene(
            "duo_groom",
            center_x=500.0,
            ground_y=800,
            scale=0.8,
            avail_rect=QRect(0, 0, 1920, 1040),
        )
        assert win.isVisible() is True

        # Enable click-through -> adds WindowTransparentForInput while preserving core hints & visibility
        win.set_click_through(True)
        flags = win.windowFlags()
        assert win.is_click_through is True
        assert bool(flags & Qt.WindowType.WindowTransparentForInput)
        assert bool(flags & Qt.WindowType.FramelessWindowHint)
        assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
        if sys.platform != "darwin":
            assert bool(flags & Qt.WindowType.Tool)
        assert win.isVisible() is True

        # Toggling always_on_top preserves click-through
        win.set_always_on_top(False)
        assert bool(win.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        assert not bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

        # Disable click-through cleanly restores interactive window
        win.set_click_through(False)
        assert win.is_click_through is False
        assert not bool(win.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
        assert win.isVisible() is True
    finally:
        win.close()


def test_duo_window_fade_in_and_fade_out_complete_smoothly_offscreen(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    win = DuoSceneWindow(_make_test_manifest(tmp_path))
    try:
        # Fade in from hidden
        win.fade_in(duration_ms=40)
        assert win.isVisible() is True
        assert win.windowOpacity() <= 0.1
        _spin_events(qapp, 120)
        assert win.isVisible() is True
        assert win.windowOpacity() == pytest.approx(1.0, abs=0.05)

        # Fade out to hidden + callback fires once and opacity resets to 1.0 after hide
        done_calls: list[str] = []
        win.fade_out(duration_ms=40, on_finished=lambda: done_calls.append("done"))
        _spin_events(qapp, 120)
        assert done_calls == ["done"]
        assert win.isVisible() is False
        assert win.windowOpacity() == pytest.approx(1.0, abs=0.05)

        # Zero-duration fade_in / fade_out complete synchronously
        win.fade_in(duration_ms=0)
        assert win.isVisible() is True
        assert win.windowOpacity() == pytest.approx(1.0)

        sync_calls: list[str] = []
        win.fade_out(duration_ms=0, on_finished=lambda: sync_calls.append("sync"))
        assert sync_calls == ["sync"]
        assert win.isVisible() is False
    finally:
        win.close()


def test_duo_window_rapid_fade_retriggers_cancel_previous_without_callback_leak(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    win = DuoSceneWindow(_make_test_manifest(tmp_path))
    try:
        assert win.start_scene(
            "duo_groom",
            center_x=500.0,
            ground_y=800,
            scale=0.8,
            avail_rect=QRect(0, 0, 1920, 1040),
        )

        leaked: list[str] = []
        final_calls: list[str] = []

        # Trigger fade_out, immediately cancel with fade_in -> cb1 must NEVER fire
        win.fade_out(duration_ms=80, on_finished=lambda: leaked.append("cb1"))
        _spin_events(qapp, 20)
        win.fade_in(duration_ms=40)
        _spin_events(qapp, 140)
        assert leaked == []
        assert win.isVisible() is True
        assert win.windowOpacity() == pytest.approx(1.0, abs=0.05)

        # Trigger fade_out #1, immediately replace with fade_out #2 -> only cb2 fires
        win.fade_out(duration_ms=80, on_finished=lambda: leaked.append("cb_old"))
        win.fade_out(duration_ms=40, on_finished=lambda: final_calls.append("cb_new"))
        _spin_events(qapp, 140)
        assert leaked == []
        assert final_calls == ["cb_new"]
        assert win.isVisible() is False

        # Trigger fade_out, immediately interrupted by start_scene -> no stale hide or callback
        win.show()
        win.fade_out(duration_ms=80, on_finished=lambda: leaked.append("cb_before_restart"))
        assert win.start_scene(
            "duo_groom",
            center_x=500.0,
            ground_y=800,
            scale=0.8,
            avail_rect=QRect(0, 0, 1920, 1040),
        )
        _spin_events(qapp, 140)
        assert leaked == []
        assert win.is_active is True
        assert win.isVisible() is True
        assert win.windowOpacity() == pytest.approx(1.0, abs=0.05)
    finally:
        win.close()
