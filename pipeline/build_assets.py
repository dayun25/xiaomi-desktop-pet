"""Cutout, edge decontamination, alignment, and micro-motion asset pipeline for XiaoMi."""

from __future__ import annotations

import argparse
import filecmp
import io
import json
import logging
import shutil
import struct
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat

from app.motion_graph import MULTI_HUB_TRANSITION_EDGES, expand_multi_hub_manifest_entries
from pipeline import (
    BOTTOM_MARGIN,
    CANVAS_SIZE,
    DEFAULT_SCALE,
    DEFAULT_WEBP_FPS,
    ICON_REL_PATH,
    ICON_SIZE,
    MANIFEST_V2_VERSION,
    MANIFEST_VERSION,
    NON_GROUNDED_STATES,
    PET_NAME,
    STATE_SPECS,
    build_manifest,
    build_state_entry,
    build_transition_entry,
    make_ground_shadow,
)
from pipeline.verify_assets import VerificationResult, verify_manifest

logger = logging.getLogger(__name__)

REMBG_MODEL_NAME = "birefnet-general"
SUPPORTED_EXTS: tuple[str, ...] = (".png", ".jpg", ".jpeg")

# Max (width, height) bounding boxes per pose on a 256x256 canvas,
# calibrated to keep XiaoMi's head & body proportions uniform across all states.
STATE_FIT_BOUNDS: dict[str, tuple[int, int]] = {
    "stand": (152, 152),
    "walk_left": (232, 160),
    "walk_right": (232, 160),
    "patpat": (152, 152),
    "sleep": (166, 120),
    "drag": (140, 198),
    "fall": (168, 168),
    "feed": (152, 152),
    "sulk": (166, 136),
    "easter_sploot": (210, 128),
    "easter_belly": (206, 118),
    "easter_pillow": (216, 120),
}

VIDEO_STATE_SETTINGS: dict[str, tuple[int, float]] = {
    # state_key -> (target_frame_count, playback_fps)
    "walk": (14, 11.0),
    "stand": (10, 5.0),
    "patpat": (10, 7.5),
    "sleep": (8, 4.0),
    "drag": (10, 8.0),
    "fall": (8, 8.0),
    "feed": (10, 7.5),
    "sulk": (10, 6.0),
    "easter_sploot": (10, 5.0),
    "easter_belly": (10, 5.0),
    "easter_pillow": (10, 5.0),
}

# Raw photo mappings for real-photo easter eggs and fallback sulk / icon
RAW_EASTER_SOURCES: dict[str, str] = {
    "easter_sploot": "01_sploot_front",
    "easter_belly": "03_desk_belly_up",
    "easter_pillow": "05_desk_pillow_chill",
}
RAW_SULK_FALLBACK = "06_sploot_back_beans"
RAW_ICON_SOURCE = "02_portrait_side"

GENERATED_SINGLE_STATES: tuple[str, ...] = (
    "stand",
    "patpat",
    "sleep",
    "drag",
    "fall",
    "feed",
    "sulk",
)


def parse_alpha_matting(spec: str | bool | None) -> tuple[bool, set[str]]:
    """Parse --alpha-matting value into (global_enabled, state_name_set)."""
    if spec is True:
        return True, set()
    if spec is False or spec is None:
        return False, set()
    cleaned = str(spec).strip()
    if not cleaned:
        return False, set()
    lowered = cleaned.lower()
    if lowered in {"all", "true", "1", "yes", "*"}:
        return True, set()
    if lowered in {"none", "false", "0", "no"}:
        return False, set()
    tokens = {part.strip().lower() for part in cleaned.split(",") if part.strip()}
    return False, tokens


def should_use_alpha_matting(
    source_key: str,
    global_enabled: bool,
    enabled_states: set[str],
) -> bool:
    """Determine whether alpha matting is enabled for a given source key/state."""
    if global_enabled:
        return True
    key = source_key.lower()
    if key in enabled_states:
        return True
    if key in {"walk", "walk_left", "walk_right"} and (
        enabled_states & {"walk", "walk_left", "walk_right"}
    ):
        return True
    if key.startswith("easter_") and "easter" in enabled_states:
        return True
    return False


def find_source_image(directory: Path, stem: str) -> Path | None:
    """Locate an image file by stem supporting .png/.jpg/.jpeg (case-insensitive)."""
    if not directory.is_dir():
        return None
    for ext in SUPPORTED_EXTS:
        candidate = directory / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    target_lower = stem.lower()
    matches: list[Path] = []
    for entry in directory.iterdir():
        if entry.is_file() and entry.stem.lower() == target_lower and entry.suffix.lower() in SUPPORTED_EXTS:
            matches.append(entry)
    if not matches:
        return None
    ext_rank = {ext: idx for idx, ext in enumerate(SUPPORTED_EXTS)}
    matches.sort(key=lambda p: (ext_rank.get(p.suffix.lower(), 99), p.name))
    return matches[0]


def _import_rembg() -> Any:
    """Lazily import rembg only when background removal is actually executed."""
    import rembg  # type: ignore[import-untyped]

    return rembg


def create_rembg_session(model_name: str = REMBG_MODEL_NAME) -> Any:
    """Create a reusable rembg session pinned to birefnet-general with low-RAM ONNX options."""
    rembg_mod = _import_rembg()
    try:
        import inspect
        import onnxruntime as ort  # type: ignore[import-untyped]

        sig = inspect.signature(rembg_mod.new_session)
        if "sess_opts" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            opts = ort.SessionOptions()
            opts.enable_cpu_mem_arena = False
            opts.enable_mem_pattern = False
            opts.intra_op_num_threads = 4
            return rembg_mod.new_session(model_name, sess_opts=opts)
    except Exception:
        pass
    return rembg_mod.new_session(model_name)


def load_image_oriented(path: Path) -> Image.Image:
    """Open an image file and apply EXIF orientation safely."""
    with Image.open(path) as im:
        im.load()
        oriented = ImageOps.exif_transpose(im)
        return oriented.copy()


def _has_transparency(img: Image.Image) -> bool:
    if img.mode != "RGBA":
        return False
    min_alpha, _ = img.getchannel("A").getextrema()
    return min_alpha < 255


def cutout_image(
    img: Image.Image,
    *,
    session: Any = None,
    alpha_matting: bool = False,
    skip_rembg: bool = False,
) -> Image.Image:
    """Remove background via rembg(birefnet-general) unless --skip-rembg is enabled."""
    if skip_rembg:
        return img.convert("RGBA")

    rembg_mod = _import_rembg()
    active_session = session if session is not None else rembg_mod.new_session(REMBG_MODEL_NAME)

    if alpha_matting:
        result = rembg_mod.remove(
            img,
            session=active_session,
            alpha_matting=True,
            alpha_matting_foreground_threshold=240,
            alpha_matting_background_threshold=15,
            alpha_matting_erode_size=6,
        )
    else:
        result = rembg_mod.remove(img, session=active_session)

    if not isinstance(result, Image.Image):
        raise TypeError(f"Expected PIL.Image from rembg.remove, got {type(result).__name__}")
    return result.convert("RGBA")


