"""Comprehensive unit and integration tests for the XiaoMi asset pipeline."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageOps

from pipeline import (
    BOTTOM_MARGIN,
    CANVAS_SIZE,
    ICON_REL_PATH,
    ICON_SIZE,
    MANIFEST_VERSION,
    PET_NAME,
    STATE_ORDER,
    STATE_SPECS,
)
from pipeline import build_assets as build_mod
from pipeline import make_placeholders as ph_mod
from pipeline import verify_assets as verify_mod


def _make_rgba_cat(
    size: tuple[int, int] = (320, 320),
    *,
    asymmetric: bool = False,
    color: tuple[int, int, int, int] = (120, 100, 85, 255),
) -> Image.Image:
    """Create a synthetic transparent RGBA cat cutout for offline testing."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    w, h = size
    # Body centered inside transparent padding
    draw.ellipse([w * 0.22, h * 0.26, w * 0.78, h * 0.84], fill=color)
    # Ears
    draw.polygon([(w * 0.28, h * 0.30), (w * 0.34, h * 0.14), (w * 0.44, h * 0.28)], fill=color)
    draw.polygon([(w * 0.72, h * 0.30), (w * 0.66, h * 0.14), (w * 0.56, h * 0.28)], fill=color)
    if asymmetric:
        # Distinct bright head/nose marker on the RIGHT side (facing right)
        draw.ellipse([w * 0.62, h * 0.34, w * 0.86, h * 0.56], fill=(230, 80, 60, 255))
        # Distinct blue tail marker on the LEFT side
        draw.rectangle([w * 0.14, h * 0.48, w * 0.26, h * 0.74], fill=(60, 120, 230, 255))
    return img


def _make_rgb_photo_with_bg(
    size: tuple[int, int] = (300, 360),
    bg_color: tuple[int, int, int] = (245, 245, 245),
    fg_color: tuple[int, int, int] = (95, 78, 66),
) -> Image.Image:
    """Create a synthetic RGB photo (dark subject on light background)."""
    img = Image.new("RGB", size, bg_color)
    draw = ImageDraw.Draw(img)
    w, h = size
    draw.ellipse([w * 0.2, h * 0.2, w * 0.8, h * 0.82], fill=fg_color)
    return img


def _populate_synthetic_sources(
    gen_dir: Path,
    raw_dir: Path,
    *,
    rgba_cutouts: bool = True,
    include_sulk_in_gen: bool = False,
) -> None:
    gen_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    gen_names = ["stand", "walk", "patpat", "sleep", "drag", "fall", "feed"]
    if include_sulk_in_gen:
        gen_names.append("sulk")

    for name in gen_names:
        if rgba_cutouts:
            im = _make_rgba_cat(asymmetric=(name == "walk"))
            im.save(gen_dir / f"{name}.png", format="PNG")
        else:
            im = _make_rgb_photo_with_bg()
            im.save(gen_dir / f"{name}.jpg", format="JPEG")

    raw_stems = [
        "01_sploot_front",
        "02_portrait_side",
        "03_desk_belly_up",
        "05_desk_pillow_chill",
        "06_sploot_back_beans",
    ]
    for stem in raw_stems:
        if rgba_cutouts and stem != "02_portrait_side":
            im = _make_rgba_cat((360, 280))
            im.save(raw_dir / f"{stem}.png", format="PNG")
        else:
            im = _make_rgb_photo_with_bg((320, 400))
            im.save(raw_dir / f"{stem}.jpg", format="JPEG")


