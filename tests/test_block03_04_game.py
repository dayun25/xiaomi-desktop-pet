"""Comprehensive unit, visual-occlusion, and Win32 smoke tests for Block 03 & Block 04."""

from __future__ import annotations

import gc
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

from app.models import ManifestLoader, PetManifest
from app.mouse_chase import (
    DEFAULT_CHASE_SPEED_PX_PER_SEC,
    DEFAULT_HIT_RADIUS_PX,
    DEFAULT_HOLD_DURATION_SEC,
    DEFAULT_TIMEOUT_SEC,
    MouseChaseController,
    build_cat_paw_overlay_pixmap,
    compute_paw_tip_screen_pos,
    cursor_is_in_ground_reach,
    draw_replacement_arrow,
    euclidean_distance_2d,
    paint_paw_occlusion,
)
from app.win_cursor_hold import (
    WinCursorHold,
    _DefaultWin32Backend,
    is_cursor_already_confined,
    is_windows_cursor_hold_supported,
    qt_logical_to_win32_physical,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
XIAOMI_MANIFEST = REPO_ROOT / "assets" / "manifest.json"
XIAOHUI_MANIFEST = REPO_ROOT / "assets" / "pets" / "xiaohui" / "manifest.json"


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class FakeClock:
    """Deterministic monotonic clock for tests."""

    def __init__(self, initial: float = 100.0) -> None:
        self.now = float(initial)

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> float:
        self.now += float(dt)
        return self.now


class FakeWin32Backend:
    """Mockable Win32 cursor backend recording all ClipCursor calls."""

    def __init__(
        self,
        *,
        virtual_rect: tuple[int, int, int, int] = (0, 0, 1920, 1080),
        initial_clip_rect: tuple[int, int, int, int] | None = None,
        cursor_pos: tuple[int, int] = (500, 900),
        clip_succeeds: bool = True,
    ) -> None:
        self.virtual_rect = virtual_rect
        self.current_clip: tuple[int, int, int, int] = (
            initial_clip_rect if initial_clip_rect is not None else virtual_rect
        )
        self.cursor_pos = cursor_pos
        self.clip_succeeds = clip_succeeds
        self.clip_calls: list[tuple[int, int, int, int] | None] = []

    def clip_cursor(self, rect: tuple[int, int, int, int] | None) -> bool:
        self.clip_calls.append(rect)
        if not self.clip_succeeds:
            return False
        if rect is None:
            self.current_clip = self.virtual_rect
        else:
            self.current_clip = rect
        return True

    def get_clip_cursor(self) -> tuple[int, int, int, int] | None:
        return self.current_clip

    def get_cursor_pos(self) -> tuple[int, int] | None:
        return self.cursor_pos

    def get_virtual_screen_rect(self) -> tuple[int, int, int, int] | None:
        return self.virtual_rect


class FakePetWindow:
    """Duck-typed desktop pet window for deterministic MouseChaseController tests."""

    def __init__(
        self,
        *,
        x: float = 200.0,
        y: float = 856.0,
        width: int = 184,
        height: int = 184,
        scale: float = 0.72,
        visible: bool = True,
        low_disturbance_mode: bool = False,
        manifest: PetManifest | None = None,
    ) -> None:
        self._pos_x = float(x)
        self._pos_y = float(y)
        self._w = int(width)
        self._h = int(height)
        self.scale = float(scale)
        self._visible = bool(visible)
        self.low_disturbance_mode = bool(low_disturbance_mode)
        self.manifest = manifest

        self.current_state = "stand"
        self.state_history: list[str] = ["stand"]
        self.autonomous_paused = False
        self.autonomous_resumed_count = 0
        self.cursor_shape: Qt.CursorShape | None = None
        self.unset_cursor_count = 0
        self.hearts_spawned = 0
        self.update_count = 0

    def x(self) -> int:
        return round(self._pos_x)

    def y(self) -> int:
        return round(self._pos_y)

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h

    def isVisible(self) -> bool:  # noqa: N802
        return self._visible

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)

    def _set_position(self, x: float, y: float) -> None:
        self._pos_x = float(x)
        self._pos_y = float(y)

    def set_state(self, state_name: str) -> None:
        self.current_state = state_name
        self.state_history.append(state_name)

    def pause_autonomous(self) -> None:
        self.autonomous_paused = True

    def resume_autonomous(self) -> None:
        self.autonomous_paused = False
        self.autonomous_resumed_count += 1

    def setCursor(self, shape: Qt.CursorShape) -> None:  # noqa: N802
        self.cursor_shape = shape

    def unsetCursor(self) -> None:  # noqa: N802
        self.cursor_shape = None
        self.unset_cursor_count += 1

    def spawn_hearts(self, count: int = 1) -> None:
        self.hearts_spawned += count

    def update(self) -> None:
        self.update_count += 1


# =============================================================================
# Block 04 · Win32 Coordinate Math, Foreign Clip Detection, & WinCursorHold
# =============================================================================


