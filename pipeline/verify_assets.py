"""Asset pack verifier and 3-background contact sheet generator for XiaoMi."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from pipeline import (
    BOTTOM_MARGIN,
    CANVAS_SIZE,
    CONTACT_SHEET_REL_PATH,
    MANIFEST_V2_VERSION,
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
    checked_transitions: int = 0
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


def _validate_rgba_frame(
    im: Image.Image,
    label: str,
    expected_size: tuple[int, int],
    *,
    grounded: bool,
    errors: list[str],
) -> bool:
    if im.mode != "RGBA":
        errors.append(f"Frame '{label}' must be RGBA, got {im.mode}.")
        return False
    if im.size != expected_size:
        errors.append(f"Frame '{label}' size must be {expected_size}, got {im.size}.")
        return False

    alpha = im.getchannel("A")
    bbox = alpha.getbbox()
    if bbox is None:
        errors.append(f"Frame '{label}' is completely transparent.")
        return False

    if grounded:
        bottom_gap = expected_size[1] - bbox[3]
        if bottom_gap > MAX_GROUNDED_BOTTOM_GAP:
            errors.append(
                f"Grounded frame '{label}' is floating: bottom gap {bottom_gap}px "
                f"> {MAX_GROUNDED_BOTTOM_GAP}px."
            )
        bottom_row = alpha.crop((0, expected_size[1] - 1, expected_size[0], expected_size[1]))
        _, max_bottom_alpha = bottom_row.getextrema()
        if max_bottom_alpha > MAX_BOTTOM_EDGE_ALPHA:
            errors.append(
                f"Grounded frame '{label}' is clipped at bottom edge "
                f"(bottom row max alpha={max_bottom_alpha})."
            )
    return True


def _verify_clip_file(
    assets_dir: Path,
    clip_rel: Any,
    owner_label: str,
    expected_size: tuple[int, int],
    *,
    expected_frame_count: Any = None,
    expected_fps: Any = None,
    grounded: bool = False,
    errors: list[str],
) -> tuple[int, Image.Image | None]:
    if not _is_posix_relative(clip_rel):
        errors.append(f"{owner_label} 'clip' must be a POSIX relative path, got {clip_rel!r}.")
        return 0, None
    clip_file = assets_dir / clip_rel
    if not clip_file.is_file():
        errors.append(f"Missing clip file for {owner_label}: {clip_file}")
        return 0, None

    first_frame: Image.Image | None = None
    count = 0
    try:
        with Image.open(clip_file) as im:
            n_frames = max(1, int(getattr(im, "n_frames", 1)))
            if expected_frame_count is not None:
                if (
                    isinstance(expected_frame_count, bool)
                    or not isinstance(expected_frame_count, int)
                    or expected_frame_count <= 0
                ):
                    errors.append(
                        f"{owner_label} 'frame_count' must be a positive int, got {expected_frame_count!r}."
                    )
                elif expected_frame_count != n_frames:
                    errors.append(
                        f"{owner_label} 'frame_count' mismatch for '{clip_rel}': "
                        f"manifest={expected_frame_count}, actual={n_frames}."
                    )
            for idx in range(n_frames):
                im.seek(idx)
                im.load()
                count += 1
                if n_frames > 1 and isinstance(expected_fps, (int, float)) and expected_fps > 0:
                    delay = im.info.get("duration", 0)
                    if abs(delay - 1000 / expected_fps) > 1:
                        errors.append(
                            f"{owner_label} frame #{idx} duration {delay} ms differs from {expected_fps:g} fps."
                        )
                valid = _validate_rgba_frame(
                    im,
                    f"{clip_rel}#{idx}",
                    expected_size,
                    grounded=grounded,
                    errors=errors,
                )
                if valid and first_frame is None:
                    first_frame = im.copy()
    except Exception as exc:
        errors.append(f"Failed to read clip '{clip_rel}' for {owner_label}: {exc}")
    return count, first_frame


def verify_manifest(
    manifest_path: str | Path,
    *,
    contact_sheet_path: str | Path | None = None,
    generate_contact_sheet: bool = True,
) -> VerificationResult:
    """Validate manifest.json (v1 PNG or v2 WebP + transitions), icon, grounding, and build contact_sheet.png."""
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
    version = data.get("version")
    if isinstance(version, bool) or version not in (MANIFEST_VERSION, MANIFEST_V2_VERSION):
        errors.append(
            f"Expected version in ({MANIFEST_VERSION}, {MANIFEST_V2_VERSION}), got {version!r}."
        )
    is_v2 = version == MANIFEST_V2_VERSION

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
    checked_transitions = 0
    sheet_rows_meta: list[tuple[str, str, Image.Image | None, bool, str | None]] = []
    state_first_frames: dict[str, Image.Image] = {}

    ordered_names = [s for s in STATE_ORDER if s in states] + [s for s in states if s not in STATE_ORDER]

    def _has_state_mirror_cycle(start_name: str) -> bool:
        visited: set[str] = {start_name}
        cur = start_name
        while True:
            entry = states.get(cur)
            if not isinstance(entry, dict):
                return False
            nxt = entry.get("mirror_of")
            if not isinstance(nxt, str) or not nxt.strip():
                return False
            nxt = nxt.strip()
            if nxt in visited:
                return True
            if nxt not in states:
                return False
            visited.add(nxt)
            cur = nxt

    for state_name in ordered_names:
        cfg = states[state_name]
        checked_states += 1
        state_errors_before = len(errors)
        first_frame_img: Image.Image | None = None
        mirror_target: str | None = None

        if not isinstance(cfg, dict):
            errors.append(f"State '{state_name}' must be an object.")
            continue

        if not isinstance(cfg.get("label"), str) or not cfg["label"].strip():
            errors.append(f"State '{state_name}' missing valid 'label'.")

        mirror_of = cfg.get("mirror_of") if is_v2 else None
        is_mirror = isinstance(mirror_of, str) and bool(mirror_of.strip())

        fps = cfg.get("fps")
        if fps is not None or not is_mirror:
            if not isinstance(fps, (int, float)) or isinstance(fps, bool) or fps <= 0:
                errors.append(f"State '{state_name}' must have positive numeric 'fps', got {fps!r}.")

        loop = cfg.get("loop")
        if loop is not None or not is_mirror:
            if not isinstance(loop, bool):
                errors.append(f"State '{state_name}' must have boolean 'loop', got {loop!r}.")
            elif not loop and "repeat" in cfg:
                rep = cfg["repeat"]
                if not isinstance(rep, int) or isinstance(rep, bool) or rep < 1:
                    errors.append(f"State '{state_name}' must have positive integer 'repeat', got {rep!r}.")

        anchor = cfg.get("anchor_offset")
        if anchor is not None or not is_mirror:
            if (
                not isinstance(anchor, list)
                or len(anchor) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in anchor)
            ):
                errors.append(f"State '{state_name}' must have 2-number 'anchor_offset', got {anchor!r}.")

        move_vx = cfg.get("move_vx")
        if move_vx is not None or not is_mirror:
            if not isinstance(move_vx, (int, float)) or isinstance(move_vx, bool):
                errors.append(f"State '{state_name}' must have numeric 'move_vx', got {move_vx!r}.")

        grounded = state_name not in NON_GROUNDED_STATES
        frame_summary = "0"

        if is_v2 and "mirror_of" in cfg:
            if not isinstance(mirror_of, str) or not mirror_of.strip():
                errors.append(f"State '{state_name}' has invalid 'mirror_of': {mirror_of!r}.")
            else:
                target_name = mirror_of.strip()
                mirror_target = target_name
                if target_name == state_name:
                    errors.append(f"State '{state_name}' cannot mirror itself.")
                elif target_name not in states:
                    errors.append(f"State '{state_name}' mirror_of target '{target_name}' does not exist.")
                elif _has_state_mirror_cycle(state_name):
                    errors.append(f"State '{state_name}' has cyclic 'mirror_of' reference.")
                frame_summary = f"mirror->{target_name}"
        elif is_v2 and "clip" in cfg and cfg["clip"] is not None:
            clip_count, first_frame_img = _verify_clip_file(
                assets_dir,
                cfg.get("clip"),
                f"State '{state_name}'",
                expected_size,
                expected_frame_count=cfg.get("frame_count"),
                expected_fps=fps,
                grounded=grounded,
                errors=errors,
            )
            checked_frames += clip_count
            frame_summary = f"{clip_count} (webp)"
        else:
            frames = cfg.get("frames")
            if not isinstance(frames, list) or not frames:
                if is_v2:
                    errors.append(
                        f"State '{state_name}' must have a non-empty 'frames' list, 'clip', or 'mirror_of'."
                    )
                else:
                    errors.append(f"State '{state_name}' must have a non-empty 'frames' list.")
                continue

            frame_summary = str(len(frames))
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
                        valid = _validate_rgba_frame(
                            im,
                            frame_rel,
                            expected_size,
                            grounded=grounded,
                            errors=errors,
                        )
                        if valid and first_frame_img is None:
                            first_frame_img = im.copy()
                except Exception as exc:
                    errors.append(f"Failed to read frame '{frame_rel}': {exc}")

        if first_frame_img is not None:
            state_first_frames[state_name] = first_frame_img

        status_tag = "OK" if len(errors) == state_errors_before else "ERR"
        subtitle = (
            f"frames: {frame_summary}\n"
            f"fps: {fps}\n"
            f"mode: {'grounded' if grounded else 'airborne'}\n"
            f"status: {status_tag}"
        )
        sheet_rows_meta.append((state_name, subtitle, first_frame_img, grounded, mirror_target))

    # v2 Transitions validation
    if is_v2 and "transitions" in data and data["transitions"] is not None:
        raw_transitions = data["transitions"]
        trans_entries: dict[str, tuple[str | None, str | None, dict[str, Any]]] = {}

        def _extract_trans_endpoints(
            entry: dict[str, Any],
            key_hint: str | None = None,
        ) -> tuple[str | None, str | None, str | None]:
            fs = entry.get("from_state") if isinstance(entry.get("from_state"), str) else entry.get("from")
            ts = entry.get("to_state") if isinstance(entry.get("to_state"), str) else entry.get("to")
            fs = fs.strip() if isinstance(fs, str) and fs.strip() else None
            ts = ts.strip() if isinstance(ts, str) and ts.strip() else None
            k = entry.get("key") if isinstance(entry.get("key"), str) and entry.get("key").strip() else key_hint
            k = k.strip() if isinstance(k, str) and k.strip() else None
            if (fs is None or ts is None) and k is not None and "->" in k:
                lhs, rhs = k.split("->", 1)
                fs = fs or (lhs.strip() or None)
                ts = ts or (rhs.strip() or None)
            if k is None and fs and ts:
                k = f"{fs}->{ts}"
            return k, fs, ts

        if isinstance(raw_transitions, dict):
            for raw_k, entry in raw_transitions.items():
                if not isinstance(raw_k, str) or not isinstance(entry, dict):
                    errors.append(f"Transition entry '{raw_k!r}' must be a JSON object.")
                    continue
                tk, fs, ts = _extract_trans_endpoints(entry, key_hint=raw_k)
                if not tk:
                    errors.append(f"Transition entry '{raw_k!r}' has empty key.")
                    continue
                trans_entries[tk] = (fs, ts, entry)
        elif isinstance(raw_transitions, list):
            for idx, entry in enumerate(raw_transitions):
                if not isinstance(entry, dict):
                    errors.append(f"Transition list item #{idx} must be a JSON object.")
                    continue
                tk, fs, ts = _extract_trans_endpoints(entry)
                if not tk:
                    errors.append(f"Transition list item #{idx} missing valid endpoints/key.")
                    continue
                trans_entries[tk] = (fs, ts, entry)
        else:
            errors.append("Manifest 'transitions' must be an object or list.")

        def _has_trans_cycle(start_key: str) -> bool:
            visited: set[str] = {start_key}
            cur = start_key
            while True:
                rec = trans_entries.get(cur)
                if rec is None:
                    return False
                ent = rec[2]
                rev_k = ent.get("reverse_of")
                mir_k = ent.get("mirror_of")
                nxt = rev_k if isinstance(rev_k, str) and rev_k.strip() else (
                    mir_k if isinstance(mir_k, str) and mir_k.strip() else None
                )
                if nxt is None:
                    return False
                nxt = nxt.strip()
                if nxt in visited:
                    return True
                if nxt not in trans_entries:
                    return False
                visited.add(nxt)
                cur = nxt

        for t_key, (fs, ts, t_cfg) in trans_entries.items():
            checked_transitions += 1
            if not fs or not ts:
                errors.append(f"Transition '{t_key}' must specify valid 'from_state' and 'to_state'.")
            t_fps = t_cfg.get("fps")
            if t_fps is not None and (
                isinstance(t_fps, bool) or not isinstance(t_fps, (int, float)) or t_fps <= 0
            ):
                errors.append(f"Transition '{t_key}' must have positive numeric 'fps', got {t_fps!r}.")
            t_weight = t_cfg.get("weight")
            if t_weight is not None and (
                isinstance(t_weight, bool) or not isinstance(t_weight, (int, float)) or t_weight <= 0
            ):
                errors.append(f"Transition '{t_key}' must have positive numeric 'weight', got {t_weight!r}.")
            t_int = t_cfg.get("interruptible")
            if t_int is not None and not isinstance(t_int, bool):
                errors.append(f"Transition '{t_key}' must have boolean 'interruptible', got {t_int!r}.")

            rev_of = t_cfg.get("reverse_of")
            mir_of = t_cfg.get("mirror_of")
            has_rev = rev_of is not None
            has_mir = mir_of is not None

            if has_rev or has_mir:
                if has_rev and has_mir and rev_of != mir_of:
                    errors.append(
                        f"Transition '{t_key}' cannot specify conflicting 'reverse_of' and 'mirror_of'."
                    )
                    continue
                ref_key = rev_of if has_rev else mir_of
                if not isinstance(ref_key, str) or not ref_key.strip():
                    errors.append(f"Transition '{t_key}' has invalid alias reference: {ref_key!r}.")
                    continue
                ref_key = ref_key.strip()
                if ref_key == t_key:
                    errors.append(f"Transition '{t_key}' cannot reference itself.")
                elif ref_key not in trans_entries:
                    errors.append(f"Transition '{t_key}' references missing transition '{ref_key}'.")
                elif _has_trans_cycle(t_key):
                    errors.append(f"Transition '{t_key}' has cyclic alias reference.")
            elif "clip" in t_cfg and t_cfg["clip"] is not None:
                clip_count, _ = _verify_clip_file(
                    assets_dir,
                    t_cfg.get("clip"),
                    f"Transition '{t_key}'",
                    expected_size,
                    expected_frame_count=t_cfg.get("frame_count"),
                    expected_fps=t_fps,
                    grounded=False,
                    errors=errors,
                )
                checked_frames += clip_count
            elif isinstance(t_cfg.get("frames"), list) and t_cfg["frames"]:
                for idx, frame_rel in enumerate(t_cfg["frames"]):
                    checked_frames += 1
                    if not _is_posix_relative(frame_rel):
                        errors.append(
                            f"Transition '{t_key}' frame #{idx} path must be POSIX relative: {frame_rel!r}"
                        )
                        continue
                    frame_file = assets_dir / frame_rel
                    if not frame_file.is_file():
                        errors.append(f"Missing frame file for transition '{t_key}' #{idx}: {frame_file}")
                        continue
                    try:
                        with Image.open(frame_file) as im:
                            im.load()
                            _validate_rgba_frame(
                                im,
                                frame_rel,
                                expected_size,
                                grounded=False,
                                errors=errors,
                            )
                    except Exception as exc:
                        errors.append(f"Failed to read transition frame '{frame_rel}': {exc}")
            else:
                errors.append(
                    f"Transition '{t_key}' must specify 'clip', 'frames', 'reverse_of', or 'mirror_of'."
                )

    sheet_rows: list[tuple[str, str, Image.Image | None, bool]] = []
    for s_name, subtitle, preview, grounded, mirror_target in sheet_rows_meta:
        if preview is None and mirror_target is not None:
            target_preview = state_first_frames.get(mirror_target)
            if target_preview is not None:
                preview = ImageOps.mirror(target_preview)
        sheet_rows.append((s_name, subtitle, preview, grounded))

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
        checked_transitions=checked_transitions,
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
        trans_note = (
            f", {result.checked_transitions} transitions"
            if result.checked_transitions > 0
            else ""
        )
        print(
            f"[verify_assets] OK: {result.checked_states} states, {result.checked_frames} frames{trans_note} verified."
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