def test_make_placeholders_contract_and_speed(tmp_path: Path) -> None:
    start = time.perf_counter()
    rc = ph_mod.main(["--out", str(tmp_path)])
    elapsed = time.perf_counter() - start

    assert rc == 0
    assert elapsed < 5.0

    manifest_path = tmp_path / "manifest.json"
    assert manifest_path.is_file()
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert data["version"] == MANIFEST_VERSION
    assert data["pet_name"] == PET_NAME
    assert data["canvas_size"] == list(CANVAS_SIZE)
    assert data["default_scale"] == pytest.approx(0.72)
    assert data["icon"] == ICON_REL_PATH

    icon_path = tmp_path / ICON_REL_PATH
    assert icon_path.is_file()
    with Image.open(icon_path) as icon:
        assert icon.mode == "RGBA"
        assert icon.size == ICON_SIZE
        # Circular icon should have transparent corners
        assert icon.getpixel((0, 0))[3] == 0
        assert icon.getpixel((ICON_SIZE[0] // 2, ICON_SIZE[1] // 2))[3] > 200

    assert set(data["states"].keys()) == set(STATE_ORDER)
    for state_name in STATE_ORDER:
        spec = STATE_SPECS[state_name]
        entry = data["states"][state_name]
        assert entry["label"] == spec.label
        assert entry["fps"] == pytest.approx(spec.fps)
        assert entry["loop"] is spec.loop
        assert entry["anchor_offset"] == list(spec.anchor_offset)
        assert entry["move_vx"] == pytest.approx(spec.move_vx)
        assert len(entry["frames"]) == spec.frame_count
        if not spec.loop:
            assert entry["repeat"] == spec.repeat
        for rel in entry["frames"]:
            assert "\\" not in rel
            assert (tmp_path / rel).is_file()

    # Verify via verify_assets CLI
    vrc = verify_mod.main([str(manifest_path)])
    assert vrc == 0
    contact_sheet = tmp_path / "sprites" / "contact_sheet.png"
    assert contact_sheet.is_file()
    with Image.open(contact_sheet) as sheet:
        assert sheet.mode == "RGBA"
        assert sheet.width > CANVAS_SIZE[0] * 3
        assert sheet.height > CANVAS_SIZE[1] * len(STATE_ORDER)


def test_build_assets_skip_rembg_full_and_sulk_fallback(tmp_path: Path) -> None:
    gen_dir = tmp_path / "generated_raw"
    raw_dir = tmp_path / "raw_photos"
    out_dir = tmp_path / "out"
    _populate_synthetic_sources(gen_dir, raw_dir, rgba_cutouts=True, include_sulk_in_gen=False)

    rc = build_mod.main(
        [
            "--generated-dir",
            str(gen_dir),
            "--raw-dir",
            str(raw_dir),
            "--out-dir",
            str(out_dir),
            "--walk-facing",
            "right",
            "--skip-rembg",
        ]
    )
    assert rc == 0

    manifest_path = out_dir / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    # All 12 states present including sulk via 06_sploot_back_beans fallback
    assert set(data["states"].keys()) == set(STATE_ORDER)
    assert (out_dir / "sprites" / "contact_sheet.png").is_file()
    assert (out_dir / ICON_REL_PATH).is_file()

    for state_name, entry in data["states"].items():
        assert len(entry["frames"]) == STATE_SPECS[state_name].frame_count
        for rel in entry["frames"]:
            with Image.open(out_dir / rel) as im:
                assert im.mode == "RGBA"
                assert im.size == CANVAS_SIZE
                assert im.getchannel("A").getbbox() is not None


def test_build_assets_graceful_skip_missing_optional_sources(tmp_path: Path) -> None:
    gen_dir = tmp_path / "generated_raw"
    raw_dir = tmp_path / "raw_photos"
    out_dir = tmp_path / "out"
    gen_dir.mkdir()
    raw_dir.mkdir()
    _make_rgba_cat().save(gen_dir / "stand.png", format="PNG")
    _make_rgb_photo_with_bg().save(raw_dir / "02_portrait_side.jpg", format="JPEG")

    manifest_path, verification = build_mod.build_assets(
        generated_dir=gen_dir,
        raw_dir=raw_dir,
        out_dir=out_dir,
        skip_rembg=True,
    )
    assert verification.ok
    assert manifest_path.is_file()
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert list(data["states"].keys()) == ["stand"]
    assert (out_dir / "sprites" / "contact_sheet.png").is_file()


def test_build_assets_mock_rembg_session_and_alpha_matting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gen_dir = tmp_path / "generated_raw"
    raw_dir = tmp_path / "raw_photos"
    out_dir = tmp_path / "out"
    gen_dir.mkdir()
    raw_dir.mkdir()

    for name in ("stand", "walk", "patpat"):
        _make_rgb_photo_with_bg().save(gen_dir / f"{name}.jpg", format="JPEG")
    _make_rgb_photo_with_bg().save(raw_dir / "02_portrait_side.jpg", format="JPEG")

    session_calls: list[str] = []
    remove_calls: list[dict[str, Any]] = []

    class FakeRembg:
        @staticmethod
        def new_session(model_name: str) -> str:
            session_calls.append(model_name)
            return f"session:{model_name}"

        @staticmethod
        def remove(img: Image.Image, **kwargs: Any) -> Image.Image:
            remove_calls.append({"size": img.size, **kwargs})
            # Convert bright background pixels to transparent RGBA
            rgba = img.convert("RGBA")
            px = rgba.load()
            assert px is not None
            for y in range(rgba.height):
                for x in range(rgba.width):
                    r, g, b, _ = px[x, y]
                    if r > 220 and g > 220 and b > 220:
                        px[x, y] = (255, 255, 255, 0)
            return rgba

    monkeypatch.setattr(build_mod, "_import_rembg", lambda: FakeRembg)

    manifest_path, verification = build_mod.build_assets(
        generated_dir=gen_dir,
        raw_dir=raw_dir,
        out_dir=out_dir,
        alpha_matting="stand,walk",
        skip_rembg=False,
    )
    assert verification.ok
    assert manifest_path.is_file()
    # Session created once and pinned to birefnet-general
    assert session_calls == ["birefnet-general"]
    # 3 images removed: stand, patpat, walk (stand & walk with alpha_matting=True, patpat without)
    assert len(remove_calls) == 3
    matting_flags = [bool(call.get("alpha_matting", False)) for call in remove_calls]
    assert matting_flags.count(True) == 2
    assert matting_flags.count(False) == 1
    assert all(call["session"] == "session:birefnet-general" for call in remove_calls)


def test_walk_mirror_facing_both_directions(tmp_path: Path) -> None:
    cutout = _make_rgba_cat(asymmetric=True)

    # Case 1: source faces right (red marker on right half)
    left_r, right_r = build_mod.synthesize_walk_frames(cutout, walk_facing="right")
    assert len(left_r) == 4 and len(right_r) == 4
    for lf, rf in zip(left_r, right_r):
        diff = ImageChops.difference(lf, ImageOps.mirror(rf))
        assert diff.getbbox() is None, "walk_left must be exact horizontal mirror of walk_right"

    # Verify red head marker is on right half in walk_right[0] and left half in walk_left[0]
    def _red_centroid_x(im: Image.Image) -> float:
        xs: list[int] = []
        px = im.load()
        assert px is not None
        for y in range(im.height):
            for x in range(im.width):
                r, g, b, a = px[x, y]
                if a > 128 and r > 180 and g < 120 and b < 120:
                    xs.append(x)
        assert xs, "Expected red orientation marker pixels"
        return sum(xs) / len(xs)

    assert _red_centroid_x(right_r[0]) > CANVAS_SIZE[0] / 2
    assert _red_centroid_x(left_r[0]) < CANVAS_SIZE[0] / 2

    # Case 2: source treated as facing left -> walk_left keeps marker on right, walk_right mirrors it
    left_l, right_l = build_mod.synthesize_walk_frames(cutout, walk_facing="left")
    for lf, rf in zip(left_l, right_l):
        diff = ImageChops.difference(lf, ImageOps.mirror(rf))
        assert diff.getbbox() is None
    assert _red_centroid_x(left_l[0]) > CANVAS_SIZE[0] / 2
    assert _red_centroid_x(right_l[0]) < CANVAS_SIZE[0] / 2


def test_bottom_alignment_and_contact_shadow_presence() -> None:
    # Compact solid square subject so shadow vs non-shadow difference is unambiguous
    subject = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    draw = ImageDraw.Draw(subject)
    # Narrow bottom paw column so shadow protrudes visibly to left/right near y=246
    draw.rectangle([40, 20, 140, 120], fill=(110, 95, 80, 255))
    draw.rectangle([78, 120, 102, 170], fill=(240, 238, 234, 255))

    stand_frames = build_mod.synthesize_state_frames("stand", subject)
    stand0 = stand_frames[0]
    alpha = stand0.getchannel("A")
    bbox = alpha.getbbox()
    assert bbox is not None
    # Bottom aligned to canvas_h - BOTTOM_MARGIN (252)
    assert CANVAS_SIZE[1] - bbox[3] == BOTTOM_MARGIN

    # Shadow should exist horizontally beside the narrow paw near y = 246 (semi-transparent dark)
    px = stand0.load()
    assert px is not None
    shadow_samples = [px[x, 246] for x in (90, 95, 160, 165)]
    assert any(0 < a < 160 and r < 50 and g < 50 and b < 50 for r, g, b, a in shadow_samples)

    # Airborne states (drag / fall) must NOT have a ground contact shadow at the bottom
    for airborne in ("drag", "fall"):
        frames = build_mod.synthesize_state_frames(airborne, subject)
        f0 = frames[0]
        # Verify bottom margin & ground shadow area near x=90, y=248 is transparent
        # (subject is centered vertically with height<=220 so bottom <= 238)
        ab_bbox = f0.getchannel("A").getbbox()
        assert ab_bbox is not None
        assert ab_bbox[3] < CANVAS_SIZE[1] - BOTTOM_MARGIN - 4


def test_decontaminate_edges_reduces_white_halo() -> None:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Outer white-contaminated semi-transparent halo
    draw.rectangle([16, 16, 48, 48], fill=(250, 250, 250, 90))
    # Solid dark interior fur
    draw.rectangle([18, 18, 46, 46], fill=(60, 50, 42, 255))

    cleaned = build_mod.decontaminate_edges(img)
    before_rgb = img.getpixel((17, 32))[:3]
    after_rgb = cleaned.getpixel((17, 32))[:3]
    assert sum(after_rgb) < sum(before_rgb) - 200
    # Solid interior pixel stays untouched
    assert cleaned.getpixel((32, 32)) == (60, 50, 42, 255)


def test_verify_assets_failure_cases(tmp_path: Path) -> None:
    # Start from a valid placeholder pack
    manifest_path = ph_mod.generate_placeholders(tmp_path)
    assert verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False).ok

    # 1. Missing frame file
    stand0 = tmp_path / "sprites" / "stand" / "stand_0.png"
    backup = stand0.read_bytes()
    stand0.unlink()
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("Missing frame" in e for e in res.errors)
    assert verify_mod.main([str(manifest_path), "--no-contact-sheet"]) == 1
    stand0.write_bytes(backup)

    # 2. Wrong dimensions (128x128)
    Image.new("RGBA", (128, 128), (100, 100, 100, 255)).save(stand0, format="PNG")
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("size" in e for e in res.errors)

    # 3. Wrong mode (RGB)
    Image.new("RGB", CANVAS_SIZE, (100, 100, 100)).save(stand0, format="PNG")
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("RGBA" in e for e in res.errors)

    # 4. Completely transparent frame
    Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0)).save(stand0, format="PNG")
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("transparent" in e for e in res.errors)

    # 5. Floating grounded frame (way above bottom)
    floating = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    ImageDraw.Draw(floating).rectangle([80, 20, 176, 120], fill=(100, 100, 100, 255))
    floating.save(stand0, format="PNG")
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("floating" in e for e in res.errors)

    # 6. Bottom-clipped grounded frame (solid pixels hitting last row 255)
    clipped = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    ImageDraw.Draw(clipped).rectangle([80, 120, 176, 255], fill=(100, 100, 100, 255))
    clipped.save(stand0, format="PNG")
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("clipped" in e for e in res.errors)

    # Restore valid stand0, then break icon.png
    stand0.write_bytes(backup)
    icon_path = tmp_path / ICON_REL_PATH
    icon_path.unlink()
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert not res.ok
    assert any("Icon" in e for e in res.errors)


