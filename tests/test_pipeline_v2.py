"""Unit and end-to-end tests for Block 04: 24fps WebP v2 pipeline, transitions, UI, and packaging."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image, ImageDraw
from PyQt6.QtWidgets import QApplication

from app.animation_store import ClipFrameStore
from app.config import UserConfig, resolve_paths
from app.manager_window import PetCenterWindow
from app.models import ManifestLoader, PetState
from app.motion_graph import MULTI_HUB_TRANSITION_EDGES, MotionGraph
from app.pet_manager import PetManager
from app.pet_window import PetWindow
from pipeline import CANVAS_SIZE, ICON_REL_PATH, MANIFEST_V2_VERSION
from pipeline import build_assets as build_mod
from pipeline import generate_videos as gen_mod
from pipeline import verify_assets as verify_mod
from scripts import package_apps as pkg_mod


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_synthetic_mp4(
    out_path: Path,
    *,
    num_frames: int = 12,
    fps: int = 24,
    size: tuple[int, int] = (320, 200),
    base_rgb: tuple[int, int, int] = (140, 110, 90),
    moving_marker: bool = True,
) -> Path:
    """Create a real short synthetic .mp4 using ffmpeg (purely offline)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not available in PATH")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    with tempfile.TemporaryDirectory(prefix="synth_mp4_") as td:
        tdir = Path(td)
        for i in range(num_frames):
            img = Image.new("RGB", (w, h), base_rgb)
            draw = ImageDraw.Draw(img)
            # Draw asymmetric marker moving across frames to verify motion & mirroring
            dx = int((i / max(1, num_frames - 1)) * (w * 0.25)) if moving_marker else 0
            draw.ellipse([w * 0.15 + dx, h * 0.2, w * 0.65 + dx, h * 0.85], fill=(60, 50, 45))
            draw.rectangle([w * 0.68, h * 0.28, w * 0.85, h * 0.50], fill=(220, 70, 50))
            img.save(tdir / f"f_{i:04d}.png", format="PNG")

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-framerate",
            str(fps),
            "-i",
            str(tdir / "f_%04d.png"),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(out_path),
        ]
        subprocess.run(cmd, check=True)
    return out_path


def _make_rgba_asymmetric_cat(size: tuple[int, int] = (240, 240)) -> Image.Image:
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    w, h = size
    draw.ellipse([w * 0.2, h * 0.25, w * 0.8, h * 0.85], fill=(110, 95, 85, 255))
    # Bright red marker on RIGHT side
    draw.rectangle([w * 0.68, h * 0.35, w * 0.84, h * 0.55], fill=(235, 50, 40, 255))
    return im


# ---------------------------------------------------------------------------
# 1. Temporal Alpha Stabilization & Transition Composition Tests
# ---------------------------------------------------------------------------


def test_stabilize_alpha_sequence_suppresses_flicker_and_preserves_motion() -> None:
    size = (32, 32)
    frames: list[Image.Image] = []
    for i in range(5):
        im = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        # Static body in center
        draw.rectangle([10, 10, 22, 22], fill=(120, 90, 70, 255))
        # Moving limb shifting sharply right on frames 2..4 (high RGB + alpha delta > motion_threshold)
        if i >= 2:
            draw.rectangle([23, 12, 28, 18], fill=(220, 180, 150, 255))
        # Single-frame isolated alpha flicker spike at (4, 4) ONLY on frame 2
        if i == 2:
            im.putpixel((4, 4), (120, 90, 70, 220))
        frames.append(im)

    stabilized = build_mod.stabilize_alpha_sequence(frames, ema_alpha=0.65, motion_threshold=28.0)
    assert len(stabilized) == 5

    # Single-frame spike at (4, 4) on frame 2 must be completely suppressed by 3-frame median
    assert stabilized[2].getpixel((4, 4))[3] == 0
    # Static interior remains fully opaque across all frames
    for f in stabilized:
        assert f.getpixel((16, 16))[3] == 255
    # Fast-moving limb appearing on frame 2..4 stays sharp (not smeared/faded on frame 3)
    assert stabilized[2].getpixel((25, 15))[3] == 255
    assert stabilized[3].getpixel((25, 15))[3] == 255
    assert stabilized[1].getpixel((25, 15))[3] == 0

    # Single-frame sequence returned cleanly unchanged
    single = build_mod.stabilize_alpha_sequence([frames[0]])
    assert len(single) == 1
    assert single[0].tobytes() == frames[0].tobytes()


