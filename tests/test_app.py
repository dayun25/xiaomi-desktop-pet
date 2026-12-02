"""Offscreen unit and UI tests for the XiaoMi desktop pet application."""

from __future__ import annotations

import json
import os
import random
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication

from app.behaviors import BehaviorScheduler
from app.config import UserConfig
from app.main import SingleInstanceGuard, main
from app.models import (
    EASTER_STATE_NAMES,
    ManifestLoader,
    ManifestNotFoundError,
    PetState,
)
from app.pet_window import PetWindow
from app.tray_and_tools import CompanionTools, TrayAndMenuController, build_pet_icon

ALL_12_STATES: dict[str, dict] = {
    "stand": {"label": "发呆", "fps": 4.0, "loop": True, "anchor_offset": [0, 0], "move_vx": 0.0, "frames": 2},
    "walk_left": {"label": "向左散步", "fps": 6.0, "loop": True, "anchor_offset": [0, 0], "move_vx": -45.0, "frames": 2},
    "walk_right": {"label": "向右散步", "fps": 6.0, "loop": True, "anchor_offset": [0, 0], "move_vx": 45.0, "frames": 2},
    "patpat": {"label": "摸头享受", "fps": 6.5, "loop": False, "repeat": 2, "anchor_offset": [0, 0], "move_vx": 0.0, "frames": 2},
    "sleep": {"label": "打盹", "fps": 2.5, "loop": True, "anchor_offset": [0, 4], "move_vx": 0.0, "frames": 2},
    "drag": {"label": "被拎起", "fps": 5.0, "loop": True, "anchor_offset": [0, 0], "move_vx": 0.0, "frames": 2},
    "fall": {"label": "下落", "fps": 6.0, "loop": True, "anchor_offset": [0, 0], "move_vx": 0.0, "frames": 2},
    "feed": {"label": "干饭", "fps": 5.0, "loop": False, "repeat": 2, "anchor_offset": [0, 0], "move_vx": 0.0, "frames": 2},
    "sulk": {"label": "小脾气", "fps": 3.0, "loop": False, "repeat": 2, "anchor_offset": [0, 0], "move_vx": 0.0, "frames": 2},
    "easter_sploot": {"label": "大字趴", "fps": 3.0, "loop": True, "anchor_offset": [0, 6], "move_vx": 0.0, "frames": 2},
    "easter_belly": {"label": "翻肚皮", "fps": 3.0, "loop": True, "anchor_offset": [0, 6], "move_vx": 0.0, "frames": 2},
    "easter_pillow": {"label": "枕小枕头", "fps": 2.5, "loop": True, "anchor_offset": [0, 6], "move_vx": 0.0, "frames": 2},
}


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_png(path: Path, size: int = 32, color: tuple[int, int, int, int] = (180, 150, 130, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(size, size, QImage.Format.Format_RGBA8888)
    image.fill(QColor(*color))
    assert image.save(str(path), "PNG")


def _build_temp_manifest(
    root: Path,
    *,
    include_states: list[str] | None = None,
    include_icon: bool = True,
) -> Path:
    assets_dir = root / "assets"
    sprites_dir = assets_dir / "sprites"
    sprites_dir.mkdir(parents=True, exist_ok=True)

    selected = include_states if include_states is not None else list(ALL_12_STATES.keys())
    states_payload: dict[str, dict] = {}
    for idx, state_name in enumerate(selected):
        meta = ALL_12_STATES[state_name]
        frame_rel_paths: list[str] = []
        for frame_i in range(meta["frames"]):
            rel = f"sprites/{state_name}/{state_name}_{frame_i}.png"
            _write_png(
                assets_dir / rel,
                size=64,
                color=((80 + idx * 13) % 255, (110 + frame_i * 40) % 255, 140, 255),
            )
            frame_rel_paths.append(rel)
        entry = {
            "label": meta["label"],
            "frames": frame_rel_paths,
            "fps": meta["fps"],
            "loop": meta["loop"],
            "anchor_offset": meta["anchor_offset"],
            "move_vx": meta["move_vx"],
        }
        if "repeat" in meta:
            entry["repeat"] = meta["repeat"]
        states_payload[state_name] = entry

    icon_rel = "sprites/icon.png"
    if include_icon:
        _write_png(assets_dir / icon_rel, size=48, color=(200, 170, 140, 255))

    manifest_data = {
        "version": 1,
        "pet_name": "小咪",
        "canvas_size": [256, 256],
        "default_scale": 0.72,
        "icon": icon_rel,
        "states": states_payload,
    }
    manifest_path = assets_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest_path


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


# ---------------------------------------------------------------------------
# Config & Models Tests
# ---------------------------------------------------------------------------


def test_user_config_persistence_and_corrupt_fallback(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"

    default_cfg = UserConfig.load(cfg_path)
    assert default_cfg.scale == pytest.approx(0.72)
    assert default_cfg.always_on_top is True
    assert default_cfg.last_pos is None
    assert default_cfg.water_interval_min == 45
    assert default_cfg.pomodoro_work_min == 25
    assert default_cfg.pomodoro_break_min == 5

    custom = UserConfig(
        scale=0.9,
        always_on_top=False,
        last_pos=[320, 480],
        water_interval_min=30,
        pomodoro_work_min=20,
        pomodoro_break_min=4,
    )
    custom.save(cfg_path)
    reloaded = UserConfig.load(cfg_path)
    assert reloaded == custom

    # Corrupt JSON gracefully falls back to defaults
    cfg_path.write_text("{broken json!!!", encoding="utf-8")
    fallback = UserConfig.load(cfg_path)
    assert fallback == UserConfig()


def test_manifest_loader_valid_and_fallback_and_missing(qapp: QApplication, tmp_path: Path) -> None:
    # 1. Valid full manifest
    full_path = _build_temp_manifest(tmp_path / "full")
    manifest = ManifestLoader.load(full_path)
    assert manifest.pet_name == "小咪"
    assert manifest.canvas_size == (256, 256)
    assert manifest.default_scale == pytest.approx(0.72)
    assert manifest.icon is not None and manifest.icon.is_file()
    assert len(manifest.states) == 12
    assert manifest.resolve_state("stand").name == "stand"

    # 2. Missing optional easter & sulk states fall back cleanly
    minimal_path = _build_temp_manifest(
        tmp_path / "minimal",
        include_states=["stand", "sleep"],
        include_icon=False,
    )
    minimal = ManifestLoader.load(minimal_path)
    assert minimal.icon is None
    assert minimal.resolve_state("easter_sploot").name == "sleep"
    assert minimal.resolve_state("easter_belly").name == "sleep"
    assert minimal.resolve_state("sulk").name == "stand"
    assert minimal.resolve_state("nonexistent_pose").name == "stand"

    # 3. Missing manifest gives friendly error
    missing_path = tmp_path / "not_built" / "manifest.json"
    with pytest.raises(ManifestNotFoundError) as exc_info:
        ManifestLoader.load(missing_path)
    assert "未找到小咪素材清单" in str(exc_info.value)

    loaded, err = ManifestLoader.try_load(missing_path)
    assert loaded is None
    assert err is not None and "pipeline" in err


def test_pet_state_mutations_clamping_and_persistence(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"

    state = PetState()
    assert (state.hunger, state.mood, state.affection) == (85, 85, 10)

    for _ in range(10):
        state.pat()
    assert state.mood == 100
    assert state.affection == 30
    assert state.total_pats == 10

    state.feed(amount=50)
    assert state.hunger == 100
    assert state.total_feeds == 1

    # Decay down to lower bound
    for _ in range(80):
        state.tick_decay(hunger_delta=3, mood_delta=2)
    assert state.hunger == 0
    assert state.mood == 0

    # Affection upper clamp
    state.affection = 9998
    state.feed(amount=10)
    assert state.affection == 9999

    state.save(state_path)
    reloaded = PetState.load(state_path)
    assert reloaded == state

    # Corrupt file falls back cleanly
    state_path.write_text("not-json", encoding="utf-8")
    assert PetState.load(state_path) == PetState()


# ---------------------------------------------------------------------------
# BehaviorScheduler Tests
# ---------------------------------------------------------------------------


def test_behavior_scheduler_transitions_and_boundary_reversal() -> None:
    scheduler = BehaviorScheduler(
        available_states=ALL_12_STATES.keys(),
        rng=random.Random(42),
    )
    normal_pet = PetState(hunger=75, mood=70)

    seen = {scheduler.next_decision("stand", normal_pet).next_state for _ in range(120)}
    assert {"walk_left", "walk_right", "sleep"}.issubset(seen)
    assert any(e in seen for e in EASTER_STATE_NAMES)

    # Block 00 finite successors: walk -> stand/easter_sploot, sleep -> sleep/stand
    walk_next = {scheduler.next_decision("walk_left", normal_pet).next_state for _ in range(40)}
    assert walk_next.issubset({"stand", "easter_sploot"})
    sleep_next = {scheduler.next_decision("sleep", normal_pet).next_state for _ in range(40)}
    assert sleep_next.issubset({"sleep", "stand"})

    # Boundary reversal
    next_state, clamped_x = scheduler.resolve_walk_boundary("walk_left", -5.0, 184, 0, 1280)
    assert next_state == "walk_right"
    assert clamped_x == 0.0

    next_state, clamped_x = scheduler.resolve_walk_boundary("walk_right", 1120.0, 184, 0, 1280)
    assert next_state == "walk_left"
    assert clamped_x == 1280 - 184


def test_behavior_scheduler_low_hunger_and_high_mood_bias() -> None:
    hungry_scheduler = BehaviorScheduler(
        available_states=ALL_12_STATES.keys(),
        rng=random.Random(7),
    )
    hungry_pet = PetState(hunger=20, mood=60)
    hungry_decisions = [hungry_scheduler.next_decision("stand", hungry_pet) for _ in range(250)]
    hungry_sleep_count = sum(1 for d in hungry_decisions if d.next_state == "sleep")
    hungry_bubbles = [d.bubble_text for d in hungry_decisions if d.bubble_text]

    full_scheduler = BehaviorScheduler(
        available_states=ALL_12_STATES.keys(),
        rng=random.Random(7),
    )
    happy_pet = PetState(hunger=90, mood=95)
    happy_decisions = [full_scheduler.next_decision("stand", happy_pet) for _ in range(250)]
    happy_sleep_count = sum(1 for d in happy_decisions if d.next_state == "sleep")
    happy_easter_count = sum(
        1 for d in happy_decisions if d.next_state in ("easter_sploot", "easter_belly")
    )
    hungry_easter_count = sum(
        1 for d in hungry_decisions if d.next_state in ("easter_sploot", "easter_belly")
    )

    assert hungry_sleep_count > happy_sleep_count * 2
    assert len(hungry_bubbles) > 0
    assert happy_easter_count > hungry_easter_count * 2


# ---------------------------------------------------------------------------
# PetWindow & Companion Tools UI Tests (offscreen)
# ---------------------------------------------------------------------------


def test_pet_window_renders_all_12_states_and_non_loop_returns(
    qapp: QApplication, tmp_path: Path
) -> None:
    manifest_path = _build_temp_manifest(tmp_path)
    manifest = ManifestLoader.load(manifest_path)

    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        for state_name in ALL_12_STATES:
            window.set_state(state_name)
            assert window.current_state == state_name
            window.advance_frame()
            rendered = window.grab()
            assert not rendered.isNull()
            assert rendered.width() == window.width()
            assert rendered.height() == window.height()

        # Non-looping state (patpat: 2 frames x repeat 2 = 4 advances) returns to stand
        window.set_state("patpat")
        for _ in range(4):
            window.advance_frame()
        assert window.current_state == "stand"

        # Prevent macOS WindowServer cached-alpha shadow ghosting
        assert bool(window.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
        assert bool(window.bubble.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
        window.set_always_on_top(False)
        assert bool(window.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
        assert bool(window.bubble.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
        window.set_always_on_top(True)
        assert bool(window.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
    finally:
        window.close()


@pytest.mark.parametrize("asset_root", ["assets", "assets/pets/xiaohui"])
def test_calibrated_drag_keeps_head_size_and_extends_body(qapp, tmp_path, asset_root):
    from PIL import ImageQt
    from statistics import median

    root = Path(__file__).resolve().parents[1] / asset_root
    manifest = ManifestLoader.load(root / "manifest.json")
    window = PetWindow(manifest, config_path=tmp_path / "config.json", state_path=tmp_path / "state.json")
    try:
        window.set_scale(1.0)
        window.show()
        window._set_position(100, 100)

        def measure(name):
            window.set_state(name)
            image = ImageQt.fromqimage(window.grab()).convert("RGBA")
            alpha = image.getchannel("A").point(lambda value: 255 if value >= 128 else 0)
            left, top, right, bottom = alpha.getbbox()
            assert 0 < left < right < image.width and 0 < top < bottom < image.height
            # Compare the front-facing head just below the ears on both shipped cats.
            scale = manifest.states[name].display_scale * window.devicePixelRatioF()
            widths = []
            for offset in range(12, 23):
                y = top + round(offset * scale)
                x0, _, x1, _ = alpha.crop((0, y, image.width, y + 1)).getbbox()
                widths.append(x1 - x0)
            return median(widths), bottom - top

        stand_head, stand_height = measure("stand")
        stand_pos = window.standing_window_position()
        drag_head, drag_height = measure("drag")
        assert abs(drag_head / stand_head - 1) < 0.09
        assert drag_height > 1.45 * stand_height
        assert window.standing_window_position() == pytest.approx(stand_pos, abs=1)
        assert manifest.states["walk_right"].display_scale == manifest.states["walk_left"].display_scale
        window.start_fall()
        for _ in range(200):
            window.step_physics(0.02)
            if window.current_state != "fall":
                break
        assert window.current_state in ("stand", "sulk")
        assert window.y() == window._ground_y_for(window._current_screen_geometry())
    finally:
        window.close()


def test_macos_window_compat_and_hidpi_scaling(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.pet_window as pet_window_mod

    manifest_path = _build_temp_manifest(tmp_path)
    manifest = ManifestLoader.load(manifest_path)
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        # 0. Constructing PetWindow must not prematurely show() before caller is ready
        assert not window.isVisible()

        # 1. Even when sys.platform == 'darwin', offscreen QPA must never call ObjC on fake winId
        monkeypatch.setattr(pet_window_mod.sys, "platform", "darwin")
        window.show()
        qapp.processEvents()
        pet_window_mod._configure_macos_window(window, join_all_spaces=True)

        # 2. macOS Control+Left-Click (MetaModifier in Qt) opens context menu instead of patting
        menu_positions: list[QPoint] = []
        window.context_menu_requested.connect(menu_positions.append)
        ctrl_click = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(40, 40),
            QPointF(window.pos() + QPoint(40, 40)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.MetaModifier,
        )
        window.mousePressEvent(ctrl_click)
        assert len(menu_positions) == 1
        assert window.pet_state.total_pats == 0

        # 3. HiDPI / Retina (2x) scaling preserves 2x physical pixels with devicePixelRatio == 2.0
        monkeypatch.setattr(window, "devicePixelRatioF", lambda: 2.0)
        pixmap = window._load_pixmap(window.current_spec, 0)
        assert not pixmap.isNull()
        assert pixmap.devicePixelRatio() == pytest.approx(2.0)
        expected_w, expected_h = window._target_window_size(window.scale)
        assert pixmap.width() == round(expected_w * 2.0)
        assert pixmap.height() == round(expected_h * 2.0)
    finally:
        window.close()


def test_pet_window_pat_drag_fall_scale_and_easter(
    qapp: QApplication, tmp_path: Path
) -> None:
    manifest_path = _build_temp_manifest(tmp_path)
    manifest = ManifestLoader.load(manifest_path)

    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(hunger=80, mood=80, affection=10),
        scheduler=BehaviorScheduler(
            available_states=manifest.states.keys(),
            rng=random.Random(99),
        ),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        origin = window.pos()

        # 1. Left click with <= 6px movement triggers pat
        press_global = origin + QPoint(50, 50)
        window.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(50, 50),
                press_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        window.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(53, 52),
                press_global + QPoint(3, 2),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        window.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(53, 52),
                press_global + QPoint(3, 2),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert window.current_state == "patpat"
        assert window.pet_state.total_pats == 1
        assert window.pet_state.mood == 86
        assert window.pet_state.affection == 12
        assert window.hearts_count >= 1
        assert not window.bubble.isVisible()
        assert window.bubble.text == ""

        # 2. Drag > 6px lifts XiaoMi -> release enters gravity fall -> lands on ground
        avail = window._current_screen_geometry()
        ground_y = avail.bottom() - window.height() + 1

        start_global = window.pos() + QPoint(60, 60)
        window.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(60, 60),
                start_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        lifted_global = QPoint(start_global.x(), max(avail.top() + 20, ground_y - 180) + 60)
        window.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(60, 60),
                lifted_global,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        assert window.current_state == "drag"
        assert window.y() < ground_y

        window.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(60, 60),
                lifted_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert window.current_state == "fall"

        for _ in range(200):
            if window.current_state != "fall":
                break
            window.step_physics(0.02)

        assert window.current_state in ("stand", "sulk")
        assert window.y() == ground_y

        # 3. Double click triggers an easter egg posture
        window.mouseDoubleClickEvent(
            _mouse_event(
                QEvent.Type.MouseButtonDblClick,
                QPoint(40, 40),
                window.pos() + QPoint(40, 40),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        assert window.current_state in EASTER_STATE_NAMES

        # 4. Scale switching resizes window and persists config
        window.set_scale(1.1)
        assert window.scale == pytest.approx(1.1)
        assert window.width() == round(256 * 1.1)
        assert window.height() == round(256 * 1.1)
        assert UserConfig.load(tmp_path / "data" / "config.json").scale == pytest.approx(1.1)

        # 5. Recall puts XiaoMi back on primary screen bottom-right ground
        window.recall_to_corner(announce=True)
        primary_avail = window._primary_screen_geometry()
        assert window.y() == primary_avail.bottom() - window.height() + 1
    finally:
        window.close()


def test_companion_tools_and_tray_controller(qapp: QApplication, tmp_path: Path) -> None:
    manifest_path = _build_temp_manifest(tmp_path, include_icon=False)
    manifest = ManifestLoader.load(manifest_path)

    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(hunger=70, mood=82),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    controller = TrayAndMenuController(window)
    received: list[tuple[str, str]] = []
    controller.tools.reminder_triggered.connect(lambda t, m: received.append((t, m)))

    try:
        # Fallback icon works cleanly when icon.png is absent
        fallback_icon = build_pet_icon(None)
        assert not fallback_icon.isNull()
        assert controller.tooltip_text() == "小咪 - 桌面宠物（心情 82 | 饱食 70）"

        # Pomodoro full cycle: start -> work_done -> break_done
        controller.tools.start_pomodoro(work_sec=0.02, break_sec=0.02)
        assert controller.tools.pomodoro_phase == "work"
        assert received[-1][0] == "番茄钟开始"

        controller.tools._on_pomodoro_timeout()
        assert controller.tools.pomodoro_phase == "break"
        assert received[-1][0] == "专注结束"
        assert not window.bubble.isVisible()

        controller.tools._on_pomodoro_timeout()
        assert controller.tools.pomodoro_phase == "idle"
        assert received[-1][0] == "休息结束"

        # Water reminder callback
        controller.tools.set_water_reminder(True, interval_sec=0.05)
        assert controller.tools.water_enabled is True
        controller.tools._on_water_timeout()
        assert received[-1][0] == "喝水提醒"
        assert not window.bubble.isVisible()

        # Feeding updates stats & tooltip
        window.feed("fish")
        assert window.pet_state.total_feeds == 1
        assert "饱食 88" in controller.tooltip_text()
    finally:
        controller.cleanup()
        window.close()


def test_single_instance_guard_and_missing_manifest_cli(
    qapp: QApplication,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server_name = f"xiaomi_test_lock_{uuid.uuid4().hex}"
    primary = SingleInstanceGuard(server_name)
    secondary = SingleInstanceGuard(server_name)
    recalled: list[bool] = []
    primary.recall_requested.connect(lambda: recalled.append(True))

    try:
        assert primary.acquire() is True
        assert secondary.acquire() is False
        for _ in range(20):
            qapp.processEvents()
            if recalled:
                break
        assert recalled == [True]
    finally:
        secondary.close()
        primary.close()

    # Isolate from any live XiaoMi instance running on the developer's desktop
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "SINGLE_INSTANCE_KEY", f"xiaomi_test_cli_{uuid.uuid4().hex}")

    # Running main() against missing manifest exits cleanly with code 1 and friendly stderr
    code = main(
        [
            "--manifest",
            str(tmp_path / "missing_manifest.json"),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "未找到小咪素材清单" in captured.err