def test_contact_sheet_three_backgrounds(tmp_path: Path) -> None:
    manifest_path = ph_mod.generate_placeholders(tmp_path)
    sheet_path = tmp_path / "sprites" / "contact_sheet.png"
    res = verify_mod.verify_manifest(manifest_path, contact_sheet_path=sheet_path)
    assert res.ok
    assert res.contact_sheet == sheet_path
    assert sheet_path.is_file()

    with Image.open(sheet_path) as sheet:
        assert sheet.mode == "RGBA"
        # Sample top-left corner of each of the 3 background cells on row 0
        # label_w=210, pad=12, header_h=44, cell_size=256
        y_sample = 44 + 12 + 4
        col_xs = [210 + 12 * (i + 1) + 256 * i + 4 for i in range(3)]
        c_checker = sheet.getpixel((col_xs[0], y_sample))
        c_dark = sheet.getpixel((col_xs[1], y_sample))
        c_white = sheet.getpixel((col_xs[2], y_sample))
        assert c_checker == verify_mod.CHECKER_A
        assert c_dark == verify_mod.DARK_BG
        assert c_white == verify_mod.WHITE_BG


def test_build_circular_icon_opaque_and_transparent() -> None:
    opaque = _make_rgb_photo_with_bg((300, 420))
    icon_a = build_mod.build_circular_icon(opaque)
    assert icon_a.mode == "RGBA"
    assert icon_a.size == ICON_SIZE
    assert icon_a.getpixel((0, 0))[3] == 0
    assert icon_a.getpixel((64, 64))[3] == 255

    transparent = _make_rgba_cat((300, 300))
    icon_b = build_mod.build_circular_icon(transparent)
    assert icon_b.mode == "RGBA"
    assert icon_b.size == ICON_SIZE
    assert icon_b.getpixel((0, 0))[3] == 0
    assert icon_b.getpixel((64, 64))[3] > 200


def test_parse_alpha_matting_modes() -> None:
    assert build_mod.parse_alpha_matting("") == (False, set())
    assert build_mod.parse_alpha_matting("all") == (True, set())
    assert build_mod.parse_alpha_matting(True) == (True, set())
    global_on, states = build_mod.parse_alpha_matting("stand, walk")
    assert not global_on
    assert states == {"stand", "walk"}
    assert build_mod.should_use_alpha_matting("walk_left", global_on, states)
    assert build_mod.should_use_alpha_matting("stand", global_on, states)
    assert not build_mod.should_use_alpha_matting("patpat", global_on, states)


def test_rembg_is_lazily_imported() -> None:
    """Importing pipeline modules and running offline tools must not import rembg."""
    # Note: rembg should never have been imported during this offline test suite
    assert "rembg" not in sys.modules
