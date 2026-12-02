"""Deterministic offscreen tests for 5 vector particles and multi-cat SocialCoordinator."""

from __future__ import annotations

import json
import os
import random
import shutil
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QImage, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from app.config import UserConfig, resolve_paths
from app.pet_manager import PetManager
from app.pet_window import SUPPORTED_PARTICLE_KINDS, PetWindow
from app.social import (
    FOLLOW_WALK_MAX_GAP_PX,
    FOLLOW_WALK_MIN_GAP_PX,
    SocialCoordinator,
)
from app.tray_and_tools import TrayAndMenuController
from tests.test_motion_and_edge import _build_v2_multi_hub_manifest


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_png(
    path: Path, size: int = 48, color: tuple[int, int, int, int] = (175, 165, 195, 255)
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(QColor(*color))
    assert img.save(str(path), "PNG")


def _make_full_pet_manifest(root_dir: Path, pet_name: str) -> Path:
    root_dir.mkdir(parents=True, exist_ok=True)
    states = {}
    for st, label, loop in (
        ("stand", "发呆", True),
        ("walk_left", "向左散步", True),
        ("walk_right", "向右散步", True),
        ("patpat", "摸头享受", False),
        ("sleep", "打盹", True),
        ("drag", "拎起", True),
        ("fall", "下落", True),
        ("feed", "干饭", False),
        ("sulk", "生闷气", False),
        ("easter_pillow", "枕小枕头", True),
        ("easter_belly", "翻肚皮", True),
        ("easter_sploot", "大字趴", True),
    ):
        rel = f"sprites/{st}/{st}_0.png"
        _write_png(root_dir / rel)
        states[st] = {
            "label": label,
            "frames": [rel],
            "fps": 6.0,
            "loop": loop,
            "repeat": 2 if not loop else 1,
            "anchor_offset": [0, 0],
            "move_vx": -45.0 if st == "walk_left" else (45.0 if st == "walk_right" else 0.0),
        }
    _write_png(root_dir / "sprites/icon.png", size=48)
    manifest = {
        "version": 1,
        "pet_name": pet_name,
        "canvas_size": [200, 200],
        "default_scale": 0.72,
        "icon": "sprites/icon.png",
        "states": states,
    }
    manifest_path = root_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def _setup_two_cat_manager(
    tmp_path: Path,
    *,
    rng_seed: int = 42,
    cooldown_range: tuple[float, float] = (45.0, 90.0),
    group_nap_probability: float = 0.45,
) -> tuple[PetManager, SocialCoordinator, PetWindow, PetWindow]:
    assets_dir = tmp_path / "assets"
    _make_full_pet_manifest(assets_dir, "小咪")
    _make_full_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰")

    paths = resolve_paths(project_root=tmp_path)
    # Keep manager's built-in coordinator disabled so standalone `coord` can be driven
    # with deterministic fake `now` timestamps without real-time signal interference.
    manager_config = UserConfig(scale=0.72, social_interactions_enabled=False)
    manager = PetManager(paths=paths, config=manager_config)
    manager.load_all()
    manager.show_initial_pets()

    coord_config = UserConfig(scale=0.72, social_interactions_enabled=True)
    coord = SocialCoordinator(
        manager,
        config=coord_config,
        rng=random.Random(rng_seed),
        cooldown_range=cooldown_range,
        group_nap_probability=group_nap_probability,
    )
    win_a = manager.windows["xiaomi"]
    win_b = manager.windows["xiaohui"]
    # Place on the same ground y with neutral starting gap (300px)
    avail = win_a._current_screen_geometry()
    ground_y = win_a._ground_y_for(avail)
    win_a._set_position(avail.left() + 180, ground_y)
    win_b._set_position(avail.left() + 480, ground_y)
    win_a.set_state("stand", interrupt=True)
    win_b.set_state("stand", interrupt=True)
    return manager, coord, win_a, win_b


def _mouse_event(
    event_type: QEvent.Type,
    local: QPoint,
    global_pt: QPoint,
    button: Qt.MouseButton,
    buttons: Qt.MouseButton,
) -> QMouseEvent:
    return QMouseEvent(
        event_type,
        QPointF(local),
        QPointF(global_pt),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


class QtClock:
    """Deliver the production QTimer signals at their deadlines without wall-clock sleeps."""

    def __init__(self, monkeypatch):
        self.ms = 0
        self.deadlines = {}
        clock = self

        class Timer(QTimer):
            def start(self, interval=None):
                if interval is not None:
                    self.setInterval(interval)
                clock.deadlines[self] = clock.ms + self.interval()

            def stop(self):
                clock.deadlines.pop(self, None)

            def isActive(self):
                return self in clock.deadlines

            def remainingTime(self):
                return clock.deadlines[self] - clock.ms if self.isActive() else -1

        from app import pet_window, social

        for module in (pet_window, social):
            monkeypatch.setattr(module, "QTimer", Timer)
            monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: self.ms / 1000))

    def advance(self, milliseconds):
        end = self.ms + milliseconds
        while self.deadlines:
            timer = min(self.deadlines, key=self.deadlines.get)
            due = self.deadlines[timer]
            if due > end:
                break
            self.ms = due
            if timer.isSingleShot():
                timer.stop()
            else:
                timer.start()
            timer.timeout.emit()
        self.ms = end


