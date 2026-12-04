"""End-to-end desktop integration tests for Blocks 00–07 on real offscreen PyQt6 widgets."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt6.QtGui import QColor, QEnterEvent, QImage, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication

from app.behaviors import BehaviorDecision, BehaviorScheduler
from app.config import UserConfig, resolve_paths
from app.edge_hide import (
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    CORNER_ANCHORS,
    EDGE_ANCHORS,
    compute_edge_hide_placement,
    compute_visible_mask_local,
    ease_in_out_cubic,
    ease_out_cubic,
    peek_tilt_degrees,
    peek_tilt_pivot_local,
)
from app.manager_window import PetCenterWindow
from app.models import STATE_FALLBACK_CHAINS, ManifestLoader, PetState
from app.silhouette import SilhouetteMetrics
from app.mouse_chase import MouseChaseController
from app.pet_manager import PetManager
from app.pet_window import PetWindow
from app.tray_and_tools import TrayAndMenuController
from app.win_cursor_hold import WinCursorHold


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_cat_png(path: Path, size: int = 64, color: tuple[int, int, int, int] = (175, 155, 140, 255)) -> None:
    """Create a realistic transparent-padded cat silhouette PNG (not full-bleed square)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    # Centered cat body inside [20%..80%] x [15%..95%]
    x0, x1 = int(size * 0.22), int(size * 0.78)
    y0, y1 = int(size * 0.18), int(size * 0.94)
    c = QColor(*color)
    for y in range(y0, y1):
        for x in range(x0, x1):
            img.setPixelColor(x, y, c)
    assert img.save(str(path), "PNG")


def _make_pet_manifest(
    root_dir: Path,
    pet_name: str,
    *,
    color: tuple[int, int, int, int] = (175, 155, 140, 255),
) -> Path:
    root_dir.mkdir(parents=True, exist_ok=True)
    states_meta = (
        ("stand", "发呆", 5.0, True, 0.0, 2),
        ("walk_left", "向左散步", 11.0, True, -45.0, 3),
        ("walk_right", "向右散步", 11.0, True, 45.0, 3),
        ("patpat", "摸头享受", 6.0, False, 0.0, 2),
        ("sleep", "打盹", 4.0, True, 0.0, 2),
        ("drag", "被拎起", 5.0, True, 0.0, 2),
        ("fall", "下落", 6.0, True, 0.0, 2),
        ("feed", "干饭", 5.0, False, 0.0, 2),
        ("sulk", "小脾气", 3.0, False, 0.0, 2),
        ("easter_sploot", "大字趴", 3.0, True, 0.0, 2),
        ("easter_belly", "翻肚皮", 3.0, True, 0.0, 2),
        ("easter_pillow", "枕小枕头", 2.5, True, 0.0, 2),
    )
    states: dict[str, dict] = {}
    for st, label, fps, loop, vx, n_frames in states_meta:
        frames = []
        for idx in range(n_frames):
            rel = f"sprites/{st}/{st}_{idx}.png"
            _write_cat_png(root_dir / rel, size=64, color=color)
            frames.append(rel)
        states[st] = {
            "label": label,
            "frames": frames,
            "fps": fps,
            "loop": loop,
            "repeat": 1,
            "anchor_offset": [0, 0],
            "move_vx": vx,
            "display_scale": 1.0,
        }
    _write_cat_png(root_dir / "sprites/icon.png", size=48, color=color)
    manifest = {
        "version": 1,
        "pet_name": pet_name,
        "canvas_size": [256, 256],
        "default_scale": 0.72,
        "icon": "sprites/icon.png",
        "states": states,
    }
    manifest_path = root_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def _setup_two_cat_workspace(tmp_path: Path) -> tuple[PetManager, PetCenterWindow, TrayAndMenuController]:
    assets_dir = tmp_path / "assets"
    _make_pet_manifest(assets_dir, "小咪", color=(180, 145, 120, 255))
    _make_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰", color=(140, 145, 160, 255))
    paths = resolve_paths(project_root=tmp_path)
    config = UserConfig.load(paths.config_path)
    manager = PetManager(paths=paths, config=config)
    manager.load_all()
    manager.show_initial_pets()
    center = PetCenterWindow(pet_manager=manager)
    primary = manager.primary_window()
    assert primary is not None
    tray = TrayAndMenuController(
        primary,
        pet_manager=manager,
        open_manager_callback=center.open_management_tab,
        open_pipeline_callback=center.open_pipeline_tab,
    )
    return manager, center, tray


