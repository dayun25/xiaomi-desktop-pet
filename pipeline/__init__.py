"""Asset cutout, alignment, micro-motion, and verification pipeline for XiaoMi."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

MANIFEST_VERSION = 1
MANIFEST_V2_VERSION = 2
DEFAULT_WEBP_FPS = 24.0
PET_NAME = "小咪"
CANVAS_SIZE: tuple[int, int] = (256, 256)
DEFAULT_SCALE = 0.72
ICON_REL_PATH = "sprites/icon.png"
ICON_SIZE: tuple[int, int] = (128, 128)
CONTACT_SHEET_REL_PATH = "sprites/contact_sheet.png"
BOTTOM_MARGIN = 4

NON_GROUNDED_STATES: frozenset[str] = frozenset({"drag", "fall"})


@dataclass(frozen=True)
class StateSpec:
    name: str
    label: str
    fps: float
    loop: bool
    anchor_offset: tuple[int, int]
    move_vx: float
    frame_count: int
    repeat: int | None = None

    @property
    def grounded(self) -> bool:
        return self.name not in NON_GROUNDED_STATES


STATE_ORDER: tuple[str, ...] = (
    "stand",
    "walk_left",
    "walk_right",
    "patpat",
    "sleep",
    "drag",
    "fall",
    "feed",
    "sulk",
    "easter_sploot",
    "easter_belly",
    "easter_pillow",
)

STATE_SPECS: dict[str, StateSpec] = {
    "stand": StateSpec(
        name="stand",
        label="发呆",
        fps=4.0,
        loop=True,
        anchor_offset=(0, 0),
        move_vx=0.0,
        frame_count=6,
    ),
    "walk_left": StateSpec(
        name="walk_left",
        label="向左散步",
        fps=6.0,
        loop=True,
        anchor_offset=(0, 0),
        move_vx=-45.0,
        frame_count=4,
    ),
    "walk_right": StateSpec(
        name="walk_right",
        label="向右散步",
        fps=6.0,
        loop=True,
        anchor_offset=(0, 0),
        move_vx=45.0,
        frame_count=4,
    ),
    "patpat": StateSpec(
        name="patpat",
        label="摸头享受",
        fps=6.5,
        loop=False,
        repeat=2,
        anchor_offset=(0, 0),
        move_vx=0.0,
        frame_count=4,
    ),
    "sleep": StateSpec(
        name="sleep",
        label="打盹",
        fps=2.5,
        loop=True,
        anchor_offset=(0, 4),
        move_vx=0.0,
        frame_count=6,
    ),
    "drag": StateSpec(
        name="drag",
        label="被拎起",
        fps=5.0,
        loop=True,
        anchor_offset=(0, 0),
        move_vx=0.0,
        frame_count=3,
    ),
    "fall": StateSpec(
        name="fall",
        label="下落",
        fps=6.0,
        loop=True,
        anchor_offset=(0, 0),
        move_vx=0.0,
        frame_count=2,
    ),
    "feed": StateSpec(
        name="feed",
        label="干饭",
        fps=5.0,
        loop=False,
        repeat=2,
        anchor_offset=(0, 0),
        move_vx=0.0,
        frame_count=4,
    ),
    "sulk": StateSpec(
        name="sulk",
        label="小脾气",
        fps=3.0,
        loop=False,
        repeat=2,
        anchor_offset=(0, 0),
        move_vx=0.0,
        frame_count=2,
    ),
    "easter_sploot": StateSpec(
        name="easter_sploot",
        label="大字趴",
        fps=3.0,
        loop=True,
        anchor_offset=(0, 6),
        move_vx=0.0,
        frame_count=6,
    ),
    "easter_belly": StateSpec(
        name="easter_belly",
        label="翻肚皮",
        fps=3.0,
        loop=True,
        anchor_offset=(0, 6),
        move_vx=0.0,
        frame_count=6,
    ),
    "easter_pillow": StateSpec(
        name="easter_pillow",
        label="枕小枕头",
        fps=2.5,
        loop=True,
        anchor_offset=(0, 6),
        move_vx=0.0,
        frame_count=6,
    ),
}


def build_state_entry(
    state_name: str,
    frames: list[str] | None = None,
    *,
    clip: str | None = None,
    frame_count: int | None = None,
    mirror_of: str | None = None,
    fps: float | None = None,
    repeat: int | None = None,
    label: str | None = None,
    face_anchor: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Build a manifest state entry supporting v1 PNG frames and v2 WebP clips / mirror_of."""
    spec = STATE_SPECS[state_name]
    entry: dict[str, Any] = {
        "label": label.strip() if isinstance(label, str) and label.strip() else spec.label,
    }
    if mirror_of is not None:
        entry["mirror_of"] = mirror_of
        if frame_count is not None and frame_count > 0:
            entry["frame_count"] = int(frame_count)
    elif clip is not None:
        entry["clip"] = clip.replace("\\", "/")
        if frame_count is not None and frame_count > 0:
            entry["frame_count"] = int(frame_count)
    else:
        entry["frames"] = [p.replace("\\", "/") for p in (frames or [])]

    entry["fps"] = float(fps) if fps is not None else spec.fps
    entry["loop"] = spec.loop
    resolved_repeat = repeat if repeat is not None else spec.repeat
    if not spec.loop and resolved_repeat is not None:
        entry["repeat"] = int(resolved_repeat)
    entry["anchor_offset"] = list(spec.anchor_offset)
    entry["move_vx"] = spec.move_vx
    if face_anchor is not None:
        entry["face_anchor"] = [float(face_anchor[0]), float(face_anchor[1])]
    return entry