def test_endpoint_fit_preserves_the_video_subject() -> None:
    raw = _make_rgba_asymmetric_cat()
    reference = build_mod.compose_video_sequence("stand", [raw])[0]
    # An accessory visible only in the reference must never be pasted onto the last video frame.
    ImageDraw.Draw(reference).rectangle((116, 186, 136, 201), fill=(0, 255, 0, 255))
    fitted = build_mod.compose_transition_sequence("stand", "stand", [raw] * 4, state_poses=(reference, reference))
    assert len({im.tobytes() for im in fitted}) == 1
    assert fitted[-1].getpixel((125, 192)) != (0, 255, 0, 255)


def test_compose_transition_sequence_interpolates_bounds_and_shadow() -> None:
    cat = _make_rgba_asymmetric_cat((220, 180))
    seq = [cat.copy() for _ in range(5)]

    # Grounded -> Airborne (stand -> drag): shadow fades out 64 -> 0 and subject rises
    stand_to_drag = build_mod.compose_transition_sequence("stand", "drag", seq)
    assert len(stand_to_drag) == 5
    def body_bounds(frame):
        return frame.getchannel("A").point(lambda a: 255 if a > 96 else 0).getbbox()

    first_bbox = body_bounds(stand_to_drag[0])
    last_bbox = body_bounds(stand_to_drag[-1])
    assert first_bbox is not None and last_bbox is not None
    # First frame is grounded (bottom near 252); last frame is airborne (higher bottom, no ground shadow)
    assert CANVAS_SIZE[1] - first_bbox[3] == 4
    assert last_bbox[3] < first_bbox[3] - 10

    # Airborne -> Grounded (fall -> stand): shadow fades in 0 -> 64 and lands cleanly at bottom
    fall_to_stand = build_mod.compose_transition_sequence("fall", "stand", seq)
    f0_bbox = body_bounds(fall_to_stand[0])
    f_last_bbox = body_bounds(fall_to_stand[-1])
    assert f0_bbox is not None and f_last_bbox is not None
    assert f0_bbox[3] < f_last_bbox[3] - 10
    assert CANVAS_SIZE[1] - f_last_bbox[3] == 4


# ---------------------------------------------------------------------------
# 2. End-to-End 24fps Synthetic Video -> WebP v2 -> verify -> ClipFrameStore -> PetWindow
# ---------------------------------------------------------------------------