def _mouse_event(
    event_type: QEvent.Type,
    local_pos: QPoint,
    global_pos: QPoint,
    button: Qt.MouseButton,
    buttons: Qt.MouseButton,
) -> QMouseEvent:
    return QMouseEvent(
        event_type,
        QPointF(local_pos),
        QPointF(global_pos),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


class _FakeWin32Backend:
    """Deterministic fake Win32 cursor backend for Block 03/04 integration tests."""

    def __init__(self) -> None:
        self.clip_calls: list[tuple[int, int, int, int] | None] = []
        self.current_clip: tuple[int, int, int, int] = (0, 0, 1920, 1080)
        self.virtual_rect: tuple[int, int, int, int] = (0, 0, 1920, 1080)
        self.cursor_pos: tuple[int, int] = (500, 600)

    def clip_cursor(self, rect: tuple[int, int, int, int] | None) -> bool:
        self.clip_calls.append(rect)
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


# ---------------------------------------------------------------------------
# Block 05: Size Adjustment (0%–200%, step 1%, multi-entry sync, 0% semantics)
# ---------------------------------------------------------------------------


def test_block05_size_201_values_sync_zero_semantics_and_small_render_sizes(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, center, tray = _setup_two_cat_workspace(tmp_path)
    try:
        xiaomi = manager.windows["xiaomi"]
        xiaohui = manager.windows["xiaohui"]
        card_mi = center.management_page._cards["xiaomi"]

        # 1. Exhaustive 0..200 integer roundtrip through PetManager & UserConfig persistence
        for pct in range(0, 201):
            applied = manager.set_pet_scale_pct("xiaomi", pct)
            assert applied == pct
            assert xiaomi.scale_pct == pct
            assert manager.config.get_pet_scale_pct("xiaomi") == pct
        assert UserConfig.load(manager.paths.config_path).get_pet_scale_pct("xiaomi") == 200

        # 2. Spot-check key sizes and confirm small sizes (1%, 5%, 10%, 15%) visibly differ
        small_widths = []
        for pct in (1, 5, 10, 15):
            manager.set_pet_scale_pct("xiaomi", pct)
            w, h = xiaomi.render_size()
            assert w == max(1, round(256 * pct / 100.0))
            assert h == max(1, round(256 * pct / 100.0))
            small_widths.append(w)
        assert len(set(small_widths)) == 4  # Strictly distinct, not clamped at 32px!

        for pct in (0, 1, 72, 73, 99, 100, 101, 199, 200):
            manager.set_pet_scale_pct("xiaomi", pct)
            assert xiaomi.scale_pct == pct
            assert card_mi.size_slider.value() == pct
            assert card_mi.size_spin.value() == pct
            assert tray._size_panel.spin.value() == pct
            assert f"小咪（{pct}%）" == tray._per_pet_size_actions["xiaomi"].text()

        # 3. Typing 73% + stepUp() -> 74% + slider drag all route through same unified path
        card_mi.size_spin.setValue(73)
        assert xiaomi.scale_pct == 73
        card_mi.size_spin.stepUp()
        assert xiaomi.scale_pct == 74
        assert card_mi.size_slider.value() == 74
        assert tray._size_panel.slider.value() == 74

        # Per-cat independence: xiaohui remains at 72%
        assert xiaohui.scale_pct == 72

        # 4. 0% hides window while preserving visible=True preference; tray dialog can restore it
        assert manager.is_pet_visible("xiaomi") is True
        manager.set_pet_scale_pct("xiaomi", 0)
        assert xiaomi.isVisible() is False
        assert manager.is_pet_visible("xiaomi") is True
        assert manager.is_effectively_visible("xiaomi") is False
        assert "0%" in card_mi.status_badge.text()
        assert card_mi.toggle_btn.text() == "隐藏猫咪"
        assert "小咪（0%）" == tray._per_pet_size_actions["xiaomi"].text()

        # Restore from tray SizeAdjustDialog
        dlg = tray.open_size_adjust_dialog("xiaomi")
        assert "小咪" in dlg.windowTitle()
        assert dlg.panel.spin.value() == 0
        dlg.panel.spin.setValue(85)
        assert xiaomi.scale_pct == 85
        assert xiaomi.isVisible() is True
        assert card_mi.size_spin.value() == 85

        # 5. Manually hidden cat stays hidden when scaled from 0% to 80%
        manager.set_pet_visible("xiaohui", False)
        assert xiaohui.isVisible() is False
        manager.set_pet_scale_pct("xiaohui", 0)
        assert xiaohui.isVisible() is False
        manager.set_pet_scale_pct("xiaohui", 80)
        assert xiaohui.scale_pct == 80
        assert manager.is_pet_visible("xiaohui") is False
        assert xiaohui.isVisible() is False
    finally:
        tray.cleanup()
        center.close()
        manager.cleanup()


@pytest.mark.parametrize("scale_pct", [100, 200])
def test_block05_real_shipped_cat_drag_fall_land_at_100_and_200_pct(
    qapp: QApplication, tmp_path: Path, scale_pct: int
) -> None:
    from statistics import median
    from PIL import ImageQt

    manifest_path = Path(__file__).resolve().parents[1] / "assets" / "manifest.json"
    manifest = ManifestLoader.load(manifest_path)
    window = PetWindow(
        manifest=manifest,
        config_path=tmp_path / "config.json",
        state_path=tmp_path / "state.json",
    )
    try:
        window.set_scale_pct(scale_pct)
        window.show()
        window._set_position(120, 80)

        def measure(name: str) -> tuple[float, int]:
            window.set_state(name)
            img = ImageQt.fromqimage(window.grab()).convert("RGBA")
            alpha = img.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
            left, top, right, bottom = alpha.getbbox()
            assert 0 < left < right < img.width and 0 < top < bottom < img.height
            eff_scale = (scale_pct / 100.0) * manifest.states[name].display_scale * window.devicePixelRatioF()
            widths = []
            for offset in range(12, 23):
                y = min(img.height - 1, top + round(offset * eff_scale))
                row_box = alpha.crop((0, y, img.width, y + 1)).getbbox()
                if row_box is not None:
                    widths.append(row_box[2] - row_box[0])
            return median(widths), bottom - top

        stand_head, stand_h = measure("stand")
        drag_head, drag_h = measure("drag")
        assert abs(drag_head / stand_head - 1.0) < 0.12
        assert drag_h > 1.40 * stand_h

        window.start_fall()
        for _ in range(250):
            if window.current_state != "fall":
                break
            window.step_physics(0.02)
        assert window.current_state in ("stand", "sulk")
        assert window.y() == window._ground_y_for(window._current_screen_geometry())
    finally:
        window.close()


# ---------------------------------------------------------------------------
# Block 00: Single-cat Autonomous Behavior on Real PetWindow
# ---------------------------------------------------------------------------


def test_block00_autonomous_lifecycle_extend_continuity_and_pause_resume(
    qapp: QApplication, tmp_path: Path
) -> None:
    manifest_path = _make_pet_manifest(tmp_path / "assets", "小咪")
    manifest = ManifestLoader.load(manifest_path)

    clock_t = [100.0]
    scheduler = BehaviorScheduler(
        available_states=manifest.states.keys(),
        rng=random.Random(7),
        clock=lambda: clock_t[0],
    )
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(hunger=80, mood=80, affection=10),
        scheduler=scheduler,
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        assert window._behavior_timer.isActive()

        # 1. extend_current=True preserves _frame_index without resetting animation
        window.set_state("stand", autonomous_duration_sec=120.0)
        window._frame_index = 1
        decision = BehaviorDecision(next_state="stand", duration_sec=150.0, extend_current=True)
        window._apply_autonomous_decision(decision, clock_t[0] + 150.0)
        assert window.current_state == "stand"
        assert window._frame_index == 1  # Continuous!
        assert window.autonomous_expiry_at == pytest.approx(250.0)

        # 2. Walk target_x stops cleanly at target and transitions to stand/easter_sploot
        avail = window._current_screen_geometry()
        window._set_position(avail.left() + 200, window._ground_y_for(avail))
        walk_dec = BehaviorDecision(
            next_state="walk_right",
            duration_sec=12.0,
            target_x=float(avail.left() + 260),
            extend_current=False,
        )
        window._apply_autonomous_decision(walk_dec, clock_t[0] + 12.0)
        assert window.current_state == "walk_right"
        for _ in range(100):
            if window.current_state != "walk_right":
                break
            window.step_physics(0.05)
        assert window.current_state in ("stand", "easter_sploot")
        assert abs(window.x() - (avail.left() + 260)) <= 2

        # 3. Sleep/resume guard: 5-hour clock jump triggers at most ONE decision
        window.set_state("stand", autonomous_duration_sec=100.0)
        clock_t[0] += 5 * 3600.0
        first = window.check_autonomous_due(now=clock_t[0])
        assert first is not None
        second = window.check_autonomous_due(now=clock_t[0])
        assert second is None  # Already rescheduled far into the future!

        # 4. Pat interrupts autonomous timer; after animation ends it returns to stand & reschedules
        window.pet_state.affection = 10
        window.pat()
        low_hearts = window.hearts_count
        assert window.current_state == "patpat"
        assert not window._behavior_timer.isActive()
        for _ in range(3):
            window.advance_frame()
        assert window.current_state == "stand"
        assert window._behavior_timer.isActive()

        # Higher affection produces richer pat heart response
        window._hearts.clear()
        window.pet_state.affection = 90
        window.pat()
        assert window.hearts_count > low_hearts

        # 5. Hide pauses autonomous timer, show reschedules it
        window.set_state("stand", autonomous_duration_sec=100.0)
        assert window._behavior_timer.isActive()
        window.set_pet_visible(False)
        assert not window._behavior_timer.isActive()
        window.set_pet_visible(True)
        assert window._behavior_timer.isActive()
    finally:
        window.close()


# ---------------------------------------------------------------------------
# Block 01 & 02: Dual-Cat Follow Walk & Feed Spectate via PetManager
# ---------------------------------------------------------------------------


def test_block01_02_real_pet_manager_follow_walk_and_feed_spectate(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, center, tray = _setup_two_cat_workspace(tmp_path)
    try:
        xiaomi = manager.windows["xiaomi"]
        xiaohui = manager.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        ground_y = xiaomi._ground_y_for(avail)

        # Place xiaohui behind xiaomi on same ground band with plenty of room ahead
        xiaohui._set_position(avail.left() + 80, ground_y)
        xiaomi._set_position(avail.left() + 420, ground_y)
        xiaohui.set_state("stand")
        xiaomi.set_state("walk_right")

        # Tick social coordinator past 1.0s continuous leader walk
        manager.social.clear_cooldown()
        t = 10.0
        for _ in range(6):
            t += 0.25
            manager.social.tick(0.25, now=t)

        scene = manager.social.active_scene
        assert scene is not None
        assert scene.kind == "follow_walk"
        assert scene.primary_id == "xiaomi"
        assert scene.partner_id == "xiaohui"
        assert xiaohui.current_state == "walk_right"

        # Single physics update advances follower toward leader
        start_x = xiaohui.x()
        for _ in range(20):
            xiaohui.step_physics(0.05)
        assert xiaohui.x() > start_x

        # Dragging leader immediately cancels social scene & clears override
        xiaomi.drag_started.emit()
        assert manager.social.active_scene is None
        assert xiaohui.current_state == "stand"

        # Block 02: Feed spectate
        manager.social._cooldown_until = None
        xiaohui._set_position(avail.left() + 100, ground_y)
        xiaomi._set_position(avail.left() + 480, ground_y)
        xiaohui.set_state("stand")
        xiaomi.feed("fish")

        scene = manager.social.active_scene
        assert scene is not None
        assert scene.kind == "feed_spectate"
        assert scene.primary_id == "xiaomi"
        assert scene.partner_id == "xiaohui"

        # Repeated feeding on primary cat preserves spectate
        xiaomi.feed("treat")
        assert manager.social.active_scene is not None
        assert manager.social.active_scene.kind == "feed_spectate"

        # Scaling partner to 0% immediately aborts social scene
        manager.set_pet_scale_pct("xiaohui", 0)
        assert manager.social.active_scene is None
    finally:
        tray.cleanup()
        center.close()
        manager.cleanup()


# ---------------------------------------------------------------------------
# Block 03 & 04: Mouse Chase, Occlusion Paint, Hold & Safe Release
# ---------------------------------------------------------------------------


def test_block03_04_mouse_chase_catch_occlusion_hold_and_interrupts(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, center, tray = _setup_two_cat_workspace(tmp_path)
    try:
        xiaomi = manager.windows["xiaomi"]
        backend = _FakeWin32Backend()
        clock_t = [100.0]
        hold = WinCursorHold(backend=backend, enabled=True, allow_offscreen=True)
        xiaomi._cursor_hold = hold
        xiaomi.mouse_chase = MouseChaseController(
            xiaomi,
            cursor_hold=hold,
            clock=lambda: clock_t[0],
            on_finished=xiaomi._on_mouse_chase_finished,
            paw_anchor_frac=(0.74, 0.90),
        )

        # 1. DND refuses mouse chase with friendly prompt (no blocking dialog)
        manager.set_low_disturbance_mode(True)
        ok, err = manager.start_mouse_chase("xiaomi")
        assert ok is False
        assert err is not None and "低打扰模式" in err

        tray._toggle_mouse_chase()
        assert tray.last_notice_message is not None and "低打扰模式" in tray.last_notice_message
        assert xiaomi.is_in_mouse_game is False

        # 2. Turn DND off and run full chase -> catch -> 0.35s hold -> release with heart
        manager.set_low_disturbance_mode(False)
        avail = xiaomi._current_screen_geometry()
        ground_y = xiaomi._ground_y_for(avail)
        xiaomi._set_position(avail.left() + 200, ground_y)
        xiaomi._hearts.clear()

        ok, err = manager.start_mouse_chase("xiaomi")
        assert ok is True and err is None
        assert xiaomi.is_in_mouse_game is True

        # Place cursor ahead on ground level within reach
        target_cx = float(xiaomi.x() + xiaomi.width() * 0.74 + 40.0)
        target_cy = float(xiaomi.y() + xiaomi.height() * 0.90)
        backend.cursor_pos = (round(target_cx), round(target_cy))

        caught = False
        for _ in range(40):
            clock_t[0] += 0.05
            res = xiaomi.step_mouse_chase(
                0.05,
                (target_cx, target_cy),
                window_is_foreground=True,
                now=clock_t[0],
            )
            if res["phase"] == "holding":
                caught = True
                break
        assert caught is True
        assert xiaomi.mouse_chase.is_holding is True
        assert hold.is_holding is True
        assert xiaomi.mouse_chase.should_swallow_mouse_event() is True

        # Paint occlusion overlay on real offscreen widget without error
        rendered = xiaomi.grab()
        assert not rendered.isNull()

        # Swallowed clicks do NOT pat the cat
        pats_before = xiaomi.pet_state.total_pats
        xiaomi.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(40, 40),
                xiaomi.pos() + QPoint(40, 40),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        xiaomi.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(40, 40),
                xiaomi.pos() + QPoint(40, 40),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert xiaomi.pet_state.total_pats == pats_before

        # Advance 0.36s -> releases hold, spawns catch heart, ends round
        clock_t[0] += 0.36
        done_res = xiaomi.step_mouse_chase(
            0.05,
            (target_cx, target_cy),
            window_is_foreground=True,
            now=clock_t[0],
        )
        assert done_res["action"] == "caught_completed"
        assert xiaomi.is_in_mouse_game is False
        assert hold.is_holding is False
        assert backend.clip_calls[-1] is None
        assert xiaomi.hearts_count >= 1

        # 3. Interrupts: Esc, focus loss, hide, 0% scale, DND ON all release hold cleanly
        for interrupt_kind in ("esc", "focus_loss", "hide", "zero_scale", "dnd"):
            manager.set_low_disturbance_mode(False)
            manager.set_pet_scale_pct("xiaomi", 72)
            manager.set_pet_visible("xiaomi", True)
            ok, _ = manager.start_mouse_chase("xiaomi")
            assert ok is True
            paw_cx = float(xiaomi.x() + xiaomi.width() * 0.74)
            paw_cy = float(xiaomi.y() + xiaomi.height() * 0.90)
            backend.cursor_pos = (round(paw_cx), round(paw_cy))
            clock_t[0] += 0.05
            xiaomi.step_mouse_chase(0.05, (paw_cx, paw_cy), window_is_foreground=True, now=clock_t[0])
            assert hold.is_holding is True

            if interrupt_kind == "esc":
                ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
                xiaomi.keyPressEvent(ev)
            elif interrupt_kind == "focus_loss":
                xiaomi.changeEvent(QEvent(QEvent.Type.WindowDeactivate))
            elif interrupt_kind == "hide":
                manager.set_pet_visible("xiaomi", False)
            elif interrupt_kind == "zero_scale":
                manager.set_pet_scale_pct("xiaomi", 0)
            elif interrupt_kind == "dnd":
                manager.set_low_disturbance_mode(True)

            assert xiaomi.is_in_mouse_game is False, f"Failed to stop on {interrupt_kind}"
            assert hold.is_holding is False, f"Cursor hold leaked on {interrupt_kind}"
    finally:
        tray.cleanup()
        center.close()
        manager.cleanup()


# ---------------------------------------------------------------------------
# Block 06: Edge & Corner Hiding, Tight Mask, Peek, Recall, Multi-cat Corners
# ---------------------------------------------------------------------------


def test_block06_edge_hide_mask_peek_recall_corner_avoidance_and_resize(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, center, tray = _setup_two_cat_workspace(tmp_path)
    try:
        xiaomi = manager.windows["xiaomi"]
        xiaohui = manager.windows["xiaohui"]

        # 1. Edge hide sets anchor immediately, walks/slides into tight mask, pauses autonomous timer
        anchor = manager.hide_pet_at_edge("xiaomi", preferred_side="left")
        assert anchor == ANCHOR_LEFT_EDGE
        assert xiaomi.is_edge_hidden is True
        assert not xiaomi._behavior_timer.isActive()
        xiaomi.finish_hide_transition_immediately()
        assert not xiaomi.mask().isEmpty()
        masked_rect = xiaomi.mask().boundingRect()
        assert masked_rect.width() < xiaomi.width()

        # 2. Hover peeks out smoothly (larger exposed width), tuck pulls back smoothly
        x_hidden = xiaomi.x()
        xiaomi.enterEvent(QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10)))
        assert xiaomi.is_peeking is True
        for _ in range(15):
            xiaomi.step_physics(0.02)
        assert xiaomi.x() > x_hidden

        xiaomi.tuck_back_to_edge()
        assert xiaomi.is_peeking is False
        for _ in range(15):
            xiaomi.step_physics(0.02)
        assert xiaomi.x() == x_hidden

        # 3. Scale change while hidden preserves anchor & recomputes placement
        manager.set_pet_scale_pct("xiaomi", 120)
        assert xiaomi.hide_anchor == ANCHOR_LEFT_EDGE
        assert not xiaomi.mask().isEmpty()
        xiaomi.reposition_for_screen_change()
        assert xiaomi.hide_anchor == ANCHOR_LEFT_EDGE

        # 4. Left click recalls cat back onto desktop and clears mask
        recalled_events: list[str] = []
        xiaomi.user_interacted.connect(recalled_events.append)
        press_pos = xiaomi.pos() + QPoint(masked_rect.center().x(), masked_rect.center().y())
        xiaomi.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                masked_rect.center(),
                press_pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        xiaomi.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                masked_rect.center(),
                press_pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert xiaomi.hide_anchor is None
        assert xiaomi.mask().isEmpty()
        assert "recall" in recalled_events
        for _ in range(80):
            xiaomi.step_physics(0.02)
        assert xiaomi._behavior_timer.isActive()

        # 5. Multi-cat corner hide avoids crowding same corner
        c1 = manager.hide_pet_at_corner("xiaomi")
        c2 = manager.hide_pet_at_corner("xiaohui")
        assert c1 in CORNER_ANCHORS
        assert c2 in CORNER_ANCHORS
        assert c1 != c2

        # 6. Drag near screen right edge snaps to right_edge hide
        manager.recall_pet("xiaomi", announce=False)
        avail = xiaomi._current_screen_geometry()
        start_pt = xiaomi.pos() + QPoint(50, 50)
        xiaomi.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(50, 50),
                start_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        near_right = QPoint(avail.right() - 10, avail.top() + 200)
        xiaomi.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(50, 50),
                near_right,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        xiaomi.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(50, 50),
                near_right,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert xiaomi.hide_anchor == ANCHOR_RIGHT_EDGE
    finally:
        tray.cleanup()
        center.close()
        manager.cleanup()


# ---------------------------------------------------------------------------
# Block 07: Low-Disturbance Mode Full Lifecycle & Restart Persistence
# ---------------------------------------------------------------------------


def test_block07_low_disturbance_lifecycle_and_restart_respects_hidden_and_zero(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, center, tray = _setup_two_cat_workspace(tmp_path)
    try:
        xiaomi = manager.windows["xiaomi"]
        xiaohui = manager.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        ground_y = xiaomi._ground_y_for(avail)

        # Start a walk + hearts before toggling DND ON
        xiaomi._set_position(avail.left() + 300, ground_y)
        xiaohui._set_position(avail.left() + 600, ground_y)
        xiaomi.set_state("walk_right")
        xiaomi.spawn_hearts(count=3)
        assert xiaomi.hearts_count == 3

        # Toggle DND ON via PetManagementPage checkbox -> syncs tray & settles both cats distinctly
        center.management_page.low_disturbance_cb.setChecked(True)
        assert manager.config.low_disturbance_mode is True
        assert tray._low_disturbance_action.isChecked() is True
        assert xiaomi.hearts_count == 0
        assert xiaomi.hide_anchor is not None
        assert xiaohui.hide_anchor is not None
        assert xiaomi.hide_anchor != xiaohui.hide_anchor
        assert not xiaomi._behavior_timer.isActive()
        assert not xiaohui._behavior_timer.isActive()

        # Decorative hearts suppressed during DND; manual pat plays brief patpat then returns to rest
        xiaomi.pat()
        assert xiaomi.current_state == "patpat"
        assert xiaomi.hearts_count == 0
        for _ in range(3):
            xiaomi.advance_frame()
        assert xiaomi.hide_anchor is not None
        assert not xiaomi._behavior_timer.isActive()

        # Auto-peek disabled during DND
        if xiaomi.hide_anchor in EDGE_ANCHORS:
            xiaomi.enterEvent(QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10)))
            assert xiaomi.is_peeking is False

        # Dragging while DND turns ON lets drag finish, then settles on landing
        manager.set_low_disturbance_mode(False)
        xiaomi._set_position(avail.left() + 360, ground_y)
        start_pt = xiaomi.pos() + QPoint(50, 50)
        xiaomi.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(50, 50),
                start_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        lifted_pt = QPoint(start_pt.x(), max(avail.top() + 60, ground_y - 160))
        xiaomi.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(50, 50),
                lifted_pt,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        assert xiaomi.is_dragging is True
        manager.set_low_disturbance_mode(True)
        assert xiaomi.is_dragging is True
        assert xiaomi.hide_anchor is None  # Deferred until drop lands
        xiaomi.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(50, 50),
                lifted_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        for _ in range(250):
            if xiaomi.hide_anchor is not None:
                break
            xiaomi.step_physics(0.02)
        assert xiaomi.hide_anchor is not None

        # Toggle DND OFF via tray menu -> resumes autonomous behavior
        tray._low_disturbance_action.setChecked(False)
        assert manager.config.low_disturbance_mode is False
        assert center.management_page.low_disturbance_cb.isChecked() is False
        assert xiaomi.hide_anchor is None
        assert xiaomi._behavior_timer.isActive()

        # Prepare restart test: DND=True, xiaomi visible (72%), xiaohui at 0% (visible=True),
        # plus add a third cat manually hidden (visible=False, 72%)
        _make_pet_manifest(tmp_path / "assets" / "pets" / "tuanzi", "团子")
        manager.reload_pets(auto_show_new=True)
        manager.set_pet_visible("tuanzi", False)
        manager.set_pet_scale_pct("xiaohui", 0)
        manager.set_low_disturbance_mode(True)
        manager.save_all()
    finally:
        tray.cleanup()
        center.close()
        manager.cleanup()

    # Simulated app restart from persisted config.json
    paths = resolve_paths(project_root=tmp_path)
    reloaded_cfg = UserConfig.load(paths.config_path)
    assert reloaded_cfg.low_disturbance_mode is True
    assert reloaded_cfg.get_pet_scale_pct("xiaohui") == 0
    assert reloaded_cfg.is_pet_visible("xiaohui") is True
    assert reloaded_cfg.is_pet_visible("tuanzi") is False

    manager2 = PetManager(paths=paths, config=reloaded_cfg)
    try:
        manager2.load_all()
        manager2.show_initial_pets()

        mi2 = manager2.windows["xiaomi"]
        hui2 = manager2.windows["xiaohui"]
        tuan2 = manager2.windows["tuanzi"]

        assert mi2.isVisible() is True
        assert mi2.low_disturbance_mode is True
        assert mi2.hide_anchor is not None

        assert hui2.scale_pct == 0
        assert hui2.isVisible() is False
        assert manager2.is_pet_visible("xiaohui") is True

        assert tuan2.isVisible() is False
        assert manager2.is_pet_visible("tuanzi") is False
    finally:
        manager2.cleanup()


# ---------------------------------------------------------------------------
# Smooth Edge-Hide / Peek / Recall Animations + Dedicated Edge-Peek Sprites
# ---------------------------------------------------------------------------


def test_edge_peek_dedicated_states_easing_and_smooth_animations(
    qapp: QApplication, tmp_path: Path
) -> None:
    # 1. Verify STATE_FALLBACK_CHAINS & pure easing / tilt / dedicated placement math
    assert STATE_FALLBACK_CHAINS["edge_peek_right"] == ("edge_peek_right", "edge_peek_left", "stand", "sleep")
    assert STATE_FALLBACK_CHAINS["edge_peek_left"] == ("edge_peek_left", "edge_peek_right", "stand", "sleep")

    assert ease_out_cubic(0.0) == pytest.approx(0.0)
    assert ease_out_cubic(1.0) == pytest.approx(1.0)
    assert ease_out_cubic(0.5) > 0.5
    assert ease_in_out_cubic(0.0) == pytest.approx(0.0)
    assert ease_in_out_cubic(0.5) == pytest.approx(0.5)
    assert ease_in_out_cubic(1.0) == pytest.approx(1.0)

    assert peek_tilt_degrees(ANCHOR_LEFT_EDGE, 0.0) == pytest.approx(0.0)
    assert peek_tilt_degrees(ANCHOR_LEFT_EDGE, 1.0) == pytest.approx(4.5)
    assert peek_tilt_degrees(ANCHOR_RIGHT_EDGE, 0.0) == pytest.approx(0.0)
    assert peek_tilt_degrees(ANCHOR_RIGHT_EDGE, 1.0) == pytest.approx(-4.5)
    assert peek_tilt_degrees("bottom_left_corner", 1.0) == pytest.approx(0.0)

    avail_tuple = (0, 0, 1920, 1040)
    body = SilhouetteMetrics(0.20, 0.30, 0.80, 0.95, 0.25, (0.75, 0.90))
    left_ded_tuck = compute_edge_hide_placement(
        ANCHOR_LEFT_EDGE,
        avail_rect=avail_tuple,
        win_w=200,
        win_h=200,
        body_metrics=body,
        peek=False,
        use_dedicated_peek_sprite=True,
    )
    left_ded_peek = compute_edge_hide_placement(
        ANCHOR_LEFT_EDGE,
        avail_rect=avail_tuple,
        win_w=200,
        win_h=200,
        body_metrics=body,
        peek=True,
        use_dedicated_peek_sprite=True,
    )
    right_ded_tuck = compute_edge_hide_placement(
        ANCHOR_RIGHT_EDGE,
        avail_rect=avail_tuple,
        win_w=200,
        win_h=200,
        body_metrics=body,
        peek=False,
        use_dedicated_peek_sprite=True,
    )
    assert left_ded_tuck.recommended_state == "edge_peek_right"
    assert left_ded_tuck.exposed_ratio == pytest.approx(0.90, abs=0.03)
    assert left_ded_peek.exposed_ratio == pytest.approx(1.00, abs=0.03)
    assert left_ded_peek.window_x > left_ded_tuck.window_x
    assert right_ded_tuck.recommended_state == "edge_peek_left"

    # 2. Build a workspace where xiaomi HAS dedicated edge_peek sprites and xiaohui falls back to stand
    _make_pet_manifest(tmp_path / "assets", "小咪")
    _make_pet_manifest(tmp_path / "assets" / "pets" / "xiaohui", "小灰")
    mi_manifest_path = tmp_path / "assets" / "manifest.json"
    mi_data = json.loads(mi_manifest_path.read_text(encoding="utf-8"))
    for st_name in ("edge_peek_left", "edge_peek_right"):
        rel = f"sprites/{st_name}_00.png"
        _write_cat_png(tmp_path / "assets" / rel, color=(220, 170, 120, 255))
        mi_data["states"][st_name] = {
            "label": st_name,
            "fps": 3,
            "loop": True,
            "repeat": 1,
            "anchor_offset": [0, 0],
            "move_vx": 0,
            "display_scale": 1.0,
            "frames": [rel],
        }
    mi_manifest_path.write_text(json.dumps(mi_data, ensure_ascii=False, indent=2), encoding="utf-8")

    # Manifest without edge_peek falls back cleanly to stand via STATE_FALLBACK_CHAINS
    hui_manifest = ManifestLoader.load(tmp_path / "assets" / "pets" / "xiaohui" / "manifest.json")
    assert hui_manifest.resolve_state("edge_peek_right").name == "stand"
    assert hui_manifest.resolve_state("edge_peek_left").name == "stand"

    paths = resolve_paths(project_root=tmp_path)
    cfg = UserConfig(scale=0.72)
    manager = PetManager(paths=paths, config=cfg)
    try:
        manager.load_all()
        manager.show_initial_pets()
        xiaomi = manager.windows["xiaomi"]
        xiaohui = manager.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        ground_y = xiaomi._ground_y_for(avail)

        # 3. Walk-to-edge + slide-in from > 40px away using dedicated edge_peek_right
        xiaomi._set_position(avail.left() + 260, ground_y)
        xiaomi.hide_at_anchor(ANCHOR_LEFT_EDGE, persist=False, animate=True)
        assert xiaomi.is_edge_hidden is True
        assert xiaomi.hide_anchor == ANCHOR_LEFT_EDGE
        assert xiaomi.current_state == "walk_left"
        assert xiaomi._motion_timer.isActive()

        seen_sliding = False
        for _ in range(200):
            xiaomi.step_physics(0.02)
            if xiaomi._hide_approach_phase == "sliding":
                seen_sliding = True
            if not xiaomi._hide_approach_phase and xiaomi._hide_slide_anim is None:
                break
        assert seen_sliding is True
        assert xiaomi.current_state == "edge_peek_right"
        assert not xiaomi.mask().isEmpty()
        tucked_x = xiaomi.x()

        # 4. Eased peek-out with curious tilt (+4.5°) and smooth tuck-back (0°)
        xiaomi.peek_from_edge(auto_tuck_ms=0, animate=True)
        assert xiaomi.is_peeking is True
        assert xiaomi._motion_timer.isActive()
        # Mid-slide check (0.10s of 0.22s)
        for _ in range(5):
            xiaomi.step_physics(0.02)
        mid_x = xiaomi.x()
        mid_tilt = xiaomi.current_peek_tilt_degrees()
        assert mid_x > tucked_x
        assert 0.5 < mid_tilt < 4.5
        assert not xiaomi.mask().isEmpty()

        # Finish peek slide -> full tilt +4.5° & paintEvent runs cleanly
        for _ in range(10):
            xiaomi.step_physics(0.02)
        peeked_x = xiaomi.x()
        assert peeked_x > mid_x
        assert xiaomi.current_peek_tilt_degrees() == pytest.approx(4.5, abs=0.05)
        assert not xiaomi.grab().isNull()

        # Tuck back -> returns to tucked_x and 0° tilt
        xiaomi.tuck_back_to_edge(animate=True)
        for _ in range(15):
            xiaomi.step_physics(0.02)
        assert xiaomi.x() == tucked_x
        assert xiaomi.current_peek_tilt_degrees() == pytest.approx(0.0, abs=1e-3)

        # 5. Smooth recall slides out & walks inward (~60-90px) then settles in stand
        xiaomi.recall_from_hide(emit_interaction=False, animate=True)
        assert xiaomi.hide_anchor is None
        seen_recall_walk = False
        for _ in range(120):
            xiaomi.step_physics(0.02)
            if xiaomi.current_state == "walk_right":
                seen_recall_walk = True
            if not xiaomi._hide_approach_phase and xiaomi._hide_slide_anim is None:
                break
        assert seen_recall_walk is True
        assert xiaomi.current_state == "stand"
        assert xiaomi.x() >= avail.left() + 60
        assert xiaomi._behavior_timer.isActive()

        # 6. Near-edge drop skips walking and goes straight to slide; fallback cat uses "stand"
        xiaohui._set_position(avail.right() - xiaohui.width() - 10, ground_y)
        xiaohui.hide_at_anchor(ANCHOR_RIGHT_EDGE, persist=False, animate=True)
        assert xiaohui._hide_approach_phase == "sliding"
        assert xiaohui.current_state == "stand"
        for _ in range(15):
            xiaohui.step_physics(0.02)
        assert xiaohui._hide_approach_phase == ""

        # Instant animate=False snaps right away on right edge with edge_peek_left
        xiaomi._set_position(avail.left() + 300, ground_y)
        xiaomi.hide_at_anchor(ANCHOR_RIGHT_EDGE, persist=False, animate=False)
        assert xiaomi.current_state == "edge_peek_left"
        assert xiaomi._hide_approach_phase == ""
        xiaomi.peek_from_edge(auto_tuck_ms=0, animate=False)
        assert xiaomi.current_peek_tilt_degrees() == pytest.approx(-4.5, abs=0.05)
    finally:
        manager.cleanup()


def test_real_edge_peek_ears_intact_and_wall_flush_on_both_cats(qapp: QApplication) -> None:
    """Verify real XiaoMi & XiaoHui edge_peek sprites never lose ear pixels to setMask or screen edge."""
    from PyQt6.QtGui import QColor, QImage, QPainter, QRegion

    # 1. Center-pivoted fallback sprites must also expand mask upward when tilted
    fallback_body = SilhouetteMetrics(0.65, 80 / 256, 1.0, 1.0, 0.25, (0.8, 0.9))
    unrot_mask, _ = compute_visible_mask_local(
        win_x=1664,
        win_y=500,
        win_w=256,
        win_h=256,
        avail_rect=(0, 0, 1920, 1040),
        body_metrics=fallback_body,
        tilt_degrees=0.0,
    )
    rot_mask, _ = compute_visible_mask_local(
        win_x=1664,
        win_y=500,
        win_w=256,
        win_h=256,
        avail_rect=(0, 0, 1920, 1040),
        body_metrics=fallback_body,
        tilt_degrees=-4.5,
        pivot_local=(128.0, 128.0),
    )
    assert rot_mask[1] < unrot_mask[1] - 5  # rotated ear tip (~y=72) included in mask

    # 2. Dedicated pivot anchors at wall-side top (x=0 or x=W, y=body_top)
    assert peek_tilt_pivot_local(
        ANCHOR_LEFT_EDGE,
        draw_x=0.0,
        draw_y=0.0,
        draw_w=256.0,
        draw_h=256.0,
        body_metrics=SilhouetteMetrics(0.0, 80 / 256, 0.35, 1.0, 0.25, (0.2, 0.9)),
        use_dedicated_peek_sprite=True,
    ) == pytest.approx((0.0, 80.0))
    assert peek_tilt_pivot_local(
        ANCHOR_RIGHT_EDGE,
        draw_x=0.0,
        draw_y=0.0,
        draw_w=256.0,
        draw_h=256.0,
        body_metrics=fallback_body,
        use_dedicated_peek_sprite=True,
    ) == pytest.approx((256.0, 80.0))

    # 3. End-to-end real PetWindow render check on both XiaoMi and XiaoHui
    repo_root = Path(__file__).resolve().parents[1]
    paths = resolve_paths(project_root=repo_root)
    cfg = UserConfig(scale=1.0)
    manager = PetManager(paths=paths, config=cfg)
    try:
        manager.load_all()
        manager.show_initial_pets()
        for pet_id in ("xiaomi", "xiaohui"):
            win = manager.windows[pet_id]
            avail = win._current_screen_geometry()
            for anchor in (ANCHOR_LEFT_EDGE, ANCHOR_RIGHT_EDGE):
                tuck_placement = win.hide_at_anchor(anchor, persist=False, animate=False)
                assert tuck_placement.exposed_ratio >= 0.89

                peek_placement = win.peek_from_edge(auto_tuck_ms=0, animate=False)
                assert peek_placement is not None
                assert peek_placement.exposed_ratio >= 0.99
                if anchor == ANCHOR_LEFT_EDGE:
                    assert peek_placement.window_x > tuck_placement.window_x
                else:
                    assert peek_placement.window_x < tuck_placement.window_x

                for frame_idx in (0, 5):
                    win._frame_index = frame_idx
                    saved_mask = QRegion(win.mask())
                    win.clearMask()
                    raw_img = win.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                    win.setMask(saved_mask)

                    masked_img = QImage(
                        raw_img.width(), raw_img.height(), QImage.Format.Format_RGBA8888
                    )
                    masked_img.fill(QColor(0, 0, 0, 0))
                    p = QPainter(masked_img)
                    p.setClipRegion(saved_mask)
                    p.drawImage(0, 0, raw_img)
                    p.end()

                    # Check zero opaque pixels inside avail_rect are clipped by setMask (especially ear tips!)
                    clipped_pixels = 0
                    wall_opaque_rows = 0
                    w_px, h_px = raw_img.width(), raw_img.height()
                    wall_col = (
                        avail.left() - win.x()
                        if anchor == ANCHOR_LEFT_EDGE
                        else (avail.left() + avail.width() - 1) - win.x()
                    )
                    assert 0 <= wall_col < w_px, (
                        f"{pet_id} {anchor}: physical screen edge col {wall_col} outside window [0, {w_px})"
                    )
                    for y in range(h_px):
                        if masked_img.pixelColor(wall_col, y).alpha() >= 128:
                            wall_opaque_rows += 1
                        for x in range(w_px):
                            scr_x = win.x() + x
                            scr_y = win.y() + y
                            in_screen = (
                                avail.left() <= scr_x < avail.left() + avail.width()
                                and avail.top() <= scr_y < avail.top() + avail.height()
                            )
                            if not in_screen:
                                continue
                            if (
                                raw_img.pixelColor(x, y).alpha() >= 128
                                and masked_img.pixelColor(x, y).alpha() < 128
                            ):
                                clipped_pixels += 1

                    assert clipped_pixels == 0, (
                        f"{pet_id} {anchor} frame={frame_idx}: setMask clipped {clipped_pixels} opaque pixels"
                    )
                    assert wall_opaque_rows >= 30, (
                        f"{pet_id} {anchor} frame={frame_idx}: wall edge gap (only {wall_opaque_rows} flush rows)"
                    )

            # Interacting (feed / pat / easter / pose) while edge-hidden must clear edge hide & clip mask
            # so full-body animations never get sliced vertically inside the narrow edge_peek region.
            win.hide_at_anchor(ANCHOR_RIGHT_EDGE, persist=False, animate=False)
            assert win.is_edge_hidden
            win.feed("fish")
            assert not win.is_edge_hidden
            assert win.hide_anchor is None
            assert win.mask().isEmpty()
            assert win._current_state_name == "feed"

            win.hide_at_anchor(ANCHOR_LEFT_EDGE, persist=False, animate=False)
            assert win.is_edge_hidden
            win.pat()
            assert not win.is_edge_hidden
            assert win.hide_anchor is None
            assert win.mask().isEmpty()
            assert win._current_state_name == "patpat"

            win.hide_at_anchor(ANCHOR_RIGHT_EDGE, persist=False, animate=False)
            assert win.is_edge_hidden
            win.trigger_easter_egg("easter_belly")
            assert not win.is_edge_hidden
            assert win.hide_anchor is None
            assert win.mask().isEmpty()
            assert win._current_state_name == "easter_belly"
    finally:
        manager.cleanup()


def test_real_pet_manager_jealousy_pat_wiring_and_peek_play(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, center, tray = _setup_two_cat_workspace(tmp_path)
    try:
        xiaomi = manager.windows["xiaomi"]
        xiaohui = manager.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        ground_y = xiaomi._ground_y_for(avail)

        # 1. PetWindow.pat() -> patted signal -> PetManager -> SocialCoordinator.on_pet_patted -> jealousy!
        xiaomi._set_position(avail.left() + 200, ground_y)
        xiaohui._set_position(avail.left() + 620, ground_y)
        xiaohui.set_state("stand")

        xiaomi.pat()
        xiaomi.pat()
        assert manager.social.active_scene is None
        xiaomi.pat()
        assert manager.social.active_scene is not None
        assert manager.social.active_scene.kind == "jealousy"
        assert xiaohui.current_state == "sulk"

        # Patting the sulking cat immediately cheers it up!
        xiaohui.pat()
        assert manager.social.active_scene is None
        assert xiaohui.current_state == "patpat"

        # 2. Real PetWindow peek_play: hide xiaomi at left edge, xiaohui walks over, peeks, recalls!
        manager.social._cooldown_until = None
        xiaohui.set_state("stand")
        xiaohui._set_position(avail.left() + 420, ground_y)
        xiaomi.hide_at_anchor(ANCHOR_LEFT_EDGE, persist=False, animate=False)
        assert xiaomi.is_edge_hidden is True

        t = 100.0
        manager.social.tick(0.25, now=t)
        assert manager.social.active_scene is not None
        assert manager.social.active_scene.kind == "peek_play"

        for _ in range(80):
            for _sub in range(5):
                xiaohui.step_physics(0.05)
                xiaomi.step_physics(0.05)
            t += 0.25
            manager.social.tick(0.25, now=t)
            if manager.social.active_scene is not None and manager.social.active_scene.phase == "peeking":
                break
        assert manager.social.active_scene is not None
        assert manager.social.active_scene.phase == "peeking"
        assert xiaomi.is_peeking is True

        for _ in range(12):
            for _sub in range(5):
                xiaohui.step_physics(0.05)
                xiaomi.step_physics(0.05)
            t += 0.25
            manager.social.tick(0.25, now=t)
        assert manager.social.active_scene is None
        assert xiaomi.is_edge_hidden is False
    finally:
        tray.cleanup()
        center.close()
        manager.cleanup()