def build_transition_entry(
    from_state: str,
    to_state: str,
    *,
    clip: str | None = None,
    frames: list[str] | None = None,
    fps: float = DEFAULT_WEBP_FPS,
    frame_count: int | None = None,
    reverse_of: str | None = None,
    mirror_of: str | None = None,
    interruptible: bool = True,
    weight: float = 1.0,
) -> dict[str, Any]:
    """Build a single v2 manifest transition entry."""
    entry: dict[str, Any] = {
        "from_state": from_state,
        "to_state": to_state,
    }
    if reverse_of is not None:
        entry["reverse_of"] = reverse_of
    elif mirror_of is not None:
        entry["mirror_of"] = mirror_of
    elif clip is not None:
        entry["clip"] = clip.replace("\\", "/")
    elif frames is not None:
        entry["frames"] = [p.replace("\\", "/") for p in frames]

    entry["fps"] = float(fps)
    if frame_count is not None and frame_count > 0:
        entry["frame_count"] = int(frame_count)
    elif frames:
        entry["frame_count"] = len(frames)
    entry["interruptible"] = bool(interruptible)
    entry["weight"] = float(weight)
    return entry


def build_manifest(
    states: dict[str, dict[str, Any]],
    icon: str = ICON_REL_PATH,
    canvas_size: tuple[int, int] = CANVAS_SIZE,
    *,
    pet_name: str = PET_NAME,
    default_scale: float = DEFAULT_SCALE,
    version: int = MANIFEST_VERSION,
    transitions: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the top-level manifest dictionary (v1 or v2)."""
    ordered_states: dict[str, dict[str, Any]] = {}
    for name in STATE_ORDER:
        if name in states:
            ordered_states[name] = states[name]
    for name, entry in states.items():
        if name not in ordered_states:
            ordered_states[name] = entry

    resolved_name = pet_name.strip() if isinstance(pet_name, str) and pet_name.strip() else PET_NAME
    manifest: dict[str, Any] = {
        "version": int(version),
        "pet_name": resolved_name,
        "canvas_size": [int(canvas_size[0]), int(canvas_size[1])],
        "default_scale": float(default_scale),
        "icon": icon.replace("\\", "/"),
        "states": ordered_states,
    }
    if transitions is not None:
        manifest["transitions"] = transitions
    return manifest


def make_ground_shadow(
    canvas_size: tuple[int, int] = CANVAS_SIZE,
    center_x: int | None = None,
    base_y: int | None = None,
    rx: int = 62,
    ry: int = 4,
    max_alpha: int = 66,
) -> Image.Image:
    """Create a soft semi-transparent elliptical contact shadow for grounded poses.

    The shadow stays strictly above ``base_y`` (exclusive row index, default
    ``canvas_h - BOTTOM_MARGIN`` = 252) so the canvas bottom margin remains clear.
    """
    w, h = canvas_size
    cx = w // 2 if center_x is None else int(center_x)
    by = (h - BOTTOM_MARGIN) if base_y is None else int(base_y)
    rx = max(16, min(int(rx), w // 2 - 6))
    ry = max(2, min(int(ry), 10))
    blur_r = 2

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cy = by - ry - blur_r
    draw.ellipse(
        [cx - rx, cy - ry, cx + rx, cy + ry],
        fill=(18, 18, 26, max_alpha),
    )
    inner_rx = max(8, int(rx * 0.62))
    inner_ry = max(1, int(ry * 0.55))
    draw.ellipse(
        [cx - inner_rx, cy - inner_ry, cx + inner_rx, cy + inner_ry],
        fill=(10, 10, 18, min(255, int(max_alpha * 1.15))),
    )
    layer = layer.filter(ImageFilter.GaussianBlur(radius=blur_r))

    if by < h:
        clear = ImageDraw.Draw(layer)
        clear.rectangle([0, by, w - 1, h - 1], fill=(0, 0, 0, 0))
    return layer


__all__ = [
    "BOTTOM_MARGIN",
    "CANVAS_SIZE",
    "CONTACT_SHEET_REL_PATH",
    "DEFAULT_SCALE",
    "DEFAULT_WEBP_FPS",
    "ICON_REL_PATH",
    "ICON_SIZE",
    "MANIFEST_V2_VERSION",
    "MANIFEST_VERSION",
    "NON_GROUNDED_STATES",
    "PET_NAME",
    "STATE_ORDER",
    "STATE_SPECS",
    "StateSpec",
    "build_manifest",
    "build_state_entry",
    "build_transition_entry",
    "make_ground_shadow",
]
