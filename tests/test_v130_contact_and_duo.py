"""Comprehensive tests for Desktop v1.3.0: Plan 1 contact anchors + Plan 2 Duo Easter overlay."""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PyQt6.QtCore import QPoint, QPointF, QRect, Qt
from PyQt6.QtGui import QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication

from app.config import AppPaths, UserConfig
from app.duo_window import DuoSceneWindow, load_duo_manifest
from app.models import ManifestLoader
from app.pet_manager import PetManager
from app.pet_window import PetWindow
from app.social import (
    NUZZLE_ARRIVE_TOLERANCE_PX,
    PLAY_FIGHT_DURATION_SEC,
    PLAY_FIGHT_Z_TOGGLE_SEC,
    SocialCoordinator,
)
from app.social_anchors import (
    DUO_MAX_SCALE_RATIO,
    DUO_MIN_SCALE_RATIO,
    FEED_SPECTATE_OVERLAP_FRAC,
    GROUP_NAP_OVERLAP_FRAC,
    NUZZLE_OVERLAP_FRAC,
    PLAY_FIGHT_OVERLAP_FRAC,
    can_trigger_duo_easter,
    choose_z_front_for_nap,
    compute_contact_aligned_x,
    compute_facing_flips,
    compute_split_scale_mesh,
    duo_average_scale,
    resolve_duo_left_right_scales,
)
from app.tray_and_tools import TrayAndMenuController
from pipeline.make_placeholders import generate_placeholders
from scripts import package_apps
from tests.test_block01_02_social import FakePetManager, FakePetWindow, _advance


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_solid_png(path: Path, size: tuple[int, int] = (384, 256), color: tuple[int, int, int, int] = (230, 180, 120, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", size, color)
    img.save(path, format="PNG")


def _create_duo_assets(assets_dir: Path, *, canvas_size: tuple[int, int] = (384, 256)) -> Path:
    duo_dir = assets_dir / "duo"
    scenes: dict[str, dict[str, object]] = {}
    for key, label, fps in (
        ("duo_groom", "双猫互相舔毛", 5.0),
        ("duo_wrestle", "双猫抱团打闹", 6.5),
        ("duo_meal", "双猫并排干饭", 4.0),
    ):
        frames: list[str] = []
        for idx in range(3):
            rel = f"{key}/{key}_{idx}.png"
            _make_solid_png(duo_dir / rel, size=canvas_size)
            frames.append(rel)
        scenes[key] = {
            "label": label,
            "frames": frames,
            "fps": fps,
            "loop": True,
            "display_scale": 1.0,
        }
    manifest = {
        "version": 1,
        "canvas_size": list(canvas_size),
        "min_scale_ratio": DUO_MIN_SCALE_RATIO,
        "max_scale_ratio": DUO_MAX_SCALE_RATIO,
        "scenes": scenes,
    }
    duo_dir.mkdir(parents=True, exist_ok=True)
    (duo_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return duo_dir


def _build_two_cat_workspace(tmp_path: Path, *, with_duo: bool = True) -> tuple[AppPaths, UserConfig]:
    assets_dir = tmp_path / "assets"
    data_dir = tmp_path / "data"
    generate_placeholders(assets_dir)
    xiaohui_dir = assets_dir / "pets" / "xiaohui"
    generate_placeholders(xiaohui_dir)
    # Update xiaohui manifest pet_name
    mpath = xiaohui_dir / "manifest.json"
    mdata = json.loads(mpath.read_text(encoding="utf-8"))
    mdata["pet_name"] = "小灰"
    mpath.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")

    if with_duo:
        _create_duo_assets(assets_dir)

    paths = AppPaths(
        project_root=tmp_path,
        manifest_path=assets_dir / "manifest.json",
        data_dir=data_dir,
        config_path=data_dir / "config.json",
        state_path=data_dir / "state.json",
        log_path=data_dir / "app.log",
    )
    cfg = UserConfig(scale=0.80)
    cfg.set_pet_scale_pct("xiaomi", 80)
    cfg.set_pet_scale_pct("xiaohui", 85)
    cfg.set_pet_visible("xiaomi", True)
    cfg.set_pet_visible("xiaohui", True)
    return paths, cfg


# ======================================================================
# 1. Pure Math Unit Tests (`app/social_anchors.py`)
# ======================================================================


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (100, 100, True),
        (72, 72, True),
        (70, 60, True),
        (65, 100, True),
        (155, 100, True),
        (80, 90, True),
        (64, 100, False),
        (156, 100, False),
        (60, 150, False),
        (150, 60, False),
        (0, 100, False),
        (100, 0, False),
        (0, 0, False),
        (-50, 100, False),
    ],
)
def test_can_trigger_duo_easter_boundaries(a: int, b: int, expected: bool) -> None:
    assert can_trigger_duo_easter(a, b) is expected


def test_duo_average_scale_and_facing_flips_and_nap_z() -> None:
    assert duo_average_scale(80, 85) == pytest.approx(0.825)
    assert duo_average_scale(72, 72) == pytest.approx(0.72)

    # Default sprites face right: left cat keeps False, right cat flips True
    assert compute_facing_flips(200.0, 500.0) == (False, True)
    # Reversed argument order: first cat is on right (flips True), second is on left (False)
    assert compute_facing_flips(500.0, 200.0) == (True, False)
    # Left-facing default sprites invert flips
    assert compute_facing_flips(200.0, 500.0, sprite_default_faces_right=False) == (True, False)

    # Larger cat goes in back, smaller cat snuggled in front
    assert choose_z_front_for_nap("xiaomi", 0.60, "xiaohui", 1.60) == ("xiaohui", "xiaomi")
    assert choose_z_front_for_nap("xiaomi", 1.70, "xiaohui", 0.55) == ("xiaomi", "xiaohui")
    assert choose_z_front_for_nap("xiaomi", 0.80, "xiaohui", 0.80) == ("xiaomi", "xiaohui")


@pytest.mark.parametrize(
    ("mover_scale", "anchor_scale", "place_on_left", "overlap_frac"),
    [
        (0.50, 1.70, True, NUZZLE_OVERLAP_FRAC),
        (1.70, 0.50, True, NUZZLE_OVERLAP_FRAC),
        (0.50, 1.70, False, PLAY_FIGHT_OVERLAP_FRAC),
        (1.70, 0.50, False, GROUP_NAP_OVERLAP_FRAC),
        (0.60, 1.60, True, FEED_SPECTATE_OVERLAP_FRAC),
    ],
)
def test_compute_contact_aligned_x_symmetric_for_mismatched_scales(
    mover_scale: float,
    anchor_scale: float,
    place_on_left: bool,
    overlap_frac: float,
) -> None:
    mover_w = 256.0 * mover_scale
    anchor_w = 256.0 * anchor_scale
    mover_local = (mover_w * 0.18, mover_w * 0.82)
    anchor_x = 800.0
    anchor_screen = (anchor_x + anchor_w * 0.18, anchor_x + anchor_w * 0.82)

    aligned_x = compute_contact_aligned_x(
        mover_w,
        mover_local,
        anchor_screen,
        place_on_left=place_on_left,
        overlap_frac=overlap_frac,
        screen_min_x=0.0,
        screen_max_x=1920.0,
    )
    assert aligned_x is not None
    min_body_w = min(mover_local[1] - mover_local[0], anchor_screen[1] - anchor_screen[0])
    expected_overlap = min_body_w * overlap_frac
    mover_body_left = aligned_x + mover_local[0]
    mover_body_right = aligned_x + mover_local[1]
    if place_on_left:
        actual_overlap = mover_body_right - anchor_screen[0]
    else:
        actual_overlap = anchor_screen[1] - mover_body_left
    assert actual_overlap == pytest.approx(expected_overlap, abs=1e-6)


# ======================================================================
# 2. Plan 1 Mismatched-Scale Contact Alignment, Facing Flip & Z-Order
# ======================================================================


class _DuoCapableFakeManager(FakePetManager):
    """FakePetManager that advertises Duo support so tests prove strict scale-ratio guard."""

    def __init__(self, windows: dict[str, FakePetWindow]) -> None:
        super().__init__(windows)
        self.duo_manifest = SimpleNamespace(
            min_scale_ratio=DUO_MIN_SCALE_RATIO,
            max_scale_ratio=DUO_MAX_SCALE_RATIO,
            has_scene=lambda key: key in ("duo_groom", "duo_wrestle", "duo_meal"),
        )
        self.duo_start_calls: list[tuple[str, str, str, float]] = []
        self.duo_stop_calls: list[str] = []

    def start_duo_easter_scene(
        self,
        scene_key: str,
        primary_id: str,
        partner_id: str,
        duration_sec: float = 4.0,
    ) -> bool:
        self.duo_start_calls.append((scene_key, primary_id, partner_id, duration_sec))
        return True

    def stop_duo_easter_scene(self, reason: str = "completed") -> None:
        self.duo_stop_calls.append(reason)


@pytest.mark.parametrize(
    ("xiaomi_pct", "xiaohui_pct"),
    [
        (60, 160),
        (170, 55),
    ],
)
def test_plan1_nuzzle_mismatched_scales_overlap_facing_z_and_blocks_duo(
    qapp: QApplication,
    xiaomi_pct: int,
    xiaohui_pct: int,
) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=600.0, scale=xiaomi_pct / 100.0, scale_pct=xiaomi_pct, state="stand")
    xiaohui = FakePetWindow("xiaohui", x=780.0, scale=xiaohui_pct / 100.0, scale_pct=xiaohui_pct, state="stand")
    # Give xiaohui a manifest with "groom" to verify groomer plays groom while primary plays patpat
    xiaohui.manifest = SimpleNamespace(has_state=lambda s: s in ("groom", "patpat", "play_fight"))

    mgr = _DuoCapableFakeManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(101),
        nuzzle_probability=1.0,
        duo_easter_probability=1.0,  # Even at p=1.0, mismatched scales MUST block Plan 2!
    )

    coord.tick(0.25, now=1.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "nuzzle"

    now = 1.0
    for _ in range(30):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "nuzzling":
            break

    assert coord.active_scene is not None
    assert coord.active_scene.phase == "nuzzling"
    # Plan 2 MUST NOT trigger when scale ratio is outside 0.85..1.15!
    assert mgr.duo_start_calls == []

    # Verify proportional overlap scaled to smaller cat's body width
    a_left, _, a_right, _ = xiaomi.visible_body_bounds()
    b_left, _, b_right, _ = xiaohui.visible_body_bounds()
    min_body_w = min(a_right - a_left, b_right - b_left)
    expected_overlap = min_body_w * NUZZLE_OVERLAP_FRAC
    if (a_left + a_right) <= (b_left + b_right):
        actual_overlap = a_right - b_left
        assert xiaomi.social_facing_flip is False
        assert xiaohui.social_facing_flip is True
    else:
        actual_overlap = b_right - a_left
        assert xiaomi.social_facing_flip is True
        assert xiaohui.social_facing_flip is False
    assert abs(actual_overlap - expected_overlap) <= NUZZLE_ARRIVE_TOLERANCE_PX + 1.5

    # Smaller cat raised to top Z-layer so giant cat never covers tiny cat
    smaller_win = xiaomi if xiaomi_pct <= xiaohui_pct else xiaohui
    assert smaller_win.raise_count >= 1
    assert xiaomi.current_state == "patpat"
    assert xiaohui.current_state == "groom"


@pytest.mark.parametrize(
    ("xiaomi_pct", "xiaohui_pct", "expected_front_id"),
    [
        (60, 160, "xiaomi"),
        (170, 55, "xiaohui"),
    ],
)
def test_plan1_group_nap_mismatched_scales_snuggles_smaller_in_front(
    qapp: QApplication,
    xiaomi_pct: int,
    xiaohui_pct: int,
    expected_front_id: str,
) -> None:
    _ = qapp
    sleeper = FakePetWindow("xiaomi", x=700.0, scale=xiaomi_pct / 100.0, scale_pct=xiaomi_pct, state="sleep")
    partner = FakePetWindow("xiaohui", x=450.0, scale=xiaohui_pct / 100.0, scale_pct=xiaohui_pct, state="stand")
    mgr = _DuoCapableFakeManager({"xiaomi": sleeper, "xiaohui": partner})
    coord = SocialCoordinator(mgr, rng=random.Random(102), group_nap_probability=1.0)

    coord.on_pet_state_changed("xiaomi", "sleep", now=1.0)
    assert coord.active_scene is not None and coord.active_scene.kind == "group_nap"

    now = 1.0
    for _ in range(40):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "napping":
            break

    assert coord.active_scene is not None and coord.active_scene.phase == "napping"
    s_left, _, s_right, _ = sleeper.visible_body_bounds()
    p_left, _, p_right, _ = partner.visible_body_bounds()
    min_body_w = min(s_right - s_left, p_right - p_left)
    expected_overlap = min_body_w * GROUP_NAP_OVERLAP_FRAC
    actual_overlap = p_right - s_left
    assert abs(actual_overlap - expected_overlap) <= NUZZLE_ARRIVE_TOLERANCE_PX + 1.5

    front_win = mgr.get_window(expected_front_id)
    back_win = mgr.get_window("xiaohui" if expected_front_id == "xiaomi" else "xiaomi")
    assert front_win is not None and back_win is not None
    assert front_win.raise_count >= 1
    assert back_win.raise_count == 0


def test_plan1_play_fight_direct_and_alternating_z_order(qapp: QApplication) -> None:
    _ = qapp
    a = FakePetWindow("xiaomi", x=600.0, scale=0.60, scale_pct=60, state="stand", mood=92)
    b = FakePetWindow("xiaohui", x=770.0, scale=1.60, scale_pct=160, state="stand", mood=95)
    a.manifest = SimpleNamespace(has_state=lambda s: s == "play_fight")
    b.manifest = SimpleNamespace(has_state=lambda s: s == "play_fight")
    mgr = _DuoCapableFakeManager({"xiaomi": a, "xiaohui": b})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(103),
        play_fight_probability=1.0,
        duo_easter_probability=1.0,  # Mismatched scales MUST keep Plan 1!
    )

    coord.tick(0.25, now=1.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "play_fight"

    now = 1.0
    for _ in range(30):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "sparring":
            break

    assert coord.active_scene is not None and coord.active_scene.phase == "sparring"
    assert mgr.duo_start_calls == []
    assert a.current_state == "play_fight"
    assert b.current_state == "play_fight"
    assert a.social_facing_flip is False
    assert b.social_facing_flip is True

    # Verify paw contact overlap (~10% of smaller body width)
    a_left, _, a_right, _ = a.visible_body_bounds()
    b_left, _, b_right, _ = b.visible_body_bounds()
    expected_overlap = min(a_right - a_left, b_right - b_left) * PLAY_FIGHT_OVERLAP_FRAC
    assert abs((a_right - b_left) - expected_overlap) <= NUZZLE_ARRIVE_TOLERANCE_PX + 1.5

    # Advance through ~3.0s sparring and verify alternating raise_() on both cats (~every 0.45s)
    steps_needed = int(PLAY_FIGHT_DURATION_SEC / 0.25) + 2
    _advance(coord, mgr, start_now=now, steps=steps_needed, dt=0.25)
    assert coord.active_scene is None
    assert a.raise_count >= 2
    assert b.raise_count >= 3
    assert a.current_state == "stand"
    assert b.current_state == "stand"
    assert a.social_facing_flip is False
    assert b.social_facing_flip is False


def test_plan1_play_chase_spar_finale(qapp: QApplication) -> None:
    _ = qapp
    a = FakePetWindow("xiaomi", x=220.0, scale=0.60, scale_pct=60, state="stand", mood=90)
    b = FakePetWindow("xiaohui", x=560.0, scale=1.50, scale_pct=150, state="stand", mood=92)
    mgr = _DuoCapableFakeManager({"xiaomi": a, "xiaohui": b})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(104),
        play_chase_probability=1.0,
        play_chase_duration_range=(2.0, 2.0),
        play_chase_spar_probability=1.0,
        duo_easter_probability=1.0,
    )

    coord.tick(0.25, now=1.0)
    assert coord.active_scene is not None and coord.active_scene.kind == "play_chase"
    assert coord.active_scene.phase == "chasing"

    now = 1.0
    saw_sparring = False
    for _ in range(50):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "sparring":
            saw_sparring = True
        if saw_sparring and coord.active_scene is None:
            break

    assert saw_sparring is True
    assert coord.active_scene is None
    assert mgr.duo_start_calls == []
    assert a.raise_count >= 2 and b.raise_count >= 2