def _decontaminate_edges_python(
    rgba: Image.Image,
    *,
    alpha_floor: int,
    solid_threshold: int,
    passes: int,
) -> Image.Image:
    w, h = rgba.size
    raw = rgba.tobytes()
    n = w * h
    r_arr = [float(raw[i * 4]) for i in range(n)]
    g_arr = [float(raw[i * 4 + 1]) for i in range(n)]
    b_arr = [float(raw[i * 4 + 2]) for i in range(n)]
    a_arr = [0.0 if raw[i * 4 + 3] <= alpha_floor else float(raw[i * 4 + 3]) for i in range(n)]

    solid = [a >= solid_threshold for a in a_arr]
    fringe = [(a > 0.0) and (not s) for a, s in zip(a_arr, solid)]
    if not any(fringe) or not any(solid):
        buf = bytearray(raw)
        for i in range(n):
            buf[i * 4 + 3] = int(max(0.0, min(255.0, a_arr[i])))
        return Image.frombytes("RGBA", (w, h), bytes(buf))

    prop_r = [r_arr[i] if solid[i] else 0.0 for i in range(n)]
    prop_g = [g_arr[i] if solid[i] else 0.0 for i in range(n)]
    prop_b = [b_arr[i] if solid[i] else 0.0 for i in range(n)]
    valid = [1 if solid[i] else 0 for i in range(n)]

    for _ in range(passes):
        updates: list[tuple[int, float, float, float]] = []
        for y in range(h):
            row = y * w
            y0 = max(0, y - 1)
            y1 = min(h - 1, y + 1)
            for x in range(w):
                idx = row + x
                if valid[idx]:
                    continue
                x0 = max(0, x - 1)
                x1 = min(w - 1, x + 1)
                sr = sg = sb = 0.0
                sw = 0
                for ny in range(y0, y1 + 1):
                    nrow = ny * w
                    for nx in range(x0, x1 + 1):
                        nidx = nrow + nx
                        if valid[nidx]:
                            sr += prop_r[nidx]
                            sg += prop_g[nidx]
                            sb += prop_b[nidx]
                            sw += 1
                if sw > 0:
                    updates.append((idx, sr / sw, sg / sw, sb / sw))
        if not updates:
            break
        for idx, nr, ng, nb in updates:
            prop_r[idx] = nr
            prop_g[idx] = ng
            prop_b[idx] = nb
            valid[idx] = 1

    buf = bytearray(n * 4)
    for i in range(n):
        a = a_arr[i]
        r, g, b = r_arr[i], g_arr[i], b_arr[i]
        if fringe[i] and valid[i]:
            t = 1.0 - (a / float(solid_threshold))
            strength = max(0.0, min(0.9, t * 0.9))
            r = r * (1.0 - strength) + prop_r[i] * strength
            g = g * (1.0 - strength) + prop_g[i] * strength
            b = b * (1.0 - strength) + prop_b[i] * strength
        if 0.0 < a < 24.0:
            a *= 0.65
        off = i * 4
        buf[off] = int(max(0.0, min(255.0, r)))
        buf[off + 1] = int(max(0.0, min(255.0, g)))
        buf[off + 2] = int(max(0.0, min(255.0, b)))
        buf[off + 3] = int(max(0.0, min(255.0, a)))
    return Image.frombytes("RGBA", (w, h), bytes(buf))


def decontaminate_edges(
    img: Image.Image,
    *,
    alpha_floor: int = 8,
    solid_threshold: int = 235,
    passes: int = 3,
) -> Image.Image:
    """Suppress white/background halo spill on semi-transparent fur fringe pixels."""
    rgba = img.convert("RGBA")
    try:
        import numpy as np
    except ImportError:
        return _decontaminate_edges_python(
            rgba,
            alpha_floor=alpha_floor,
            solid_threshold=solid_threshold,
            passes=passes,
        )

    arr = np.asarray(rgba, dtype=np.float32).copy()
    alpha = arr[..., 3]
    alpha[alpha <= alpha_floor] = 0.0

    solid = alpha >= solid_threshold
    fringe = (alpha > 0.0) & (~solid)
    if not np.any(fringe) or not np.any(solid):
        arr[..., 3] = np.clip(alpha, 0.0, 255.0)
        return Image.fromarray(arr.astype(np.uint8), mode="RGBA")

    # Dilate solid foreground RGB outward into adjacent semi-transparent fringe
    rgb_prop = np.where(solid[..., None], arr[..., :3], 0.0)
    valid = solid.astype(np.float32)

    h, w = valid.shape
    for _ in range(passes):
        rgb_pad = np.pad(rgb_prop, ((1, 1), (1, 1), (0, 0)), mode="edge")
        val_pad = np.pad(valid, ((1, 1), (1, 1)), mode="constant", constant_values=0.0)

        sum_rgb = np.zeros_like(rgb_prop)
        sum_w = np.zeros_like(valid)
        for dy in range(3):
            for dx in range(3):
                weight = val_pad[dy : dy + h, dx : dx + w]
                sum_rgb += rgb_pad[dy : dy + h, dx : dx + w] * weight[..., None]
                sum_w += weight

        fill_mask = (valid == 0.0) & (sum_w > 0.0)
        if not np.any(fill_mask):
            break
        rgb_prop[fill_mask] = sum_rgb[fill_mask] / sum_w[fill_mask, None]
        valid[fill_mask] = 1.0

    target_mask = fringe & (valid > 0.0)
    if np.any(target_mask):
        t = 1.0 - (alpha[target_mask] / float(solid_threshold))
        strength = np.clip(t * 0.9, 0.0, 0.9)[..., None]
        arr[target_mask, :3] = (
            arr[target_mask, :3] * (1.0 - strength) + rgb_prop[target_mask] * strength
        )

    very_faint = (alpha > 0.0) & (alpha < 24.0)
    alpha[very_faint] *= 0.65

    arr[..., :3] = np.clip(arr[..., :3], 0.0, 255.0)
    arr[..., 3] = np.clip(alpha, 0.0, 255.0)
    return Image.fromarray(arr.astype(np.uint8), mode="RGBA")


def crop_and_scale_subject(
    rgba: Image.Image,
    target_bounds: tuple[int, int] = (224, 224),
) -> Image.Image:
    """Trim transparent margins via alpha bbox and scale proportionally within target_bounds."""
    img = rgba.convert("RGBA")
    alpha = img.getchannel("A")
    # Prefer meaningful alpha (>12) so 1-alpha specks don't distort cropping
    clean_mask = alpha.point(lambda a: 255 if a > 12 else 0)
    bbox = clean_mask.getbbox() or alpha.getbbox()
    if bbox is None:
        raise ValueError("Cutout image has no non-transparent pixels.")

    cropped = img.crop(bbox)
    max_w, max_h = target_bounds
    scale = min(max_w / cropped.width, max_h / cropped.height)
    new_w = max(1, int(round(cropped.width * scale)))
    new_h = max(1, int(round(cropped.height * scale)))
    return cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _compose_grounded_frame(
    subject: Image.Image,
    *,
    sx: float = 1.0,
    sy: float = 1.0,
    angle: float = 0.0,
    dx: int = 0,
    dy: int = 0,
    shadow_scale: float = 1.0,
    shadow_alpha: int = 66,
) -> Image.Image:
    """Transform a normalized subject, add contact shadow, and anchor 4px from bottom."""
    cw, ch = CANVAS_SIZE
    new_w = max(1, int(round(subject.width * sx)))
    new_h = max(1, int(round(subject.height * sy)))
    transformed = subject.resize((new_w, new_h), Image.Resampling.LANCZOS)

    if abs(angle) > 1e-3:
        transformed = transformed.rotate(
            angle,
            resample=Image.Resampling.BICUBIC,
            expand=True,
        )
        tb = transformed.getbbox()
        if tb:
            transformed = transformed.crop(tb)

    # Guarantee subject never overflows canvas margins
    max_w = cw - 8
    max_h = ch - BOTTOM_MARGIN - 6
    if transformed.width > max_w or transformed.height > max_h:
        fit = min(max_w / transformed.width, max_h / transformed.height)
        transformed = transformed.resize(
            (max(1, int(round(transformed.width * fit))), max(1, int(round(transformed.height * fit)))),
            Image.Resampling.LANCZOS,
        )

    x = (cw - transformed.width) // 2 + dx
    y = (ch - BOTTOM_MARGIN) - transformed.height + dy
    x = max(2, min(cw - transformed.width - 2, x))
    y = max(2, min((ch - BOTTOM_MARGIN) - transformed.height, y))

    shadow_rx = int(max(32, min(92, subject.width * 0.36 * shadow_scale)))
    shadow = make_ground_shadow(
        CANVAS_SIZE,
        center_x=cw // 2 + dx,
        base_y=ch - BOTTOM_MARGIN,
        rx=shadow_rx,
        ry=4,
        max_alpha=shadow_alpha,
    )

    fg = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    fg.paste(transformed, (x, y))
    return Image.alpha_composite(shadow, fg)


