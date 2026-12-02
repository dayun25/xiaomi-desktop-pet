"""Offscreen unit tests for Block 02: transitions, micro-look, minute-scale rhythm, and edge hiding."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

from app.behaviors import BehaviorDecision, BehaviorScheduler
from app.config import UserConfig
from app.models import EASTER_STATE_NAMES, ManifestLoader, PetManifest, PetState
from app.motion_graph import MULTI_HUB_TRANSITION_EDGES, expand_multi_hub_manifest_entries
from app.pet_window import PetWindow
from app.tray_and_tools import TrayAndMenuController


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_png(path: Path, size: int = 32, color: tuple[int, int, int, int] = (180, 150, 130, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(QColor(*color))
    assert img.save(str(path), "PNG")


def _write_animated_rgba_webp(
    path: Path,
    frame_specs: list[tuple[int, int, tuple[int, int, int, int]]],
    *,
    size: int = 32,
    duration_ms: int = 42,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames: list[Image.Image] = []
    for x, y, rgba in frame_specs:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        for dx in range(4):
            for dy in range(4):
                img.putpixel((x + dx, y + dy), rgba)
        frames.append(img)
    frames[0].save(
        str(path),
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        lossless=True,
        kmax=1,
    )


def _build_v1_manifest(root: Path) -> PetManifest:
    assets_dir = root / "v1_assets"
    states: dict[str, Any] = {}
    for idx, (name, loop, vx) in enumerate(
        (
            ("stand", True, 0.0),
            ("walk_left", True, -45.0),
            ("walk_right", True, 45.0),
            ("patpat", False, 0.0),
            ("sleep", True, 0.0),
            ("drag", True, 0.0),
            ("fall", True, 0.0),
            ("feed", False, 0.0),
            ("sulk", False, 0.0),
            ("easter_sploot", True, 0.0),
            ("easter_belly", True, 0.0),
            ("easter_pillow", True, 0.0),
        )
    ):
        frames: list[str] = []
        for fi in range(3):
            rel = f"sprites/{name}/{name}_{fi}.png"
            _write_png(
                assets_dir / rel,
                size=48,
                color=((70 + idx * 14) % 255, (90 + fi * 45) % 255, 160, 255),
            )
            frames.append(rel)
        states[name] = {
            "label": name,
            "frames": frames,
            "fps": 6.0,
            "loop": loop,
            "repeat": 1,
            "anchor_offset": [0, 0],
            "move_vx": vx,
        }
    manifest_path = assets_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": 1,
                "pet_name": "小咪",
                "canvas_size": [256, 256],
                "default_scale": 0.72,
                "states": states,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return ManifestLoader.load(manifest_path)


def _build_v2_multi_hub_manifest(root: Path) -> PetManifest:
    assets_dir = root / "v2_assets"
    base_states = [
        ("stand", True, 0.0, [0.5, 0.35]),
        ("walk_right", True, 45.0, [0.55, 0.35]),
        ("sleep", True, 0.0, [0.5, 0.5]),
        ("patpat", False, 0.0, [0.5, 0.35]),
        ("feed", False, 0.0, [0.5, 0.35]),
        ("sulk", False, 0.0, [0.5, 0.35]),
        ("drag", True, 0.0, [0.5, 0.3]),
        ("fall", True, 0.0, [0.5, 0.35]),
        ("easter_sploot", True, 0.0, [0.5, 0.45]),
        ("easter_belly", True, 0.0, [0.5, 0.45]),
        ("easter_pillow", True, 0.0, [0.5, 0.45]),
    ]
    states_payload: dict[str, Any] = {}
    for idx, (name, loop, vx, anchor) in enumerate(base_states):
        rel = f"clips/{name}.webp"
        _write_animated_rgba_webp(
            assets_dir / rel,
            [
                (2, 2, ((50 + idx * 17) % 255, 110, 170, 255)),
                (8, 2, ((50 + idx * 17) % 255, 170, 110, 255)),
                (14, 2, (110, (50 + idx * 17) % 255, 200, 255)),
            ],
            size=32,
        )
        states_payload[name] = {
            "label": name,
            "clip": rel,
            "fps": 24.0,
            "frame_count": 3,
            "loop": loop,
            "move_vx": vx,
            "face_anchor": anchor,
        }
    states_payload["walk_left"] = {
        "label": "walk_left",
        "mirror_of": "walk_right",
        "move_vx": -45.0,
    }

    base_transitions: dict[str, dict[str, Any]] = {}
    for idx, edge in enumerate(MULTI_HUB_TRANSITION_EDGES):
        rel = f"clips/transitions/{edge.from_state}_to_{edge.to_state}.webp"
        _write_animated_rgba_webp(
            assets_dir / rel,
            [
                (2, 6, ((40 + idx * 15) % 255, 30, 30, 255)),
                (8, 6, (30, (40 + idx * 15) % 255, 30, 255)),
                (14, 6, (30, 30, (40 + idx * 15) % 255, 255)),
            ],
            size=32,
        )
        base_transitions[edge.key] = {
            "from_state": edge.from_state,
            "to_state": edge.to_state,
            "clip": rel,
            "fps": 24.0,
            "frame_count": 3,
            "interruptible": edge.interruptible,
            "weight": edge.weight,
        }

    expanded = expand_multi_hub_manifest_entries(base_transitions)
    manifest_path = assets_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": 2,
                "pet_name": "小灰",
                "canvas_size": [256, 256],
                "default_scale": 0.72,
                "states": states_payload,
                "transitions": expanded,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return ManifestLoader.load(manifest_path)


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
# 1. UserConfig New Fields Tests
# ---------------------------------------------------------------------------


def test_user_config_new_motion_and_edge_fields(tmp_path: Path) -> None:
    cfg = UserConfig()
    assert cfg.state_duration_scale == pytest.approx(1.0)
    assert cfg.micro_look_enabled is True
    assert cfg.edge_hide_enabled is True
    assert cfg.social_interactions_enabled is True

    # Out-of-bounds clamping & invalid types
    low = UserConfig(state_duration_scale=0.001)
    assert low.state_duration_scale == pytest.approx(0.02)
    high = UserConfig(state_duration_scale=99.0)
    assert high.state_duration_scale == pytest.approx(5.0)
    invalid = UserConfig.from_dict(
        {
            "state_duration_scale": float("nan"),
            "micro_look_enabled": "yes",
            "edge_hide_enabled": 0,
            "social_interactions_enabled": None,
        }
    )
    assert invalid.state_duration_scale == pytest.approx(1.0)
    assert invalid.micro_look_enabled is True
    assert invalid.edge_hide_enabled is True
    assert invalid.social_interactions_enabled is True

    # Round-trip save / load
    cfg_path = tmp_path / "config.json"
    custom = UserConfig(
        state_duration_scale=0.25,
        micro_look_enabled=False,
        edge_hide_enabled=False,
        social_interactions_enabled=False,
    )
    custom.save(cfg_path)
    reloaded = UserConfig.load(cfg_path)
    assert reloaded == custom
    assert reloaded.state_duration_scale == pytest.approx(0.25)
    assert reloaded.micro_look_enabled is False
    assert reloaded.edge_hide_enabled is False
    assert reloaded.social_interactions_enabled is False


# ---------------------------------------------------------------------------
# 2. Minute-Scale Behavior Rhythm & Duration Scaling Tests
# ---------------------------------------------------------------------------


def test_minute_scale_state_durations_and_scale_multiplier() -> None:
    scheduler = BehaviorScheduler(rng=random.Random(123), duration_scale=1.0)
    normal_pet = PetState(hunger=80, mood=75)
    hungry_pet = PetState(hunger=20, mood=50)

    # Returning from non-stand to stand uses minute-scale stand range [90, 210]
    for _ in range(40):
        d = scheduler.next_decision("sleep", normal_pet)
        assert d.next_state == "stand"
        assert 90.0 <= d.duration_sec <= 210.0

    # Check direct sampling ranges at scale=1.0
    for _ in range(40):
        assert 90.0 <= scheduler.sample_state_duration("stand") <= 210.0
        assert 180.0 <= scheduler.sample_state_duration("sleep", is_hungry=False) <= 420.0
        assert 260.0 <= scheduler.sample_state_duration("sleep", is_hungry=True) <= 420.0
        for easter in EASTER_STATE_NAMES:
            assert 120.0 <= scheduler.sample_state_duration(easter) <= 300.0
        assert 120.0 <= scheduler.sample_state_duration("edge_hide_left") <= 360.0
        assert 120.0 <= scheduler.sample_state_duration("edge_hide_right") <= 360.0
        assert 8.0 <= scheduler.sample_state_duration("walk_left") <= 20.0
        assert 8.0 <= scheduler.sample_state_duration("walk_right") <= 20.0
        assert 25.0 <= scheduler.edge_peek_interval_sec() <= 55.0
        assert 2.0 <= scheduler.edge_peek_duration_sec() <= 3.0
        # Interactive states stay short regardless of scale
        for short_st in ("patpat", "feed", "sulk"):
            assert 1.5 <= scheduler.sample_state_duration(short_st) <= 3.5

    # Hungry sleep decisions are biased to [260, 420]
    sleep_durs = [
        d.duration_sec
        for d in (scheduler.next_decision("stand", hungry_pet) for _ in range(100))
        if d.next_state == "sleep"
    ]
    assert sleep_durs
    assert all(260.0 <= dur <= 420.0 for dur in sleep_durs)

    # Scaling down to 0.1 scales autonomous durations proportionally, keeping interactive states short
    scheduler.set_duration_scale(0.1)
    assert scheduler.duration_scale == pytest.approx(0.1)
    for _ in range(40):
        assert 9.0 <= scheduler.sample_state_duration("stand") <= 21.0
        assert 18.0 <= scheduler.sample_state_duration("sleep") <= 42.0
        assert 12.0 <= scheduler.sample_state_duration("easter_sploot") <= 30.0
        assert 12.0 <= scheduler.sample_state_duration("edge_hide_left") <= 36.0
        assert 0.8 <= scheduler.sample_state_duration("walk_right") <= 2.0
        assert 2.5 <= scheduler.edge_peek_interval_sec() <= 5.5
        assert 2.0 <= scheduler.edge_peek_duration_sec() <= 3.0
        assert 1.5 <= scheduler.sample_state_duration("patpat") <= 3.5


# ---------------------------------------------------------------------------
# 3. Transition Queue, Interrupts, Loop-Close Wait & Crossfade Fallback Tests
# ---------------------------------------------------------------------------


def test_v2_transition_queue_playback_interrupt_and_loop_close(
    qapp: QApplication, tmp_path: Path
) -> None:
    manifest = _build_v2_multi_hub_manifest(tmp_path)
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        assert window._anim_timer.timerType() == Qt.TimerType.PreciseTimer
        # Move to sleep first via direct 1-hop transition (stand -> sleep: 3 frames)
        window.set_state("sleep")
        assert window.is_transitioning is True
        assert window.pending_target_state == "sleep"
        for _ in range(3):
            window.advance_frame()
        assert window.is_transitioning is False
        assert window.current_state == "sleep"

        # An unreflected sleeper rises into walk_right and uses the authored turn.
        window.set_state("walk_left")
        assert window.is_transitioning is True
        assert window.pending_target_state == "walk_left"
        first_step = window.active_transition_step
        assert first_step is not None
        assert first_step.from_state == "sleep"
        assert first_step.to_state in ("stand", "easter_sploot")

        # Advance 3 frames to complete step 0 and enter step 1
        for _ in range(3):
            assert not window.grab().isNull()
            window.advance_frame()

        second_step = window.active_transition_step
        assert window.is_transitioning is True
        assert second_step is not None
        assert second_step.from_state == first_step.to_state
        assert second_step.to_state == "walk_right"
        assert second_step.mirror is False

        for _ in range(3):
            window.advance_frame()
        assert window.active_transition_step.spec.key == "walk_left->walk_right"
        assert window.active_transition_step.reverse
        for _ in range(3):
            assert not window.grab().isNull()
            window.advance_frame()

        assert window.is_transitioning is False
        assert window.active_transition_step is None
        assert window.pending_target_state is None
        assert window.current_state == "walk_left"

        # 2. Interrupting mid-transition with user pat() clears queue immediately
        window.set_state("sleep")
        assert window.is_transitioning is True
        window.pat()
        assert window.is_transitioning is False
        assert window.pending_target_state is None
        assert window.current_state == "patpat"
        assert window.is_crossfading is True

        # Return to stand, start transition to sleep, then interrupt with drag
        window.set_state("stand")
        window.set_state("sleep")
        assert window.is_transitioning is True
        window.set_state("drag", interrupt=True)
        assert window.is_transitioning is False
        assert window.current_state == "drag"
        assert window.is_crossfading is True

        # 3. Autonomous switch (interrupt=False) waits for loop close at frame 0
        window.set_state("stand")
        assert window.current_state == "stand"
        window.advance_frame()  # frame_index -> 1 (out of 3)
        window.set_state("sleep", interrupt=False)
        assert window.is_waiting_loop_close is True
        assert window.is_transitioning is False
        assert window.current_state == "stand"

        window.advance_frame()  # frame_index -> 2
        assert window.is_waiting_loop_close is True
        window.advance_frame()  # wraps to 0 -> triggers queued transition
        assert window.is_waiting_loop_close is False
        assert window.is_transitioning is True
        assert window.pending_target_state == "sleep"

        # Complete transition and also test 180ms loop-close timeout path
        for _ in range(3):
            window.advance_frame()
        assert window.current_state == "sleep"
        window.advance_frame()  # frame_index -> 1
        window.set_state("stand", interrupt=False)
        assert window.is_waiting_loop_close is True
        window._on_loop_close_timeout()
        assert window.is_waiting_loop_close is False
        assert window.is_transitioning is True
        assert window.pending_target_state == "stand"
    finally:
        window.close()


def test_transition_draw_and_interrupt_share_directed_anchor(qapp, tmp_path):
    _build_v2_multi_hub_manifest(tmp_path)
    path = tmp_path / "v2_assets" / "manifest.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    anchors = {
        "stand": (5, 2), "walk_left": (-6, 9), "walk_right": (8, -4),
        "sleep": (6, 6), "easter_sploot": (-2, -2),
    }
    for state, offset in anchors.items():
        payload["states"][state]["anchor_offset"] = offset
    edge = payload["transitions"]["stand->sleep"]
    clip = path.parent / edge["clip"]
    with Image.open(clip) as image:
        frame = image.convert("RGBA")
    frame.save(clip, lossless=True)
    edge["frame_count"] = 1
    path.write_text(json.dumps(payload), encoding="utf-8")
    window = PetWindow(ManifestLoader.load(path), config=UserConfig(micro_look_enabled=False),
                       config_path=tmp_path / "config.json", state_path=tmp_path / "state.json")

    def pixels(pixmap):
        return pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)

    def assert_frame(offset):
        sprite, anchor = window._capture_current_frame()
        assert anchor == offset
        actual = window.grab()
        expected = QPixmap(actual.size())
        expected.setDevicePixelRatio(actual.devicePixelRatio())
        expected.fill(Qt.GlobalColor.transparent)
        painter = QPainter(expected)
        width = round(sprite.width() / sprite.devicePixelRatio())
        height = round(sprite.height() / sprite.devicePixelRatio())
        painter.drawPixmap((window.width() - width) // 2 + round(offset[0] * window.scale),
                           window.height() - height + round(offset[1] * window.scale), sprite)
        painter.end()
        assert pixels(actual) == pixels(expected)

    try:
        window.show()
        window.set_state("sleep")
        assert_frame(anchors["stand"])  # single-frame edge
        window.advance_frame()
        assert_frame(anchors["sleep"])

        window.set_state("walk_left")
        hops = []
        while window.active_transition_step:
            step = window.active_transition_step
            hops.append((step.from_state, step.to_state))
            count = window.frame_store.frame_count(step.spec)
            start, end = anchors[step.from_state], anchors[step.to_state]
            for i in range(count):
                fraction = i / max(1, count - 1)
                assert_frame(tuple(s + fraction * (e - s) for s, e in zip(start, end)))
                window.advance_frame()
        assert len(hops) == 3 and hops[-1] == ("walk_right", "walk_left")
        assert_frame(anchors["walk_left"])

        window.set_state("stand")  # reverse + mirror of stand -> walk_right
        assert window.active_transition_step.reverse and window.active_transition_step.mirror
        assert_frame(anchors["walk_left"])
        window.advance_frame()
        assert_frame((-0.5, 5.5))
        before = pixels(window.grab())
        window.trigger_easter_egg("easter_belly")
        assert window.is_crossfading and window._crossfade_from_anchor == (-0.5, 5.5)
        assert pixels(window.grab()) == before
    finally:
        window.close()


def _asymmetric_manifest(root: Path) -> PetManifest:
    # Each state has a unique silhouette and a coloured tip exclusively on its left.
    states, images = {}, {}
    for i, name in enumerate(("stand", "walk_right", "easter_sploot", "sleep", "easter_belly",
                              "easter_pillow", "drag", "fall", "patpat", "feed", "sulk")):
        im = Image.new("RGBA", (40, 40))
        draw = ImageDraw.Draw(im)
        draw.rectangle((5, 10 + i, 22, 30), fill=(110, 130, 70, 255))
        draw.rectangle((4, 5 + i, 8, 15 + i), fill=(200, 20, 10, 255))
        if name == "drag":
            im = images["stand"].copy()  # permits a genuine single-frame stand -> drag edge
        images[name] = im
        im.save(root / f"{name}.webp", lossless=True)
        states[name] = {"clip": f"{name}.webp", "frame_count": 1, "fps": 24, "loop": True}
    images["walk_left"] = images["walk_right"].transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    states["walk_left"] = {"mirror_of": "walk_right", "move_vx": -45}
    edges = {}
    for edge in MULTI_HUB_TRANSITION_EDGES:
        rel = f"{edge.from_state}_{edge.to_state}.webp"
        frames = [images[edge.from_state]]
        if edge.to_state != "drag":
            frames.append(images[edge.to_state])
        frames[0].save(root / rel, save_all=True, append_images=frames[1:], duration=42, lossless=True)
        edges[edge.key] = {"clip": rel, "frame_count": len(frames), "fps": 24}
    path = root / "manifest.json"
    path.write_text(json.dumps({"version": 2, "canvas_size": [40, 40], "states": states,
                                "transitions": expand_multi_hub_manifest_entries(edges)}), encoding="utf-8")
    return ManifestLoader.load(path)


@pytest.mark.parametrize("asset", ["asymmetric", "xiaohui"])
def test_window_oriented_video_seams(qapp, tmp_path, asset):
    if asset == "xiaohui":
        path = Path(__file__).resolve().parents[1] / "build/xiaohui-colab/final/manifest.json"
        if not path.is_file():
            pytest.skip("real XiaoHui v2 build unavailable")
        manifest = ManifestLoader.load(path)
    else:
        manifest = _asymmetric_manifest(tmp_path)
    window = PetWindow(manifest, config=UserConfig(micro_look_enabled=False),
                       config_path=tmp_path / "config.json", state_path=tmp_path / "state.json")
    errors = []

    def screen_pixels():
        image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
        return Image.frombytes("RGBA", (image.width(), image.height()),
                               image.constBits().asstring(image.sizeInBytes()), "raw", "RGBA", image.bytesPerLine())

    def seam(before, label):
        after = screen_pixels()
        alpha = before.getchannel("A")
        assert ImageChops.difference(alpha, after.getchannel("A")).getbbox() is None, label
        diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
        error = sum(ImageStat.Stat(diff, alpha.point(lambda a: 255 if a > 32 else 0)).mean) / 3
        assert error <= 4, (label, error)
        errors.append(error)

    def pose(expected_state, reflected):
        assert window.current_state == expected_state
        sprite, _ = window._capture_current_frame()
        expected = window.frame_store.get_pixmap(
            manifest.states[expected_state], 0, (sprite.width(), sprite.height()), mirror=reflected
        )
        assert sprite.toImage() == expected.toImage(), (expected_state, reflected)

    def play(target, reflected):
        before = screen_pixels()
        window.set_state(target)
        assert window.is_transitioning and not window.is_crossfading
        seam(before, target + " start")
        route = []
        while window.active_transition_step:
            step = window.active_transition_step
            route.append((step.from_state, step.to_state))
            for _ in range(window.frame_store.frame_count(step.spec) - 1):
                window.advance_frame()
            end = screen_pixels()
            window.advance_frame()
            seam(end, step.to_state + " end")
        pose(target, reflected)
        return route

    try:
        window.show()
        for hub in ("stand", "easter_sploot"):
            if window.current_state != hub:
                play(hub, False)
            assert play("walk_left", False) == [(hub, "walk_right"), ("walk_right", "walk_left")]
            assert play(hub, True) == [("walk_left", hub)]
            assert play("walk_left", False) == [(hub, "walk_left")]
            play(hub, True)
            play("sleep", True)
            play("easter_belly", True)
            play("easter_pillow", True)
            play("stand", True)
            assert play("walk_right", False) == [("stand", "walk_left"), ("walk_left", "walk_right")]
            play("stand", False)

        play("walk_left", False)
        play("stand", True)
        play("drag", True)
        window.start_fall()
        window.step_physics(0.001)
        if not window.is_transitioning:
            window.step_physics(0.02)
        while window.is_transitioning:
            window.advance_frame()
        pose("stand", True)

        window.set_state("sleep")
        window.advance_frame()
        snapshot = window._capture_current_frame()
        window.feed()
        assert window.is_crossfading and window._crossfade_from_pixmap.toImage() == snapshot[0].toImage()
        pose("feed", True)
        window.pat()
        pose("patpat", True)
        window.set_state("walk_right")
        assert window.is_crossfading and window.is_transitioning
        window.step_physics(0.2)
        assert window.active_transition_step.to_state == "walk_left"
        while window.active_transition_step.to_state != "walk_right":
            window.advance_frame()
        window.set_state("walk_right")  # repeated input cannot skip the physical turn
        assert window.active_transition_step.spec.key == "walk_left->walk_right"
        while window.is_transitioning:
            window.advance_frame()
        pose("walk_right", False)

        # Interrupt each end of the actual turn. The frozen frame and the new
        # non-directional pose both retain the orientation seen at that instant.
        for near_end in (False, True):
            window.set_state("walk_left")
            assert window.active_transition_step.spec.key == "walk_left->walk_right"
            if near_end:
                for _ in range(window._transition_frame_count - 1):
                    window.advance_frame()
            frozen = window._capture_current_frame()[0].toImage()
            window.pat()
            assert window._crossfade_from_pixmap.toImage() == frozen
            pose("patpat", near_end)
            if not near_end:
                window.set_state("walk_right")
                window.step_physics(0.18)
        print(f"{asset}: {len(errors)} window seams, identical alpha, max body RGB MAE {max(errors):.3f}")
    finally:
        window.close()


def test_v1_crossfade_squash_stretch_and_walk_ramp(qapp: QApplication, tmp_path: Path) -> None:
    manifest = _build_v1_manifest(tmp_path)
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        window.set_state("sleep")
        assert window.current_state == "sleep"
        assert window.is_transitioning is False
        assert window.is_crossfading is True
        assert window.crossfade_progress == pytest.approx(0.0)

        # Mid-crossfade & squash-stretch pulse
        window.step_physics(0.09)
        assert window.is_crossfading is True
        assert 0.3 < window.crossfade_progress < 0.8
        sx, sy = window.squash_stretch_scale
        assert 0.94 <= sx <= 1.06
        assert 0.94 <= sy <= 1.06
        assert sx > 1.0 and sy < 1.0
        rendered = window.grab()
        assert not rendered.isNull()

        # After 180ms total, both crossfade and squash finish cleanly
        window.step_physics(0.12)
        assert window.is_crossfading is False
        assert window.squash_stretch_scale == pytest.approx((1.0, 1.0))

        # Walk speed ramps smoothly over 0.25s
        avail = window._current_screen_geometry()
        mid_x = avail.left() + max(100, avail.width() // 2)
        window._set_position(mid_x, window._ground_y_for(avail))
        window.set_state("walk_right", autonomous_duration_sec=10.0)
        x0 = window._pos_x
        window.step_physics(0.02)
        first_step_dx = window._pos_x - x0
        for _ in range(15):
            window.step_physics(0.02)
        x_before_full = window._pos_x
        window.step_physics(0.02)
        full_step_dx = window._pos_x - x_before_full
        assert 0.0 < first_step_dx < full_step_dx
    finally:
        window.close()


# ---------------------------------------------------------------------------
# 4. Light 2.5D Micro-Look Tests
# ---------------------------------------------------------------------------


def test_micro_look_tracks_cursor_and_custom_target_within_bounds(
    qapp: QApplication, tmp_path: Path
) -> None:
    manifest = _build_v2_multi_hub_manifest(tmp_path)
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72, micro_look_enabled=True),
        pet_state=PetState(),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        assert window.current_state == "stand"

        # Track far right-down cursor -> positive angle & offsets strictly clamped
        far_right = QPointF(window.x() + 2000.0, window.y() + 1500.0)
        for _ in range(40):
            angle, ox, oy, breath = window.step_micro_look(0.05, cursor_global_pos=far_right)
            assert -3.2 <= angle <= 3.2
            assert -3.0 <= ox <= 3.0
            assert -3.0 <= oy <= 3.0
            assert 0.988 <= breath <= 1.012

        angle, ox, oy, _ = window.micro_look_state
        assert angle > 1.5
        assert ox > 1.5
        assert oy > 1.5
        assert not window.grab().isNull()

        # set_look_target overrides cursor (simulate companion cat on the far left)
        far_left_cat = QPointF(window.x() - 2000.0, window.y() - 1200.0)
        window.set_look_target(far_left_cat)
        for _ in range(45):
            angle, ox, oy, breath = window.step_micro_look(0.05, cursor_global_pos=far_right)
            assert -3.2 <= angle <= 3.2
            assert -3.0 <= ox <= 3.0
            assert -3.0 <= oy <= 3.0
            assert 0.988 <= breath <= 1.012
        assert window.micro_look_state[0] < -1.5
        assert window.micro_look_state[1] < -1.5
        assert window.micro_look_state[2] < -1.5

        # Disabling micro-look smoothly decays back to exact (0, 0, 0, 1.0)
        window.set_micro_look_enabled(False, persist=True)
        for _ in range(60):
            window.step_micro_look(0.05, cursor_global_pos=far_right)
        assert window.micro_look_state == pytest.approx((0.0, 0.0, 0.0, 1.0))
        assert UserConfig.load(tmp_path / "data" / "config.json").micro_look_enabled is False
    finally:
        window.close()


# ---------------------------------------------------------------------------
# 5. Edge Hiding, Peek-a-Boo & Corner Cozy Tests
# ---------------------------------------------------------------------------


def test_edge_hide_drag_snap_hover_peek_click_popout_and_corner_cozy(
    qapp: QApplication, tmp_path: Path
) -> None:
    manifest = _build_v1_manifest(tmp_path)
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72, edge_hide_enabled=True),
        pet_state=PetState(),
        scheduler=BehaviorScheduler(
            available_states=manifest.states.keys(),
            rng=random.Random(7),
            duration_scale=1.0,
            edge_hide_enabled=True,
        ),
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    try:
        window.show()
        avail = window._current_screen_geometry()
        w = window.width()

        # 1. enter_edge_hide("left") / ("right") hides 48%-56% off-screen
        window.enter_edge_hide("left")
        assert window.current_state == "edge_hide_left"
        assert window.is_edge_hidden is True
        hidden_left_frac = (avail.left() - window.x()) / float(w)
        assert 0.48 <= hidden_left_frac <= 0.56

        window.enter_edge_hide("right")
        assert window.current_state == "edge_hide_right"
        hidden_right_frac = ((window.x() + w) - (avail.right() + 1)) / float(w)
        assert 0.48 <= hidden_right_frac <= 0.56

        # 2. Hover triggers edge_peek_* + '?' particle; click pops back to safe zone + heart
        assert window.handle_edge_hover() is True
        assert window.current_state == "edge_peek_right"
        assert "question" in window.active_particle_kinds
        assert not window.grab().isNull()

        # Peek return timeout tucks back into edge_hide_right
        window._on_edge_peek_return_timeout()
        assert window.current_state == "edge_hide_right"

        # Single left-click pops back to desktop safe zone + stand + heart particles
        click_global = window.pos() + QPoint(20, 40)
        window.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(20, 40),
                click_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        window.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(20, 40),
                click_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert window.current_state == "stand"
        assert window.is_edge_hidden is False
        assert avail.left() <= window.x() <= avail.right() + 1 - w
        assert "heart" in window.active_particle_kinds

        # 3. Dragging to <= 24px from left screen edge snaps to edge_hide_left on release
        start_global = window.pos() + QPoint(50, 50)
        window.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(50, 50),
                start_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        # drag_offset is (w/2, h*0.28), so choose global_x such that new_top_left.x == avail.left() + 10
        drag_near_left = QPoint(avail.left() + 10 + round(w * 0.5), avail.top() + 200)
        window.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(50, 50),
                drag_near_left,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        assert window.current_state == "drag"
        window.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(50, 50),
                drag_near_left,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert window.current_state == "edge_hide_left"
        assert window.x() < avail.left()

        # Dragging to safe center releases into gravity fall (NOT edge hide)
        window.exit_edge_hide(spawn_hearts=False)
        center_start = window.pos() + QPoint(50, 50)
        window.mousePressEvent(
            _mouse_event(
                QEvent.Type.MouseButtonPress,
                QPoint(50, 50),
                center_start,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
            )
        )
        center_drop = QPoint(avail.left() + avail.width() // 2, avail.top() + 150)
        window.mouseMoveEvent(
            _mouse_event(
                QEvent.Type.MouseMove,
                QPoint(50, 50),
                center_drop,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )
        )
        window.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(50, 50),
                center_drop,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert window.current_state == "fall"

        # 4. Walk boundary helper with allow_edge_hide=True vs default False + smooth walk-in hide
        st_default, _ = BehaviorScheduler.resolve_walk_boundary("walk_left", -2.0, 180, 0, 1280)
        assert st_default == "walk_right"
        st_hide, _ = BehaviorScheduler.resolve_walk_boundary(
            "walk_left", -2.0, 180, 0, 1280, allow_edge_hide=True, hide_probability=1.0
        )
        assert st_hide == "edge_hide_left"

        # Smooth slide into edge hide during walk step_physics
        window.set_state("walk_left", autonomous_duration_sec=10.0)
        window._set_position(avail.left() + 1, window._ground_y_for(avail))
        # Seed RNG so next random() < 0.28 triggers edge hide on boundary contact
        window.scheduler.rng = random.Random(1)
        original_resolve = window.scheduler.resolve_walk_boundary
        window.scheduler.resolve_walk_boundary = (  # type: ignore[method-assign]
            lambda **kw: ("edge_hide_left", float(avail.left()))
        )
        window.step_physics(0.05)
        window.scheduler.resolve_walk_boundary = original_resolve  # type: ignore[method-assign]
        assert window.current_state == "edge_hide_left"
        for _ in range(30):
            window.step_physics(0.02)
        hidden_slide_frac = (avail.left() - window.x()) / float(w)
        assert 0.48 <= hidden_slide_frac <= 0.56
        window.exit_edge_hide(spawn_hearts=False)

        # 5. Corner Cozy: near corner (< 320px) walks to corner first, then sleeps
        plan = BehaviorScheduler.plan_corner_cozy("sleep", 140.0, 180, 0, 1280)
        assert plan == ("walk_left", 0.0)
        assert BehaviorScheduler.plan_corner_cozy("stand", 140.0, 180, 0, 1280) is None
        assert BehaviorScheduler.plan_corner_cozy("sleep", 550.0, 180, 0, 1280) is None

        window.set_state("stand")
        ground_y = window._ground_y_for(avail)
        window._set_position(avail.left() + 120, ground_y)
        # Force next autonomous decision to be "sleep"
        window.scheduler.next_decision = lambda _st, _ps: BehaviorDecision(  # type: ignore[method-assign]
            next_state="sleep",
            duration_sec=200.0,
        )
        window._on_autonomous_tick()
        assert window.current_state == "walk_left"

        for _ in range(250):
            if window.current_state == "sleep":
                break
            window.step_physics(0.02)
        assert window.current_state == "sleep"
        assert window.x() == avail.left()
    finally:
        window.close()


# ---------------------------------------------------------------------------
# 6. Tray & Context Menu Toggles Integration Tests
# ---------------------------------------------------------------------------


def test_tray_menu_edge_hide_and_micro_look_toggles(qapp: QApplication, tmp_path: Path) -> None:
    manifest = _build_v1_manifest(tmp_path)
    cfg_path = tmp_path / "data" / "config.json"
    window = PetWindow(
        manifest=manifest,
        config=UserConfig(scale=0.72),
        pet_state=PetState(),
        config_path=cfg_path,
        state_path=tmp_path / "data" / "state.json",
    )
    controller = TrayAndMenuController(window)
    try:
        window.show()
        assert controller._edge_hide_action.text() == "贴边躲藏（工作免打扰）"
        assert controller._edge_hide_action.isCheckable() is True
        assert controller._edge_hide_action.isChecked() is False

        assert controller._micro_look_action.text() == "视线跟随微动"
        assert controller._micro_look_action.isCheckable() is True
        assert controller._micro_look_action.isChecked() is True

        # Toggle edge hide ON via menu action
        controller._edge_hide_action.trigger()
        assert window.is_edge_hidden is True
        assert controller._edge_hide_action.isChecked() is True

        # Toggle edge hide OFF via menu action -> pops back to stand
        controller._edge_hide_action.trigger()
        assert window.is_edge_hidden is False
        assert window.current_state == "stand"
        assert controller._edge_hide_action.isChecked() is False

        # Toggle micro-look OFF via menu action -> updates and persists config
        controller._micro_look_action.trigger()
        assert window.config.micro_look_enabled is False
        assert controller._micro_look_action.isChecked() is False
        assert UserConfig.load(cfg_path).micro_look_enabled is False

        # Toggle micro-look back ON
        controller._micro_look_action.trigger()
        assert window.config.micro_look_enabled is True
        assert UserConfig.load(cfg_path).micro_look_enabled is True
    finally:
        controller.cleanup()
        window.close()