@pytest.fixture
def v2_desktop(qapp, tmp_path, monkeypatch, request):
    clock = QtClock(monkeypatch)
    _build_v2_multi_hub_manifest(tmp_path)
    paths = resolve_paths(project_root=tmp_path)
    shutil.copytree(tmp_path / "v2_assets", paths.assets_dir)
    shutil.copytree(tmp_path / "v2_assets", paths.assets_dir / "pets" / "xiaohui")
    manager = PetManager(paths, UserConfig(social_interactions_enabled=getattr(request, "param", True)))
    manager.load_all()
    manager.show_initial_pets()
    a, b = manager.windows["xiaomi"], manager.windows["xiaohui"]
    ground = a._ground_y_for(a._current_screen_geometry())
    a._set_position(130, ground)
    b._set_position(500, ground)
    # Provide the tray endpoint on Qt's offscreen platform. The controller installs its real menu.
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    tray = TrayAndMenuController(a, pet_manager=manager)
    try:
        yield clock, manager, tray, a, b
    finally:
        tray.cleanup()
        manager.cleanup()


def _context_menu(window, tray):
    QTest.mouseClick(window, Qt.MouseButton.RightButton)
    assert tray.menu.isVisible() and tray._target_window() is window
    tray.menu.hide()
    return tray.menu


def _menu_action(menu, *labels):
    for label in labels:
        action = next(action for action in menu.actions() if action.text() == label)
        menu = action.menu()
    return action


def _drag_to(window, target):
    local = window.rect().center()
    QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=local)
    QApplication.sendEvent(window, _mouse_event(
        QEvent.Type.MouseMove, local, target, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton
    ))
    assert window.is_dragging
    QApplication.sendEvent(window, _mouse_event(
        QEvent.Type.MouseButtonRelease, local, target, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    ))


def _record_edges(window):
    edges = []

    def observe():
        step = window.active_transition_step
        if step and (not edges or edges[-1] != (step.from_state, step.to_state)):
            assert step.spec.clip.is_file() and not window.grab().isNull()
            edges.append((step.from_state, step.to_state))

    window._anim_timer.timeout.connect(observe)
    return edges


def test_v2_encounter_turns_in_place_before_synchronized_pats(v2_desktop):
    clock, manager, tray, a, b = v2_desktop
    b._set_position(a.x() + 145, a.y())
    positions = (a.pos(), b.pos())
    edges = _record_edges(b)
    _menu_action(_context_menu(b, tray), "切换姿势", "散步").trigger()
    clock.advance(200)
    scene = manager.social_coordinator.active_scene
    assert scene.kind == "nuzzle" and scene.settling
    assert "heart" not in a.active_particle_kinds
    clock.advance(550)
    assert ("walk_right", "walk_left") in edges
    assert (a.pos(), b.pos()) == positions
    assert a.current_state == b.current_state == "patpat"
    assert "heart" in a.active_particle_kinds and "heart" in b.active_particle_kinds
    assert a.micro_look_state[0] > 0 > b.micro_look_state[0]
    clock.advance(3100)
    assert a.current_state == b.current_state == "stand"
    assert manager.social_coordinator.active_scene is None
    assert manager.social_coordinator.is_in_cooldown()


@pytest.mark.parametrize(("seed", "final_pose", "symbol"), [(1, "stand", "question"), (2, "feed", "note")])
def test_v2_repeated_feeds_do_not_restart_companion_approach(v2_desktop, seed, final_pose, symbol):
    clock, manager, tray, a, b = v2_desktop
    manager.social_coordinator._rng.seed(seed)
    feed = _menu_action(_context_menu(a, tray), "喂食", "喂小鱼干")
    feed.trigger()
    scene = manager.social_coordinator.active_scene
    assert scene.kind == "meal_crowd"
    assert b.pending_target_state == "walk_left"
    clock.advance(650)
    assert a.current_state == "feed" and b.current_state == "walk_left"
    assert a.x() + 125 < b.x() < 500
    feed.trigger()
    assert manager.social_coordinator.active_scene is scene
    for _ in range(16):
        clock.advance(125)
        if symbol in b.active_particle_kinds:
            break
    assert b.current_state == final_pose and symbol in b.active_particle_kinds
    assert abs((b.x() - a.x()) - 125) <= 1