def _compose_drag_frame(subject: Image.Image, angle: float) -> Image.Image:
    """Top-anchored gentle swing for drag state (no ground shadow)."""
    cw, ch = CANVAS_SIZE
    layer = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    x = (cw - subject.width) // 2
    top_y = max(12, (ch - subject.height) // 2)
    layer.paste(subject, (x, top_y))
    if abs(angle) <= 1e-3:
        return layer
    pivot_y = top_y + int(round(subject.height * 0.12))
    return layer.rotate(
        angle,
        resample=Image.Resampling.BICUBIC,
        center=(cw / 2.0, float(pivot_y)),
        expand=False,
    )


def _compose_fall_frame(subject: Image.Image, sx: float, sy: float) -> Image.Image:
    """Centered vertical stretch for fall state (no ground shadow)."""
    cw, ch = CANVAS_SIZE
    new_w = max(1, int(round(subject.width * sx)))
    new_h = max(1, int(round(subject.height * sy)))
    transformed = subject.resize((new_w, new_h), Image.Resampling.LANCZOS)
    max_w, max_h = cw - 8, ch - 8
    if transformed.width > max_w or transformed.height > max_h:
        fit = min(max_w / transformed.width, max_h / transformed.height)
        transformed = transformed.resize(
            (max(1, int(round(transformed.width * fit))), max(1, int(round(transformed.height * fit)))),
            Image.Resampling.LANCZOS,
        )
    layer = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    x = (cw - transformed.width) // 2
    y = (ch - transformed.height) // 2
    layer.paste(transformed, (x, y))
    return layer


def synthesize_state_frames(state_name: str, cutout_rgba: Image.Image) -> list[Image.Image]:
    """Generate procedural micro-motion frames for a single non-walk state per PLAN.md 5.2."""
    bounds = STATE_FIT_BOUNDS.get(state_name, (224, 224))
    subject = crop_and_scale_subject(cutout_rgba, bounds)

    if state_name == "stand":
        scales = (1.00, 1.012, 1.022, 1.016, 1.007, 1.00)
        return [_compose_grounded_frame(subject, sy=sy) for sy in scales]

    if state_name == "patpat":
        pairs = ((1.00, 1.00), (1.05, 0.92), (1.02, 0.96), (1.00, 1.00))
        return [_compose_grounded_frame(subject, sx=sx, sy=sy) for sx, sy in pairs]

    if state_name in {"sleep", "easter_sploot", "easter_belly", "easter_pillow"}:
        steps = (
            (1.000, 1.000),
            (1.002, 1.006),
            (1.004, 1.012),
            (1.005, 1.015),
            (1.003, 1.010),
            (1.001, 1.003),
        )
        return [_compose_grounded_frame(subject, sx=sx, sy=sy) for sx, sy in steps]

    if state_name == "drag":
        return [_compose_drag_frame(subject, angle) for angle in (-4.0, 0.0, 4.0)]

    if state_name == "fall":
        return [_compose_fall_frame(subject, sx, sy) for sx, sy in ((1.00, 1.00), (0.98, 1.04))]

    if state_name == "feed":
        steps = (
            (1.000, 1.000, 0.0),
            (1.020, 0.960, -2.0),
            (1.005, 0.985, 1.0),
            (1.025, 0.955, -2.5),
        )
        return [
            _compose_grounded_frame(subject, sx=sx, sy=sy, angle=ang)
            for sx, sy, ang in steps
        ]

    if state_name == "sulk":
        return [
            _compose_grounded_frame(subject, dx=0, sy=1.000),
            _compose_grounded_frame(subject, dx=2, sy=0.992),
        ]

    raise ValueError(f"Unsupported single-state synthesis for '{state_name}'")


def synthesize_walk_frames(
    cutout_rgba: Image.Image,
    *,
    walk_facing: str = "right",
) -> tuple[list[Image.Image], list[Image.Image]]:
    """Generate mirrored 4-frame walk_left and walk_right sequences with bounce and tilt."""
    if walk_facing not in {"left", "right"}:
        raise ValueError(f"walk_facing must be 'left' or 'right', got {walk_facing!r}")

    subject = crop_and_scale_subject(cutout_rgba, STATE_FIT_BOUNDS["walk_right"])
    dys = (0, -5, 0, -3)
    angles = (0.0, 2.5, 0.0, -2.5)

    primary_frames = [
        _compose_grounded_frame(
            subject,
            angle=angles[i],
            dy=dys[i],
            shadow_scale=0.90 if dys[i] < 0 else 1.0,
            shadow_alpha=52 if dys[i] < 0 else 66,
        )
        for i in range(4)
    ]
    mirrored_frames = [ImageOps.mirror(frame) for frame in primary_frames]

    if walk_facing == "right":
        return mirrored_frames, primary_frames
    return primary_frames, mirrored_frames


def build_circular_icon(src_img: Image.Image, size: tuple[int, int] = ICON_SIZE) -> Image.Image:
    """Smart center-crop a portrait photo into an anti-aliased circular RGBA avatar."""
    rgba = src_img.convert("RGBA")
    if _has_transparency(rgba):
        bbox = rgba.getchannel("A").getbbox()
        if bbox:
            rgba = rgba.crop(bbox)

    w, h = rgba.size
    side = min(w, h)
    left = (w - side) // 2
    # Slightly favor upper-center on tall portraits so face stays centered
    if h > w:
        top = int(round((h - side) * 0.35))
    else:
        top = (h - side) // 2
    square = rgba.crop((left, top, left + side, top + side))

    hi_size = (size[0] * 2, size[1] * 2)
    hi = square.resize(hi_size, Image.Resampling.LANCZOS)

    mask = Image.new("L", hi_size, 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse([2, 2, hi_size[0] - 3, hi_size[1] - 3], fill=255)

    # Preserve any existing transparency inside the circle
    existing_alpha = hi.getchannel("A")
    combined_alpha = (
        ImageChops.darker(existing_alpha, mask) if _has_transparency(hi) else mask
    )
    hi.putalpha(combined_alpha)
    return hi.resize(size, Image.Resampling.LANCZOS)


def find_source_video(directory: Path, stem: str) -> Path | None:
    """Locate an animation video clip (.mp4/.webm/.mov) by stem."""
    if not directory.is_dir():
        return None
    for ext in (".mp4", ".webm", ".mov"):
        candidate = directory / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    return None


def stabilize_alpha_sequence(
    cutout_frames: list[Image.Image],
    *,
    ema_alpha: float = 0.65,
    motion_threshold: float = 28.0,
) -> list[Image.Image]:
    """Suppress 24fps fur-fringe alpha flicker via 3-frame temporal median + motion-adaptive EMA.

    Preserves crisp silhouette edges when frame-to-frame RGB/alpha motion exceeds ``motion_threshold``.
    """
    if not cutout_frames or any(im.size != cutout_frames[0].size for im in cutout_frames):
        return [im.convert("RGBA") for im in cutout_frames]
    return list(_iter_stabilized(cutout_frames, ema_alpha, motion_threshold))


def _iter_stabilized(
    frames: Iterable[Image.Image], ema_alpha: float = 0.65, motion_threshold: float = 28.0,
) -> Iterator[Image.Image]:
    """Keep only three source frames and one preceding filtered alpha plane."""
    try:
        import numpy as np
    except ImportError:
        np = None

    weight_min = max(0.05, min(1.0, ema_alpha))
    threshold = max(1.0, motion_threshold)
    source = (im if im.mode == "RGBA" else im.convert("RGBA") for im in frames)
    previous = next(source, None)
    if previous is None:
        return
    previous = previous.convert("RGBA")
    yield previous
    prev_alpha = previous.getchannel("A")
    filtered = list(prev_alpha.getdata()) if np is None else np.asarray(prev_alpha, dtype=np.float32)
    current = next(source, None)
    while current is not None:
        following = next(source, None)
        alpha = current.getchannel("A")
        median = alpha
        if following is not None:
            # median(a,b,c) = max(min(a,b), min(max(a,b),c))
            median = ImageChops.lighter(
                ImageChops.darker(prev_alpha, alpha),
                ImageChops.darker(ImageChops.lighter(prev_alpha, alpha), following.getchannel("A")),
            )
        difference = ImageChops.difference(current.convert("RGB"), previous.convert("RGB"))
        if np is not None:
            target = np.asarray(median, dtype=np.float32)
            motion = np.maximum(np.asarray(difference).mean(axis=2, dtype=np.float32), np.abs(target - filtered))
            weight = weight_min + (1 - weight_min) * np.minimum(motion / threshold, 1)
            filtered = filtered + weight * (target - filtered)
            result_alpha = Image.fromarray(np.rint(filtered).astype(np.uint8))
        else:
            for i, (target, rgb) in enumerate(zip(median.getdata(), difference.getdata())):
                motion = max(sum(rgb) / 3, abs(target - filtered[i]))
                weight = weight_min + (1 - weight_min) * min(motion / threshold, 1)
                filtered[i] += weight * (target - filtered[i])
            result_alpha = Image.frombytes("L", alpha.size, bytes(map(round, filtered)))
        result = current.convert("RGBA")
        result.putalpha(result_alpha)
        yield result
        previous, prev_alpha, current = current, alpha, following


def save_animated_webp(
    frames: Sequence[Image.Image],
    out_path: str | Path,
    *,
    fps: float = DEFAULT_WEBP_FPS,
    quality: int = 88,
    lossless: bool = False,
) -> Path:
    """Save an RGBA frame sequence as a transparent animated WebP with kmax=1 (no Qt delta ghosting)."""
    if not frames:
        raise ValueError("Cannot save animated WebP with 0 frames.")
    rgba_frames = [im if im.mode == "RGBA" else im.convert("RGBA") for im in frames]
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    frame_ms = 1000 / fps
    durations = [round((i + 1) * frame_ms) - round(i * frame_ms) for i in range(len(frames))]
    options = dict(quality=max(1, min(100, quality)), method=4, lossless=lossless)
    with tempfile.TemporaryDirectory(prefix=".webp-", dir=target.parent) as tmp:
        encoded = Path(tmp) / target.name
        rgba_frames[0].save(
            encoded, format="WEBP", save_all=True, append_images=rgba_frames[1:],
            duration=durations, loop=0, kmax=1, **options,
        )
        with Image.open(encoded) as clip:
            merged = clip.n_frames < len(frames)
        if merged:
            _save_fixed_rate_webp(encoded, rgba_frames, durations, options)
        encoded.replace(target)
    return target


def _save_fixed_rate_webp(
    target: Path, frames: list[Image.Image], durations: list[int], options: dict[str, Any],
) -> None:
    """libwebp coalesces holds. Emit one independently decodable frame per runtime tick."""
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return tag + struct.pack("<I", len(payload)) + payload + bytes(len(payload) % 2)

    width, height = frames[0].size
    size = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    with target.open("wb") as output:
        output.write(b"RIFF" + bytes(4) + b"WEBP")
        output.write(chunk(b"VP8X", bytes([0x12, 0, 0, 0]) + size))
        output.write(chunk(b"ANIM", bytes(6)))
        for frame, duration in zip(frames, durations):
            buffer = io.BytesIO()
            frame.save(buffer, format="WEBP", **options)
            data = buffer.getvalue()
            offset = 12
            # A still WebP can wrap VP8/VP8L in VP8X. ANMF takes only the image chunks.
            payload = bytearray()
            while offset < len(data):
                length = struct.unpack_from("<I", data, offset + 4)[0]
                end = offset + 8 + length + length % 2
                if data[offset:offset + 4] in (b"ALPH", b"VP8 ", b"VP8L"):
                    payload.extend(data[offset:end])
                offset = end
            # Full canvas at (0,0), replace previous pixels including transparent edges.
            header = bytes(6) + size + duration.to_bytes(3, "little") + bytes([2])
            output.write(chunk(b"ANMF", header + payload))
        riff_length = output.tell() - 8
        output.seek(4)
        output.write(struct.pack("<I", riff_length))


def _iter_video_frames(
    video_path: Path,
    *,
    target_frames: int | None = 14,
    target_fps: float | None = None,
    drop_closing_duplicate: bool = True,
    constant_velocity_loop: bool = False,
) -> Iterator[Image.Image]:
    """Extract evenly spaced RGB/RGBA frames from a video clip using ffmpeg.

    When ``target_fps`` is provided (e.g. ``24.0``), ffmpeg samples frames at that exact
    frame rate via ``-vf fps=<target_fps>``. When ``target_frames`` is ``None``, all
    sampled frames (optionally trimming the closing duplicate frame for seamless loops)
    are preserved.
    """
    with tempfile.TemporaryDirectory(prefix="xiaomi_vid_") as tmp:
        out_pattern = str(Path(tmp) / "frame_%04d.png")
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
        ]
        if target_fps is not None and target_fps > 0:
            cmd.extend(["-vf", f"fps={target_fps:g}"])
        elif not constant_velocity_loop:
            cmd.extend(["-vf", "fps=12"])
        cmd.append(out_pattern)
        subprocess.run(cmd, check=True)
        extracted = sorted(Path(tmp).glob("frame_*.png"))
        if not extracted:
            raise RuntimeError(f"ffmpeg extracted 0 frames from {video_path}")

        chosen: list[Path]
        if (
            constant_velocity_loop
            and target_frames is not None
            and target_fps is None
            and len(extracted) >= max(24, target_frames + 8)
        ):
            try:
                import numpy as np

                small = [
                    np.asarray(Image.open(p).convert("RGB").resize((128, 96)), dtype=np.float32)
                    for p in extracted
                ]
                # Deduplicate near-identical frames (e.g. 16fps padded to 30fps)
                uniq_idx = [0]
                for i in range(1, len(small)):
                    if float(np.abs(small[i] - small[uniq_idx[-1]]).mean()) >= 1.2:
                        uniq_idx.append(i)
                u = [small[i] for i in uniq_idx]

                if len(u) >= target_frames + 6:
                    # Skip initial slow ease-in frames and locate minimum-seam active gait loop
                    min_len = max(target_frames + 2, 16)
                    start_lo = min(4, max(0, len(u) - min_len - 2))
                    end_hi = max(start_lo + min_len + 1, len(u) - 2)
                    best: tuple[float, int, int] | None = None
                    for s in range(start_lo, max(start_lo + 1, end_hi - min_len)):
                        for e in range(s + min_len, min(end_hi, s + 48)):
                            seam = float(np.abs(u[e] - u[s]).mean())
                            if best is None or seam < best[0]:
                                best = (seam, s, e)
                    if best is not None:
                        _, s, e = best
                        seg = u[s:e]
                        cum = [0.0]
                        for i in range(len(seg)):
                            d = float(np.abs(seg[(i + 1) % len(seg)] - seg[i]).mean())
                            cum.append(cum[-1] + d)
                        total = cum[-1] if cum[-1] > 0 else 1.0
                        picked_u: list[int] = []
                        for k in range(target_frames):
                            target = k * total / float(target_frames)
                            idx = min(range(len(seg)), key=lambda j: abs(cum[j] - target))
                            u_idx = s + idx
                            if not picked_u or picked_u[-1] != u_idx:
                                picked_u.append(u_idx)
                        chosen = [extracted[uniq_idx[idx]] for idx in picked_u]
                    else:
                        chosen = []
                else:
                    chosen = []
            except Exception as exc:
                logger.warning("Constant-velocity loop analysis fell back for %s: %s", video_path.name, exc)
                chosen = []
        else:
            chosen = []

        if not chosen:
            pool = extracted
            if target_frames is None:
                if drop_closing_duplicate and len(pool) > 4:
                    pool = pool[:-1]
                chosen = pool
            else:
                if drop_closing_duplicate and len(pool) > max(4, target_frames):
                    pool = pool[:-1]
                count = min(target_frames, len(pool))
                if count == len(pool):
                    chosen = pool
                else:
                    indices = [
                        min(len(pool) - 1, int(round(i * (len(pool) - 1) / max(1, count - 1))))
                        for i in range(count)
                    ]
                    seen: set[int] = set()
                    chosen = []
                    for idx in indices:
                        if idx not in seen:
                            seen.add(idx)
                            chosen.append(pool[idx])

        for p in chosen:
            with Image.open(p) as im:
                yield im.convert("RGBA" if "A" in im.getbands() else "RGB")


def extract_video_frames(
    video_path: Path, *, target_frames: int | None = 14, target_fps: float | None = None,
    drop_closing_duplicate: bool = True, constant_velocity_loop: bool = False,
) -> list[Image.Image]:
    return list(_iter_video_frames(
        video_path, target_frames=target_frames, target_fps=target_fps,
        drop_closing_duplicate=drop_closing_duplicate, constant_velocity_loop=constant_velocity_loop,
    ))


def compose_video_sequence(
    state_name: str,
    cutout_frames: list[Image.Image],
) -> list[Image.Image]:
    """Normalize an animated sequence with ONE shared scale & baseline to prevent jitter."""
    if not cutout_frames:
        raise ValueError(f"Empty video cutout sequence for '{state_name}'")

    bboxes: list[tuple[int, int, int, int]] = []
    for im in cutout_frames:
        rgba = im.convert("RGBA")
        alpha = rgba.getchannel("A")
        clean_mask = alpha.point(lambda a: 255 if a > 12 else 0)
        bb = clean_mask.getbbox() or alpha.getbbox()
        if bb is None:
            raise ValueError(f"Transparent frame encountered in video sequence '{state_name}'")
        bboxes.append(bb)

    # Compute union bounding box across the whole clip so camera/scale never jitters
    u_left = min(b[0] for b in bboxes)
    u_top = min(b[1] for b in bboxes)
    u_right = max(b[2] for b in bboxes)
    u_bottom = max(b[3] for b in bboxes)
    u_w = max(1, u_right - u_left)
    u_h = max(1, u_bottom - u_top)

    bounds = STATE_FIT_BOUNDS.get(state_name, (200, 180))
    scale = min(bounds[0] / u_w, bounds[1] / u_h)
    scaled_w = max(1, int(round(u_w * scale)))
    scaled_h = max(1, int(round(u_h * scale)))

    cw, ch = CANVAS_SIZE
    grounded = state_name not in NON_GROUNDED_STATES
    paste_x = (cw - scaled_w) // 2
    paste_y = (ch - BOTTOM_MARGIN - scaled_h) if grounded else (ch - scaled_h) // 2

    # Estimate representative grounded subject width for soft contact shadow
    median_w = sorted((b[2] - b[0]) for b in bboxes)[len(bboxes) // 2]
    shadow_rx = int(max(32, min(92, median_w * scale * 0.36)))
    base_shadow = (
        make_ground_shadow(
            CANVAS_SIZE,
            center_x=cw // 2,
            base_y=ch - BOTTOM_MARGIN,
            rx=shadow_rx,
            ry=4,
            max_alpha=64,
        )
        if grounded
        else None
    )

    out_frames: list[Image.Image] = []
    for im in cutout_frames:
        cropped = im.convert("RGBA").crop((u_left, u_top, u_right, u_bottom))
        resized = cropped.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)
        fg = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
        fg.paste(resized, (paste_x, paste_y))
        if base_shadow is not None:
            out_frames.append(Image.alpha_composite(base_shadow, fg))
        else:
            out_frames.append(fg)
    return out_frames


def compose_transition_sequence(
    from_state: str,
    to_state: str,
    cutout_frames: list[Image.Image],
    *,
    state_poses: tuple[Image.Image, Image.Image] | None = None,
) -> list[Image.Image]:
    """Compose a transition sequence with linear fit-bound, baseline, and shadow interpolation."""
    if len(cutout_frames) < 2:
        raise ValueError(f"Transition '{from_state}->{to_state}' requires two endpoint frames")

    def subject_box(im: Image.Image) -> tuple[int, int, int, int]:
        alpha = im.getchannel("A")
        # Ignore the contact shadow when measuring a composed state's body.
        box = alpha.point(lambda a: 255 if a > 96 else 0).getbbox() or alpha.getbbox()
        if box is None:
            raise ValueError(f"Transparent endpoint in '{from_state}->{to_state}'")
        return box

    cw, ch = CANVAS_SIZE
    endpoints = (cutout_frames[0], cutout_frames[-1])
    if state_poses is None:
        state_poses = (
            compose_video_sequence(from_state, [endpoints[0]])[0],
            compose_video_sequence(to_state, [endpoints[1]])[0],
        )
    transforms = []
    for source, pose in zip(endpoints, state_poses):
        x0, y0, x1, y1 = subject_box(source)
        left, top, right, bottom = subject_box(pose)
        sx, sy = (right - left) / (x1 - x0), (bottom - top) / (y1 - y0)
        dx, dy = left - x0 * sx, top - y0 * sy
        # A stray tuft at the extremity can shift the fitted face and paws by several pixels.
        # Register the actual body and markings without replacing frames with a state still.
        fitted = source.transform(
            CANVAS_SIZE, Image.Transform.AFFINE, (1 / sx, 0, -dx / sx, 0, 1 / sy, -dy / sy),
            Image.Resampling.BICUBIC,
        )
        def registration_planes(frame: Image.Image) -> tuple[Image.Image, Image.Image]:
            mask = frame.getchannel("A").point(lambda a: 255 if a > 96 else 0)
            return mask, Image.composite(frame.convert("L"), Image.new("L", CANVAS_SIZE, 136), mask)

        ref_planes, fit_planes = registration_planes(pose), registration_planes(fitted)
        def registration_error(offset: tuple[int, int]) -> float:
            return sum(
                ImageStat.Stat(ImageChops.difference(ref, ImageChops.offset(fit, *offset))).sum[0]
                for ref, fit in zip(ref_planes, fit_planes)
            )

        offsets = [(x, y) for x in range(-5, 6) for y in range(-5, 6)]
        ox, oy = min(offsets, key=lambda p: (registration_error(p), abs(p[0]) + abs(p[1])))
        transforms.append((sx, sy, dx + ox, dy + oy))
    shadow_from = 0 if from_state in NON_GROUNDED_STATES else 64
    shadow_to = 0 if to_state in NON_GROUNDED_STATES else 64
    frames = []
    for i, im in enumerate(cutout_frames):
        t = i / max(1, len(cutout_frames) - 1)
        sx, sy, dx, dy = (a + (b - a) * t for a, b in zip(*transforms))
        body = im.transform(
            CANVAS_SIZE, Image.Transform.AFFINE, (1 / sx, 0, -dx / sx, 0, 1 / sy, -dy / sy),
            Image.Resampling.BICUBIC,
        )
        opacity = round(shadow_from + (shadow_to - shadow_from) * t)
        if opacity:
            left, _, right, _ = subject_box(body)
            shadow = make_ground_shadow(
                CANVAS_SIZE, center_x=cw // 2, base_y=ch - BOTTOM_MARGIN,
                rx=int(max(32, min(92, (right - left) * 0.36))), ry=4, max_alpha=opacity,
            )
            body = Image.alpha_composite(shadow, body)
        frames.append(body)
    return frames


def _load_pet_meta(out_dir: Path) -> dict[str, Any]:
    meta_path = out_dir / "pet_meta.json"
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_state_frames(
    out_dir: Path,
    state_name: str,
    frames: list[Image.Image],
    *,
    fps: float | None = None,
    repeat: int | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    state_dir = out_dir / "sprites" / state_name
    state_dir.mkdir(parents=True, exist_ok=True)
    for stale in state_dir.glob("*.png"):
        stale.unlink()
    rel_paths: list[str] = []
    for idx, frame in enumerate(frames):
        rel = f"sprites/{state_name}/{state_name}_{idx}.png"
        frame.save(out_dir / rel, format="PNG")
        rel_paths.append(rel)
    return build_state_entry(state_name, rel_paths, fps=fps, repeat=repeat, label=label)


def _save_state_asset(
    out_dir: Path,
    state_name: str,
    frames: list[Image.Image],
    *,
    asset_format: str = "png",
    webp_quality: int = 88,
    fps: float | None = None,
    still_fps: float = DEFAULT_WEBP_FPS,
    repeat: int | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    if asset_format == "webp":
        resolved_fps = float(fps) if fps is not None else still_fps
        if fps is None:
            # Still-image poses use sparse motion keys. Keep their original tempo.
            source_fps = STATE_SPECS[state_name].fps
            keys = [frame.convert("RGBa") for frame in frames]
            count = max(1, round(len(keys) * resolved_fps / source_fps))
            frames = []
            for i in range(count):
                pos = i * len(keys) / count
                left = int(pos)
                frames.append(Image.blend(keys[left], keys[(left + 1) % len(keys)], pos - left).convert("RGBA"))
        rel = f"clips/{state_name}.webp"
        save_animated_webp(frames, out_dir / rel, fps=resolved_fps, quality=webp_quality)
        with Image.open(out_dir / rel) as clip:
            encoded_count = clip.n_frames
        return build_state_entry(
            state_name,
            clip=rel,
            frame_count=encoded_count,
            fps=resolved_fps,
            repeat=repeat,
            label=label,
        )
    return _save_state_frames(out_dir, state_name, frames, fps=fps, repeat=repeat, label=label)


def _discover_transition_videos(videos_dir: Path) -> list[tuple[str, str, Path]]:
    trans_dir = videos_dir / "transitions"
    if not trans_dir.is_dir():
        return []
    found: list[tuple[str, str, Path]] = []
    seen_keys: set[tuple[str, str]] = set()
    ext_rank = {".mp4": 0, ".webm": 1, ".mov": 2}
    candidates = [
        p for p in trans_dir.iterdir()
        if p.is_file() and p.suffix.lower() in ext_rank and "__to__" in p.stem and "." not in p.stem
    ]
    candidates.sort(key=lambda p: (p.stem, ext_rank.get(p.suffix.lower(), 9)))
    for path in candidates:
        lhs, rhs = path.stem.split("__to__", 1)
        from_state, to_state = lhs.strip(), rhs.strip()
        if not from_state or not to_state:
            continue
        pair = (from_state, to_state)
        if pair in seen_keys:
            continue
        seen_keys.add(pair)
        found.append((from_state, to_state, path))
    return found


@contextmanager
def _build_workspace(destination: Path) -> Iterator[Path]:
    from PyQt6.QtCore import QLockFile

    destination.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(destination / ".asset-build.lock"))
    lock.setStaleLockTime(0)  # A live CPU build can legitimately take hours.
    if not lock.tryLock():
        raise RuntimeError(f"Could not lock asset output directory: {destination}")
    try:
        with tempfile.TemporaryDirectory(prefix=".asset-build-", dir=destination) as tmp:
            yield Path(tmp)
    finally:
        lock.unlock()


def build_assets(
    *,
    generated_dir: str | Path = "assets/generated_raw",
    raw_dir: str | Path = "assets/raw_photos",
    videos_dir: str | Path | None = None,
    out_dir: str | Path = "assets",
    walk_facing: str = "right",
    alpha_matting: str | bool = "",
    skip_rembg: bool = False,
    only_states: Sequence[str] | None = None,
    pet_name: str | None = None,
    format: str = "png",
    fps: float | None = None,
    build_transitions: bool = False,
    webp_quality: int = 88,
) -> tuple[Path, VerificationResult]:
    """Run the full cutout, normalization, micro-motion/video-frames, manifest, and verify pipeline."""
    destination = Path(out_dir)
    with _build_workspace(destination) as tmp:
        staging = tmp / "output"
        staging.mkdir()
        runtime_paths = ("sprites", "clips", "manifest.json")
        for name in (*runtime_paths, "pet_meta.json"):
            src = destination / name
            if src.is_dir():
                shutil.copytree(src, staging / name)
            elif src.is_file():
                shutil.copy2(src, staging / name)

        manifest, verification = _build_staged_assets(
            generated_dir=generated_dir, raw_dir=raw_dir, videos_dir=videos_dir, out_path=staging,
            walk_facing=walk_facing, alpha_matting=alpha_matting, skip_rembg=skip_rembg,
            only_states=only_states, pet_name=pet_name, format=format, fps=fps,
            build_transitions=build_transitions, webp_quality=webp_quality,
        )
        if verification.ok:
            _publish_assets(staging, destination, tmp / "backup", runtime_paths)
        if verification.contact_sheet:
            verification.contact_sheet = (
                destination / verification.contact_sheet.relative_to(staging) if verification.ok else None
            )
        return destination / manifest.name, verification


def _publish_assets(staging: Path, destination: Path, backup: Path, names: Sequence[str]) -> None:
    # Leave the running pet's files in place throughout generation and verification.
    # Replace changed files atomically, publish the manifest last, and roll back I/O errors.
    published: list[Path] = []
    try:
        for name in names:
            src = staging / name
            paths = {p.relative_to(staging) for p in src.rglob("*") if p.is_file()} if src.is_dir() else set()
            if src.is_file():
                paths.add(Path(name))
            elif src.is_dir():
                paths.update(p.relative_to(destination) for p in (destination / name).rglob("*") if p.is_file())
            for rel in sorted(paths):
                candidate = staging / rel
                old = destination / rel
                if old.is_file():
                    if candidate.exists() and filecmp.cmp(candidate, old, shallow=False):
                        continue
                    (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(old, backup / rel)
                old.parent.mkdir(parents=True, exist_ok=True)
                if candidate.exists():
                    candidate.replace(old)
                else:
                    old.unlink()
                published.append(rel)
    except OSError:
        for rel in reversed(published):
            if (backup / rel).exists():
                (backup / rel).replace(destination / rel)
            else:
                (destination / rel).unlink()
        raise


def _build_staged_assets(
    *, generated_dir: str | Path, raw_dir: str | Path, videos_dir: str | Path | None,
    out_path: Path, walk_facing: str, alpha_matting: str | bool, skip_rembg: bool,
    only_states: Sequence[str] | None, pet_name: str | None, format: str, fps: float | None,
    build_transitions: bool, webp_quality: int,
) -> tuple[Path, VerificationResult]:
    asset_format = str(format).strip().lower()
    if asset_format not in {"png", "webp"}:
        raise ValueError(f"Unsupported format {format!r}; expected 'png' or 'webp'.")
    is_webp = asset_format == "webp"
    effective_video_fps: float | None = (
        float(fps)
        if (fps is not None and float(fps) > 0)
        else (DEFAULT_WEBP_FPS if is_webp else None)
    )

    gen_path = Path(generated_dir)
    raw_path = Path(raw_dir)
    vid_path = Path(videos_dir) if videos_dir is not None else (gen_path.parent / "generated_videos")
    (out_path / "sprites").mkdir(parents=True, exist_ok=True)
    if is_webp:
        (out_path / "clips").mkdir(parents=True, exist_ok=True)

    pet_meta = _load_pet_meta(out_path)
    resolved_pet_name = (
        pet_name.strip()
        if isinstance(pet_name, str) and pet_name.strip()
        else (
            str(pet_meta["pet_name"]).strip()
            if isinstance(pet_meta.get("pet_name"), str) and str(pet_meta["pet_name"]).strip()
            else PET_NAME
        )
    )
    meta_scale = pet_meta.get("default_scale")
    resolved_default_scale = (
        float(meta_scale)
        if isinstance(meta_scale, (int, float)) and not isinstance(meta_scale, bool) and meta_scale > 0
        else DEFAULT_SCALE
    )
    custom_labels: dict[str, str] = {}
    if isinstance(pet_meta.get("state_labels"), dict):
        for k, v in pet_meta["state_labels"].items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                custom_labels[k] = v.strip()

    filter_states: set[str] | None = (
        {s.strip().lower() for s in only_states if s.strip()} if only_states else None
    )

    def want_state(name: str) -> bool:
        if filter_states is None:
            return True
        if name in filter_states:
            return True
        if name == "walk" and bool(filter_states & {"walk", "walk_left", "walk_right"}):
            return True
        return False

    global_matting, matting_states = parse_alpha_matting(alpha_matting)
    session: Any = None

    def get_session() -> Any:
        nonlocal session
        if session is None and not skip_rembg:
            session = create_rembg_session(REMBG_MODEL_NAME)
        return session

    def process_image_obj(raw_img: Image.Image, state_key: str) -> Image.Image:
        use_matting = should_use_alpha_matting(state_key, global_matting, matting_states)
        cut = cutout_image(
            raw_img,
            session=None if skip_rembg else get_session(),
            alpha_matting=use_matting,
            skip_rembg=skip_rembg,
        )
        return decontaminate_edges(cut)

    def process_source(src_file: Path, state_key: str) -> Image.Image:
        return process_image_obj(load_image_oriented(src_file), state_key)

    def process_video_source(
        video_file: Path,
        state_key: str,
        *,
        is_transition: bool = False,
    ) -> tuple[list[Image.Image], float]:
        if is_transition or effective_video_fps is not None:
            vid_fps = effective_video_fps if effective_video_fps is not None else DEFAULT_WEBP_FPS
            raw_frames = _iter_video_frames(
                video_file, target_frames=None, target_fps=vid_fps, drop_closing_duplicate=False,
            )
            def cutouts_at_fps() -> Iterator[Image.Image]:
                for frame in raw_frames:
                    frame.thumbnail((768, 768), Image.Resampling.LANCZOS)
                    yield process_image_obj(frame, state_key)

            return list(_iter_stabilized(cutouts_at_fps())), vid_fps

        target_count, legacy_fps = VIDEO_STATE_SETTINGS.get(state_key, (12, 8.0))
        rgb_frames = extract_video_frames(
            video_file,
            target_frames=target_count,
            constant_velocity_loop=(state_key == "walk"),
        )
        cutouts = []
        for frame in rgb_frames:
            if max(frame.size) > 768:
                frame = frame.copy()
                frame.thumbnail((768, 768), Image.Resampling.LANCZOS)
            cutouts.append(process_image_obj(frame, state_key))
        return cutouts, legacy_fps

    states_manifest: dict[str, dict[str, Any]] = {}
    existing_transitions: dict[str, dict[str, Any]] | None = None
    existing_manifest_path = out_path / "manifest.json"
    if filter_states is not None and existing_manifest_path.is_file():
        existing_data = json.loads(existing_manifest_path.read_text(encoding="utf-8"))
        if isinstance(existing_data.get("states"), dict):
            states_manifest.update(existing_data["states"])
        if isinstance(existing_data.get("transitions"), dict):
            existing_transitions = dict(existing_data["transitions"])

    first_available_source: Path | None = None

    # 1. Single-source generated poses (video clip > generated image > raw fallback for sulk)
    for state_name in GENERATED_SINGLE_STATES:
        if not want_state(state_name):
            continue
        vid_src = find_source_video(vid_path, state_name)
        if vid_src is not None:
            cutouts, vid_fps = process_video_source(vid_src, state_name)
            frames = compose_video_sequence(state_name, cutouts)
            del cutouts
            states_manifest[state_name] = _save_state_asset(
                out_path,
                state_name,
                frames,
                asset_format=asset_format,
                webp_quality=webp_quality,
                fps=vid_fps,
                repeat=1,
                label=custom_labels.get(state_name),
            )
            logger.info(
                "Built state '%s' (%d video frames @ %.1f fps, format=%s) from %s",
                state_name,
                len(frames),
                vid_fps,
                asset_format,
                vid_src.name,
            )
            continue

        src = find_source_image(gen_path, state_name)
        if src is None and state_name == "sulk":
            src = find_source_image(raw_path, RAW_SULK_FALLBACK)
            if src is not None:
                logger.info("Using raw fallback for 'sulk': %s", src)
        if src is None:
            logger.warning("Skipping missing source for state '%s'", state_name)
            continue
        if first_available_source is None:
            first_available_source = src

        cutout = process_source(src, state_name)
        frames = synthesize_state_frames(state_name, cutout)
        states_manifest[state_name] = _save_state_asset(
            out_path,
            state_name,
            frames,
            asset_format=asset_format,
            webp_quality=webp_quality,
            still_fps=effective_video_fps or DEFAULT_WEBP_FPS,
            label=custom_labels.get(state_name),
        )
        logger.info("Built state '%s' (%d frames, format=%s) from %s", state_name, len(frames), asset_format, src.name)

    # 2. Walk (video clip > generated image, mirrored into walk_left + walk_right)
    if want_state("walk"):
        walk_vid = find_source_video(vid_path, "walk")
        if walk_vid is not None:
            cutouts, vid_fps = process_video_source(walk_vid, "walk")
            primary_frames = compose_video_sequence("walk_right", cutouts)
            del cutouts
            mirrored_frames = [ImageOps.mirror(f) for f in primary_frames]
            left_frames, right_frames = (
                (mirrored_frames, primary_frames)
                if walk_facing == "right"
                else (primary_frames, mirrored_frames)
            )
            if is_webp:
                states_manifest["walk_right"] = _save_state_asset(
                    out_path,
                    "walk_right",
                    right_frames,
                    asset_format="webp",
                    webp_quality=webp_quality,
                    fps=vid_fps,
                    label=custom_labels.get("walk_right"),
                )
                states_manifest["walk_left"] = build_state_entry(
                    "walk_left",
                    mirror_of="walk_right",
                    frame_count=states_manifest["walk_right"]["frame_count"],
                    fps=vid_fps,
                    label=custom_labels.get("walk_left"),
                )
            else:
                states_manifest["walk_left"] = _save_state_frames(
                    out_path, "walk_left", left_frames, fps=vid_fps, label=custom_labels.get("walk_left")
                )
                states_manifest["walk_right"] = _save_state_frames(
                    out_path, "walk_right", right_frames, fps=vid_fps, label=custom_labels.get("walk_right")
                )
            logger.info(
                "Built 'walk_left' & 'walk_right' (%d video frames @ %.1f fps, format=%s, walk_facing=%s) from %s",
                len(right_frames),
                vid_fps,
                asset_format,
                walk_facing,
                walk_vid.name,
            )
        else:
            walk_src = find_source_image(gen_path, "walk")
            if walk_src is not None:
                if first_available_source is None:
                    first_available_source = walk_src
                walk_cutout = process_source(walk_src, "walk")
                left_frames, right_frames = synthesize_walk_frames(walk_cutout, walk_facing=walk_facing)
                if is_webp:
                    states_manifest["walk_right"] = _save_state_asset(
                        out_path,
                        "walk_right",
                        right_frames,
                        asset_format="webp",
                        webp_quality=webp_quality,
                        still_fps=effective_video_fps or DEFAULT_WEBP_FPS,
                        label=custom_labels.get("walk_right"),
                    )
                    states_manifest["walk_left"] = build_state_entry(
                        "walk_left",
                        mirror_of="walk_right",
                        fps=states_manifest["walk_right"]["fps"],
                        frame_count=states_manifest["walk_right"]["frame_count"],
                        label=custom_labels.get("walk_left"),
                    )
                else:
                    states_manifest["walk_left"] = _save_state_frames(
                        out_path, "walk_left", left_frames, label=custom_labels.get("walk_left")
                    )
                    states_manifest["walk_right"] = _save_state_frames(
                        out_path, "walk_right", right_frames, label=custom_labels.get("walk_right")
                    )
                logger.info(
                    "Built 'walk_left' & 'walk_right' (4 frames, format=%s, walk_facing=%s) from %s",
                    asset_format,
                    walk_facing,
                    walk_src.name,
                )
            else:
                logger.warning("Skipping missing source for 'walk' (walk_left/walk_right)")

    # 3. Easter eggs (video clip > AI-completed generated image > raw photo fallback)
    for state_name, raw_stem in RAW_EASTER_SOURCES.items():
        if not want_state(state_name):
            continue
        vid_src = find_source_video(vid_path, state_name)
        if vid_src is not None:
            cutouts, vid_fps = process_video_source(vid_src, state_name)
            frames = compose_video_sequence(state_name, cutouts)
            del cutouts
            states_manifest[state_name] = _save_state_asset(
                out_path,
                state_name,
                frames,
                asset_format=asset_format,
                webp_quality=webp_quality,
                fps=vid_fps,
                label=custom_labels.get(state_name),
            )
            logger.info(
                "Built easter egg '%s' (%d video frames @ %.1f fps, format=%s) from %s",
                state_name,
                len(frames),
                vid_fps,
                asset_format,
                vid_src.name,
            )
            continue

        src = find_source_image(gen_path, state_name) or find_source_image(raw_path, raw_stem)
        if src is None:
            logger.warning("Skipping missing source '%s' for '%s'", raw_stem, state_name)
            continue
        if first_available_source is None:
            first_available_source = src
        cutout = process_source(src, state_name)
        frames = synthesize_state_frames(state_name, cutout)
        states_manifest[state_name] = _save_state_asset(
            out_path,
            state_name,
            frames,
            asset_format=asset_format,
            webp_quality=webp_quality,
            still_fps=effective_video_fps or DEFAULT_WEBP_FPS,
            label=custom_labels.get(state_name),
        )
        logger.info("Built easter egg '%s' (%d frames, format=%s) from %s", state_name, len(frames), asset_format, src.name)

    if not states_manifest:
        raise FileNotFoundError(
            f"No source images found in generated_dir={gen_path} or raw_dir={raw_path}."
        )

    # 3b. Transition clips (videos_dir/transitions/<from>__to__<to>.{mp4,webm,mov})
    transitions_manifest: dict[str, dict[str, Any]] | None = existing_transitions
    if build_transitions:
        def state_pose(name: str) -> Image.Image:
            entry = states_manifest[name]
            mirror = entry.get("mirror_of")
            if mirror:
                return ImageOps.mirror(state_pose(mirror))
            relative_path = entry.get("clip") or entry["frames"][0]
            with Image.open(out_path / relative_path) as image:
                return image.convert("RGBA")

        edge_meta = {edge.key: edge for edge in MULTI_HUB_TRANSITION_EDGES}
        base_transitions: dict[str, dict[str, Any]] = {}
        for from_state, to_state, trans_vid in _discover_transition_videos(vid_path):
            key = f"{from_state}->{to_state}"
            cutouts, trans_fps = process_video_source(trans_vid, key, is_transition=True)
            frames = compose_transition_sequence(
                from_state, to_state, cutouts, state_poses=(state_pose(from_state), state_pose(to_state)),
            )
            del cutouts
            meta_edge = edge_meta.get(key)
            interruptible = meta_edge.interruptible if meta_edge is not None else True
            weight = meta_edge.weight if meta_edge is not None else 1.0
            if is_webp:
                rel = f"clips/transitions/{from_state}__to__{to_state}.webp"
                save_animated_webp(frames, out_path / rel, fps=trans_fps, quality=webp_quality)
                with Image.open(out_path / rel) as clip:
                    encoded_count = clip.n_frames
                base_transitions[key] = build_transition_entry(
                    from_state,
                    to_state,
                    clip=rel,
                    fps=trans_fps,
                    frame_count=encoded_count,
                    interruptible=interruptible,
                    weight=weight,
                )
            else:
                t_dir = out_path / "sprites" / "transitions" / f"{from_state}__to__{to_state}"
                t_dir.mkdir(parents=True, exist_ok=True)
                for stale in t_dir.glob("*.png"):
                    stale.unlink()
                rel_paths: list[str] = []
                for idx, frame in enumerate(frames):
                    rel = f"sprites/transitions/{from_state}__to__{to_state}/frame_{idx}.png"
                    frame.save(out_path / rel, format="PNG")
                    rel_paths.append(rel)
                base_transitions[key] = build_transition_entry(
                    from_state,
                    to_state,
                    frames=rel_paths,
                    fps=trans_fps,
                    frame_count=len(frames),
                    interruptible=interruptible,
                    weight=weight,
                )
            logger.info(
                "Built transition '%s' (%d frames @ %.1f fps, format=%s) from %s",
                key,
                len(frames),
                trans_fps,
                asset_format,
                trans_vid.name,
            )
        if base_transitions:
            transitions_manifest = {**(existing_transitions or {}), **expand_multi_hub_manifest_entries(base_transitions)}
        elif transitions_manifest is None:
            transitions_manifest = {}

    # 4. Circular avatar icon (sprites/icon.png)
    if filter_states is None or not (out_path / ICON_REL_PATH).is_file():
        meta_icon_stem = pet_meta.get("raw_icon_source")
        icon_src = (
            find_source_image(gen_path, "icon")
            or (
                find_source_image(raw_path, str(meta_icon_stem))
                if isinstance(meta_icon_stem, str) and meta_icon_stem.strip()
                else None
            )
            or find_source_image(raw_path, RAW_ICON_SOURCE)
            or find_source_image(gen_path, "stand")
            or first_available_source
        )
        if icon_src is not None:
            icon_img = build_circular_icon(load_image_oriented(icon_src), ICON_SIZE)
            icon_img.save(out_path / ICON_REL_PATH, format="PNG")
            logger.info("Built circular icon -> %s (from %s)", out_path / ICON_REL_PATH, icon_src.name)
        else:
            # Fallback to first built video frame if only videos were supplied
            fallback_clip = out_path / "clips" / "stand.webp"
            fallback_png = out_path / "sprites" / "stand" / "stand_0.png"
            fallback_src = fallback_clip if fallback_clip.is_file() else (fallback_png if fallback_png.is_file() else None)
            if fallback_src is not None:
                icon_img = build_circular_icon(load_image_oriented(fallback_src), ICON_SIZE)
                icon_img.save(out_path / ICON_REL_PATH, format="PNG")
                logger.info("Built circular icon -> %s (from %s)", out_path / ICON_REL_PATH, fallback_src.name)
            else:
                logger.warning("No source image available to generate %s", ICON_REL_PATH)

    # 5. Write manifest.json (v2 for webp or transitions, v1 otherwise)
    manifest_version = (
        MANIFEST_V2_VERSION if (is_webp or transitions_manifest or any(
            entry.get("clip") or entry.get("mirror_of") for entry in states_manifest.values()
        )) else MANIFEST_VERSION
    )
    manifest = build_manifest(
        states_manifest,
        icon=ICON_REL_PATH,
        pet_name=resolved_pet_name,
        default_scale=resolved_default_scale,
        version=manifest_version,
        transitions=transitions_manifest if (manifest_version == MANIFEST_V2_VERSION and transitions_manifest) else None,
    )
    manifest_path = out_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 6. Auto-verify & generate contact_sheet.png
    verification = verify_manifest(manifest_path, generate_contact_sheet=True)
    return manifest_path, verification


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[build_assets] %(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(
        description="Build transparent 256x256 sprite frames and manifest.json for a desktop pet."
    )
    parser.add_argument(
        "--pet-id",
        default="",
        help="Optional pet workspace ID under assets/pets/<pet-id> (auto-sets directories)",
    )
    parser.add_argument(
        "--pet-name",
        default=None,
        help="Display name written into manifest.json (defaults to pet_meta.json or 小咪)",
    )
    parser.add_argument(
        "--generated-dir",
        default=None,
        help="Directory with AI-generated pose images (default: assets/generated_raw)",
    )
    parser.add_argument(
        "--raw-dir",
        default=None,
        help="Directory with real photos for easter eggs/icon (default: assets/raw_photos)",
    )
    parser.add_argument(
        "--videos-dir",
        default=None,
        help="Directory with AI-generated loop videos per state (default: sibling generated_videos/)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Output assets directory (default: assets)",
    )
    parser.add_argument(
        "--walk-facing",
        choices=("right", "left"),
        default="right",
        help="Initial facing direction of walk source image (default: right)",
    )
    parser.add_argument(
        "--alpha-matting",
        nargs="?",
        const="all",
        default="",
        help="Enable rembg alpha matting globally (--alpha-matting) or for specific states (e.g. stand,walk)",
    )
    parser.add_argument(
        "--skip-rembg",
        action="store_true",
        help="Skip rembg background removal (use when inputs are already RGBA transparent cutouts)",
    )
    parser.add_argument(
        "--states",
        default="",
        help="Optional comma-separated subset of states to rebuild incrementally (preserves other states in manifest.json)",
    )
    parser.add_argument(
        "--format",
        choices=("png", "webp"),
        default="png",
        help="Output asset format: 'png' (v1 compatible) or 'webp' (24fps v2 animated RGBA WebP)",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=None,
        help="Target FPS for video extraction & playback (defaults to 24.0 when --format webp)",
    )
    parser.add_argument(
        "--build-transitions",
        action="store_true",
        help="Scan videos_dir/transitions/ and build multi-hub transition clips into manifest.json",
    )
    parser.add_argument(
        "--webp-quality",
        type=int,
        default=88,
        help="WebP encoding quality 1-100 (default: 88)",
    )
    args = parser.parse_args(argv)

    pet_id = args.pet_id.strip()
    if pet_id and pet_id != "xiaomi":
        base_dir = Path("assets") / "pets" / pet_id
        generated_dir = args.generated_dir or str(base_dir / "generated_raw")
        raw_dir = args.raw_dir or str(base_dir / "raw_photos")
        videos_dir = args.videos_dir or str(base_dir / "generated_videos")
        out_dir = args.out_dir or str(base_dir)
    else:
        generated_dir = args.generated_dir or "assets/generated_raw"
        raw_dir = args.raw_dir or "assets/raw_photos"
        videos_dir = args.videos_dir
        out_dir = args.out_dir or "assets"

    only_states = [s.strip() for s in args.states.split(",") if s.strip()] or None
    try:
        manifest_path, verification = build_assets(
            generated_dir=generated_dir,
            raw_dir=raw_dir,
            videos_dir=videos_dir,
            out_dir=out_dir,
            walk_facing=args.walk_facing,
            alpha_matting=args.alpha_matting,
            skip_rembg=args.skip_rembg,
            only_states=only_states,
            pet_name=args.pet_name,
            format=args.format,
            fps=args.fps,
            build_transitions=args.build_transitions,
            webp_quality=args.webp_quality,
        )
    except Exception as exc:
        logger.error("Build failed: %s", exc)
        return 1

    if not verification.ok:
        logger.error("Verification failed for %s:", manifest_path)
        for err in verification.errors:
            logger.error("  - %s", err)
        return 1

    trans_note = (
        f", {verification.checked_transitions} transitions"
        if verification.checked_transitions > 0
        else ""
    )
    print(
        f"[build_assets] Built {verification.checked_states} states "
        f"({verification.checked_frames} frames{trans_note}) -> {manifest_path}"
    )
    if verification.contact_sheet:
        print(f"[build_assets] Contact sheet: {verification.contact_sheet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
