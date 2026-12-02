"""Unit tests for Manifest v2, pure-PyQt6 WebP ClipFrameStore, and multi-hub MotionGraph."""

from __future__ import annotations

import ast
import json
import math
import os
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PyQt6.QtGui import QColor, QImage, QImageReader, QPixmap
from PyQt6.QtWidgets import QApplication

from app.animation_store import ClipFrameStore
from app.models import (
    ManifestLoader,
    PetManifest,
    StateSpec,
    TransitionSpec,
)
from app.motion_graph import (
    MULTI_HUB_TRANSITION_EDGES,
    SEATED_MICRO_STATES,
    MotionGraph,
    expand_multi_hub_manifest_entries,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_png(path: Path, size: int = 16, color: tuple[int, int, int, int] = (200, 120, 90, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(QColor(*color))
    assert img.save(str(path), "PNG")


def _write_animated_rgba_webp(
    path: Path,
    frame_specs: list[tuple[int, int, tuple[int, int, int, int]]],
    *,
    size: int = 16,
    duration_ms: int = 42,
) -> None:
    """Create a lossless animated RGBA WebP with transparent background and 1 marked 2x2 pixel block per frame."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames: list[Image.Image] = []
    for x, y, rgba in frame_specs:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        for dx in range(2):
            for dy in range(2):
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


def _write_manifest(assets_dir: Path, payload: dict[str, Any]) -> Path:
    assets_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = assets_dir / "manifest.json"
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


# ---------------------------------------------------------------------------
# 1. Manifest v1 Backward Compatibility & Edge Fallback Tests
# ---------------------------------------------------------------------------


def test_manifest_v1_real_assets_and_edge_fallbacks(tmp_path: Path) -> None:
    real_manifest_path = REPO_ROOT / "assets" / "manifest.json"
    real_manifest = ManifestLoader.load(real_manifest_path)

    assert real_manifest.version == 1
    assert real_manifest.transitions == ()
    assert real_manifest.transition_map() == {}
    assert real_manifest.get_transition("stand", "sleep") is None
    assert real_manifest.transition_by_key("stand->sleep") is None

    stand = real_manifest.resolve_state("stand")
    assert stand.name == "stand"
    assert stand.clip is None
    assert stand.mirror_of is None
    assert stand.face_anchor is None
    assert stand.frame_count == len(stand.frames) > 0

    # Edge hide/peek states gracefully fall back to stand on v1 assets
    for edge_state in ("edge_hide_left", "edge_hide_right", "edge_peek_left", "edge_peek_right"):
        assert real_manifest.resolve_state(edge_state).name == "stand"

    # When one side of edge_hide/edge_peek exists, the opposite side falls back to it first
    assets_dir = tmp_path / "v1_edge"
    _write_png(assets_dir / "sprites/sleep/s0.png")
    _write_png(assets_dir / "sprites/edge_hide_right/h0.png")
    _write_png(assets_dir / "sprites/edge_peek_left/p0.png")
    manifest_path = _write_manifest(
        assets_dir,
        {
            "version": 1,
            "pet_name": "测试猫",
            "states": {
                "sleep": {"label": "打盹", "frames": ["sprites/sleep/s0.png"]},
                "edge_hide_right": {"label": "右躲", "frames": ["sprites/edge_hide_right/h0.png"]},
                "edge_peek_left": {"label": "左探头", "frames": ["sprites/edge_peek_left/p0.png"]},
            },
        },
    )
    loaded = ManifestLoader.load(manifest_path)
    assert loaded.resolve_state("edge_hide_left").name == "edge_hide_right"
    assert loaded.resolve_state("edge_peek_right").name == "edge_peek_left"
    assert loaded.resolve_state("stand").name == "sleep"

    # Legacy positional StateSpec construction remains 100% compatible
    legacy_spec = StateSpec("stand", "发呆", (assets_dir / "sprites/sleep/s0.png",))
    assert legacy_spec.frame_count == 1
    assert legacy_spec.clip is None
    assert legacy_spec.mirror_of is None
    assert legacy_spec.face_anchor is None


# ---------------------------------------------------------------------------
# 2. Manifest v2 Parsing Tests (WebP clips, mirror_of, face_anchor, transitions)
# ---------------------------------------------------------------------------


def test_manifest_v2_clips_mirror_face_anchor_and_transitions_dict_and_list(tmp_path: Path) -> None:
    assets_dir = tmp_path / "v2_dict"
    _write_animated_rgba_webp(
        assets_dir / "clips/stand.webp",
        [(2, 2, (255, 0, 0, 255)), (4, 2, (0, 255, 0, 255))],
    )
    _write_animated_rgba_webp(
        assets_dir / "clips/walk_right.webp",
        [(2, 4, (200, 10, 10, 255)), (5, 4, (10, 200, 10, 255)), (8, 4, (10, 10, 200, 255))],
    )
    _write_animated_rgba_webp(
        assets_dir / "clips/transitions/stand_to_walk_right.webp",
        [(1, 1, (255, 80, 0, 255)), (6, 1, (0, 80, 255, 255))],
    )
    _write_png(assets_dir / "sprites/t_png/f0.png")
    _write_png(assets_dir / "sprites/t_png/f1.png")

    payload: dict[str, Any] = {
        "version": 2,
        "pet_name": "小灰",
        "canvas_size": [256, 256],
        "default_scale": 0.72,
        "states": {
            # Declared BEFORE walk_right to verify order-independent mirror resolution
            "walk_left": {
                "label": "向左散步",
                "mirror_of": "walk_right",
                "move_vx": -45.0,
            },
            "walk_left_fast": {
                "label": "快步向左",
                "mirror_of": "walk_right",
                "fps": 30.0,
                "anchor_offset": [-3, 1],
                "face_anchor": [0.4, 0.25],
                "move_vx": -60.0,
            },
            "walk_right": {
                "label": "向右散步",
                "clip": "clips/walk_right.webp",
                "fps": 24.0,
                "frame_count": 3,
                "anchor_offset": [2, -4],
                "face_anchor": [0.62, 0.31],
                "move_vx": 45.0,
            },
            "stand": {
                "label": "发呆",
                "clip": "clips/stand.webp",
                "fps": 24.0,
                "face_anchor": [1.5, 0.5],  # out of [0..1] -> parsed as None
            },
            # Invalid mirror states must be skipped safely
            "broken_missing_mirror": {"label": "缺失", "mirror_of": "does_not_exist"},
            "self_cycle": {"label": "自环", "mirror_of": "self_cycle"},
            "cycle_a": {"label": "环A", "mirror_of": "cycle_b"},
            "cycle_b": {"label": "环B", "mirror_of": "cycle_a"},
        },
        "transitions": {
            # Chained alias declared before its parent
            "walk_left->stand": {
                "from_state": "walk_left",
                "to_state": "stand",
                "reverse_of": "stand->walk_left",
            },
            "stand->walk_left": {
                "from": "stand",
                "to": "walk_left",
                "mirror_of": "stand->walk_right",
            },
            "stand->walk_right": {
                "from_state": "stand",
                "to_state": "walk_right",
                "clip": "clips/transitions/stand_to_walk_right.webp",
                "fps": 24.0,
                "frame_count": 2,
                "interruptible": True,
                "weight": 1.0,
            },
            "walk_right->stand": {
                "from_state": "walk_right",
                "to_state": "stand",
                "reverse_of": "stand->walk_right",
                "weight": 1.25,
            },
            "stand->sleep": {
                "from_state": "stand",
                "to_state": "sleep",
                "frames": ["sprites/t_png/f0.png", "sprites/t_png/f1.png"],
                "fps": 12.0,
                "interruptible": False,
            },
            # Invalid transitions must be skipped safely
            "broken_clip": {"from_state": "stand", "to_state": "drag", "clip": "clips/missing.webp"},
            "broken_ref": {"from_state": "drag", "to_state": "stand", "reverse_of": "nonexistent"},
            "t_cycle_1": {"from_state": "a", "to_state": "b", "reverse_of": "t_cycle_2"},
            "t_cycle_2": {"from_state": "b", "to_state": "a", "mirror_of": "t_cycle_1"},
            "ambiguous_dual": {
                "from_state": "x",
                "to_state": "y",
                "reverse_of": "stand->walk_right",
                "mirror_of": "stand->sleep",
            },
        },
    }

    manifest = ManifestLoader.load(_write_manifest(assets_dir, payload))
    assert manifest.version == 2
    assert manifest.pet_name == "小灰"

    # Valid states parsed, invalid/cyclic skipped
    assert set(manifest.states.keys()) == {"stand", "walk_right", "walk_left", "walk_left_fast"}
    assert manifest.states["stand"].face_anchor is None
    assert manifest.states["stand"].frame_count == 0  # omitted in manifest -> probed by ClipFrameStore

    walk_left = manifest.states["walk_left"]
    assert walk_left.mirror_of == "walk_right"
    assert walk_left.fps == pytest.approx(24.0)
    assert walk_left.frame_count == 3
    assert walk_left.anchor_offset == (2, -4)
    assert walk_left.face_anchor == pytest.approx((0.62, 0.31))
    assert walk_left.move_vx == pytest.approx(-45.0)

    walk_left_fast = manifest.states["walk_left_fast"]
    assert walk_left_fast.fps == pytest.approx(30.0)
    assert walk_left_fast.anchor_offset == (-3, 1)
    assert walk_left_fast.face_anchor == pytest.approx((0.4, 0.25))

    # Valid transitions parsed, invalid/cyclic skipped
    assert len(manifest.transitions) == 5
    t_map = manifest.transition_map()
    assert ("stand", "walk_right") in t_map
    assert ("walk_right", "stand") in t_map
    assert ("stand", "walk_left") in t_map
    assert ("walk_left", "stand") in t_map
    assert ("stand", "sleep") in t_map

    t_wl_stand = manifest.get_transition("walk_left", "stand")
    assert t_wl_stand is not None
    assert t_wl_stand.reverse_of == "stand->walk_left"
    assert t_wl_stand.fps == pytest.approx(24.0)
    assert t_wl_stand.frame_count == 2

    t_wr_stand = manifest.transition_by_key("walk_right->stand")
    assert t_wr_stand is not None
    assert t_wr_stand.weight == pytest.approx(1.25)

    t_sleep = manifest.get_transition("stand", "sleep")
    assert t_sleep is not None
    assert t_sleep.frame_count == 2
    assert t_sleep.interruptible is False

    # Also verify list-format transitions
    list_payload = dict(payload)
    list_payload["transitions"] = [
        {
            "from": "stand",
            "to": "walk_right",
            "clip": "clips/transitions/stand_to_walk_right.webp",
            "fps": 24.0,
        },
        {
            "key": "walk_right->stand",
            "from_state": "walk_right",
            "to_state": "stand",
            "reverse_of": "stand->walk_right",
        },
    ]
    manifest_list = ManifestLoader.load(_write_manifest(assets_dir, list_payload))
    assert len(manifest_list.transitions) == 2
    assert manifest_list.get_transition("stand", "walk_right") is not None
    assert manifest_list.get_transition("walk_right", "stand") is not None


# ---------------------------------------------------------------------------
# 3. ClipFrameStore Tests (Pure PyQt6 WebP Decoding, Reverse/Mirror, LRU)
# ---------------------------------------------------------------------------


def test_animation_store_has_no_heavy_runtime_imports() -> None:
    source = (REPO_ROOT / "app" / "animation_store.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden = {"PIL", "cv2", "numpy", "torch", "onnxruntime", "rembg", "transformers"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_clip_frame_store_webp_decode_alpha_reverse_mirror_and_shared_lru(
    qapp: QApplication, tmp_path: Path
) -> None:
    assets_dir = tmp_path / "store_assets"
    # 3 distinct frames (16x16), transparent background, asymmetric marker blocks:
    # Frame 0: red at (2, 2)   -> mirrored x = 16 - 1 - 2 = 13 (block occupies x=12..13)
    # Frame 1: green at (4, 6) -> mirrored block occupies x=10..11
    # Frame 2: blue at (1, 10) -> mirrored block occupies x=13..14
    _write_animated_rgba_webp(
        assets_dir / "clips/walk_right.webp",
        [
            (2, 2, (255, 0, 0, 255)),
            (4, 6, (0, 255, 0, 255)),
            (1, 10, (0, 0, 255, 255)),
        ],
        size=16,
    )
    _write_animated_rgba_webp(
        assets_dir / "clips/transitions/stand_to_walk_right.webp",
        [
            (1, 2, (240, 20, 20, 255)),
            (3, 2, (20, 240, 20, 255)),
            (5, 2, (20, 20, 240, 255)),
        ],
        size=16,
    )
    _write_animated_rgba_webp(
        assets_dir / "clips/sleep.webp",
        [(6, 6, (180, 180, 20, 255)), (8, 6, (180, 20, 180, 255))],
        size=16,
    )
    _write_png(assets_dir / "sprites/png_state/f0.png", size=16, color=(12, 34, 56, 255))
    _write_png(assets_dir / "sprites/png_state/f1.png", size=16, color=(78, 90, 120, 255))

    manifest = ManifestLoader.load(
        _write_manifest(
            assets_dir,
            {
                "version": 2,
                "pet_name": "小灰",
                "states": {
                    "walk_right": {"label": "向右", "clip": "clips/walk_right.webp", "fps": 24.0},
                    "walk_left": {"label": "向左", "mirror_of": "walk_right"},
                    "sleep": {"label": "打盹", "clip": "clips/sleep.webp", "fps": 24.0},
                    "png_state": {
                        "label": "旧PNG",
                        "frames": ["sprites/png_state/f0.png", "sprites/png_state/f1.png"],
                    },
                },
                "transitions": {
                    "stand->walk_right": {
                        "from_state": "stand",
                        "to_state": "walk_right",
                        "clip": "clips/transitions/stand_to_walk_right.webp",
                        "fps": 24.0,
                    },
                    "walk_right->stand": {
                        "from_state": "walk_right",
                        "to_state": "stand",
                        "reverse_of": "stand->walk_right",
                    },
                    "stand->walk_left": {
                        "from_state": "stand",
                        "to_state": "walk_left",
                        "mirror_of": "stand->walk_right",
                    },
                    "walk_left->stand": {
                        "from_state": "walk_left",
                        "to_state": "stand",
                        "reverse_of": "stand->walk_left",
                    },
                },
            },
        )
    )

    store = ClipFrameStore(manifest, max_cached_clips=2)
    walk_right = manifest.states["walk_right"]
    walk_left = manifest.states["walk_left"]

    # Frame count probed accurately from WebP even when manifest omitted frame_count
    assert store.frame_count(walk_right) == 3
    assert store.frame_count(walk_left) == 3

    # Forward decode + alpha preservation
    pm0 = store.get_pixmap(walk_right, 0, (16, 16))
    img0 = pm0.toImage()
    assert not pm0.isNull()
    assert img0.hasAlphaChannel()
    assert img0.pixelColor(2, 2).getRgb() == (255, 0, 0, 255)
    assert img0.pixelColor(13, 2).alpha() == 0  # transparent background preserved

    # Reverse=True reverses index order (0 -> frame 2 blue at (1, 10))
    pm_rev0 = store.get_pixmap(walk_right, 0, (16, 16), reverse=True)
    img_rev0 = pm_rev0.toImage()
    assert img_rev0.pixelColor(1, 10).getRgb() == (0, 0, 255, 255)
    assert img_rev0.pixelColor(2, 2).alpha() == 0

    # Mirror via mirror_of state flips horizontally (2..3 -> 12..13) and shares 1 LRU slot
    pm_left0 = store.get_pixmap(walk_left, 0, (16, 16))
    img_left0 = pm_left0.toImage()
    assert img_left0.pixelColor(13, 2).getRgb() == (255, 0, 0, 255)
    assert img_left0.pixelColor(2, 2).alpha() == 0
    assert store.cached_clip_keys() == ["state:walk_right"]

    # Explicit mirror=True XORs with walk_left's inherent mirror -> back to unmirrored
    pm_left_unmirrored = store.get_pixmap(walk_left, 0, (16, 16), mirror=True)
    assert pm_left_unmirrored.toImage().pixelColor(2, 2).getRgb() == (255, 0, 0, 255)

    # All 4 transition aliases share 1 root clip LRU slot
    t_fwd = manifest.transition_by_key("stand->walk_right")
    t_rev = manifest.transition_by_key("walk_right->stand")
    t_mir = manifest.transition_by_key("stand->walk_left")
    t_mir_rev = manifest.transition_by_key("walk_left->stand")
    assert t_fwd and t_rev and t_mir and t_mir_rev

    assert store.get_pixmap(t_fwd, 0, (16, 16)).toImage().pixelColor(1, 2).getRgb() == (240, 20, 20, 255)
    assert store.get_pixmap(t_rev, 0, (16, 16)).toImage().pixelColor(5, 2).getRgb() == (20, 20, 240, 255)
    assert store.get_pixmap(t_mir, 0, (16, 16)).toImage().pixelColor(14, 2).getRgb() == (240, 20, 20, 255)
    # Chained reverse_of -> mirror_of: frame 0 becomes frame 2 (x=5..6 blue) mirrored to x=9..10
    img_mr0 = store.get_pixmap(t_mir_rev, 0, (16, 16)).toImage()
    assert img_mr0.pixelColor(10, 2).getRgb() == (20, 20, 240, 255)
    assert img_mr0.pixelColor(5, 2).alpha() == 0

    assert store.cached_clip_keys() == ["state:walk_right", "transition:stand->walk_right"]

    # Add an extra scaled size for walk_right, then touch transition so walk_right is oldest
    pm_scaled = store.get_pixmap(walk_right, 1, (32, 32))
    assert (pm_scaled.width(), pm_scaled.height()) == (32, 32)
    store.get_pixmap(t_fwd, 1, (16, 16))
    assert store.cached_clip_keys() == ["state:walk_right", "transition:stand->walk_right"]

    scaled_before = store.scaled_cache_size()
    assert scaled_before >= 7  # walk_right has >=4 entries, transition has >=4 entries

    # Loading a 3rd root clip ("sleep") evicts oldest ("state:walk_right") AND drops all its scaled pixmaps
    assert store.preload(manifest.states["sleep"]) == 2
    assert store.cached_clip_keys() == ["transition:stand->walk_right", "state:sleep"]
    scaled_after = store.scaled_cache_size()
    assert scaled_after < scaled_before

    # v1 PNG state still decodes cleanly through the same store
    png_pm = store.get_pixmap(manifest.states["png_state"], 1, (16, 16))
    assert png_pm.toImage().pixelColor(4, 4).getRgb() == (78, 90, 120, 255)
    assert store.cached_clip_keys() == ["state:sleep", "state:png_state"]

    # set_manifest / clear drop everything
    store.set_manifest(manifest)
    assert store.cached_clip_keys() == []
    assert store.scaled_cache_size() == 0

    with pytest.raises(ValueError):
        ClipFrameStore(manifest, max_cached_clips=0)


# ---------------------------------------------------------------------------
# 4. MotionGraph Tests (12-Edge Multi-Hub Expansion, Routing, Crossfade Fallback)
# ---------------------------------------------------------------------------


def test_long_clip_starts_lazily_and_keeps_bounded_frame_buffers(qapp, tmp_path):
    markers = [(i % 12, i // 12, (i + 100, 10, 20, 255)) for i in range(72)]
    _write_animated_rgba_webp(tmp_path / "clips/stand.webp", markers)
    manifest = ManifestLoader.load(_write_manifest(tmp_path, {
        "version": 2,
        "states": {"stand": {"label": "坐", "clip": "clips/stand.webp", "fps": 24}},
    }))
    store = ClipFrameStore(manifest)
    spec = manifest.states["stand"]
    assert store.preload(spec) == 72
    cursor = store._clip_cache["state:stand"]
    assert cursor.next_index == 1
    for index in (*range(72), *reversed(range(72))):
        image = store.get_pixmap(spec, index, (16, 16)).toImage()
        x, y, color = markers[index]
        assert image.pixelColor(x, y).getRgb() == color
        assert len(cursor.recent) <= 8
        assert store.scaled_cache_size() <= 12


def test_cold_reverse_seeks_independent_webp_frames_and_shares_mirrors(qapp, tmp_path, monkeypatch):
    path = tmp_path / "keys.webp"
    frames = []
    for index in range(120):
        frame = Image.new("RGBA", (32, 32))
        for xy in ((0, 0), (31, 31), (2, 5)):
            frame.putpixel(xy, (index + 20, 60, 100, 160))
        frames.append(frame)
    frames[0].save(path, save_all=True, append_images=frames[1:], lossless=True, kmax=1, duration=42)
    reference = QImageReader(str(path))
    expected = [QPixmap.fromImage(reference.read()).toImage() for _ in frames]
    assert all(not image.isNull() for image in expected)

    calls = []

    class CountingReader(QImageReader):
        def read(self):
            calls.append(self.currentImageNumber())
            return super().read()

    monkeypatch.setattr("app.animation_store.QImageReader", CountingReader)
    _write_png(tmp_path / "still.png", size=32)
    manifest = ManifestLoader.load(_write_manifest(tmp_path, {
        "version": 2, "states": {
            "stand": {"clip": path.name, "fps": 24},
            "reflected": {"mirror_of": "stand"},
            "still": {"frames": ["still.png"]},
        },
    }))
    store = ClipFrameStore(manifest)
    for i, target in enumerate(reversed(expected)):
        assert store.get_pixmap(manifest.states["stand"], i, (32, 32), reverse=True).toImage() == target
        mirror = store.get_pixmap(manifest.states["reflected"], i, (32, 32), reverse=True)
        assert mirror.toImage() == target.mirrored(True, False)
    assert store.cached_clip_keys() == ["state:stand"]
    assert calls == []

    store.clear()
    stand, still = manifest.states["stand"], manifest.states["still"]
    for i in range(4):
        frame = store.get_pixmap(stand, i, (32, 32))
        assert frame.toImage() == expected[i]
    cursor = store._clip_cache["state:stand"]
    assert cursor.reader is not None
    cached_images = {i: img.cacheKey() for i, img in cursor.recent.items()}
    png = store.get_pixmap(still, 0, (32, 32))
    assert png.toImage().pixelColor(0, 0).getRgb() == (200, 120, 90, 255)
    assert cursor.reader is None
    assert {i: img.cacheKey() for i, img in cursor.recent.items()} == cached_images
    assert store.get_pixmap(stand, 3, (32, 32)).cacheKey() == frame.cacheKey()
    assert store.get_pixmap(stand, 81, (32, 32)).toImage() == expected[81]
    assert store.get_pixmap(still, 0, (32, 32)).cacheKey() == png.cacheKey()
    flipped = store.get_pixmap(manifest.states["reflected"], 3, (32, 32), reverse=True)
    assert flipped.toImage() == expected[-4].mirrored(True, False)
    assert len(calls) == 4  # The uncached keyframes did not replay the original sequence.


def test_reverse_composites_partial_delta_webp_frames(qapp, tmp_path):
    path = tmp_path / "delta.webp"
    frames = []
    for index in range(48):
        frame = Image.new("RGBA", (64, 64))
        frame.paste((20, 90, 30, 255), (1, 1, 63, 63))
        frame.putpixel((5 + index, 12), (200, 20, 60, 100))
        frames.append(frame)
    frames[0].save(path, save_all=True, append_images=frames[1:], lossless=True,
                   minimize_size=True, duration=42)
    reader = QImageReader(str(path))
    expected = [QPixmap.fromImage(reader.read()).toImage() for _ in frames]
    _write_png(tmp_path / "still.png")
    manifest = ManifestLoader.load(_write_manifest(tmp_path, {
        "version": 2, "states": {
            "stand": {"clip": path.name, "fps": 24},
            "still": {"frames": ["still.png"]},
        },
    }))
    store = ClipFrameStore(manifest)
    for reverse in (False, True):
        for i in range(len(frames)):
            if i % 11 == 5:
                store.preload(manifest.states["still"])
                assert store._clip_cache["state:stand"].reader is None
            target = expected[-1 - i] if reverse else expected[i]
            assert not target.isNull()
            image = store.get_pixmap(manifest.states["stand"], i, (64, 64), reverse=reverse).toImage()
            assert image == target
    assert len(store._clip_cache["state:stand"].keyframes.offsets) < len(frames)


def test_four_clip_eviction_and_pixel_budgets_include_large_pngs(qapp, tmp_path):
    frames = []
    for index in range(3):
        name = f"f{index}.png"
        _write_png(tmp_path / name, size=540 if index == 2 else 384)
        frames.append(name)
    states = {f"s{i}": {"frames": frames} for i in range(5)}
    manifest = ManifestLoader.load(_write_manifest(tmp_path, {"version": 1, "states": states}))
    store = ClipFrameStore(manifest)
    for spec in manifest.states.values():
        for index, size in enumerate((400, 410, 800)):
            pixmap = store.get_pixmap(spec, index, (size, size))
            assert pixmap.width() == size
            assert len(store.cached_clip_keys()) <= 4
            for cursor in store._clip_cache.values():
                assert sum(img.sizeInBytes() for img in cursor.recent.values()) <= 1024 * 1024
            assert sum(p.width() * p.height() * p.depth() // 8
                       for p in store._scaled_cache.values()) <= 2 * 1024 * 1024
    assert store.cached_clip_keys() == [f"state:s{i}" for i in range(1, 5)]
    assert all(key[0] != "state:s0" for key in store._scaled_cache)


def _build_full_multi_hub_manifest(tmp_path: Path) -> PetManifest:
    assets_dir = tmp_path / "multi_hub"
    base_states = [
        "stand",
        "walk_right",
        "sleep",
        "patpat",
        "feed",
        "sulk",
        "drag",
        "fall",
        "easter_sploot",
        "easter_belly",
        "easter_pillow",
    ]
    states_payload: dict[str, Any] = {}
    for idx, name in enumerate(base_states):
        rel = f"clips/{name}.webp"
        _write_animated_rgba_webp(
            assets_dir / rel,
            [(2, 2, ((50 + idx * 17) % 255, 120, 180, 255))],
            size=16,
        )
        states_payload[name] = {"label": name, "clip": rel, "fps": 24.0, "frame_count": 1}
    states_payload["walk_left"] = {"label": "walk_left", "mirror_of": "walk_right", "move_vx": -45.0}

    base_transitions: dict[str, dict[str, Any]] = {}
    for idx, edge in enumerate(MULTI_HUB_TRANSITION_EDGES):
        rel = f"clips/transitions/{edge.from_state}_to_{edge.to_state}.webp"
        _write_animated_rgba_webp(
            assets_dir / rel,
            [
                (1, 1, ((40 + idx * 15) % 255, 20, 20, 255)),
                (5, 1, (20, (40 + idx * 15) % 255, 20, 255)),
                (9, 1, (20, 20, (40 + idx * 15) % 255, 255)),
            ],
            size=16,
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
    manifest_path = _write_manifest(
        assets_dir,
        {
            "version": 2,
            "pet_name": "小灰",
            "states": states_payload,
            "transitions": expanded,
        },
    )
    return ManifestLoader.load(manifest_path)


def test_expand_multi_hub_manifest_entries_and_routing(qapp: QApplication, tmp_path: Path) -> None:
    assert len(MULTI_HUB_TRANSITION_EDGES) == 12

    # Verify raw expansion counts and unidirectional guards
    base_stub = {edge.key: {"clip": f"clips/{i}.webp", "fps": 24.0} for i, edge in enumerate(MULTI_HUB_TRANSITION_EDGES)}
    expanded = MotionGraph.expand_multi_hub_manifest_entries(base_stub)
    # 12 base + 10 reverse + 2 mirror + 2 mirror_reverse = 26
    assert len(expanded) == 26
    assert "stand->drag" in expanded
    assert "drag->stand" not in expanded
    assert "fall->stand" in expanded
    assert "stand->fall" not in expanded
    assert expanded["stand->walk_left"]["mirror_of"] == "stand->walk_right"
    assert expanded["walk_left->stand"]["reverse_of"] == "stand->walk_left"
    assert expanded["easter_sploot->walk_left"]["mirror_of"] == "easter_sploot->walk_right"
    assert expanded["walk_left->easter_sploot"]["reverse_of"] == "easter_sploot->walk_left"

    manifest = _build_full_multi_hub_manifest(tmp_path)
    graph = MotionGraph.from_manifest(manifest, max_hops=3)

    # Same-state route is empty with no crossfade
    same = graph.find_route("stand", "stand")
    assert same.steps == ()
    assert same.has_transitions is False
    assert same.use_crossfade is False
    assert same.crossfade_ms == 0
    assert same.total_cost == pytest.approx(0.0)

    # Seated micro-states use 150ms crossfade without transition videos
    for src in SEATED_MICRO_STATES:
        for dst in SEATED_MICRO_STATES:
            if src == dst:
                continue
            route = graph.find_route(src, dst)
            assert route.steps == ()
            assert route.has_transitions is False
            assert route.use_crossfade is True
            assert route.crossfade_ms == 150
            assert route.total_cost == pytest.approx(0.0)

    # Direct shortcut beats multi-hop detour: easter_sploot -> sleep is 1 hop, not via stand
    direct_sleep = graph.find_route("easter_sploot", "sleep")
    assert direct_sleep.has_transitions is True
    assert direct_sleep.use_crossfade is False
    assert len(direct_sleep.steps) == 1
    assert direct_sleep.steps[0].from_state == "easter_sploot"
    assert direct_sleep.steps[0].to_state == "sleep"
    assert direct_sleep.steps[0].reverse is False

    # In-place 180-degree turns are 1 hop (forward and reverse)
    turn_r = graph.find_route("walk_left", "walk_right")
    assert len(turn_r.steps) == 1
    assert turn_r.steps[0].reverse is False
    turn_l = graph.find_route("walk_right", "walk_left")
    assert len(turn_l.steps) == 1
    assert turn_l.steps[0].reverse is True

    # Default sleep must reach the right-facing gait before turning left.
    sleep_to_wl = graph.find_route("sleep", "walk_left")
    assert sleep_to_wl.has_transitions is True
    assert sleep_to_wl.use_crossfade is False
    assert len(sleep_to_wl.steps) == 3
    assert sleep_to_wl.steps[0].from_state == "sleep"
    assert sleep_to_wl.steps[0].to_state == sleep_to_wl.steps[1].from_state
    assert sleep_to_wl.steps[1].to_state == "walk_right"
    assert sleep_to_wl.steps[2].spec.key == "walk_left->walk_right"
    reflected_sleep = graph.find_route("sleep", "walk_left", facing_left=True)
    assert len(reflected_sleep.steps) == 2
    assert all(step.mirror for step in reflected_sleep.steps)

    # Unidirectional edges work forward and fall back to 180ms crossfade in reverse
    to_drag = graph.find_route("stand", "drag")
    assert len(to_drag.steps) == 1
    assert to_drag.steps[0].reverse is False

    from_drag = graph.find_route("drag", "stand")
    assert from_drag.steps == ()
    assert from_drag.use_crossfade is True
    assert from_drag.crossfade_ms == 180
    assert math.isinf(from_drag.total_cost)

    from_fall = graph.find_route("fall", "stand")
    assert len(from_fall.steps) == 1
    to_fall = graph.find_route("stand", "fall")
    assert to_fall.use_crossfade is True
    assert to_fall.crossfade_ms == 180

    # Integration check: MotionGraph TransitionStep + ClipFrameStore produces identical pixels
    # to direct alias TransitionSpec lookup (no double-inversion of reverse/mirror!)
    store = ClipFrameStore(manifest, max_cached_clips=4)
    wl_to_stand = graph.find_route("walk_left", "stand")
    assert len(wl_to_stand.steps) == 1
    step = wl_to_stand.steps[0]
    assert step.reverse is True
    assert step.mirror is True
    assert step.spec.key == "stand->walk_right"

    alias_spec = manifest.get_transition("walk_left", "stand")
    assert alias_spec is not None
    img_via_step = store.get_pixmap(step.spec, 0, (16, 16), reverse=step.reverse, mirror=step.mirror).toImage()
    img_via_alias = store.get_pixmap(alias_spec, 0, (16, 16)).toImage()
    assert img_via_step == img_via_alias
    assert store.cached_clip_keys() == ["transition:stand->walk_right"]

    # neighbors() returns defensive copy
    stand_neighbors = graph.neighbors("stand")
    assert len(stand_neighbors) >= 6
    stand_neighbors.clear()
    assert len(graph.neighbors("stand")) >= 6


def test_motion_graph_weights_max_hops_and_v1_fallback(tmp_path: Path) -> None:
    # 1. Weighted routing & max_hops cap
    dummy = tmp_path / "dummy.webp"
    _write_animated_rgba_webp(dummy, [(2, 2, (255, 0, 0, 255))], size=16)

    t_direct = TransitionSpec("a->d", "a", "d", clip=dummy, weight=5.0)
    t_ab = TransitionSpec("a->b", "a", "b", clip=dummy, weight=1.0)
    t_bc = TransitionSpec("b->c", "b", "c", clip=dummy, weight=1.0)
    t_cd = TransitionSpec("c->d", "c", "d", clip=dummy, weight=1.0)

    manifest = PetManifest(
        version=2,
        pet_name="加权测试",
        canvas_size=(16, 16),
        default_scale=1.0,
        icon=None,
        states={"a": StateSpec("a", "a", clip=dummy)},
        assets_dir=tmp_path,
        transitions=(t_direct, t_ab, t_bc, t_cd),
    )

    # With max_hops=3, 3-hop path (cost 3.0) beats 1-hop expensive edge (cost 5.0)
    graph3 = MotionGraph.from_manifest(manifest, max_hops=3)
    r3 = graph3.find_route("a", "d")
    assert [s.to_state for s in r3.steps] == ["b", "c", "d"]
    assert r3.total_cost == pytest.approx(3.0)

    # With max_hops=2, 3-hop path is disallowed so 1-hop direct edge wins
    graph2 = MotionGraph.from_manifest(manifest, max_hops=2)
    r2 = graph2.find_route("a", "d")
    assert [s.to_state for s in r2.steps] == ["d"]
    assert r2.total_cost == pytest.approx(5.0)

    # With max_hops=2 on a 3-hop-only path (no direct edge), falls back to 180ms crossfade
    manifest_chain = PetManifest(
        version=2,
        pet_name="断边测试",
        canvas_size=(16, 16),
        default_scale=1.0,
        icon=None,
        states={"a": StateSpec("a", "a", clip=dummy)},
        assets_dir=tmp_path,
        transitions=(t_ab, t_bc, t_cd),
    )
    r_cut = MotionGraph.from_manifest(manifest_chain, max_hops=2).find_route("a", "d")
    assert r_cut.use_crossfade is True
    assert r_cut.crossfade_ms == 180
    assert math.isinf(r_cut.total_cost)

    # 2. v1 real manifest (no transitions) falls back to 180ms crossfade for non-seated transitions
    v1_manifest = ManifestLoader.load(REPO_ROOT / "assets" / "manifest.json")
    v1_graph = MotionGraph.from_manifest(v1_manifest)
    v1_route = v1_graph.find_route("stand", "sleep")
    assert v1_route.steps == ()
    assert v1_route.use_crossfade is True
    assert v1_route.crossfade_ms == 180
    assert math.isinf(v1_route.total_cost)
    assert v1_graph.find_route("stand", "patpat").crossfade_ms == 150