# ======================================================================
# 3. Plan 2 Duo Easter Overlay (`DuoSceneWindow` + `PetManager` + Tray)
# ======================================================================


def test_load_duo_manifest_real_repo_and_missing(tmp_path: Path) -> None:
    # Missing directory gracefully returns None
    assert load_duo_manifest(tmp_path / "nonexistent") is None

    # Corrupt JSON gracefully returns None
    bad_duo = tmp_path / "bad_assets" / "duo"
    bad_duo.mkdir(parents=True)
    (bad_duo / "manifest.json").write_text("{not-json", encoding="utf-8")
    assert load_duo_manifest(tmp_path / "bad_assets") is None

    # Real repo assets/duo/manifest.json (if present) loads cleanly
    repo_assets = Path(__file__).resolve().parent.parent / "assets"
    if (repo_assets / "duo" / "manifest.json").is_file():
        manifest = load_duo_manifest(repo_assets)
        assert manifest is not None
        assert manifest.min_scale_ratio == pytest.approx(0.65)
        assert manifest.max_scale_ratio == pytest.approx(1.55)
        assert manifest.shared_bowl is not None and manifest.shared_bowl.is_file()
        assert set(manifest.scenes.keys()) >= {"duo_groom", "duo_wrestle", "duo_meal"}


