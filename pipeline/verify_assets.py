"""Asset pack verifier and 3-background contact sheet generator for XiaoMi."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFont

from pipeline import (
    BOTTOM_MARGIN,
    CANVAS_SIZE,
    CONTACT_SHEET_REL_PATH,
    MANIFEST_VERSION,
    NON_GROUNDED_STATES,
    STATE_ORDER,
)

MAX_GROUNDED_BOTTOM_GAP = 16
MAX_BOTTOM_EDGE_ALPHA = 127
DARK_BG = (24, 24, 27, 255)  # #18181b
WHITE_BG = (255, 255, 255, 255)  # #ffffff
CHECKER_A = (46, 46, 54, 255)
CHECKER_B = (66, 66, 76, 255)


@dataclass
class VerificationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checked_states: int = 0
    checked_frames: int = 0
    contact_sheet: Path | None = None


def _is_posix_relative(path_str: Any) -> bool:
    if not isinstance(path_str, str) or not path_str.strip():
        return False
    if "\\" in path_str or path_str.startswith("/"):
        return False
    return True


def _make_checkerboard(size: tuple[int, int], tile: int = 16) -> Image.Image:
    w, h = size
    img = Image.new("RGBA", (w, h), CHECKER_A)
    draw = ImageDraw.Draw(img)
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            if ((x // tile) + (y // tile)) % 2 == 1:
                draw.rectangle([x, y, min(w - 1, x + tile - 1), min(h - 1, y + tile - 1)], fill=CHECKER_B)
    return img


def _render_preview_cell(
    sprite: Image.Image | None,
    bg: Image.Image,
    *,
    show_baseline: bool = True,
) -> Image.Image:
    cell = bg.copy()
    cw, ch = cell.size
    if sprite is not None:
        if sprite.size == cell.size:
            cell = Image.alpha_composite(cell, sprite)
        else:
            fitted = sprite.copy()
            if fitted.width > cw or fitted.height > ch:
                fitted.thumbnail((cw, ch), Image.Resampling.LANCZOS)
            layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            layer.paste(fitted, ((cw - fitted.width) // 2, (ch - fitted.height) // 2), fitted)
            cell = Image.alpha_composite(cell, layer)
    if show_baseline:
        draw = ImageDraw.Draw(cell)
        by = ch - BOTTOM_MARGIN
        # Subtle edge alignment ticks at y = canvas_h - BOTTOM_MARGIN
        draw.line([(0, by), (14, by)], fill=(240, 120, 120, 180), width=1)
        draw.line([(cw - 15, by), (cw - 1, by)], fill=(240, 120, 120, 180), width=1)
    return cell


def build_contact_sheet(
    rows: list[tuple[str, str, Image.Image | None, bool]],
    out_path: str | Path,
    cell_size: tuple[int, int] = CANVAS_SIZE,
) -> Path:
    """Build a 3-background (checkerboard / #18181b / #ffffff) inspection sheet."""
    cw, ch = cell_size
    label_w = 210
    pad = 12
    header_h = 44
    total_w = label_w + pad * 4 + cw * 3
    total_h = header_h + pad + max(1, len(rows)) * (ch + pad)

    sheet = Image.new("RGBA", (total_w, total_h), (28, 28, 34, 255))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    # Header bar
    draw.rectangle([0, 0, total_w - 1, header_h - 1], fill=(20, 20, 26, 255))
    draw.text((14, 15), f"XiaoMi Contact Sheet ({len(rows)} rows)", fill=(240, 240, 245, 255), font=font)
    headers = ("Checkerboard", "Dark (#18181b)", "White (#ffffff)")
    for col_idx, title in enumerate(headers):
        col_x = label_w + pad * (col_idx + 1) + cw * col_idx
        draw.text((col_x + 8, 15), title, fill=(210, 210, 220, 255), font=font)

    bg_checker = _make_checkerboard(cell_size)
    bg_dark = Image.new("RGBA", cell_size, DARK_BG)
    bg_white = Image.new("RGBA", cell_size, WHITE_BG)

    for row_idx, (name, subtitle, sprite, show_baseline) in enumerate(rows):
        y0 = header_h + pad + row_idx * (ch + pad)
        # Label panel
        draw.rectangle([pad, y0, label_w - 4, y0 + ch - 1], fill=(38, 38, 46, 255))
        draw.text((pad + 12, y0 + 24), name, fill=(250, 250, 255, 255), font=font)
        for line_idx, line in enumerate(subtitle.splitlines()):
            draw.text((pad + 12, y0 + 48 + line_idx * 18), line, fill=(185, 190, 204, 255), font=font)

        for col_idx, bg in enumerate((bg_checker, bg_dark, bg_white)):
            x0 = label_w + pad * (col_idx + 1) + cw * col_idx
            cell = _render_preview_cell(sprite, bg, show_baseline=show_baseline)
            sheet.paste(cell, (x0, y0))

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, format="PNG")
    return target