@pytest.mark.parametrize(
    ("logical", "screen_geom", "dpr", "native_origin", "expected"),
    [
        # 100% primary monitor
        ((500, 300), (0, 0, 1920, 1080), 1.0, None, (500, 300)),
        # 125% primary monitor
        ((400, 200), (0, 0, 1536, 864), 1.25, None, (500, 250)),
        # 150% primary monitor
        ((400, 200), (0, 0, 1280, 720), 1.5, None, (600, 300)),
        # 200% primary monitor (4K)
        ((960, 540), (0, 0, 1920, 1080), 2.0, None, (1920, 1080)),
        # Secondary monitor to the RIGHT (Qt6 Windows style: geom origin is native 1920, 0) at 125%
        ((2020, 200), (1920, 0, 2048, 1152), 1.25, None, (2045, 250)),
        # Secondary monitor to the LEFT (negative origin -1920, 0) at 150%
        ((-1280, 360), (-1920, 0, 1280, 720), 1.5, None, (-960, 540)),
        # Secondary monitor ABOVE primary (negative Y origin 0, -1080) at 125%
        ((100, -980), (0, -1080, 1536, 864), 1.25, None, (125, -955)),
        # Explicit native_origin override when screen_geom origin is logical
        ((-640, 360), (-1280, 0, 1280, 720), 1.5, (-1920, 0), (-960, 540)),
    ],
)
def test_qt_logical_to_win32_physical_dpi_and_multimonitor(
    logical: tuple[int, int],
    screen_geom: tuple[int, int, int, int],
    dpr: float,
    native_origin: tuple[int, int] | None,
    expected: tuple[int, int],
) -> None:
    assert (
        qt_logical_to_win32_physical(
            logical[0],
            logical[1],
            screen_geom,
            dpr,
            native_origin=native_origin,
        )
        == expected
    )


def test_is_cursor_already_confined_detection() -> None:
    virtual = (-1920, 0, 1920, 1080)
    # Full virtual desktop -> NOT confined
    assert not is_cursor_already_confined((-1920, 0, 1920, 1080), virtual)
    # Within 4px tolerance -> NOT confined
    assert not is_cursor_already_confined((-1917, 2, 1918, 1077), virtual, tolerance_px=4)
    # Sub-region confined by a game / VM window -> confined!
    assert is_cursor_already_confined((0, 0, 1920, 1080), virtual)
    assert is_cursor_already_confined((100, 100, 900, 700), virtual)
    assert is_cursor_already_confined((500, 500, 501, 501), virtual)


def test_is_windows_cursor_hold_supported_platform_and_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = FakeWin32Backend()
    # Explicit injected backend is always supported regardless of platform/offscreen
    assert is_windows_cursor_hold_supported(backend)

    # Offscreen headless without backend -> False
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    assert not is_windows_cursor_hold_supported()

    # Non-Windows platform -> False even when allow_offscreen=True
    monkeypatch.setattr(sys, "platform", "darwin")
    assert not is_windows_cursor_hold_supported(allow_offscreen=True)


def test_win_cursor_hold_skips_when_foreign_app_already_confines_cursor() -> None:
    backend = FakeWin32Backend(
        virtual_rect=(0, 0, 1920, 1080),
        initial_clip_rect=(100, 100, 1200, 800),  # Another app owns clip!
        cursor_pos=(500, 500),
    )
    hold = WinCursorHold(backend=backend, enabled=True)
    acquired = hold.acquire_at(
        500,
        500,
        screen_geom=(0, 0, 1920, 1080),
        dpr=1.0,
        window_is_foreground=True,
    )
    assert acquired is False
    assert hold.is_holding is False
    assert hold.held_physical_pos is None
    assert backend.clip_calls == []


def test_win_cursor_hold_acquire_release_and_guards() -> None:
    backend = FakeWin32Backend(
        virtual_rect=(0, 0, 1920, 1080),
        cursor_pos=(751, 901),  # 1px rounding offset from 500*1.5=750, 600*1.5=900
    )
    hold = WinCursorHold(backend=backend, enabled=True)

    # Non-foreground window refuses to clip
    assert not hold.acquire_at(500, 600, screen_geom=(0, 0, 1280, 720), dpr=1.5, window_is_foreground=False)
    assert backend.clip_calls == []

    # Disabled hold refuses to clip
    hold.enabled = False
    assert not hold.acquire_at(500, 600, screen_geom=(0, 0, 1280, 720), dpr=1.5, window_is_foreground=True)
    assert backend.clip_calls == []

    # Foreground + enabled -> prefers exact GetCursorPos (within tolerance) for zero jump
    hold.enabled = True
    assert hold.acquire_at(500, 600, screen_geom=(0, 0, 1280, 720), dpr=1.5, window_is_foreground=True)
    assert hold.is_holding is True
    assert hold.held_physical_pos == (751, 901)
    assert backend.clip_calls == [(751, 901, 752, 902)]

    # Release restores ClipCursor(None) and is idempotent
    hold.release()
    hold.release()
    assert hold.is_holding is False
    assert hold.held_physical_pos is None
    assert backend.clip_calls == [(751, 901, 752, 902), None]


