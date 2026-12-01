"""Offline development placeholder sprite generator for XiaoMi desktop pet.

Uses only Pillow and the Python standard library (zero rembg/network usage) to
generate a complete, contract-compliant asset pack in well under 1 second.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from pipeline import (
    BOTTOM_MARGIN,
    CANVAS_SIZE,
    ICON_REL_PATH,
    ICON_SIZE,
    STATE_ORDER,
    STATE_SPECS,
    build_manifest,
    build_state_entry,
    make_ground_shadow,
)

# XiaoMi tabby-and-white placeholder palette
FUR_TABBY = (132, 114, 98, 255)
FUR_STRIPE = (74, 60, 50, 255)
FUR_WHITE = (247, 244, 238, 255)
FUR_OUTLINE = (58, 48, 40, 255)
TOE_SPOT = (138, 108, 86, 255)
PINK_SOFT = (238, 166, 174, 255)
NOSE_DARK = (46, 40, 38, 255)
EYE_GOLD = (196, 212, 106, 255)
EYE_PUPIL = (30, 30, 34, 255)
PILLOW_CREAM = (246, 234, 214, 255)
PILLOW_CHERRY = (212, 74, 88, 255)
FISH_BLUE = (122, 184, 226, 255)
HEART_PINK = (242, 102, 134, 255)
BADGE_BG = (32, 34, 42, 210)
BADGE_FG = (250, 250, 252, 255)


def _draw_cat_face(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    rx: int = 44,
    ry: int = 38,
    eye_style: str = "round",
    tongue: bool = False,
) -> None:
    """Draw XiaoMi's signature round tabby head with white forehead blaze."""
    # Ears
    left_ear = [(cx - rx + 4, cy - 12), (cx - rx + 10, cy - ry - 20), (cx - 10, cy - ry + 6)]
    right_ear = [(cx + rx - 4, cy - 12), (cx + rx - 10, cy - ry - 20), (cx + 10, cy - ry + 6)]
    draw.polygon(left_ear, fill=FUR_TABBY, outline=FUR_OUTLINE)
    draw.polygon(right_ear, fill=FUR_TABBY, outline=FUR_OUTLINE)
    # Inner pink ears
    draw.polygon(
        [(cx - rx + 9, cy - 14), (cx - rx + 13, cy - ry - 10), (cx - 16, cy - ry + 8)],
        fill=PINK_SOFT,
    )
    draw.polygon(
        [(cx + rx - 9, cy - 14), (cx + rx - 13, cy - ry - 10), (cx + 16, cy - ry + 8)],
        fill=PINK_SOFT,
    )

    # Head base
    draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)

    # Forehead stripes + white blaze in the center
    for dx in (-14, 14):
        draw.line([(cx + dx, cy - ry + 4), (cx + dx // 2, cy - ry + 18)], fill=FUR_STRIPE, width=3)
    draw.ellipse([cx - 5, cy - ry + 6, cx + 5, cy - ry + 18], fill=FUR_WHITE)

    # White muzzle / cheeks
    draw.ellipse([cx - 24, cy + 2, cx + 24, cy + ry - 2], fill=FUR_WHITE)

    # Eyes
    eye_y = cy - 4
    if eye_style == "round":
        for ex in (cx - 16, cx + 16):
            draw.ellipse([ex - 9, eye_y - 9, ex + 9, eye_y + 9], fill=EYE_GOLD, outline=FUR_OUTLINE)
            draw.ellipse([ex - 5, eye_y - 5, ex + 5, eye_y + 5], fill=EYE_PUPIL)
            draw.ellipse([ex - 3, eye_y - 4, ex, eye_y - 1], fill=FUR_WHITE)
    elif eye_style == "wide":
        for ex in (cx - 16, cx + 16):
            draw.ellipse([ex - 11, eye_y - 11, ex + 11, eye_y + 11], fill=EYE_GOLD, outline=FUR_OUTLINE)
            draw.ellipse([ex - 6, eye_y - 6, ex + 6, eye_y + 6], fill=EYE_PUPIL)
            draw.ellipse([ex - 4, eye_y - 5, ex - 1, eye_y - 2], fill=FUR_WHITE)
    elif eye_style == "happy":
        for ex in (cx - 16, cx + 16):
            draw.arc([ex - 9, eye_y - 5, ex + 9, eye_y + 9], start=195, end=345, fill=FUR_OUTLINE, width=3)
    elif eye_style == "closed":
        for ex in (cx - 16, cx + 16):
            draw.arc([ex - 9, eye_y - 5, ex + 9, eye_y + 7], start=15, end=165, fill=FUR_OUTLINE, width=3)

    # Small black nose & mouth
    draw.polygon([(cx - 4, cy + 7), (cx + 4, cy + 7), (cx, cy + 12)], fill=NOSE_DARK)
    draw.arc([cx - 10, cy + 9, cx, cy + 19], start=0, end=160, fill=FUR_OUTLINE, width=2)
    draw.arc([cx, cy + 9, cx + 10, cy + 19], start=20, end=180, fill=FUR_OUTLINE, width=2)

    if tongue:
        draw.ellipse([cx - 5, cy + 15, cx + 5, cy + 25], fill=PINK_SOFT, outline=FUR_OUTLINE)

    # White whiskers
    for wy in (cy + 8, cy + 14):
        draw.line([(cx - 18, wy), (cx - rx - 14, wy - 2)], fill=FUR_WHITE, width=2)
        draw.line([(cx + 18, wy), (cx + rx + 14, wy - 2)], fill=FUR_WHITE, width=2)


def _draw_sitting_body(
    eye_style: str = "round",
    tongue: bool = False,
    heart: bool = False,
    fish: bool = False,
) -> Image.Image:
    """Draw front-facing sitting XiaoMi placeholder on a tight RGBA canvas."""
    img = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = 110

    # Fluffy tail curled on the right
    draw.arc([cx + 28, 128, cx + 92, 198], start=280, end=130, fill=FUR_STRIPE, width=16)

    # Body torso
    draw.ellipse([cx - 56, 98, cx + 56, 206], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    # White chest & belly
    draw.ellipse([cx - 32, 112, cx + 32, 202], fill=FUR_WHITE)

    # Right front leg (viewer's left): all white with brown toe spot
    draw.rounded_rectangle([cx - 34, 146, cx - 10, 206], radius=10, fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    draw.ellipse([cx - 26, 193, cx - 14, 203], fill=TOE_SPOT)

    # Left front leg (viewer's right): tabby sleeve + white mitten
    draw.rounded_rectangle([cx + 10, 146, cx + 34, 206], radius=10, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([cx + 11, 184, cx + 33, 205], radius=8, fill=FUR_WHITE)

    # Head
    _draw_cat_face(draw, cx, 78, rx=44, ry=38, eye_style=eye_style, tongue=tongue)

    if heart:
        hx, hy = cx + 48, 34
        draw.ellipse([hx - 10, hy - 8, hx + 1, hy + 3], fill=HEART_PINK)
        draw.ellipse([hx - 1, hy - 8, hx + 10, hy + 3], fill=HEART_PINK)
        draw.polygon([(hx - 9, hy + 1), (hx + 9, hy + 1), (hx, hy + 12)], fill=HEART_PINK)

    if fish:
        fx, fy = cx + 48, 188
        draw.ellipse([fx - 18, fy - 8, fx + 8, fy + 8], fill=FISH_BLUE, outline=FUR_OUTLINE, width=2)
        draw.polygon([(fx + 6, fy), (fx + 18, fy - 8), (fx + 18, fy + 8)], fill=FISH_BLUE, outline=FUR_OUTLINE)
        draw.ellipse([fx - 12, fy - 3, fx - 8, fy + 1], fill=EYE_PUPIL)

    return img


def _draw_walk_right_base(phase: int) -> Image.Image:
    """Draw a right-facing side-profile walking cat placeholder."""
    img = Image.new("RGBA", (224, 196), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Tail raised on left
    draw.arc([16, 46, 86, 132], start=110, end=275, fill=FUR_STRIPE, width=14)

    # Stride offsets for legs
    stride = (-10, 10, 8, -8)[phase % 4]
    # Back legs
    draw.rounded_rectangle([58 + stride, 126, 78 + stride, 184], radius=8, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([60 + stride, 168, 76 + stride, 183], radius=6, fill=FUR_WHITE)
    draw.rounded_rectangle([82 - stride, 128, 102 - stride, 184], radius=8, fill=FUR_STRIPE, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([84 - stride, 168, 100 - stride, 183], radius=6, fill=FUR_WHITE)

    # Front legs (white right leg + tabby sleeve left leg)
    draw.rounded_rectangle([126 - stride, 124, 146 - stride, 184], radius=8, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([128 - stride, 168, 144 - stride, 183], radius=6, fill=FUR_WHITE)
    draw.rounded_rectangle([144 + stride, 124, 164 + stride, 184], radius=8, fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    draw.ellipse([150 + stride, 173, 160 + stride, 182], fill=TOE_SPOT)

    # Side torso
    draw.ellipse([52, 82, 168, 148], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    # White belly stripe
    draw.arc([68, 114, 154, 148], start=10, end=170, fill=FUR_WHITE, width=12)
    # Tabby back stripes
    for sx in (78, 98, 118):
        draw.line([(sx, 86), (sx - 6, 112)], fill=FUR_STRIPE, width=5)

    # Right-facing head
    hx, hy = 166, 76
    draw.polygon([(hx - 14, hy - 22), (hx - 4, hy - 48), (hx + 8, hy - 24)], fill=FUR_TABBY, outline=FUR_OUTLINE)
    draw.polygon([(hx + 2, hy - 22), (hx + 16, hy - 44), (hx + 22, hy - 18)], fill=FUR_TABBY, outline=FUR_OUTLINE)
    draw.ellipse([hx - 30, hy - 28, hx + 32, hy + 28], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    # White muzzle on right side to clearly indicate right-facing direction
    draw.ellipse([hx + 4, hy + 2, hx + 34, hy + 24], fill=FUR_WHITE)
    draw.ellipse([hx + 8, hy - 10, hx + 20, hy + 2], fill=EYE_GOLD, outline=FUR_OUTLINE)
    draw.ellipse([hx + 12, hy - 7, hx + 18, hy - 1], fill=EYE_PUPIL)
    draw.polygon([(hx + 28, hy + 6), (hx + 34, hy + 6), (hx + 31, hy + 11)], fill=NOSE_DARK)
    draw.line([(hx + 26, hy + 12), (hx + 46, hy + 10)], fill=FUR_WHITE, width=2)
    draw.line([(hx + 26, hy + 17), (hx + 46, hy + 19)], fill=FUR_WHITE, width=2)

    return img


def _draw_sleep_base() -> Image.Image:
    """Draw a curled sleeping cat loaf."""
    img = Image.new("RGBA", (224, 168), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Curled body
    draw.ellipse([26, 62, 198, 158], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    for sx in (82, 108, 134):
        draw.arc([sx - 18, 66, sx + 18, 126], start=210, end=330, fill=FUR_STRIPE, width=5)
    # Tail tucked in front
    draw.rounded_rectangle([88, 134, 186, 156], radius=10, fill=FUR_STRIPE, outline=FUR_OUTLINE, width=2)
    # Resting head on left
    _draw_cat_face(draw, 74, 108, rx=38, ry=32, eye_style="closed")
    # Small Zzz hint
    draw.text((152, 34), "Zzz", fill=BADGE_BG)
    return img


def _draw_drag_base() -> Image.Image:
    """Draw suspended cat held by the scruff."""
    img = Image.new("RGBA", (196, 224), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = 98

    # Dangling back legs
    draw.rounded_rectangle([cx - 32, 152, cx - 10, 214], radius=9, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([cx - 30, 196, cx - 12, 212], radius=7, fill=FUR_WHITE)
    draw.rounded_rectangle([cx + 10, 152, cx + 32, 214], radius=9, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([cx + 12, 196, cx + 30, 212], radius=7, fill=FUR_WHITE)

    # Long hanging torso
    draw.ellipse([cx - 42, 82, cx + 42, 180], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.ellipse([cx - 24, 96, cx + 24, 174], fill=FUR_WHITE)

    # Front paws spread slightly out
    draw.rounded_rectangle([cx - 56, 106, cx - 22, 126], radius=8, fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([cx + 22, 106, cx + 56, 126], radius=8, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([cx + 40, 108, cx + 54, 124], radius=6, fill=FUR_WHITE)

    # Wide-eyed head
    _draw_cat_face(draw, cx, 60, rx=40, ry=34, eye_style="wide")
    return img


def _draw_fall_base() -> Image.Image:
    """Draw mid-air falling cat with outstretched paws."""
    img = Image.new("RGBA", (220, 206), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = 110

    # Tail streaming upward
    draw.line([(cx, 90), (cx + 46, 36)], fill=FUR_STRIPE, width=14)
    # Outstretched limbs
    draw.rounded_rectangle([26, 134, 86, 156], radius=10, fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([134, 134, 194, 156], radius=10, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([42, 162, 86, 186], radius=10, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([134, 162, 178, 186], radius=10, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)

    # Body
    draw.ellipse([cx - 48, 86, cx + 48, 176], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.ellipse([cx - 28, 102, cx + 28, 168], fill=FUR_WHITE)

    # Alert head
    _draw_cat_face(draw, cx, 78, rx=40, ry=34, eye_style="wide")
    return img


def _draw_sulk_base() -> Image.Image:
    """Draw back-facing sulking cat showing back markings and toe beans."""
    img = Image.new("RGBA", (212, 212), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = 106

    # Back-turned body
    draw.ellipse([cx - 56, 94, cx + 56, 200], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    # Signature tabby back stripes + tiny white back dot
    for sy in (112, 134, 156):
        draw.line([(cx - 34, sy), (cx + 34, sy)], fill=FUR_STRIPE, width=5)
    draw.ellipse([cx - 6, 138, cx + 6, 148], fill=FUR_WHITE)

    # Back of head & ears
    draw.polygon([(cx - 38, 68), (cx - 30, 30), (cx - 8, 52)], fill=FUR_TABBY, outline=FUR_OUTLINE)
    draw.polygon([(cx + 38, 68), (cx + 30, 30), (cx + 8, 52)], fill=FUR_TABBY, outline=FUR_OUTLINE)
    draw.ellipse([cx - 42, 46, cx + 42, 118], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)

    # Curled tail + dark toe beans peeking out
    draw.arc([cx - 72, 148, cx - 14, 202], start=80, end=270, fill=FUR_STRIPE, width=15)
    draw.ellipse([cx + 28, 180, cx + 56, 202], fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    draw.ellipse([cx + 38, 186, cx + 48, 196], fill=NOSE_DARK)
    return img


def _draw_easter_sploot_base() -> Image.Image:
    """Draw flat front sploot placeholder."""
    img = Image.new("RGBA", (220, 158), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = 110

    # Sprawled back legs
    draw.rounded_rectangle([18, 108, 76, 142], radius=12, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([144, 108, 202, 142], radius=12, fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    # Sprawled front paws
    draw.rounded_rectangle([38, 120, 96, 148], radius=10, fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    draw.rounded_rectangle([124, 120, 182, 148], radius=10, fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
    # Flat body
    draw.ellipse([48, 68, 172, 144], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.ellipse([80, 94, 140, 140], fill=FUR_WHITE)
    _draw_cat_face(draw, cx, 72, rx=40, ry=34, eye_style="round")
    return img


def _draw_easter_belly_base() -> Image.Image:
    """Draw belly-up lounging placeholder."""
    img = Image.new("RGBA", (220, 166), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = 110

    # Lying body with snow-white belly facing up
    draw.ellipse([28, 68, 192, 154], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.ellipse([48, 80, 172, 146], fill=FUR_WHITE)
    # Curled paws in the air with pink beans
    for px in (66, 154):
        draw.ellipse([px - 16, 56, px + 16, 90], fill=FUR_WHITE, outline=FUR_OUTLINE, width=2)
        draw.ellipse([px - 6, 68, px + 6, 80], fill=PINK_SOFT)
    # Relaxed head on the right
    _draw_cat_face(draw, cx, 62, rx=36, ry=30, eye_style="happy")
    return img


def _draw_easter_pillow_base() -> Image.Image:
    """Draw cat resting on a cute cherry-print pillow."""
    img = Image.new("RGBA", (224, 168), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Small cherry pillow on the left
    draw.rounded_rectangle([18, 92, 108, 158], radius=22, fill=PILLOW_CREAM, outline=FUR_OUTLINE, width=2)
    draw.ellipse([36, 126, 48, 138], fill=PILLOW_CHERRY)
    draw.ellipse([48, 128, 60, 140], fill=PILLOW_CHERRY)

    # Lounging body
    draw.ellipse([66, 76, 206, 158], fill=FUR_TABBY, outline=FUR_OUTLINE, width=2)
    draw.ellipse([96, 100, 178, 152], fill=FUR_WHITE)

    # Head resting on pillow
    _draw_cat_face(draw, 76, 86, rx=38, ry=32, eye_style="closed")
    return img


def _transform_and_place(
    subject: Image.Image,
    *,
    grounded: bool,
    sx: float = 1.0,
    sy: float = 1.0,
    angle: float = 0.0,
    dx: int = 0,
    dy: int = 0,
    pivot_top: bool = False,
    shadow_scale: float = 1.0,
    shadow_alpha: int = 66,
) -> Image.Image:
    """Apply micro-motion transform and place subject onto 256x256 RGBA canvas."""
    bbox = subject.getbbox()
    cropped = subject.crop(bbox) if bbox else subject

    new_w = max(1, int(round(cropped.width * sx)))
    new_h = max(1, int(round(cropped.height * sy)))
    transformed = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)

    if abs(angle) > 1e-3:
        transformed = transformed.rotate(
            angle,
            resample=Image.Resampling.BICUBIC,
            expand=True,
        )
        tb = transformed.getbbox()
        if tb:
            transformed = transformed.crop(tb)

    cw, ch = CANVAS_SIZE
    # Keep transformed subject strictly within canvas bounds
    max_w = cw - 8
    max_h = ch - BOTTOM_MARGIN - 8
    if transformed.width > max_w or transformed.height > max_h:
        ratio = min(max_w / transformed.width, max_h / transformed.height)
        transformed = transformed.resize(
            (max(1, int(round(transformed.width * ratio))), max(1, int(round(transformed.height * ratio)))),
            Image.Resampling.LANCZOS,
        )

    x = (cw - transformed.width) // 2 + dx
    if grounded:
        y = (ch - BOTTOM_MARGIN) - transformed.height + dy
    elif pivot_top:
        y = max(10, (ch - transformed.height) // 2 - 4) + dy
    else:
        y = (ch - transformed.height) // 2 + dy

    x = max(2, min(cw - transformed.width - 2, x))
    y = max(2, min((ch - BOTTOM_MARGIN) - transformed.height if grounded else ch - transformed.height - 2, y))

    canvas = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    if grounded:
        shadow_rx = int(max(32, min(88, transformed.width * 0.36 * shadow_scale)))
        shadow = make_ground_shadow(
            CANVAS_SIZE,
            center_x=cw // 2 + dx,
            base_y=ch - BOTTOM_MARGIN,
            rx=shadow_rx,
            ry=4,
            max_alpha=shadow_alpha,
        )
        canvas = Image.alpha_composite(canvas, shadow)

    fg = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    fg.paste(transformed, (x, y), transformed)
    return Image.alpha_composite(canvas, fg)


def _stamp_badge(img: Image.Image, text: str) -> Image.Image:
    """Stamp a compact centered ASCII state+frame badge so dev builds are easy to inspect."""
    out = img.copy()
    draw = ImageDraw.Draw(out)
    font = ImageFont.load_default()
    tb = draw.textbbox((0, 0), text, font=font)
    tw = tb[2] - tb[0]
    th = tb[3] - tb[1]
    pad_x, pad_y = 7, 4
    box_w = tw + pad_x * 2
    box_h = th + pad_y * 2
    x0 = (out.width - box_w) // 2
    y0 = 10
    draw.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=6, fill=BADGE_BG)
    draw.text((x0 + pad_x, y0 + pad_y - tb[1]), text, fill=BADGE_FG, font=font)
    return out


def _generate_state_frames(state_name: str) -> list[Image.Image]:
    """Generate all placeholder frames for a given state."""
    frames: list[Image.Image] = []
    if state_name == "stand":
        base = _draw_sitting_body(eye_style="round")
        for idx, sy in enumerate((1.00, 1.012, 1.022, 1.016, 1.007, 1.00)):
            f = _transform_and_place(base, grounded=True, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name in ("walk_left", "walk_right"):
        dys = (0, -5, 0, -3)
        angles = (0.0, 2.5, 0.0, -2.5)
        for idx in range(4):
            base = _draw_walk_right_base(idx)
            frame_right = _transform_and_place(
                base,
                grounded=True,
                angle=angles[idx],
                dy=dys[idx],
                shadow_scale=0.90 if dys[idx] < 0 else 1.0,
                shadow_alpha=52 if dys[idx] < 0 else 66,
            )
            frame = ImageOps.mirror(frame_right) if state_name == "walk_left" else frame_right
            frames.append(_stamp_badge(frame, f"{state_name} #{idx}"))
    elif state_name == "patpat":
        base = _draw_sitting_body(eye_style="happy", heart=True)
        sys_vals = (1.00, 0.92, 0.96, 1.00)
        sxs_vals = (1.00, 1.05, 1.02, 1.00)
        for idx in range(4):
            f = _transform_and_place(base, grounded=True, sx=sxs_vals[idx], sy=sys_vals[idx])
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "sleep":
        base = _draw_sleep_base()
        for idx, sy in enumerate((1.00, 1.006, 1.012, 1.015, 1.010, 1.003)):
            f = _transform_and_place(base, grounded=True, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "drag":
        base = _draw_drag_base()
        for idx, ang in enumerate((-4.0, 0.0, 4.0)):
            f = _transform_and_place(base, grounded=False, angle=ang, pivot_top=True)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "fall":
        base = _draw_fall_base()
        for idx, (sx, sy) in enumerate(((1.00, 1.00), (0.98, 1.04))):
            f = _transform_and_place(base, grounded=False, sx=sx, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "feed":
        base = _draw_sitting_body(eye_style="happy", tongue=True, fish=True)
        for idx, (sx, sy, ang) in enumerate(
            ((1.00, 1.00, 0.0), (1.02, 0.96, -2.0), (1.005, 0.985, 1.0), (1.025, 0.955, -2.5))
        ):
            f = _transform_and_place(base, grounded=True, sx=sx, sy=sy, angle=ang)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "sulk":
        base = _draw_sulk_base()
        for idx, (dx, sy) in enumerate(((0, 1.00), (2, 0.992))):
            f = _transform_and_place(base, grounded=True, dx=dx, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "easter_sploot":
        base = _draw_easter_sploot_base()
        for idx, sy in enumerate((1.00, 1.006, 1.012, 1.015, 1.010, 1.003)):
            f = _transform_and_place(base, grounded=True, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "easter_belly":
        base = _draw_easter_belly_base()
        for idx, sy in enumerate((1.00, 1.006, 1.012, 1.015, 1.010, 1.003)):
            f = _transform_and_place(base, grounded=True, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    elif state_name == "easter_pillow":
        base = _draw_easter_pillow_base()
        for idx, sy in enumerate((1.00, 1.006, 1.012, 1.015, 1.010, 1.003)):
            f = _transform_and_place(base, grounded=True, sy=sy)
            frames.append(_stamp_badge(f, f"{state_name} #{idx}"))
    else:
        raise ValueError(f"Unknown state: {state_name}")

    return frames


def _make_placeholder_icon() -> Image.Image:
    """Create a 128x128 RGBA circular XiaoMi placeholder avatar."""
    hi = Image.new("RGBA", (256, 256), (234, 224, 210, 255))
    draw = ImageDraw.Draw(hi)
    _draw_cat_face(draw, 128, 140, rx=72, ry=64, eye_style="round")

    # Supersampled circular alpha mask
    mask = Image.new("L", (256, 256), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse([4, 4, 251, 251], fill=255)
    hi.putalpha(mask)
    return hi.resize(ICON_SIZE, Image.Resampling.LANCZOS)


def generate_placeholders(out_dir: str | Path) -> Path:
    """Generate the complete 12-state placeholder pack, icon, and manifest.json."""
    out_path = Path(out_dir)
    sprites_dir = out_path / "sprites"
    sprites_dir.mkdir(parents=True, exist_ok=True)

    icon_img = _make_placeholder_icon()
    icon_img.save(out_path / ICON_REL_PATH, format="PNG")

    states_manifest: dict[str, dict] = {}
    for state_name in STATE_ORDER:
        frames = _generate_state_frames(state_name)
        assert len(frames) == STATE_SPECS[state_name].frame_count
        state_dir = sprites_dir / state_name
        state_dir.mkdir(parents=True, exist_ok=True)

        rel_paths: list[str] = []
        for idx, frame in enumerate(frames):
            rel = f"sprites/{state_name}/{state_name}_{idx}.png"
            frame.save(out_path / rel, format="PNG")
            rel_paths.append(rel)
        states_manifest[state_name] = build_state_entry(state_name, rel_paths)

    manifest = build_manifest(states_manifest, icon=ICON_REL_PATH)
    manifest_path = out_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate offline placeholder sprites and manifest.json for XiaoMi."
    )
    parser.add_argument(
        "--out",
        default="assets",
        help="Output assets directory (default: assets)",
    )
    args = parser.parse_args(argv)
    manifest_path = generate_placeholders(args.out)
    print(f"[make_placeholders] Generated {len(STATE_ORDER)} states -> {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