def test_v2_group_nap_walks_then_lies_down_and_sleeps_for_minutes(v2_desktop):
    clock, manager, tray, a, b = v2_desktop
    manager.social_coordinator._rng.seed(1)
    edges = _record_edges(b)
    _menu_action(_context_menu(a, tray), "切换姿势", "睡觉").trigger()
    clock.advance(650)
    assert manager.social_coordinator.active_scene.kind == "group_nap"
    assert b.current_state == "walk_left"
    assert b.x() > a.x() + 115
    clock.advance(2350)
    assert edges[-2:] == [("walk_left", "easter_sploot"), ("easter_sploot", "sleep")]
    assert b.current_state == a.current_state == "sleep"
    assert abs(b.x() - a.x() - 115) <= 1
    assert "zzz" in b.active_particle_kinds
    clock.advance(175_000)
    assert b.current_state == a.current_state == "sleep"
    assert manager.social_coordinator.active_scene is None
    assert b._behavior_timer.isActive()


def test_v2_follow_then_drag_release_plays_one_landing_and_stops_follower(v2_desktop):
    clock, manager, tray, a, b = v2_desktop
    a._set_position(320, a.y())
    b._set_position(75, b.y())
    edges = _record_edges(a)
    landed = []
    a.state_changed.connect(landed.append)
    _menu_action(_context_menu(a, tray), "切换姿势", "散步").trigger()
    clock.advance(1500)
    assert manager.social_coordinator.active_scene.kind == "follow_walk"
    assert a.current_state == b.current_state == "walk_right"
    assert 134 <= a.x() - b.x() <= 161
    _drag_to(a, a.pos() + QPoint(a.width() // 2, 0))
    assert a.current_state == "fall"
    assert manager.social_coordinator.active_scene is None
    clock.advance(1500)
    assert ("fall", "stand") in edges
    assert landed.count("stand") == 1
    assert b.current_state == a.current_state == "stand"
    assert b.look_target is None


def test_v2_jealousy_and_repeat_inputs_keep_latest_user_action(v2_desktop):
    clock, manager, tray, a, b = v2_desktop
    for _ in range(3):
        QTest.mouseClick(a, Qt.MouseButton.LeftButton)
        clock.advance(200)
    assert manager.social_coordinator.active_scene.kind == "jealousy"
    assert b.current_state == "sulk" and "anger" in b.active_particle_kinds
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    assert manager.social_coordinator.active_scene is None and b.current_state == "patpat"
    feed = _menu_action(_context_menu(b, tray), "喂食", "喂猫条")
    feed.trigger()
    clock.advance(1300)
    assert b.current_state == "feed"
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    clock.advance(1400)
    assert b.current_state == "patpat"
    _drag_to(b, b.pos() + QPoint(b.width() // 2, -20))
    assert b.current_state == "fall"
    clock.advance(1600)
    assert b.current_state == "stand"


@pytest.mark.parametrize("v2_desktop", [False], indirect=True)
def test_disabled_startup_tray_enable_and_edge_dwell_across_peeks(v2_desktop):
    clock, manager, tray, a, b = v2_desktop
    context = _context_menu(b, tray)
    tray_menu = tray.tray_icon.contextMenu()
    assert tray_menu is context
    edge = _menu_action(context, "显示与窗口", "贴边躲藏（工作免打扰）")
    edge.trigger()
    assert not a.is_edge_hidden and b.is_edge_hidden and edge.isChecked()
    duration = b._behavior_timer.remainingTime()
    assert 120_000 <= duration <= 360_000
    peek_at = b._edge_peek_timer.remainingTime()
    assert 25_000 <= peek_at <= 55_000
    clock.advance(peek_at)
    assert b.current_state == "edge_peek_right"
    clock.advance(3000)
    assert b.current_state == "edge_hide_right"
    assert b._behavior_timer.remainingTime() == duration - clock.ms
    clock.advance(duration - clock.ms - 1)
    assert b.is_edge_hidden
    clock.advance(1)
    assert b.current_state == "stand" and not edge.isChecked()
    _menu_action(_context_menu(a, tray), "切换姿势", "发呆").trigger()
    clock.advance(1000)
    _menu_action(tray_menu, "显示与窗口", "多猫社交互动").trigger()
    assert UserConfig.load(manager.paths.config_path).social_interactions_enabled
    b._set_position(a.x() + 145, a.y())
    clock.advance(250)
    assert manager.social_coordinator.active_scene.kind == "nuzzle"


@pytest.mark.parametrize("v2_desktop", [False], indirect=True)
@pytest.mark.parametrize(("seed", "expected"), [(4, "edge_hide_right"), (1, "walk_left")])
def test_v2_walk_boundary_hides_or_plays_the_turn(v2_desktop, seed, expected):
    clock, _, tray, a, _ = v2_desktop
    bounds = a._current_screen_geometry()
    right = bounds.right() + 1 - a.width()
    a._set_position(right - 1, a.y())
    a.scheduler.rng.seed(seed)
    edges = _record_edges(a)
    _menu_action(_context_menu(a, tray), "切换姿势", "散步").trigger()
    clock.advance(850)
    assert a.current_state == expected
    if expected == "walk_left":
        assert ("walk_right", "walk_left") in edges and a.x() < right
    else:
        assert 0.48 <= (a.x() - right) / a.width() <= 0.56
        QTest.mouseMove(a, QPoint(8, a.height() // 2))
        assert a.current_state == "edge_peek_right" and "question" in a.active_particle_kinds
        QTest.mouseClick(a, Qt.MouseButton.LeftButton)
        assert a.current_state == "stand" and "heart" in a.active_particle_kinds
    _drag_to(a, QPoint(bounds.left() + a.width() // 2 + 12, a.y() + 30))
    assert a.current_state == "edge_hide_left"
    assert 0.48 <= (bounds.left() - a.x()) / a.width() <= 0.56


@pytest.mark.parametrize("v2_desktop", [False], indirect=True)
def test_autonomous_minute_dwell_walks_to_corner_then_holds_pillow(v2_desktop, monkeypatch):
    clock, _, _, a, _ = v2_desktop
    left = a._current_screen_geometry().left()
    a._set_position(left + 95, a.y())
    monkeypatch.setattr(a.scheduler.rng, "choices", lambda *args, **kwargs: ["easter_pillow"])
    duration = a._behavior_timer.remainingTime()
    assert 90_000 <= duration <= 210_000
    clock.advance(duration - 1)
    assert a.current_state == "stand" and not a.is_transitioning
    clock.advance(800)
    assert a.current_state == "walk_left" and left < a.x() < left + 95
    clock.advance(4000)
    assert a.current_state == "easter_pillow" and a.x() == left
    remaining = a._behavior_timer.remainingTime()
    assert 115_000 <= remaining <= 300_000
    clock.advance(remaining - 1)
    assert a.current_state == "easter_pillow" and not a.is_transitioning
    clock.advance(500)
    assert a.current_state == "stand"


def test_patting_approaching_companion_cancels_pending_sleep(v2_desktop):
    clock, manager, tray, a, b = v2_desktop
    manager.social_coordinator._rng.seed(1)
    _menu_action(_context_menu(a, tray), "切换姿势", "睡觉").trigger()
    clock.advance(650)
    assert manager.social_coordinator.active_scene.kind == "group_nap"
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    place = b.pos()
    assert b.current_state == "patpat" and manager.social_coordinator.active_scene is None
    clock.advance(5000)
    assert b.pos() == place and b.current_state == "stand"
    assert b.look_target is None and not b.is_sliding


def test_v2_high_drop_plays_landing_before_sulk_even_after_fast_release(v2_desktop):
    clock, manager, _, a, b = v2_desktop
    b._set_position(a.x() + 140, a.y())
    clock.advance(250)
    assert manager.social_coordinator.active_scene.kind == "nuzzle"
    edges = _record_edges(a)
    _drag_to(a, a.pos() + QPoint(a.width() // 2, -285))
    a.scheduler.rng.seed(1)  # first landing roll is below 30%
    assert a.current_state == "fall" and manager.social_coordinator.active_scene is None
    clock.advance(1350)
    assert edges == [("fall", "stand")]
    assert a.current_state == "sulk"
    clock.advance(2000)
    assert a.current_state == "stand" and not a.is_transitioning


# ---------------------------------------------------------------------------
# 1. Five Vector Symbol Particles Lifecycle & Offscreen Rendering
# ---------------------------------------------------------------------------


def test_five_vector_particles_lifecycle_and_rendering(
    qapp: QApplication, tmp_path: Path
) -> None:
    assert SUPPORTED_PARTICLE_KINDS == ("heart", "zzz", "note", "question", "anger")
    manager, _coord, win_a, _win_b = _setup_two_cat_manager(tmp_path)
    try:
        for kind in SUPPORTED_PARTICLE_KINDS:
            win_a.spawn_symbol_particle(kind, count=2)
            assert kind in win_a.active_particle_kinds
            rendered = win_a.grab()
            assert not rendered.isNull()
            assert rendered.width() == win_a.width()
            assert rendered.height() == win_a.height()

            # Advance until expired & recycled
            for _ in range(12):
                win_a.step_physics(0.25)
            assert win_a.hearts_count == 0
            assert win_a.active_particle_kinds == []

        # Unknown kind falls back safely to "heart"
        win_a.spawn_symbol_particle("unknown_emoji", count=1)
        assert win_a.active_particle_kinds == ["heart"]
        assert not win_a.grab().isNull()

        # Sleep periodic zzz helper spawns a zzz particle when sleeping
        win_a.set_state("sleep", interrupt=True)
        win_a._on_sleep_zzz_tick()
        assert "zzz" in win_a.active_particle_kinds
        assert not win_a.grab().isNull()
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 2. Scene 1: Nuzzle (110-185px mutual gaze + patpat + heart)
# ---------------------------------------------------------------------------


def test_scene_nuzzle_trigger_mutual_gaze_and_completion(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, coord, win_a, win_b = _setup_two_cat_manager(tmp_path, rng_seed=7)
    try:
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)

        # Too far apart (300px > 185px) -> no nuzzle
        win_a._set_position(avail.left() + 180, ground_y)
        win_b._set_position(avail.left() + 480, ground_y)
        assert coord.tick(0.25, now=100.0) is None

        # Place within 110-185px (center distance == 145px) -> triggers nuzzle
        win_b._set_position(avail.left() + 325, ground_y)
        scene = coord.tick(0.25, now=101.0)
        assert scene is not None
        assert scene.kind == "nuzzle"
        assert set(scene.participants) == {"xiaomi", "xiaohui"}

        assert win_a.current_state == "patpat"
        assert win_b.current_state == "patpat"
        # During the actual greeting, both rendered poses turn toward the other cat.
        assert win_a.step_micro_look(0.25)[0] > 0
        assert win_b.step_micro_look(0.25)[0] < 0
        assert "heart" in win_a.active_particle_kinds
        assert "heart" in win_b.active_particle_kinds
        assert win_a.look_target is not None
        assert win_b.look_target is not None
        assert win_a.look_target.x() == pytest.approx(win_b.center_global_pos().x())
        assert win_b.look_target.x() == pytest.approx(win_a.center_global_pos().x())

        # Advance past scene end -> clears overrides and enters cooldown
        assert coord.tick(0.25, now=scene.ends_at + 0.1) is None
        assert coord.active_scene is None
        assert win_a.look_target is None
        assert win_b.look_target is None
        assert coord.is_in_cooldown(now=scene.ends_at + 0.2) is True
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 3. Scene 2: Meal Crowd (watch: stand + ? OR share: feed + note)
# ---------------------------------------------------------------------------


def test_scene_meal_crowd_watch_and_share_variants(
    qapp: QApplication, tmp_path: Path
) -> None:
    seen_variants: set[str] = set()
    for seed in range(1, 20):
        sub_dir = tmp_path / f"seed_{seed}"
        manager, coord, win_a, win_b = _setup_two_cat_manager(sub_dir, rng_seed=seed)
        try:
            avail = win_a._current_screen_geometry()
            ground_y = win_a._ground_y_for(avail)
            win_a._set_position(avail.left() + 200, ground_y)
            win_b._set_position(avail.left() + 520, ground_y)

            triggered = coord.on_pet_fed("xiaomi", "fish", now=10.0)
            assert triggered is True
            scene = coord.active_scene
            assert scene is not None
            assert scene.kind == "meal_crowd"
            assert scene.variant in ("watch", "share")
            seen_variants.add(scene.variant)

            assert win_b.look_target is not None
            assert win_b.look_target.x() == pytest.approx(win_a.center_global_pos().x())

            assert win_b.current_state == "walk_left"
            for step in range(40):
                win_b.step_physics(0.05)
                if step % 5 == 4:
                    coord.tick(0.25, now=10 + (step + 1) * 0.05)
            if scene.variant == "watch":
                assert win_b.current_state == "stand"
                assert "question" in win_b.active_particle_kinds
            else:
                assert win_b.current_state == "feed"
                assert "note" in win_b.active_particle_kinds

            # Step slide to completion and verify partner stops ~125px beside feeder
            gap = abs(win_b.center_global_pos().x() - win_a.center_global_pos().x())
            assert 115.0 <= gap <= 135.0
        finally:
            manager.cleanup()
        if seen_variants == {"watch", "share"}:
            break

    assert seen_variants == {"watch", "share"}


# ---------------------------------------------------------------------------
# 4. Scene 3: Group Nap (sleep -> partner slides ~115px + sleep + zzz)
# ---------------------------------------------------------------------------


def test_scene_group_nap_trigger_and_zzz_particles(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, coord, win_a, win_b = _setup_two_cat_manager(
        tmp_path, rng_seed=3, group_nap_probability=1.0
    )
    try:
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)
        win_a._set_position(avail.left() + 220, ground_y)
        win_b._set_position(avail.left() + 520, ground_y)

        win_a.set_state("sleep", interrupt=True)
        triggered = coord.on_pet_state_changed("xiaomi", "sleep", now=50.0)
        assert triggered is True
        assert coord.active_scene is not None
        assert coord.active_scene.kind == "group_nap"
        assert win_b.current_state == "walk_left"
        assert "zzz" in win_a.active_particle_kinds

        for step in range(40):
            win_b.step_physics(0.05)
            if step % 5 == 4:
                coord.tick(0.25, now=50 + (step + 1) * 0.05)
        assert win_b.current_state == "sleep"
        assert "zzz" in win_b.active_particle_kinds
        gap = abs(win_b.center_global_pos().x() - win_a.center_global_pos().x())
        assert 105.0 <= gap <= 125.0
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 5. Scene 4: Follow Walk (same direction, 135-160px gap, 6-12s duration)
# ---------------------------------------------------------------------------


def test_scene_follow_walk_direction_gap_and_natural_end(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, coord, win_a, win_b = _setup_two_cat_manager(tmp_path, rng_seed=11)
    try:
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)
        win_a._set_position(avail.left() + 340, ground_y)
        win_b._set_position(avail.left() + 100, ground_y)
        win_a.set_state("walk_right", autonomous_duration_sec=20.0, interrupt=True)

        scene = coord.tick(0.25, now=200.0)
        assert scene is not None
        assert scene.kind == "follow_walk"
        assert scene.direction == "walk_right"
        duration = scene.ends_at - scene.started_at
        assert 6.0 <= duration <= 12.0
        assert win_b.current_state == "walk_right"

        # Simulate leader & follower walking + coordinator ticks
        t = 200.25
        for _ in range(12):
            win_a.step_physics(0.25)
            win_b.step_physics(0.25)
            coord.tick(0.25, now=t)
            t += 0.25

        gap = abs(win_a.center_global_pos().x() - win_b.center_global_pos().x())
        assert FOLLOW_WALK_MIN_GAP_PX - 3.0 <= gap <= FOLLOW_WALK_MAX_GAP_PX + 3.0
        assert win_b.current_state == "walk_right"

        # Advance past scene end -> naturally ends and returns follower to stand
        assert coord.tick(0.25, now=scene.ends_at + 0.1) is None
        assert coord.active_scene is None
        assert win_b.current_state == "stand"
        assert win_b.look_target is None
        assert coord.is_in_cooldown(now=scene.ends_at + 0.2) is True
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 6. Scene 5: Jealousy (3 pats within 8s -> sulk + anger; pat jealous cat cheers up)
# ---------------------------------------------------------------------------


def test_scene_jealousy_trigger_window_and_instant_cheer_up(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, coord, win_a, win_b = _setup_two_cat_manager(tmp_path, rng_seed=5)
    try:
        # Pats spread >8s apart (9s intervals) do NOT trigger jealousy
        assert coord.on_pet_patted("xiaomi", now=10.0) is False
        assert coord.on_pet_patted("xiaomi", now=19.0) is False
        assert coord.on_pet_patted("xiaomi", now=28.0) is False
        assert coord.active_scene is None

        # 3 pats within 8s (28.0, 30.0, 32.0) -> triggers jealousy on xiaohui
        assert coord.on_pet_patted("xiaomi", now=30.0) is False
        assert coord.on_pet_patted("xiaomi", now=32.0) is True

        scene = coord.active_scene
        assert scene is not None
        assert scene.kind == "jealousy"
        assert scene.primary_id == "xiaomi"
        assert scene.partner_id == "xiaohui"
        assert win_b.current_state == "sulk"
        assert "anger" in win_b.active_particle_kinds
        assert win_b.look_target is not None
        assert win_b.look_target.x() == pytest.approx(win_a.center_global_pos().x())

        # Patting the jealous cat immediately cheers it up!
        assert coord.on_pet_patted("xiaohui", now=32.8) is True
        assert coord.active_scene is None
        assert win_b.look_target is None
        assert win_b.current_state == "patpat"
        assert "heart" in win_b.active_particle_kinds
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 7. Global Cooldown & Single-Scene Re-entry Protection
# ---------------------------------------------------------------------------


def test_global_cooldown_prevents_reentry_until_expiry(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, coord, win_a, win_b = _setup_two_cat_manager(
        tmp_path, rng_seed=19, cooldown_range=(50.0, 60.0)
    )
    try:
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)
        win_a._set_position(avail.left() + 200, ground_y)
        win_b._set_position(avail.left() + 340, ground_y)

        # Trigger nuzzle at t=10
        scene = coord.tick(0.25, now=10.0)
        assert scene is not None and scene.kind == "nuzzle"

        # Active scene blocks another trigger (meal_crowd)
        assert coord.on_pet_fed("xiaomi", "fish", now=11.0) is False
        assert coord.active_scene is scene

        # Complete scene at t=15 -> enters cooldown [50, 60]s
        assert coord.tick(0.25, now=15.0) is None
        assert coord.is_in_cooldown(now=15.1) is True
        assert coord.is_in_cooldown(now=60.0) is True

        # Reset both to stand; during cooldown neither tick() nor events may trigger
        win_a.set_state("stand", interrupt=True)
        win_b.set_state("stand", interrupt=True)
        assert coord.tick(0.25, now=40.0) is None
        assert coord.on_pet_fed("xiaomi", "treat", now=41.0) is False

        # After cooldown expires (t=80.0 > 15 + 60) -> nuzzle can trigger again
        assert coord.is_in_cooldown(now=80.0) is False
        next_scene = coord.tick(0.25, now=80.0)
        assert next_scene is not None and next_scene.kind == "nuzzle"
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 8. User Drag & Hide Instant Interruption (Signal Wiring Included)
# ---------------------------------------------------------------------------


def test_drag_and_hide_immediately_abort_active_scene(
    qapp: QApplication, tmp_path: Path
) -> None:
    assets_dir = tmp_path / "assets"
    _make_full_pet_manifest(assets_dir, "小咪")
    _make_full_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰")

    paths = resolve_paths(project_root=tmp_path)
    config = UserConfig(scale=0.72, social_interactions_enabled=True)
    manager = PetManager(paths=paths, config=config)
    manager.load_all()
    manager.show_initial_pets()
    manager.social_coordinator._timer.stop()  # drive deterministically while keeping signals wired

    try:
        win_a = manager.windows["xiaomi"]
        win_b = manager.windows["xiaohui"]
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)
        win_a._set_position(avail.left() + 200, ground_y)
        win_b._set_position(avail.left() + 345, ground_y)
        win_a.set_state("stand", interrupt=True)
        win_b.set_state("stand", interrupt=True)

        scene = manager.social_coordinator.tick(0.25, now=100.0)
        assert scene is not None and scene.kind == "nuzzle"
        assert win_a.look_target is not None
        assert win_b.look_target is not None

        # Simulate real mouse drag on win_a -> emits drag_started -> aborts scene
        start_global = win_a.pos() + QPoint(50, 50)
        win_a.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(50, 50),
                start_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        win_a.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(50, 50),
                start_global + QPoint(20, -30),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        assert win_a.is_dragging is True
        assert manager.social_coordinator.active_scene is None
        assert win_a.look_target is None
        assert win_b.look_target is None

        # Release drag & reset; test hiding participant also aborts active scene
        win_a._dragging = False
        win_a._left_pressed = False
        win_a._set_position(avail.left() + 200, ground_y)
        win_b._set_position(avail.left() + 345, ground_y)
        win_a.set_state("stand", interrupt=True)
        win_b.set_state("stand", interrupt=True)
        manager.social_coordinator._cooldown_until = None

        scene2 = manager.social_coordinator.tick(0.25, now=300.0)
        assert scene2 is not None and scene2.kind == "nuzzle"

        manager.set_pet_visible("xiaohui", False)
        assert manager.social_coordinator.active_scene is None
        assert win_a.look_target is None
        assert win_b.look_target is None
    finally:
        manager.cleanup()


# ---------------------------------------------------------------------------
# 9. Soft Anti-Overlap & Tray Menu / Config Toggle Integration
# ---------------------------------------------------------------------------


def test_soft_anti_overlap_spreads_cats_within_screen_bounds(
    qapp: QApplication, tmp_path: Path
) -> None:
    manager, coord, win_a, win_b = _setup_two_cat_manager(tmp_path, rng_seed=23)
    try:
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)

        # Case 1: Stacked in middle of screen (30px apart < 95px)
        win_a._set_position(avail.left() + 400, ground_y)
        win_b._set_position(avail.left() + 430, ground_y)
        coord.tick(0.25, now=10.0)

        for _ in range(30):
            win_a.step_physics(0.05)
            win_b.step_physics(0.05)

        dist_mid = abs(win_b.center_global_pos().x() - win_a.center_global_pos().x())
        assert dist_mid >= 108.0
        assert avail.left() <= win_a.x() <= avail.right() + 1 - win_a.width()
        assert avail.left() <= win_b.x() <= avail.right() + 1 - win_b.width()

        # Case 2: Crammed right against the right screen boundary -> slides inward, stays on-screen
        max_x_a = avail.right() + 1 - win_a.width()
        max_x_b = avail.right() + 1 - win_b.width()
        win_a._set_position(max_x_a - 10, ground_y)
        win_b._set_position(max_x_b, ground_y)
        coord.tick(0.25, now=11.0)

        for _ in range(40):
            win_a.step_physics(0.05)
            win_b.step_physics(0.05)

        dist_edge = abs(win_b.center_global_pos().x() - win_a.center_global_pos().x())
        assert dist_edge >= 108.0
        assert avail.left() <= win_a.x() <= max_x_a
        assert avail.left() <= win_b.x() <= max_x_b
    finally:
        manager.cleanup()


def test_social_toggle_and_tray_menu_integration(
    qapp: QApplication, tmp_path: Path
) -> None:
    assets_dir = tmp_path / "assets"
    _make_full_pet_manifest(assets_dir, "小咪")
    _make_full_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰")

    paths = resolve_paths(project_root=tmp_path)
    config = UserConfig(scale=0.72, social_interactions_enabled=True)
    manager = PetManager(paths=paths, config=config)
    manager.load_all()
    manager.show_initial_pets()
    manager.social_coordinator._timer.stop()

    primary = manager.primary_window()
    assert primary is not None
    tray = TrayAndMenuController(primary, pet_manager=manager)

    try:
        assert tray._social_interactions_action.text() == "多猫社交互动"
        assert tray._social_interactions_action.isCheckable() is True
        assert tray._social_interactions_action.isChecked() is True

        # Start an active nuzzle scene
        win_a = manager.windows["xiaomi"]
        win_b = manager.windows["xiaohui"]
        avail = win_a._current_screen_geometry()
        ground_y = win_a._ground_y_for(avail)
        win_a._set_position(avail.left() + 200, ground_y)
        win_b._set_position(avail.left() + 340, ground_y)
        assert manager.social_coordinator.tick(0.25, now=10.0) is not None
        assert win_a.look_target is not None

        # Toggle OFF via tray menu -> aborts scene, clears look_target, persists config
        tray._social_interactions_action.trigger()
        assert tray._social_interactions_action.isChecked() is False
        assert manager.config.social_interactions_enabled is False
        assert manager.social_coordinator.enabled is False
        assert manager.social_coordinator.active_scene is None
        assert win_a.look_target is None
        assert win_b.look_target is None
        assert UserConfig.load(paths.config_path).social_interactions_enabled is False

        # While disabled, tick() and events do not start scenes
        win_a.set_state("stand", interrupt=True)
        win_b.set_state("stand", interrupt=True)
        assert manager.social_coordinator.tick(0.25, now=20.0) is None
        assert manager.social_coordinator.on_pet_fed("xiaomi", "fish", now=21.0) is False

        # Toggle back ON -> persists and allows scenes again
        tray._social_interactions_action.trigger()
        assert tray._social_interactions_action.isChecked() is True
        assert manager.config.social_interactions_enabled is True
        assert manager.social_coordinator.enabled is True
        assert UserConfig.load(paths.config_path).social_interactions_enabled is True
        manager.social_coordinator._timer.stop()
        assert manager.social_coordinator.tick(0.25, now=30.0) is not None

        # Verify PetWindow.feed() & PetWindow.pat() real signal wiring to PetManager.social_coordinator
        manager.social_coordinator.abort_active_scene("reset", now=31.0)
        manager.social_coordinator._cooldown_until = None
        win_a.set_state("stand", interrupt=True)
        win_b.set_state("stand", interrupt=True)
        win_a._set_position(avail.left() + 180, ground_y)
        win_b._set_position(avail.left() + 480, ground_y)

        win_a.feed("treat")
        assert manager.social_coordinator.active_scene is not None
        assert manager.social_coordinator.active_scene.kind == "meal_crowd"

        manager.social_coordinator.abort_active_scene("reset", now=100.0)
        manager.social_coordinator._cooldown_until = None
        win_a.set_state("stand", interrupt=True)
        win_b.set_state("stand", interrupt=True)
        win_a.pat()
        win_a.pat()
        win_a.pat()
        assert manager.social_coordinator.active_scene is not None
        assert manager.social_coordinator.active_scene.kind == "jealousy"
        win_b.pat()
        assert manager.social_coordinator.active_scene is None
        assert win_b.current_state == "patpat"
    finally:
        tray.cleanup()
        manager.cleanup()