def test_win_cursor_hold_context_manager_and_exception_cleanup() -> None:
    backend = FakeWin32Backend(virtual_rect=(0, 0, 1920, 1080), cursor_pos=(400, 900))
    with pytest.raises(RuntimeError, match="boom"):
        with WinCursorHold(backend=backend, enabled=True) as hold:
            assert hold.acquire_at(400, 900, screen_geom=(0, 0, 1920, 1080), dpr=1.0)
            assert hold.is_holding
            raise RuntimeError("boom")

    assert backend.clip_calls == [(400, 900, 401, 901), None]

    # __del__ cleanup safety
    backend2 = FakeWin32Backend(virtual_rect=(0, 0, 1920, 1080), cursor_pos=(300, 800))
    temp_hold = WinCursorHold(backend=backend2, enabled=True)
    assert temp_hold.acquire_at(300, 800, screen_geom=(0, 0, 1920, 1080), dpr=1.0)
    del temp_hold
    gc.collect()
    assert backend2.clip_calls == [(300, 800, 301, 801), None]


@pytest.mark.skipif(sys.platform != "win32", reason="Real Win32 ClipCursor smoke test is Windows-only")
def test_real_win32_clip_cursor_non_destructive_smoke() -> None:
    """Exercise real user32 GetCursorPos + ClipCursor(1x1) + immediate ClipCursor(None)."""
    backend = _DefaultWin32Backend()
    pos = backend.get_cursor_pos()
    virt = backend.get_virtual_screen_rect()
    clip = backend.get_clip_cursor()
    assert virt is not None
    assert clip is not None
    assert virt[2] > virt[0] and virt[3] > virt[1]

    # Respect any foreign app confinement if present on the machine
    if is_cursor_already_confined(clip, virt):
        pytest.skip("Another application currently confines the cursor on this desktop")

    # On locked/non-interactive Windows sessions, GetCursorPos may return None (ERROR_ACCESS_DENIED);
    # fall back to the center of the virtual screen so WinCursorHold + ClipCursor(None) is still exercised.
    target_x, target_y = (
        pos if pos is not None else ((virt[0] + virt[2]) // 2, (virt[1] + virt[3]) // 2)
    )
    hold = WinCursorHold(backend=backend, enabled=True, allow_offscreen=True)
    try:
        ok = hold.acquire_at(
            target_x,
            target_y,
            screen_geom=(virt[0], virt[1], virt[2] - virt[0], virt[3] - virt[1]),
            dpr=1.0,
            window_is_foreground=True,
            use_current_cursor_pos=(pos is not None),
        )
        if ok:
            assert hold.is_holding is True
            active_clip = backend.get_clip_cursor()
            assert active_clip is not None
            assert active_clip == (target_x, target_y, target_x + 1, target_y + 1)
        else:
            # Desktop denied ClipCursor (e.g. locked workstation); wrapper must fail cleanly
            assert hold.is_holding is False
    finally:
        hold.release()
        backend.clip_cursor(None)

    restored_clip = backend.get_clip_cursor()
    assert restored_clip is not None
    assert not is_cursor_already_confined(restored_clip, virt)


# =============================================================================
# Block 03 · Pure Geometry, Visual Paw Occlusion, & Real Manifest Extraction
# =============================================================================


def test_geometry_helpers_paw_tip_2d_distance_and_ground_reach() -> None:
    assert DEFAULT_HIT_RADIUS_PX == pytest.approx(10.0)
    assert DEFAULT_HOLD_DURATION_SEC == pytest.approx(0.35)
    assert DEFAULT_TIMEOUT_SEC == pytest.approx(25.0)
    assert DEFAULT_CHASE_SPEED_PX_PER_SEC == pytest.approx(135.0)

    paw_r = compute_paw_tip_screen_pos(100, 800, 184, 184, facing_right=True, scale=0.72)
    paw_l = compute_paw_tip_screen_pos(100, 800, 184, 184, facing_right=False, scale=0.72)
    assert paw_r[0] > 100 + 184 * 0.5 > paw_l[0]
    assert paw_r[1] == pytest.approx(paw_l[1])
    assert 800 <= paw_r[1] <= 984

    # True 2D Euclidean distance: same X but high Y gives huge distance!
    assert euclidean_distance_2d((500.0, 960.0), (500.0, 120.0)) == pytest.approx(840.0)
    assert euclidean_distance_2d((500.0, 960.0), (506.0, 968.0)) == pytest.approx(10.0)

    # Ground reach check
    assert cursor_is_in_ground_reach(950.0, win_y=856.0, win_h=184)
    assert cursor_is_in_ground_reach(830.0, win_y=856.0, win_h=184, margin_above_px=36.0)
    assert not cursor_is_in_ground_reach(120.0, win_y=856.0, win_h=184, margin_above_px=36.0)


@pytest.mark.parametrize("facing_right", [True, False])
def test_visual_paw_occlusion_arrow_tip_visible_and_rear_covered(
    qapp: QApplication,
    facing_right: bool,
) -> None:
    """Offscreen QImage render verifies arrow tip stays visible while paw covers arrow rear."""
    _ = qapp
    catch_x, catch_y = 60.0, 60.0

    # Render arrow alone as baseline
    arrow_only = QImage(140, 140, QImage.Format.Format_RGBA8888)
    arrow_only.fill(Qt.GlobalColor.transparent)
    p1 = QPainter(arrow_only)
    draw_replacement_arrow(p1, catch_x, catch_y, scale=1.0)
    p1.end()

    # Build a distinct colored paw so we can unambiguously verify pixel-level occlusion
    paw_img = QImage(44, 44, QImage.Format.Format_RGBA8888)
    paw_img.fill(Qt.GlobalColor.transparent)
    p_paw = QPainter(paw_img)
    p_paw.setPen(Qt.PenStyle.NoPen)
    p_paw.setBrush(QColor(190, 110, 50, 255))
    # Fill paw head covering the standard paw silhouette region (y >= 0.20*44 = ~9px)
    p_paw.drawRoundedRect(6, 9, 32, 28, 10, 10)
    p_paw.end()
    paw_pixmap = QPixmap.fromImage(paw_img)

    # Render full occlusion layer: replacement arrow -> paw overlay
    combined = QImage(140, 140, QImage.Format.Format_RGBA8888)
    combined.fill(Qt.GlobalColor.transparent)
    p2 = QPainter(combined)
    paint_paw_occlusion(
        p2,
        local_catch_x=catch_x,
        local_catch_y=catch_y,
        facing_right=facing_right,
        paw_pixmap=paw_pixmap,
        scale=1.0,
    )
    p2.end()

    # 1. Arrow tip region near (catch_x, catch_y)..(catch_x+3, catch_y+6) MUST remain visible & uncovered!
    tip_white_pixels = 0
    tip_unchanged = 0
    for y in range(int(catch_y), int(catch_y) + 8):
        for x in range(int(catch_x), int(catch_x) + 6):
            c_arrow = arrow_only.pixelColor(x, y)
            c_comb = combined.pixelColor(x, y)
            if c_arrow.alpha() > 180:
                if c_comb == c_arrow:
                    tip_unchanged += 1
                if c_comb.red() > 235 and c_comb.green() > 235 and c_comb.blue() > 235:
                    tip_white_pixels += 1
    assert tip_white_pixels >= 3, "Arrow tip white interior must remain clearly visible"
    assert tip_unchanged >= 8, "Arrow tip pixels must not be covered by paw"

    # 2. Rear half of arrow around (catch_x+5..12, catch_y+13..21) MUST be covered by paw!
    rear_overwritten = 0
    for y in range(int(catch_y) + 13, int(catch_y) + 22):
        for x in range(int(catch_x) + 4, int(catch_x) + 14):
            c_arrow = arrow_only.pixelColor(x, y)
            c_comb = combined.pixelColor(x, y)
            if c_arrow.alpha() > 180 and c_comb != c_arrow and c_comb.red() > 150 and c_comb.blue() < 100:
                rear_overwritten += 1
    assert rear_overwritten >= 12, "Cat front paw must cover the rear half of the arrow"


def test_build_cat_paw_overlay_pixmap_real_manifests_and_fallback(qapp: QApplication) -> None:
    _ = qapp
    assert XIAOMI_MANIFEST.is_file(), f"Missing real manifest: {XIAOMI_MANIFEST}"
    assert XIAOHUI_MANIFEST.is_file(), f"Missing real manifest: {XIAOHUI_MANIFEST}"

    xiaomi_manifest = ManifestLoader.load(XIAOMI_MANIFEST)
    xiaohui_manifest = ManifestLoader.load(XIAOHUI_MANIFEST)

    def _opaque_stats(pm: QPixmap) -> tuple[int, tuple[float, float, float]]:
        img = pm.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        r = g = b = count = 0
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.alpha() > 120:
                    r += c.red()
                    g += c.green()
                    b += c.blue()
                    count += 1
        assert count > 0
        return count, (r / count, g / count, b / count)

    pm_xiaomi_r = build_cat_paw_overlay_pixmap(xiaomi_manifest, facing_right=True, target_size_px=44)
    pm_xiaomi_l = build_cat_paw_overlay_pixmap(xiaomi_manifest, facing_right=False, target_size_px=44)
    pm_xiaohui_r = build_cat_paw_overlay_pixmap(xiaohui_manifest, facing_right=True, target_size_px=44)
    pm_fallback = build_cat_paw_overlay_pixmap(None, facing_right=True, target_size_px=40)

    for pm, expected_size in ((pm_xiaomi_r, 44), (pm_xiaomi_l, 44), (pm_xiaohui_r, 44), (pm_fallback, 40)):
        assert not pm.isNull()
        assert pm.width() == expected_size
        assert pm.height() == expected_size

    cnt_mi, rgb_mi = _opaque_stats(pm_xiaomi_r)
    cnt_hui, rgb_hui = _opaque_stats(pm_xiaohui_r)
    assert cnt_mi > 300
    assert cnt_hui > 300
    # 小灰's light-grey fur should have a noticeably higher average luminance than 小咪's tabby fur
    lum_mi = sum(rgb_mi) / 3.0
    lum_hui = sum(rgb_hui) / 3.0
    assert lum_hui > lum_mi + 8.0

    # Left vs right mirrored pixmaps should differ horizontally
    assert pm_xiaomi_r.toImage() != pm_xiaomi_l.toImage()


# =============================================================================
# Block 03 + 04 · Full State Machine, High Cursor, & All Abort Paths
# =============================================================================


def test_full_chase_catch_hold_and_release_round() -> None:
    clock = FakeClock(1000.0)
    avail = (0, 0, 1920, 1040)
    win = FakePetWindow(x=200.0, y=1040 - 184, width=184, height=184, scale=0.72)
    # Cursor sits to the right at ground paw height
    cursor_x = 560.0
    cursor_y = (1040 - 184) + 184 * 0.90  # exact paw_y

    backend = FakeWin32Backend(
        virtual_rect=(0, 0, 1920, 1080),
        cursor_pos=(round(cursor_x), round(cursor_y)),
    )
    hold = WinCursorHold(backend=backend, enabled=True)
    finished_reasons: list[str] = []

    ctrl = MouseChaseController(
        win,
        cursor_hold=hold,
        clock=clock,
        enable_real_cursor_hold=True,
        on_finished=finished_reasons.append,
    )

    assert ctrl.start() is True
    assert ctrl.phase == "chasing"
    assert ctrl.is_active is True
    assert ctrl.should_swallow_mouse_event() is False
    assert win.autonomous_paused is True

    # Simulate chasing along ground until caught
    saw_walk_right = False
    caught_step: dict | None = None
    for _ in range(120):
        clock.advance(0.05)
        res = ctrl.step(
            0.05,
            (cursor_x, cursor_y),
            avail_rect=avail,
            screen_dpr=1.0,
            window_is_foreground=True,
        )
        # Cat keeps original display size throughout the chase
        assert win.scale == pytest.approx(0.72)
        if res["action"] == "chasing":
            assert res["state"] == "walk_right"
            saw_walk_right = True
        if res["phase"] == "holding":
            caught_step = res
            break

    assert saw_walk_right is True
    assert caught_step is not None
    assert caught_step["action"] == "caught"
    assert caught_step["distance"] <= ctrl.effective_hit_radius(0.72)
    assert 8.0 <= ctrl.effective_hit_radius(0.72) <= 12.0
    assert ctrl.phase == "holding"
    assert ctrl.is_holding is True
    assert ctrl.should_swallow_mouse_event() is True
    assert ctrl.catches_count == 1
    assert win.current_state == "stand"
    assert win.cursor_shape == Qt.CursorShape.BlankCursor
    assert hold.is_holding is True
    assert backend.clip_calls == [(round(cursor_x), round(cursor_y), round(cursor_x) + 1, round(cursor_y) + 1)]

    # Halfway through the 0.35s hold -> still holding & swallowing clicks
    clock.advance(0.20)
    mid = ctrl.step(0.20, (cursor_x, cursor_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
    assert mid["phase"] == "holding"
    assert ctrl.is_holding is True
    assert ctrl.should_swallow_mouse_event() is True
    assert hold.is_holding is True

    # Complete the 0.35s hold -> releases cursor, spawns heart, resumes autonomous!
    clock.advance(0.16)
    done = ctrl.step(0.16, (cursor_x, cursor_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
    assert done["action"] == "caught_completed"
    assert ctrl.phase == "idle"
    assert ctrl.is_active is False
    assert ctrl.is_holding is False
    assert ctrl.should_swallow_mouse_event() is False
    assert ctrl.last_exit_reason == "caught_completed"
    assert finished_reasons == ["caught_completed"]
    assert win.hearts_spawned >= 1
    assert win.cursor_shape is None
    assert win.unset_cursor_count >= 1
    assert win.autonomous_paused is False
    assert win.autonomous_resumed_count == 1
    assert hold.is_holding is False
    assert backend.clip_calls[-1] is None


def test_high_cursor_pounce_catches_stationary_cursor_midair_and_lands() -> None:
    """When cursor stays high in place (not dodged), cat crouches, leaps parabolically, catches mid-air, holds, and lands."""
    clock = FakeClock(500.0)
    avail = (0, 0, 1920, 1040)
    ground_y = 1040.0 - 184.0
    win = FakePetWindow(x=400.0, y=ground_y, width=184, height=184, scale=0.72)
    target_x, target_y = 580.0, 720.0
    backend = FakeWin32Backend(virtual_rect=(0, 0, 1920, 1080), cursor_pos=(round(target_x), round(target_y)))
    hold = WinCursorHold(backend=backend, enabled=True)
    finished: list[str] = []
    ctrl = MouseChaseController(win, cursor_hold=hold, clock=clock, on_finished=finished.append)

    assert ctrl.start() is True

    saw_crouch = False
    saw_pounce = False
    saw_midair_catch = False
    saw_falling = False
    min_y_reached = ground_y

    for _ in range(140):
        clock.advance(0.02)
        res = ctrl.step(0.02, (target_x, target_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
        min_y_reached = min(min_y_reached, win._pos_y)
        if res["phase"] == "crouching":
            saw_crouch = True
        elif res["phase"] == "pouncing":
            saw_pounce = True
        elif res["action"] == "caught_midair":
            saw_midair_catch = True
        elif res["phase"] == "falling":
            saw_falling = True
        elif res["action"] == "caught_completed":
            break

    assert saw_crouch is True
    assert saw_pounce is True
    assert saw_midair_catch is True
    assert saw_falling is True
    assert min_y_reached < ground_y - 120.0
    assert ctrl.catches_count == 1
    assert ctrl.misses_count == 0
    assert win.hearts_spawned >= 3
    assert win._pos_y == pytest.approx(ground_y)
    assert finished == ["caught_completed"]
    assert hold.is_holding is False


def test_high_cursor_pounce_dodged_triggers_missed_sulk_then_resumes() -> None:
    """When player dodges cursor away after pounce launch, cat whiffs, lands sulking (no hearts/catch), then resumes chasing."""
    clock = FakeClock(700.0)
    avail = (0, 0, 1920, 1040)
    ground_y = 1040.0 - 184.0
    win = FakePetWindow(x=400.0, y=ground_y, width=184, height=184, scale=0.72)
    aim_pos = (580.0, 480.0)
    dodged_pos = (1300.0, 260.0)
    backend = FakeWin32Backend(virtual_rect=(0, 0, 1920, 1080), cursor_pos=(580, 480))
    hold = WinCursorHold(backend=backend, enabled=True)
    ctrl = MouseChaseController(win, cursor_hold=hold, clock=clock)

    assert ctrl.start() is True

    cursor = aim_pos
    saw_launch = False
    saw_missed = False
    saw_recovered = False

    for _ in range(180):
        clock.advance(0.02)
        res = ctrl.step(0.02, cursor, avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
        if res["action"] == "pounce_launch":
            saw_launch = True
            # Player dodges cursor far away right after takeoff!
            cursor = dodged_pos
        elif res["phase"] == "missed":
            saw_missed = True
            assert res["state"] == "sulk"
        elif res["action"] == "missed_recovered":
            saw_recovered = True
            break

    assert saw_launch is True
    assert saw_missed is True
    assert saw_recovered is True
    assert ctrl.catches_count == 0
    assert ctrl.misses_count == 1
    assert win.hearts_spawned == 0
    assert hold.is_holding is False
    assert backend.clip_calls == []
    assert ctrl.is_active is True
    assert win._pos_y == pytest.approx(ground_y)


def test_pounce_selects_multiple_side_profile_styles_and_advances_frames_across_arc() -> None:
    """With directional pounce sprites available, controller varies styles randomly, matches left/right facing, and steps through multiple frames per jump."""
    import random
    from types import SimpleNamespace

    manifest = SimpleNamespace(
        has_state=lambda s: s
        in (
            "stand",
            "walk_left",
            "walk_right",
            "fall",
            "sulk",
            "play_fight",
            "pounce_leap_right",
            "pounce_leap_left",
            "pounce_reach_right",
            "pounce_reach_left",
        )
    )
    clock = FakeClock(900.0)
    avail = (0, 0, 1920, 1040)
    ground_y = 1040.0 - 184.0
    win = FakePetWindow(x=700.0, y=ground_y, width=184, height=184, scale=0.72, manifest=manifest)
    ctrl = MouseChaseController(
        win,
        cursor_hold=WinCursorHold(backend=FakeWin32Backend(), enabled=False),
        clock=clock,
        rng=random.Random(7),
    )
    assert ctrl.start() is True

    seen_styles: set[str] = set()
    seen_dirs: set[str] = set()
    first_jump_frames: list[int] = []

    # Run 6 dodged jumps alternating right & left to verify variety, facing direction, and multi-frame arc.
    for jump_idx in range(6):
        go_right = (jump_idx % 2 == 0)
        aim_x = win._pos_x + (220.0 if go_right else -120.0)
        aim_y = 480.0
        dodged_x = 1800.0 if not go_right else 100.0
        cursor = (aim_x, aim_y)
        launched = False

        for _ in range(180):
            clock.advance(0.02)
            res = ctrl.step(0.02, cursor, avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
            if res["phase"] in ("crouching", "pouncing") and jump_idx == 0:
                idx = ctrl.override_frame_index(8)
                if idx is not None:
                    first_jump_frames.append(idx)
            if res["action"] == "pounce_launch":
                launched = True
                style = res["pounce_style"]
                state = res["state"]
                seen_styles.add(style)
                if style in ("pounce_leap", "pounce_reach"):
                    expected_suffix = "_right" if go_right else "_left"
                    assert state.endswith(expected_suffix), f"Expected {expected_suffix}, got {state}"
                    seen_dirs.add(expected_suffix)
                cursor = (dodged_x, 220.0)
            elif res["action"] == "missed_recovered":
                # Advance past pounce cooldown before next jump
                clock.advance(0.40)
                break
        assert launched is True

    assert "pounce_leap" in seen_styles
    assert "pounce_reach" in seen_styles
    assert seen_dirs == {"_right", "_left"}
    assert len(set(first_jump_frames)) >= 5, f"Expected multi-frame progression, got {first_jump_frames}"
    assert first_jump_frames == sorted(first_jump_frames)


def test_pounce_height_scales_with_target_height_and_cat_body_size() -> None:
    """Jump height follows cursor altitude within reach, and scales max jump ceiling by cat body size (tiny cat falls short & sulks)."""
    avail = (0, 0, 1920, 1040)

    def run_jump(scale: float, target_y: float) -> tuple[float, bool, bool]:
        size = max(24, round(256 * scale))
        ground_y = float(1040 - size)
        clock = FakeClock(1200.0)
        win = FakePetWindow(x=500.0, y=ground_y, width=size, height=size, scale=scale)
        ctrl = MouseChaseController(
            win,
            cursor_hold=WinCursorHold(backend=FakeWin32Backend(), enabled=False),
            clock=clock,
        )
        assert ctrl.start() is True
        target = (500.0 + size * 0.85, target_y)
        max_rise = 0.0
        caught = False
        missed = False
        for _ in range(180):
            clock.advance(0.02)
            res = ctrl.step(0.02, target, avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
            max_rise = max(max_rise, ground_y - win._pos_y)
            if res["action"] == "caught_midair":
                caught = True
                break
            if res["action"] == "pounce_missed":
                missed = True
                break
        return max_rise, caught, missed

    # 1. Same cat (0.72): lower cursor -> lower jump arc; higher cursor -> higher jump arc
    low_rise, low_caught, _ = run_jump(0.72, target_y=810.0)
    high_rise, high_caught, _ = run_jump(0.72, target_y=690.0)
    assert low_caught is True and high_caught is True
    assert high_rise > low_rise + 80.0

    # 2. Same high cursor (target_y=690): tiny cat (0.30, ~77px) hits body-size cap (~1.35x = 104px), cannot reach, misses & sulks; big cat (0.90) catches it!
    tiny_rise, tiny_caught, tiny_missed = run_jump(0.30, target_y=690.0)
    big_rise, big_caught, _ = run_jump(0.90, target_y=690.0)
    assert tiny_caught is False
    assert tiny_missed is True
    assert tiny_rise <= 77 * 1.35 + 20.0
    assert big_caught is True
    assert big_rise > tiny_rise + 100.0


def test_refuses_to_start_when_low_disturbance_zero_scale_or_hidden() -> None:
    win_dnd = FakePetWindow(low_disturbance_mode=True)
    ctrl_dnd = MouseChaseController(win_dnd)
    assert ctrl_dnd.start() is False
    assert ctrl_dnd.phase == "idle"
    assert ctrl_dnd.last_exit_reason == "low_disturbance_active"

    win_zero = FakePetWindow(scale=0.0)
    ctrl_zero = MouseChaseController(win_zero)
    assert ctrl_zero.start() is False
    assert ctrl_zero.last_exit_reason == "zero_scale"

    win_hidden = FakePetWindow(visible=False)
    ctrl_hidden = MouseChaseController(win_hidden)
    assert ctrl_hidden.start() is False
    assert ctrl_hidden.last_exit_reason == "hidden"


@pytest.mark.parametrize(
    ("trigger", "expected_reason"),
    [
        ("escape", "escape"),
        ("focus_loss_method", "focus_loss"),
        ("focus_loss_step", "focus_loss"),
        ("drag", "dragged"),
        ("hide_method", "hidden"),
        ("hide_step", "hidden"),
        ("zero_scale_method", "zero_scale"),
        ("zero_scale_step", "zero_scale"),
        ("dnd_method", "low_disturbance"),
        ("dnd_step", "low_disturbance"),
        ("window_closed", "window_closed"),
    ],
)
def test_all_abort_paths_during_hold_restore_cursor_and_release_clip(
    trigger: str,
    expected_reason: str,
) -> None:
    clock = FakeClock(200.0)
    avail = (0, 0, 1920, 1040)
    win = FakePetWindow(x=400.0, y=1040 - 184, width=184, height=184, scale=0.72)
    paw_x, paw_y = compute_paw_tip_screen_pos(400.0, 1040 - 184, 184, 184, facing_right=True, scale=0.72)
    backend = FakeWin32Backend(
        virtual_rect=(0, 0, 1920, 1080),
        cursor_pos=(round(paw_x), round(paw_y)),
    )
    hold = WinCursorHold(backend=backend, enabled=True)
    finished: list[str] = []
    ctrl = MouseChaseController(win, cursor_hold=hold, clock=clock, on_finished=finished.append)

    assert ctrl.start() is True
    # Instant contact puts controller into holding + active Win32 ClipCursor
    res = ctrl.step(0.02, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
    assert res["phase"] == "holding"
    assert hold.is_holding is True
    assert win.cursor_shape == Qt.CursorShape.BlankCursor

    if trigger == "escape":
        assert ctrl.handle_key_press(Qt.Key.Key_Escape) is True
    elif trigger == "focus_loss_method":
        ctrl.handle_focus_loss()
    elif trigger == "focus_loss_step":
        clock.advance(0.05)
        ctrl.step(0.05, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=False)
    elif trigger == "drag":
        ctrl.handle_drag_started()
    elif trigger == "hide_method":
        ctrl.handle_hidden()
    elif trigger == "hide_step":
        win.set_visible(False)
        clock.advance(0.05)
        ctrl.step(0.05, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
    elif trigger == "zero_scale_method":
        ctrl.handle_scale_changed(0.0)
    elif trigger == "zero_scale_step":
        win.scale = 0.0
        clock.advance(0.05)
        ctrl.step(0.05, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
    elif trigger == "dnd_method":
        ctrl.handle_low_disturbance_changed(True)
    elif trigger == "dnd_step":
        win.low_disturbance_mode = True
        clock.advance(0.05)
        ctrl.step(0.05, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
    elif trigger == "window_closed":
        ctrl.handle_window_closed()

    assert ctrl.phase == "idle"
    assert ctrl.is_active is False
    assert ctrl.is_holding is False
    assert ctrl.should_swallow_mouse_event() is False
    assert ctrl.last_exit_reason == expected_reason
    assert finished == [expected_reason]
    assert win.cursor_shape is None
    assert hold.is_holding is False
    assert backend.clip_calls[-1] is None

    # Idempotent extra release does not fire duplicate callback or extra ClipCursor(None)
    calls_before = len(backend.clip_calls)
    ctrl.release("duplicate")
    assert len(backend.clip_calls) == calls_before
    assert finished == [expected_reason]


def test_timeout_and_cursor_leaving_screen_exit_cleanly() -> None:
    avail = (0, 0, 1920, 1040)

    # Timeout exit
    clock = FakeClock(10.0)
    win = FakePetWindow(x=400.0, y=1040 - 184)
    ctrl = MouseChaseController(win, clock=clock, timeout_sec=DEFAULT_TIMEOUT_SEC)
    assert ctrl.start() is True
    clock.advance(DEFAULT_TIMEOUT_SEC + 0.5)
    res_to = ctrl.step(0.05, (900.0, 200.0), avail_rect=avail)
    assert res_to["exit_reason"] == "timeout"
    assert ctrl.phase == "idle"
    assert win.autonomous_resumed_count == 1

    # Cursor leaving screen exit
    clock2 = FakeClock(10.0)
    win2 = FakePetWindow(x=400.0, y=1040 - 184)
    ctrl2 = MouseChaseController(win2, clock=clock2)
    assert ctrl2.start() is True
    clock2.advance(0.1)
    res_left = ctrl2.step(0.1, (2050.0, 950.0), avail_rect=avail)
    assert res_left["exit_reason"] == "left_screen"
    assert ctrl2.phase == "idle"
    assert win2.autonomous_resumed_count == 1


def test_chasing_left_and_non_oscillation_when_cursor_under_body() -> None:
    clock = FakeClock(0.0)
    avail = (0, 0, 1920, 1040)
    win = FakePetWindow(x=900.0, y=1040 - 184, width=184, height=184, scale=0.72)
    ctrl = MouseChaseController(win, clock=clock, chase_speed_px_per_sec=DEFAULT_CHASE_SPEED_PX_PER_SEC)
    assert ctrl.start() is True

    # Target to the left of the cat -> walks walk_left and catches
    target_x = 620.0
    target_y = (1040 - 184) + 184 * 0.90
    saw_walk_left = False
    for _ in range(100):
        clock.advance(0.05)
        res = ctrl.step(0.05, (target_x, target_y), avail_rect=avail)
        if res["action"] == "chasing":
            assert res["state"] == "walk_left"
            saw_walk_left = True
        if res["phase"] == "holding":
            break

    assert saw_walk_left is True
    assert ctrl.phase == "holding"
    assert ctrl.facing_right is False
    ctrl.stop("user_stopped")

    # Cursor placed right between left-paw and right-paw anchors converges cleanly without flipping
    win2 = FakePetWindow(x=500.0, y=1040 - 184, width=184, height=184, scale=0.72)
    ctrl2 = MouseChaseController(win2, clock=clock)
    assert ctrl2.start() is True
    mid_cursor = (500.0 + 184 * 0.60, (1040 - 184) + 184 * 0.90)
    for _ in range(10):
        clock.advance(0.05)
        res = ctrl2.step(0.05, mid_cursor, avail_rect=avail)
        if res["phase"] == "holding":
            break
    assert ctrl2.phase == "holding"


def test_controller_integrates_with_real_pet_window_offscreen(qapp: QApplication, tmp_path: Path) -> None:
    """Verify duck-typed MouseChaseController works directly against real PetWindow."""
    _ = qapp
    from app.config import UserConfig
    from app.pet_window import PetWindow

    manifest = ManifestLoader.load(XIAOMI_MANIFEST)
    cfg = UserConfig(scale=0.72)
    win = PetWindow(
        manifest=manifest,
        config=cfg,
        config_path=tmp_path / "config.json",
        state_path=tmp_path / "state.json",
    )
    win.show()
    try:
        clock = FakeClock(10.0)
        backend = FakeWin32Backend(virtual_rect=(0, 0, 1920, 1080))
        hold = WinCursorHold(backend=backend, enabled=True)
        ctrl = MouseChaseController(win, cursor_hold=hold, clock=clock)

        assert ctrl.start() is True
        paw_x, paw_y = compute_paw_tip_screen_pos(
            win._pos_x,
            win._pos_y,
            win.width(),
            win.height(),
            facing_right=True,
            scale=win.scale,
        )
        backend.cursor_pos = (round(paw_x), round(paw_y))
        avail = (0, 0, 1920, 1080)

        res = ctrl.step(0.02, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
        assert res["phase"] == "holding"
        assert ctrl.local_catch_pos() is not None

        # Paint overlay onto offscreen image cleanly
        canvas = QImage(win.width(), win.height(), QImage.Format.Format_RGBA8888)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        ctrl.paint_overlay(painter)
        painter.end()

        clock.advance(DEFAULT_HOLD_DURATION_SEC + 0.05)
        done = ctrl.step(0.05, (paw_x, paw_y), avail_rect=avail, screen_dpr=1.0, window_is_foreground=True)
        assert done["action"] == "caught_completed"
        assert win.hearts_count >= 1
        assert hold.is_holding is False
    finally:
        win.close()