def test_end_to_end_synthetic_24fps_webp_v2_verify_and_playback(
    qapp: QApplication, tmp_path: Path
) -> None:
    gen_dir = tmp_path / "generated_raw"
    raw_dir = tmp_path / "raw_photos"
    vid_dir = tmp_path / "generated_videos"
    out_dir = tmp_path / "out_v2"
    gen_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    # Icon source
    _make_rgba_asymmetric_cat((200, 200)).save(raw_dir / "02_portrait_side.png", format="PNG")

    # Synthetic 24fps mp4 videos (states + transitions)
    _make_synthetic_mp4(vid_dir / "stand.mp4", num_frames=12, fps=24, size=(200, 200))
    _make_synthetic_mp4(vid_dir / "walk.mp4", num_frames=12, fps=24, size=(320, 200))
    _make_synthetic_mp4(vid_dir / "sleep.mp4", num_frames=12, fps=24, size=(260, 180))
    _make_synthetic_mp4(
        vid_dir / "transitions" / "stand__to__walk_right.mp4",
        num_frames=10,
        fps=24,
        size=(320, 200),
    )
    _make_synthetic_mp4(
        vid_dir / "transitions" / "stand__to__sleep.mp4",
        num_frames=10,
        fps=24,
        size=(260, 180),
    )

    subprocess.run([
        sys.executable, "-m", "pipeline.build_assets", "--generated-dir", str(gen_dir),
        "--raw-dir", str(raw_dir), "--videos-dir", str(vid_dir), "--out-dir", str(out_dir),
        "--format", "webp", "--fps", "24", "--build-transitions", "--skip-rembg",
        "--pet-name", "小灰测试",
    ], check=True)
    manifest_path = out_dir / "manifest.json"
    subprocess.run([sys.executable, "-m", "pipeline.verify_assets", str(manifest_path)], check=True)
    assert (out_dir / "sprites" / "contact_sheet.png").is_file()
    assert (out_dir / ICON_REL_PATH).is_file()

    # Check manifest v2 structure & zero disk redundancy for walk_left
    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert raw_manifest["version"] == MANIFEST_V2_VERSION
    assert raw_manifest["pet_name"] == "小灰测试"
    assert (out_dir / "clips" / "stand.webp").is_file()
    assert (out_dir / "clips" / "walk_right.webp").is_file()
    assert not (out_dir / "clips" / "walk_left.webp").exists()
    assert raw_manifest["states"]["walk_left"]["mirror_of"] == "walk_right"
    assert raw_manifest["states"]["stand"]["fps"] == pytest.approx(24.0)
    assert raw_manifest["states"]["stand"]["frame_count"] == 12
    for state in ("walk_right", "sleep"):
        transition = out_dir / "clips" / "transitions" / f"stand__to__{state}.webp"
        with Image.open(transition) as clip:
            assert clip.n_frames == 10
            for index, endpoint in ((0, "stand"), (9, state)):
                clip.seek(index)
                with Image.open(out_dir / "clips" / f"{endpoint}.webp") as pose:
                    boxes = [im.getchannel("A").point(lambda a: 255 if a > 96 else 0).getbbox()
                             for im in (clip, pose)]
                    assert all(abs(x - y) <= 1 for x, y in zip(*boxes))

    # Check expanded transitions (stand->walk_right expands to 4 edges; stand->sleep expands to 2 edges)
    transitions = raw_manifest["transitions"]
    assert "stand->walk_right" in transitions
    assert transitions["walk_right->stand"]["reverse_of"] == "stand->walk_right"
    assert transitions["stand->walk_left"]["mirror_of"] == "stand->walk_right"
    assert transitions["walk_left->stand"]["reverse_of"] == "stand->walk_left"
    assert "stand->sleep" in transitions
    assert transitions["sleep->stand"]["reverse_of"] == "stand->sleep"

    # Re-verify explicitly via verify_manifest
    recheck = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert recheck.ok is True
    assert recheck.checked_transitions == 6

    # Runtime verification via ManifestLoader + ClipFrameStore + MotionGraph
    loaded = ManifestLoader.load(manifest_path)
    assert loaded.version == 2
    assert len(loaded.transitions) == 6

    graph = MotionGraph.from_manifest(loaded)
    route = graph.find_route("walk_left", "sleep")
    assert route.has_transitions is True
    assert len(route.steps) == 2

    store = ClipFrameStore(loaded, max_cached_clips=4)
    # Check every frame of states & transitions decodes cleanly with alpha==0 transparent background
    for state_name in ("stand", "walk_right", "walk_left", "sleep"):
        spec = loaded.states[state_name]
        fc = store.frame_count(spec)
        assert fc >= 8
        for idx in range(fc):
            pm = store.get_pixmap(spec, idx, CANVAS_SIZE)
            assert not pm.isNull()
            qi = pm.toImage()
            assert qi.hasAlphaChannel()
            # Top corners must always be strictly transparent (alpha == 0)
            assert qi.pixelColor(0, 0).alpha() == 0
            assert qi.pixelColor(CANVAS_SIZE[0] - 1, 0).alpha() == 0
            # Center foreground pixel must be opaque
            assert qi.pixelColor(CANVAS_SIZE[0] // 2, CANVAS_SIZE[1] - 60).alpha() > 200

    # Verify kmax=1 anti-ghosting across transition frames where width changes significantly:
    # stand->walk_right grows from fit width 152 (x in [52..204]) to 232 (x in [12..244]).
    # Playing in reverse (walk_right->stand): frame 0 is wide (opaque at x=25), last frame is narrow (must have alpha==0 at x=25!).
    t_rev = loaded.get_transition("walk_right", "stand")
    assert t_rev is not None
    t_fc = store.frame_count(t_rev)
    assert t_fc >= 8
    first_rev_img = store.get_pixmap(t_rev, 0, CANVAS_SIZE).toImage()
    last_rev_img = store.get_pixmap(t_rev, t_fc - 1, CANVAS_SIZE).toImage()
    assert first_rev_img.pixelColor(25, 190).alpha() > 200
    assert last_rev_img.pixelColor(25, 190).alpha() == 0, "Transparent background had delta ghosting residue!"

    # Verify PetWindow offscreen rendering with this v2 manifest
    win = PetWindow(
        manifest=loaded,
        config=UserConfig(scale=0.72),
        pet_state=PetState(),
        config_path=tmp_path / "cfg.json",
        state_path=tmp_path / "st.json",
    )
    assert not win._load_pixmap(loaded.states["stand"], 0).isNull()

    for state_name in ("stand", "walk_right", "walk_left", "sleep"):
        win.set_state(state_name)
        grabbed = win.grab()
        assert not grabbed.isNull()
        assert grabbed.width() > 0 and grabbed.height() > 0
        win.advance_frame()
    win.close()


def test_verify_assets_v2_error_detection(tmp_path: Path) -> None:
    assets_dir = tmp_path / "bad_v2"
    (assets_dir / "sprites").mkdir(parents=True)
    (assets_dir / "clips").mkdir(parents=True)
    _make_rgba_asymmetric_cat((128, 128)).save(assets_dir / "sprites" / "icon.png", format="PNG")

    valid_frame = build_mod.synthesize_state_frames("stand", _make_rgba_asymmetric_cat())[0]
    build_mod.save_animated_webp([valid_frame, valid_frame], assets_dir / "clips" / "stand.webp", fps=24.0)

    # 1. frame_count mismatch + cyclic mirror_of + broken transition ref
    manifest_path = assets_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": 2,
                "pet_name": "测试猫",
                "canvas_size": list(CANVAS_SIZE),
                "default_scale": 0.72,
                "icon": "sprites/icon.png",
                "states": {
                    "stand": {
                        "label": "发呆",
                        "clip": "clips/stand.webp",
                        "frame_count": 99,
                        "fps": 24.0,
                        "loop": True,
                        "anchor_offset": [0, 0],
                        "move_vx": 0.0,
                    },
                    "cycle_a": {"label": "A", "mirror_of": "cycle_b"},
                    "cycle_b": {"label": "B", "mirror_of": "cycle_a"},
                },
                "transitions": {
                    "stand->sleep": {
                        "from_state": "stand",
                        "to_state": "sleep",
                        "clip": "clips/missing_transition.webp",
                    },
                    "sleep->stand": {
                        "from_state": "sleep",
                        "to_state": "stand",
                        "reverse_of": "nonexistent->edge",
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    res = verify_mod.verify_manifest(manifest_path, generate_contact_sheet=False)
    assert res.ok is False
    assert any("frame_count" in e for e in res.errors)
    assert any("cyclic" in e for e in res.errors)
    assert any("Missing clip file" in e for e in res.errors)
    assert any("missing transition" in e for e in res.errors)


# ---------------------------------------------------------------------------
# 3. generate_videos.py Multi-Hub Presets, Prompts & Grey Backdrop Tests
# ---------------------------------------------------------------------------


def test_generate_videos_presets_prompts_and_studio_grey_prep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(gen_mod.TRANSITION_PRESETS["star"]) == 6
    expected_multi_hub = tuple((e.from_state, e.to_state) for e in MULTI_HUB_TRANSITION_EDGES)
    assert len(gen_mod.TRANSITION_PRESETS["multi-hub"]) == 12
    assert gen_mod.TRANSITION_PRESETS["multi-hub"] == expected_multi_hub

    prefix = gen_mod.build_transition_prefix()
    assert "no props" in prefix
    pillow_prefix = gen_mod.build_transition_prefix(pillow=True)
    assert "no props" not in pillow_prefix and "before chin contact" in pillow_prefix
    assert "returning cleanly to the exact starting frame" not in prefix
    assert "#888888" in prefix

    for from_s, to_s in gen_mod.TRANSITION_PRESETS["multi-hub"]:
        key = f"{from_s}->{to_s}"
        assert key in gen_mod.TRANSITION_MOTION_PROMPTS
        assert len(gen_mod.TRANSITION_MOTION_PROMPTS[key].strip()) > 30

    # Transparent RGBA cutout -> centered on #888888 studio grey RGB + mirror=True flips red marker
    rgba_path = tmp_path / "easter_sploot.png"
    _make_rgba_asymmetric_cat((240, 240)).save(rgba_path, format="PNG")

    grey_normal = gen_mod.prepare_studio_grey_frame(rgba_path, skip_rembg=True, mirror=False, canvas_size=256)
    assert grey_normal.mode == "RGB"
    assert grey_normal.size == (256, 256)
    assert grey_normal.getpixel((0, 0)) == gen_mod.STUDIO_GREY_RGB
    assert grey_normal.getpixel((255, 255)) == gen_mod.STUDIO_GREY_RGB
    assert gen_mod.is_studio_grey_background(grey_normal) is True

    grey_mirrored = gen_mod.prepare_studio_grey_frame(rgba_path, skip_rembg=True, mirror=True, canvas_size=256)
    assert grey_mirrored.getpixel((0, 0)) == gen_mod.STUDIO_GREY_RGB

    def _red_mean_x(im: Image.Image) -> float:
        xs = [
            x
            for y in range(im.height)
            for x in range(im.width)
            if im.getpixel((x, y))[0] > 190 and im.getpixel((x, y))[1] < 90 and im.getpixel((x, y))[2] < 90
        ]
        assert xs
        return sum(xs) / len(xs)

    assert _red_mean_x(grey_normal) > 128
    assert _red_mean_x(grey_mirrored) < 128

    # Source image mapping: walk_right -> walk.png (no mirror), walk_left -> walk.png (mirror=True)
    gen_dir = tmp_path / "gen"
    gen_dir.mkdir()
    _make_rgba_asymmetric_cat().save(gen_dir / "walk.png", format="PNG")
    _make_rgba_asymmetric_cat().save(gen_dir / "stand.png", format="PNG")
    p_wr, m_wr = gen_mod.find_transition_source_image(gen_dir, "walk_right")
    p_wl, m_wl = gen_mod.find_transition_source_image(gen_dir, "walk_left")
    assert p_wr == gen_dir / "walk.png" and m_wr is False
    assert p_wl == gen_dir / "walk.png" and m_wl is True

    # Mocked generate_one_transition saves into out_dir/transitions/walk_left__to__walk_right.mp4
    captured_payloads: list[dict[str, Any]] = []

    def fake_http_json(url: str, api_key: str, payload: dict | None = None, timeout: int = 45):
        if payload is not None:
            captured_payloads.append(payload)
            return 200, {"success": True, "data": {"taskId": "task-123"}}
        return 200, {"data": {"status": "COMPLETED", "videoUrl": "https://example.invalid/vid.mp4"}}

    def fake_urlretrieve(url: str, dest: Path):
        Path(dest).write_bytes(b"FAKE_MP4_BYTES")
        return str(dest), None

    monkeypatch.setattr(gen_mod, "_http_json", fake_http_json)
    monkeypatch.setattr(gen_mod.urllib.request, "urlretrieve", fake_urlretrieve)
    monkeypatch.setattr(gen_mod.time, "sleep", lambda _s: None)

    out_dir = tmp_path / "videos_out"
    label, ok, _msg = gen_mod.generate_one_transition(
        "walk_left",
        "walk_right",
        base_url="https://api.example.invalid",
        api_key="test-key",
        generated_dir=gen_dir,
        out_dir=out_dir,
        skip_rembg=True,
    )
    assert ok is True
    assert label == "walk_left->walk_right"
    assert (out_dir / "transitions" / "walk_left__to__walk_right.mp4").is_file()
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["firstFrameImageUrl"] != captured_payloads[0]["lastFrameImageUrl"]


# ---------------------------------------------------------------------------
# 4. manager_window.py PipelineStudioPage UI Controls & CLI Args Tests
# ---------------------------------------------------------------------------


def test_pipeline_studio_ui_24fps_and_transition_controls(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    assets_dir = tmp_path / "assets"
    (assets_dir / "sprites" / "stand").mkdir(parents=True)
    _make_rgba_asymmetric_cat((64, 64)).save(assets_dir / "sprites" / "stand" / "stand_0.png")
    _make_rgba_asymmetric_cat((48, 48)).save(assets_dir / "sprites" / "icon.png")
    (assets_dir / "manifest.json").write_text(
        json.dumps(
            {
                "version": 1,
                "pet_name": "小咪",
                "canvas_size": [256, 256],
                "default_scale": 0.72,
                "icon": "sprites/icon.png",
                "states": {
                    "stand": {
                        "label": "发呆",
                        "frames": ["sprites/stand/stand_0.png"],
                        "fps": 4.0,
                        "loop": True,
                        "anchor_offset": [0, 0],
                        "move_vx": 0.0,
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    paths = resolve_paths(project_root=tmp_path)
    manager = PetManager(paths=paths, config=UserConfig())
    manager.load_all()
    center = PetCenterWindow(pet_manager=manager)
    studio = center.pipeline_page

    # Check controls exist with expected options
    assert studio.vid_transitions_cb.isChecked() is False
    preset_values = [
        studio.vid_transition_preset_combo.itemData(i)
        for i in range(studio.vid_transition_preset_combo.count())
    ]
    assert preset_values == ["multi-hub", "star"]

    fmt_values = [
        studio.build_format_combo.itemData(i)
        for i in range(studio.build_format_combo.count())
    ]
    assert fmt_values == ["webp", "png"]

    # Video args without transitions
    vid_args_plain = studio.build_generate_videos_args()
    assert "--transitions" not in vid_args_plain

    # Video args with transitions enabled + star preset
    studio.vid_transitions_cb.setChecked(True)
    studio.vid_transition_preset_combo.setCurrentIndex(1)
    vid_args_trans = studio.build_generate_videos_args()
    assert "--transitions" in vid_args_trans
    idx_preset = vid_args_trans.index("--transition-preset")
    assert vid_args_trans[idx_preset + 1] == "star"
    monkeypatch.setattr(studio, "_save_current_meta", lambda: None)
    monkeypatch.setattr(shutil, "which", lambda _: "uv")
    launches = []
    monkeypatch.setattr(studio, "_start_pipeline_command", lambda *args: launches.append(args))
    studio._run_generate_videos()
    assert launches[0][1:] == ("uv", ["run", "--extra", "pipeline", "python", "-m", *vid_args_trans])

    # Build args for webp + build transitions
    studio.build_format_combo.setCurrentIndex(0)
    studio.build_transitions_cb.setChecked(True)
    build_args_webp = studio.build_assets_args()
    assert build_args_webp[build_args_webp.index("--format") + 1] == "webp"
    assert build_args_webp[build_args_webp.index("--fps") + 1] == "24"
    assert "--build-transitions" in build_args_webp

    # Build args for png (v1) without transitions
    studio.build_format_combo.setCurrentIndex(1)
    studio.build_transitions_cb.setChecked(False)
    build_args_png = studio.build_assets_args()
    assert build_args_png[build_args_png.index("--format") + 1] == "png"
    assert "--fps" not in build_args_png
    assert "--build-transitions" not in build_args_png

    center.close()
    manager.cleanup()


# ---------------------------------------------------------------------------
# 5. package_apps.py Asset Copy (clips/) & Qt qwebp Plugin Check Tests
# ---------------------------------------------------------------------------


def test_package_apps_copy_clips_and_verify_qt_webp_plugin(
    qapp: QApplication, tmp_path: Path
) -> None:
    src_assets = tmp_path / "src_assets"
    (src_assets / "sprites" / "stand").mkdir(parents=True)
    (src_assets / "clips" / "transitions").mkdir(parents=True)
    (src_assets / "manifest.json").write_text('{"version": 2}', encoding="utf-8")
    (src_assets / "sprites" / "icon.png").write_bytes(b"ICON")
    (src_assets / "sprites" / "contact_sheet.png").write_bytes(b"DEBUG_SHEET")
    (src_assets / "clips" / "stand.webp").write_bytes(b"WEBP_STAND")
    (src_assets / "clips" / "transitions" / "stand__to__sleep.webp").write_bytes(b"WEBP_TRANS")

    # Pet 1: clips-only v2 pet (no sprites/ dir!)
    pet_v2 = src_assets / "pets" / "xiaohui"
    (pet_v2 / "clips" / "transitions").mkdir(parents=True)
    (pet_v2 / "manifest.json").write_text('{"version": 2}', encoding="utf-8")
    (pet_v2 / "pet_meta.json").write_text('{"pet_name": "小灰"}', encoding="utf-8")
    (pet_v2 / "clips" / "stand.webp").write_bytes(b"XH_STAND")
    (pet_v2 / "clips" / "transitions" / "stand__to__walk_right.webp").write_bytes(b"XH_TRANS")

    # Pet 2: hybrid pet with contact_sheet.png that must be excluded
    pet_hybrid = src_assets / "pets" / "jubao"
    (pet_hybrid / "sprites").mkdir(parents=True)
    (pet_hybrid / "clips").mkdir(parents=True)
    (pet_hybrid / "manifest.json").write_text('{"version": 2}', encoding="utf-8")
    (pet_hybrid / "sprites" / "icon.png").write_bytes(b"JB_ICON")
    (pet_hybrid / "sprites" / "contact_sheet.png").write_bytes(b"JB_DEBUG")
    (pet_hybrid / "clips" / "stand.webp").write_bytes(b"JB_STAND")

    dest_assets = tmp_path / "staged_assets"
    pkg_mod.copy_runtime_assets(dest_assets, assets_dir=src_assets)

    assert (dest_assets / "manifest.json").is_file()
    assert (dest_assets / "sprites" / "icon.png").is_file()
    assert not (dest_assets / "sprites" / "contact_sheet.png").exists()
    assert (dest_assets / "clips" / "stand.webp").is_file()
    assert (dest_assets / "clips" / "transitions" / "stand__to__sleep.webp").is_file()

    assert (dest_assets / "pets" / "xiaohui" / "manifest.json").is_file()
    assert (dest_assets / "pets" / "xiaohui" / "pet_meta.json").is_file()
    assert (dest_assets / "pets" / "xiaohui" / "clips" / "stand.webp").is_file()
    assert (dest_assets / "pets" / "xiaohui" / "clips" / "transitions" / "stand__to__walk_right.webp").is_file()

    assert (dest_assets / "pets" / "jubao" / "sprites" / "icon.png").is_file()
    assert not (dest_assets / "pets" / "jubao" / "sprites" / "contact_sheet.png").exists()
    assert (dest_assets / "pets" / "jubao" / "clips" / "stand.webp").is_file()

    # Active PyQt6 runtime must support webp and locate qwebp plugin
    ok_env, msg_env = pkg_mod.verify_qt_webp_plugin()
    assert ok_env is True, msg_env
    assert "qwebp" in msg_env.lower()

    # Bundle scanner checks directory tree accurately
    empty_bundle = tmp_path / "empty_bundle"
    empty_bundle.mkdir()
    (empty_bundle / "imageformats").mkdir()
    (empty_bundle / "imageformats" / "qwebp.dll.disabled").touch()
    ok_missing, _ = pkg_mod.verify_qt_webp_plugin(empty_bundle)
    assert ok_missing is False

    fake_bundle = tmp_path / "fake_bundle"
    qwebp_file = fake_bundle / "_internal" / "PyQt6" / "Qt6" / "plugins" / "imageformats" / "qwebp.dll"
    qwebp_file.parent.mkdir(parents=True)
    qwebp_file.write_bytes(b"DLL")
    ok_found, msg_found = pkg_mod.verify_qt_webp_plugin(fake_bundle)
    assert ok_found is True, msg_found
    assert "qwebp.dll" in msg_found


def test_rembg_remains_lazily_imported_in_v2_suite() -> None:
    assert "rembg" not in sys.modules


def test_alpha_filter_bounds_temporary_arrays_and_preserves_input() -> None:
    pytest.importorskip("numpy")
    frames = [Image.new("RGBA", (192, 128), (20, 40, 60, 60 + i)) for i in range(48)]
    tracemalloc.start()
    try:
        filtered = build_mod.stabilize_alpha_sequence(frames)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(filtered) == len(frames)
    assert peak < 8 * 1024**2  # Prior float32 whole-clip stacks used 59 MiB here.
    assert frames[-1].getpixel((0, 0)) == (20, 40, 60, 107)


@pytest.mark.parametrize("fps", [24, 12])
def test_static_pose_encoded_clock_matches_original_tempo(tmp_path: Path, fps: int) -> None:
    generated = tmp_path / "sources"
    generated.mkdir()
    cat = _make_rgba_asymmetric_cat()
    for name in ("stand", "walk"):
        cat.save(generated / f"{name}.png")
    manifest_path, result = build_mod.build_assets(
        generated_dir=generated, raw_dir=tmp_path / "none", out_dir=tmp_path / "pet",
        format="webp", fps=fps, skip_rembg=True,
    )
    assert result.ok, result.errors
    states = json.loads(manifest_path.read_text("utf-8"))["states"]
    for state in ("stand", "walk_right"):
        entry = states[state]
        spec = build_mod.STATE_SPECS[state]
        count = round(spec.frame_count * fps / spec.fps)
        assert entry["fps"] == fps
        with Image.open(manifest_path.parent / entry["clip"]) as clip:
            assert entry["frame_count"] == clip.n_frames == count
            duration = 0
            for i in range(count):
                clip.seek(i)
                clip.load()
                duration += clip.info["duration"]
                assert abs(duration - 1000 * (i + 1) / fps) <= 0.5
    assert states["walk_left"]["frame_count"] == states["walk_right"]["frame_count"]
    assert states["walk_left"]["fps"] == fps


def test_cli_filters_transparent_video_edges(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    videos = tmp_path / "videos"
    videos.mkdir()
    source = []
    for alpha in (120, 120, 120, 210, 120, 120, 120):
        frame = Image.new("RGBA", (64, 64))
        frame.paste((90, 70, 50, alpha), (16, 16, 48, 48))
        frame.paste((90, 70, 50, 255), (24, 24, 40, 40))
        source.append(frame.tobytes())
    subprocess.run([
        ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "64x64",
        "-framerate", "24", "-i", "pipe:0", "-c:v", "qtrle", str(videos / "stand.mov"),
    ], input=b"".join(source), check=True)
    out = tmp_path / "pet"
    subprocess.run([
        sys.executable, "-m", "pipeline.build_assets", "--format", "webp", "--fps", "24",
        "--generated-dir", str(tmp_path / "empty"), "--raw-dir", str(tmp_path / "empty"),
        "--videos-dir", str(videos), "--out-dir", str(out), "--skip-rembg",
    ], check=True)
    with Image.open(out / "clips" / "stand.webp") as clip:
        assert clip.n_frames == 7
        for i in range(clip.n_frames):
            clip.seek(i)
            assert clip.getpixel((70, 176))[3] == 120
            assert clip.getpixel((128, 176))[3] == 255
            assert clip.getpixel((0, 0))[3] == 0


def test_failed_rebuild_preserves_old_assets_and_cleans_staging(tmp_path: Path) -> None:
    generated, videos, out = (tmp_path / name for name in ("generated", "videos", "pet"))
    generated.mkdir()
    videos.mkdir()
    _make_rgba_asymmetric_cat().save(generated / "stand.png")
    options = dict(generated_dir=generated, raw_dir=generated, videos_dir=videos,
                   out_dir=out, skip_rembg=True, format="webp", fps=24)
    _, result = build_mod.build_assets(**options)
    assert result.ok
    original = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    Image.new("RGB", (64, 64), "red").save(generated / "stand.png")
    (videos / "sleep.mp4").write_bytes(b"truncated")
    with pytest.raises(subprocess.CalledProcessError):
        build_mod.build_assets(**options)
    assert original == {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert not list(out.glob(".asset-build-*"))
    (videos / "transitions").mkdir()
    (videos / "transitions" / "stand__to__sleep.tmp.mp4").touch()
    assert build_mod._discover_transition_videos(videos) == []


def test_publish_failure_rolls_back_and_output_lock_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "pet"
    with build_mod._build_workspace(out) as work:
        with pytest.raises(RuntimeError, match="lock"):
            with build_mod._build_workspace(out):
                pytest.fail("Both builds acquired the same output directory")
        staging = work / "new"
        for directory, value in ((out, b"old"), (staging, b"new")):
            (directory / "clips").mkdir(parents=True)
            (directory / "clips" / "stand.webp").write_bytes(value)
            (directory / "manifest.json").write_bytes(value)
        (staging / "clips" / "walk.webp").touch()
        original_replace = Path.replace

        def fail_manifest(path, destination):
            if path == staging / "manifest.json":
                raise PermissionError("in use")
            return original_replace(path, destination)

        monkeypatch.setattr(Path, "replace", fail_manifest)
        with pytest.raises(PermissionError, match="in use"):
            build_mod._publish_assets(staging, out, work / "backup", ("clips", "manifest.json"))
    assert (out / "manifest.json").read_bytes() == (out / "clips" / "stand.webp").read_bytes() == b"old"
    assert not (out / "clips" / "walk.webp").exists()
    with build_mod._build_workspace(out):
        pass


def test_transition_batch_shares_lazy_session_and_reports_other_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeRembg:
        sessions = 0
        removals = 0

        def new_session(self, _model):
            self.sessions += 1
            return self

        def remove(self, image, session):
            assert session is self
            self.removals += 1
            return image.convert("RGBA")

    rembg = FakeRembg()
    monkeypatch.setattr(gen_mod, "_import_rembg_lazy", lambda: rembg)
    monkeypatch.setattr(gen_mod, "load_env", lambda _: {
        "VIDEO_GATEWAY_BASE_URL": "https://example.invalid", "VIDEO_GATEWAY_API_KEY": "unused",
    })
    def submit(label, **kwargs):
        if label == "stand->sleep":
            raise OSError("offline failure")
        return label, True, "offline"

    monkeypatch.setattr(gen_mod, "_submit_and_download_video", submit)
    out = tmp_path / "videos"
    for state in ("stand", "sleep", "walk", "easter_sploot", "easter_belly", "easter_pillow", "drag", "fall"):
        Image.new("RGB", (32, 32), "red").save(tmp_path / f"{state}.png")
    args = ["--transitions-only", "--generated-dir", str(tmp_path), "--out-dir", str(out)]
    assert gen_mod.main(args) == 1
    assert (rembg.sessions, rembg.removals) == (1, 9)  # Eight sources plus mirrored walk.
    log = capsys.readouterr().out
    assert log.count("[OK]") == 11 and "[FAIL] stand->sleep: offline failure" in log
    (out / "transitions").mkdir(parents=True)
    for start, end in gen_mod.TRANSITION_PRESETS["multi-hub"]:
        (out / "transitions" / f"{start}__to__{end}.mp4").write_bytes(b"cached")
    assert gen_mod.main(args) == 0
    assert (rembg.sessions, rembg.removals) == (1, 9)


def test_interrupted_download_keeps_existing_mp4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "stand__to__sleep.mp4"
    target.write_bytes(b"previous clip")
    replies = iter([(200, {"taskId": "mock"}), (200, {"status": "SUCCESS", "url": "offline"})])
    monkeypatch.setattr(gen_mod, "_http_json", lambda *a, **kw: next(replies))
    monkeypatch.setattr(gen_mod.time, "sleep", lambda _: None)

    def interrupted(_url, dest):
        Path(dest).write_bytes(b"partial")
        raise OSError("interrupted")

    monkeypatch.setattr(gen_mod.urllib.request, "urlretrieve", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        gen_mod._submit_and_download_video("test", base_url="", api_key="", payload={}, out_path=target)
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == b"previous clip"