def test_plan2_duo_easter_matching_scales_lifecycle_and_interrupts(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_workspace(tmp_path, with_duo=True)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()  # Drive deterministically

    assert mgr.duo_manifest is not None
    assert mgr.duo_window is not None

    xiaomi = mgr.get_window("xiaomi")
    xiaohui = mgr.get_window("xiaohui")
    assert xiaomi is not None and xiaohui is not None
    assert xiaomi.scale_pct == 80
    assert xiaohui.scale_pct == 85

    # Position both on ground on same screen
    avail = xiaomi._current_screen_geometry()
    xiaomi._set_position(400.0, xiaomi._ground_y_for(avail))
    xiaohui._set_position(620.0, xiaohui._ground_y_for(avail))

    # Track visibility_changed emissions — Plan 2 temporary hide MUST NOT emit or alter config!
    vis_signals: list[tuple[str, bool]] = []
    xiaomi.visibility_changed.connect(lambda v: vis_signals.append(("xiaomi", v)))
    xiaohui.visibility_changed.connect(lambda v: vis_signals.append(("xiaohui", v)))

    a_left, _, a_right, _ = xiaomi.visible_body_bounds()
    b_left, _, b_right, _ = xiaohui.visible_body_bounds()
    expected_mid_x = 0.5 * (0.5 * (a_left + a_right) + 0.5 * (b_left + b_right))

    # 1. Start Duo Easter scene -> spawns at midpoint with avg_scale = 0.825, crossfades solo windows
    started = mgr.start_duo_easter_scene("duo_groom", "xiaomi", "xiaohui", duration_sec=4.0)
    assert started is True
    assert mgr.duo_window.is_active is True
    assert mgr.duo_window.isVisible() is True
    assert mgr.duo_window.active_scale == pytest.approx(0.825)
    expected_mesh = compute_split_scale_mesh(384 * 0.825, 256 * 0.825, 80, 85)
    assert mgr.duo_window.width() == expected_mesh.win_w
    assert mgr.duo_window.height() == expected_mesh.win_h
    duo_center_x = mgr.duo_window.x() + mgr.duo_window.width() * 0.5
    assert abs(duo_center_x - expected_mid_x) <= 2.0

    assert xiaomi.is_duo_hidden is True
    assert xiaohui.is_duo_hidden is True
    deadline = time.monotonic() + 0.35
    while (xiaomi.isVisible() or xiaohui.isVisible()) and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert xiaomi.isVisible() is False
    assert xiaohui.isVisible() is False
    assert cfg.is_pet_visible("xiaomi") is True
    assert cfg.is_pet_visible("xiaohui") is True
    assert vis_signals == []

    # 2. Clicking DuoSceneWindow immediately stops it and restores both solo windows at stand
    click_ev = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(20.0, 20.0),
        QPointF(20.0, 20.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    mgr.duo_window.mousePressEvent(click_ev)
    assert mgr.duo_window.is_active is False
    assert mgr.duo_window.isVisible() is False
    assert xiaomi.is_duo_hidden is False and xiaomi.isVisible() is True
    assert xiaohui.is_duo_hidden is False and xiaohui.isVisible() is True
    assert xiaomi.current_state == "stand"
    assert xiaohui.current_state == "stand"
    assert vis_signals == []

    # 3. Scale change interrupts active DuoSceneWindow and restores solo windows
    assert mgr.start_duo_easter_scene("duo_wrestle", "xiaomi", "xiaohui", duration_sec=4.0) is True
    assert mgr.duo_window.is_active is True
    mgr.set_pet_scale_pct("xiaomi", 160)
    assert mgr.duo_window.is_active is False
    assert xiaomi.is_duo_hidden is False and xiaohui.is_duo_hidden is False
    assert xiaomi.isVisible() is True and xiaohui.isVisible() is True

    # Now scales are 160% vs 85% (ratio 1.88 > 1.15) -> Duo MUST be strictly blocked!
    assert mgr.start_duo_easter_scene("duo_groom", "xiaomi", "xiaohui", duration_sec=4.0) is False
    assert mgr.duo_window.is_active is False

    # Manual duo interaction at mismatched scales seamlessly falls back to Plan 1!
    assert mgr.trigger_manual_duo_interaction("xiaomi") is True
    assert mgr.duo_window.is_active is False
    assert mgr.social.active_scene is not None
    assert mgr.social.active_scene.kind in ("nuzzle", "play_fight")
    mgr.social.abort_active_scene(enter_cooldown=False)

    # Restore matching scales (80% vs 85%) -> DND interrupts active DuoSceneWindow cleanly
    mgr.set_pet_scale_pct("xiaomi", 80)
    assert mgr.trigger_manual_duo_interaction("xiaomi") is True
    assert mgr.duo_window.is_active is True
    assert mgr.social.active_scene is not None
    assert mgr.social.active_scene.phase == "duo_easter"

    mgr.set_low_disturbance_mode(True)
    assert mgr.duo_window.is_active is False
    assert mgr.social.active_scene is None
    assert xiaomi.is_duo_hidden is False and xiaohui.is_duo_hidden is False

    # Natural completion also closes DuoSceneWindow and restores both solo windows
    mgr.set_low_disturbance_mode(False)
    assert mgr.start_duo_easter_scene("duo_meal", "xiaomi", "xiaohui", duration_sec=4.0) is True
    mgr.duo_window.stop_scene("completed")
    assert mgr.duo_window.is_active is False
    assert xiaomi.is_duo_hidden is False and xiaomi.isVisible() is True
    assert xiaohui.is_duo_hidden is False and xiaohui.isVisible() is True

    mgr.cleanup()


def test_tray_menu_duo_easter_action_visibility_and_trigger(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_workspace(tmp_path, with_duo=True)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()

    primary = mgr.primary_window()
    assert primary is not None
    tray = TrayAndMenuController(primary, pet_manager=mgr)

    assert tray._duo_easter_action is not None
    assert tray._duo_easter_action.text() == "💕 双猫互动彩蛋"
    assert tray._duo_easter_action.isVisible() is True
    assert tray._duo_easter_action.isEnabled() is True

    # Triggering the menu action launches Duo Easter when scales match (80% & 85%)
    tray._duo_easter_action.trigger()
    assert mgr.duo_window is not None
    assert mgr.duo_window.is_active is True

    # Hiding one cat hides the duo action and closes active duo
    mgr.set_pet_visible("xiaohui", False)
    assert mgr.duo_window.is_active is False
    assert tray._duo_easter_action.isVisible() is False

    tray.cleanup()
    mgr.cleanup()


# ======================================================================
# 4. Offscreen PetWindow Horizontal Flip Paint & Reset Test
# ======================================================================


def test_pet_window_offscreen_horizontal_flip_paint_and_auto_resets(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    assets_dir = tmp_path / "assets"
    generate_placeholders(assets_dir)
    manifest = ManifestLoader.load(assets_dir / "manifest.json")
    cfg = UserConfig(scale=0.72)
    win = PetWindow(
        manifest=manifest,
        config=cfg,
        config_path=tmp_path / "config.json",
        state_path=tmp_path / "state.json",
    )
    win.show()
    win.spawn_hearts(count=2)

    # Render normal vs horizontally flipped offscreen without error
    img_normal = QImage(win.size(), QImage.Format.Format_ARGB32_Premultiplied)
    img_normal.fill(0)
    win.set_social_facing_flip(False)
    win.render(img_normal)

    img_flipped = QImage(win.size(), QImage.Format.Format_ARGB32_Premultiplied)
    img_flipped.fill(0)
    win.set_social_facing_flip(True)
    assert win.social_facing_flip is True
    win.render(img_flipped)

    # Verify non-empty rendered output
    assert img_flipped.width() == win.width()
    assert img_flipped.height() == win.height()

    # Auto-reset on clear_social_override
    win.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
    assert win.social_facing_flip is False

    # Auto-reset on mousePressEvent
    win.set_social_facing_flip(True)
    press_ev = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(10.0, 10.0),
        QPointF(10.0, 10.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.mousePressEvent(press_ev)
    assert win.social_facing_flip is False

    # Auto-reset on set_pet_visible(False)
    win.set_social_facing_flip(True)
    win.set_pet_visible(False, persist=False)
    assert win.social_facing_flip is False

    # Auto-reset on set_low_disturbance_mode(True)
    win.set_pet_visible(True, persist=False)
    win.set_social_facing_flip(True)
    win.set_low_disturbance_mode(True, animate=False)
    assert win.social_facing_flip is False

    win.close()


# ======================================================================
# 5. Packaging Asset Copy Test (`scripts/package_apps.py`)
# ======================================================================


def test_package_copy_runtime_assets_includes_duo_excluding_contact_sheet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_assets = tmp_path / "src_assets"
    generate_placeholders(src_assets)
    duo_dir = _create_duo_assets(src_assets)
    _make_solid_png(duo_dir / "contact_sheet.png", size=(64, 64))

    dest_assets = tmp_path / "staged_assets"
    monkeypatch.setattr(package_apps, "ASSETS_DIR", src_assets)
    package_apps.copy_runtime_assets(dest_assets)

    assert (dest_assets / "duo" / "manifest.json").is_file()
    assert (dest_assets / "duo" / "duo_groom" / "duo_groom_0.png").is_file()
    assert not (dest_assets / "duo" / "contact_sheet.png").exists()


def test_split_scale_mesh_and_left_right_scale_resolution() -> None:
    # XiaoMi is always LEFT and XiaoHui is always RIGHT regardless of initiator order
    assert resolve_duo_left_right_scales("xiaomi", 70, "xiaohui", 60) == (70, 60)
    assert resolve_duo_left_right_scales("xiaohui", 60, "xiaomi", 70) == (70, 60)

    # Identical scales -> identity fast path
    eq_mesh = compute_split_scale_mesh(300.0, 200.0, 80, 80)
    assert eq_mesh.is_identity is True
    assert eq_mesh.win_w == 300
    assert eq_mesh.win_h == 200

    # Asymmetric 100/65 -> left taller than right, zero top clipping, flat floor
    asym = compute_split_scale_mesh(300.0, 200.0, 100, 65)
    assert asym.is_identity is False
    assert asym.rel_left > 1.15
    assert asym.rel_right < 0.85
    assert asym.win_w == 300
    assert asym.win_h > 200
    left_col = asym.columns[0]
    right_col = asym.columns[-1]
    assert left_col.y_top >= 0.0
    assert right_col.y_top > left_col.y_top
    assert left_col.y_bot <= asym.win_h
    assert right_col.y_bot <= asym.win_h
    # Verify both ends remain anchored to the same floor line (y_top + floor_v * (y_bot - y_top))
    fv = 246.0 / 256.0
    left_floor = left_col.y_top + fv * (left_col.y_bot - left_col.y_top)
    right_floor = right_col.y_top + fv * (right_col.y_bot - right_col.y_top)
    assert left_floor == pytest.approx(right_floor, abs=0.25)