def verify_manifest(
    manifest_path: str | Path,
    *,
    contact_sheet_path: str | Path | None = None,
    generate_contact_sheet: bool = True,
) -> VerificationResult:
    """Validate manifest.json, all frames, icon, grounding, and build contact_sheet.png."""
    mpath = Path(manifest_path)
    errors: list[str] = []
    warnings: list[str] = []

    if not mpath.is_file():
        return VerificationResult(ok=False, errors=[f"Manifest not found: {mpath}"])

    try:
        data: Any = json.loads(mpath.read_text(encoding="utf-8"))
    except Exception as exc:
        return VerificationResult(ok=False, errors=[f"Invalid JSON in {mpath}: {exc}"])

    if not isinstance(data, dict):
        return VerificationResult(ok=False, errors=["Manifest root must be a JSON object."])

    assets_dir = mpath.parent

    # Top-level contract validation
    if data.get("version") != MANIFEST_VERSION:
        errors.append(f"Expected version == {MANIFEST_VERSION}, got {data.get('version')!r}.")

    pet_name = data.get("pet_name")
    if not isinstance(pet_name, str) or not pet_name.strip():
        errors.append("Manifest 'pet_name' must be a non-empty string.")

    canvas_raw = data.get("canvas_size")
    expected_size = CANVAS_SIZE
    if (
        not isinstance(canvas_raw, list)
        or len(canvas_raw) != 2
        or not all(isinstance(v, int) and v > 0 for v in canvas_raw)
    ):
        errors.append(f"Manifest 'canvas_size' must be [width, height] of positive ints, got {canvas_raw!r}.")
    else:
        expected_size = (canvas_raw[0], canvas_raw[1])
        if expected_size != CANVAS_SIZE:
            errors.append(f"Manifest 'canvas_size' must be {list(CANVAS_SIZE)}, got {canvas_raw!r}.")

    default_scale = data.get("default_scale")
    if not isinstance(default_scale, (int, float)) or isinstance(default_scale, bool) or default_scale <= 0:
        errors.append(f"Manifest 'default_scale' must be a positive number, got {default_scale!r}.")

    # Icon validation
    icon_rel = data.get("icon")
    icon_img: Image.Image | None = None
    if not _is_posix_relative(icon_rel):
        errors.append(f"Manifest 'icon' must be a POSIX relative path, got {icon_rel!r}.")
    else:
        icon_file = assets_dir / icon_rel
        if not icon_file.is_file():
            errors.append(f"Icon file missing: {icon_file}")
        else:
            try:
                with Image.open(icon_file) as im:
                    im.load()
                    if im.mode != "RGBA":
                        errors.append(f"Icon must be RGBA mode, got {im.mode}.")
                    else:
                        alpha = im.getchannel("A")
                        if alpha.getbbox() is None:
                            errors.append(f"Icon is completely transparent: {icon_file}")
                        else:
                            icon_img = im.copy()
            except Exception as exc:
                errors.append(f"Failed to open icon {icon_file}: {exc}")

    # States validation
    states = data.get("states")
    if not isinstance(states, dict) or not states:
        errors.append("Manifest 'states' must be a non-empty object.")
        return VerificationResult(ok=False, errors=errors, warnings=warnings)

    checked_states = 0
    checked_frames = 0
    sheet_rows: list[tuple[str, str, Image.Image | None, bool]] = []

    ordered_names = [s for s in STATE_ORDER if s in states] + [s for s in states if s not in STATE_ORDER]

    for state_name in ordered_names:
        cfg = states[state_name]
        checked_states += 1
        state_errors_before = len(errors)
        first_frame_img: Image.Image | None = None

        if not isinstance(cfg, dict):
            errors.append(f"State '{state_name}' must be an object.")
            continue

        if not isinstance(cfg.get("label"), str) or not cfg["label"].strip():
            errors.append(f"State '{state_name}' missing valid 'label'.")

        fps = cfg.get("fps")
        if not isinstance(fps, (int, float)) or isinstance(fps, bool) or fps <= 0:
            errors.append(f"State '{state_name}' must have positive numeric 'fps', got {fps!r}.")

        loop = cfg.get("loop")
        if not isinstance(loop, bool):
            errors.append(f"State '{state_name}' must have boolean 'loop', got {loop!r}.")
        elif not loop and "repeat" in cfg:
            rep = cfg["repeat"]
            if not isinstance(rep, int) or isinstance(rep, bool) or rep < 1:
                errors.append(f"State '{state_name}' must have positive integer 'repeat', got {rep!r}.")

        anchor = cfg.get("anchor_offset")
        if (
            not isinstance(anchor, list)
            or len(anchor) != 2
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in anchor)
        ):
            errors.append(f"State '{state_name}' must have 2-number 'anchor_offset', got {anchor!r}.")

        move_vx = cfg.get("move_vx")
        if not isinstance(move_vx, (int, float)) or isinstance(move_vx, bool):
            errors.append(f"State '{state_name}' must have numeric 'move_vx', got {move_vx!r}.")

        frames = cfg.get("frames")
        if not isinstance(frames, list) or not frames:
            errors.append(f"State '{state_name}' must have a non-empty 'frames' list.")
            continue

        grounded = state_name not in NON_GROUNDED_STATES
        for idx, frame_rel in enumerate(frames):
            checked_frames += 1
            if not _is_posix_relative(frame_rel):
                errors.append(f"State '{state_name}' frame #{idx} path must be POSIX relative: {frame_rel!r}")
                continue
            frame_file = assets_dir / frame_rel
            if not frame_file.is_file():
                errors.append(f"Missing frame file for '{state_name}' #{idx}: {frame_file}")
                continue
            try:
                with Image.open(frame_file) as im:
                    im.load()
                    if im.mode != "RGBA":
                        errors.append(f"Frame '{frame_rel}' must be RGBA, got {im.mode}.")
                        continue
                    if im.size != expected_size:
                        errors.append(
                            f"Frame '{frame_rel}' size must be {expected_size}, got {im.size}."
                        )
                        continue

                    alpha = im.getchannel("A")
                    bbox = alpha.getbbox()
                    if bbox is None:
                        errors.append(f"Frame '{frame_rel}' is completely transparent.")
                        continue

                    if first_frame_img is None:
                        first_frame_img = im.copy()

                    if grounded:
                        bottom_gap = expected_size[1] - bbox[3]
                        if bottom_gap > MAX_GROUNDED_BOTTOM_GAP:
                            errors.append(
                                f"Grounded frame '{frame_rel}' is floating: bottom gap {bottom_gap}px "
                                f"> {MAX_GROUNDED_BOTTOM_GAP}px."
                            )
                        # Check for hard bottom clipping / out-of-bounds on the very last pixel row
                        bottom_row = alpha.crop((0, expected_size[1] - 1, expected_size[0], expected_size[1]))
                        _, max_bottom_alpha = bottom_row.getextrema()
                        if max_bottom_alpha > MAX_BOTTOM_EDGE_ALPHA:
                            errors.append(
                                f"Grounded frame '{frame_rel}' is clipped at bottom edge "
                                f"(bottom row max alpha={max_bottom_alpha})."
                            )
            except Exception as exc:
                errors.append(f"Failed to read frame '{frame_rel}': {exc}")

        status_tag = "OK" if len(errors) == state_errors_before else "ERR"
        subtitle = (
            f"frames: {len(frames)}\n"
            f"fps: {fps}\n"
            f"mode: {'grounded' if grounded else 'airborne'}\n"
            f"status: {status_tag}"
        )
        sheet_rows.append((state_name, subtitle, first_frame_img, grounded))

    if icon_img is not None:
        sheet_rows.append(
            (
                "icon",
                f"size: {icon_img.width}x{icon_img.height}\nmode: RGBA\nstatus: OK",
                icon_img,
                False,
            )
        )

    out_sheet: Path | None = None
    if generate_contact_sheet and sheet_rows:
        target_sheet = Path(contact_sheet_path) if contact_sheet_path else (assets_dir / CONTACT_SHEET_REL_PATH)
        out_sheet = build_contact_sheet(sheet_rows, target_sheet, cell_size=expected_size)

    return VerificationResult(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        checked_states=checked_states,
        checked_frames=checked_frames,
        contact_sheet=out_sheet,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify XiaoMi asset manifest/sprites and generate contact_sheet.png."
    )
    parser.add_argument(
        "manifest",
        nargs="?",
        default="assets/manifest.json",
        help="Path to manifest.json (default: assets/manifest.json)",
    )
    parser.add_argument(
        "--contact-sheet",
        default=None,
        help="Optional output path for contact_sheet.png (default: <manifest_dir>/sprites/contact_sheet.png)",
    )
    parser.add_argument(
        "--no-contact-sheet",
        action="store_true",
        help="Skip generating contact_sheet.png",
    )
    args = parser.parse_args(argv)

    result = verify_manifest(
        args.manifest,
        contact_sheet_path=args.contact_sheet,
        generate_contact_sheet=not args.no_contact_sheet,
    )
    if result.ok:
        print(
            f"[verify_assets] OK: {result.checked_states} states, {result.checked_frames} frames verified."
        )
        if result.contact_sheet:
            print(f"[verify_assets] Contact sheet saved to: {result.contact_sheet}")
        return 0

    print(f"[verify_assets] FAILED with {len(result.errors)} error(s):")
    for err in result.errors:
        print(f"  - {err}")
    if result.contact_sheet:
        print(f"[verify_assets] Diagnostic contact sheet saved to: {result.contact_sheet}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
