"""Shared visible body silhouette cache and cat paw crop helper."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen

from app.models import PetManifest

ALPHA_BODY_THRESHOLD = 128
SHADOW_MEAN_ALPHA_CUTOFF = 168.0


@dataclass(frozen=True)
class SilhouetteMetrics:
    """Normalized [0.0, 1.0] visible cat body geometry across a state's frames."""

    left_frac: float
    top_frac: float
    right_frac: float
    bottom_frac: float
    head_width_frac: float
    paw_anchor_frac: tuple[float, float]

    @property
    def width_frac(self) -> float:
        return max(0.0, self.right_frac - self.left_frac)

    @property
    def height_frac(self) -> float:
        return max(0.0, self.bottom_frac - self.top_frac)

    @property
    def center_x_frac(self) -> float:
        return (self.left_frac + self.right_frac) * 0.5

    @property
    def center_y_frac(self) -> float:
        return (self.top_frac + self.bottom_frac) * 0.5


DEFAULT_SILHOUETTE = SilhouetteMetrics(
    left_frac=0.20,
    top_frac=0.15,
    right_frac=0.80,
    bottom_frac=0.95,
    head_width_frac=0.28 * (0.80 - 0.20),
    paw_anchor_frac=(0.72, 0.90),
)

_SILHOUETTE_CACHE: dict[tuple[tuple[Path, ...], tuple[int, int]], SilhouetteMetrics] = {}


def clear_silhouette_cache() -> None:
    """Clear the cached state silhouette metrics."""
    _SILHOUETTE_CACHE.clear()


def _load_rgba_image(path: Path) -> QImage | None:
    if not path.is_file():
        return None
    image = QImage(str(path))
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return None
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def _image_rgba_bytes(image: QImage) -> tuple[bytes, int, int, int]:
    width = image.width()
    height = image.height()
    bpl = image.bytesPerLine()
    ptr = image.constBits()
    ptr.setsize(bpl * height)
    return bytes(ptr), width, height, bpl


def _infer_facing_right(frames: Sequence[Path]) -> bool:
    for frame in frames:
        text = str(frame).replace("\\", "/").lower()
        if "walk_left" in text:
            return False
        if "walk_right" in text:
            return True
    return True


def _analyze_frame_alpha(
    image: QImage,
    *,
    facing_right: bool,
) -> tuple[float, float, float, float, float | None, tuple[float, float] | None] | None:
    """Return normalized (left, top, right, bottom, head_w, paw_xy) for one RGBA frame."""
    raw, w, h, bpl = _image_rgba_bytes(image)
    if w <= 0 or h <= 0:
        return None

    # Per-row scan: (y, min_x, max_x, opaque_count, mean_alpha)
    rows: list[tuple[int, int, int, int, float]] = []
    max_span = 0

    for y in range(h):
        row = raw[y * bpl : y * bpl + w * 4]
        alphas = row[3::4]
        if max(alphas) < ALPHA_BODY_THRESHOLD:
            continue
        first_x = -1
        last_x = -1
        count = 0
        alpha_sum = 0
        for x, a in enumerate(alphas):
            if a >= ALPHA_BODY_THRESHOLD:
                if first_x < 0:
                    first_x = x
                last_x = x
                count += 1
                alpha_sum += a
        if count > 0:
            span = last_x - first_x + 1
            if span > max_span:
                max_span = span
            rows.append((y, first_x, last_x, count, alpha_sum / count))

    if not rows:
        return None

    # Trim faint contact-shadow rows from the bottom of the sprite.
    min_bottom_count = max(3, int(max_span * 0.04))
    while len(rows) > 4:
        _, _, _, count, mean_alpha = rows[-1]
        if mean_alpha < SHADOW_MEAN_ALPHA_CUTOFF or count < min_bottom_count:
            rows.pop()
        else:
            break

    top_y = rows[0][0]
    bottom_y = rows[-1][0]
    left_x = min(r[1] for r in rows)
    right_x = max(r[2] for r in rows)

    body_h = max(1, bottom_y - top_y + 1)

    # Head width: upper 15%..32% band of the visible body.
    head_y0 = top_y + int(math.floor(body_h * 0.15))
    head_y1 = top_y + int(math.ceil(body_h * 0.32))
    head_spans = [
        (r[2] - r[1] + 1) / float(w)
        for r in rows
        if head_y0 <= r[0] <= head_y1
    ]
    head_width_frac = float(median(head_spans)) if head_spans else None

    # Leading front paw tip: bottom 18% of the visible body on the facing side.
    paw_y0 = bottom_y - max(1, int(math.ceil(body_h * 0.18)))
    paw_rows = [r for r in rows if r[0] >= paw_y0]
    paw_xy: tuple[float, float] | None = None
    if paw_rows:
        if facing_right:
            lead_xs = sorted(r[2] for r in paw_rows)
            paw_x_px = lead_xs[int(round(0.80 * (len(lead_xs) - 1)))]
        else:
            lead_xs = sorted(r[1] for r in paw_rows)
            paw_x_px = lead_xs[int(round(0.20 * (len(lead_xs) - 1)))]
        paw_y_px = paw_rows[int(round(0.70 * (len(paw_rows) - 1)))][0]
        paw_xy = ((paw_x_px + 0.5) / float(w), (paw_y_px + 0.5) / float(h))

    return (
        left_x / float(w),
        top_y / float(h),
        (right_x + 1) / float(w),
        (bottom_y + 1) / float(h),
        head_width_frac,
        paw_xy,
    )


def compute_state_silhouette(
    frames: Sequence[Path],
    *,
    canvas_size: tuple[int, int] = (256, 256),
) -> SilhouetteMetrics:
    """Compute and cache union visible body metrics across all frames of a state."""
    frame_key = tuple(Path(p) for p in frames)
    size_key = (max(1, int(canvas_size[0])), max(1, int(canvas_size[1])))
    cache_key = (frame_key, size_key)

    cached = _SILHOUETTE_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if not frame_key:
        _SILHOUETTE_CACHE[cache_key] = DEFAULT_SILHOUETTE
        return DEFAULT_SILHOUETTE

    facing_right = _infer_facing_right(frame_key)
    lefts: list[float] = []
    tops: list[float] = []
    rights: list[float] = []
    bottoms: list[float] = []
    head_widths: list[float] = []
    paw_xs: list[float] = []
    paw_ys: list[float] = []

    for path in frame_key:
        image = _load_rgba_image(path)
        if image is None:
            continue
        analyzed = _analyze_frame_alpha(image, facing_right=facing_right)
        if analyzed is None:
            continue
        l_f, t_f, r_f, b_f, hw_f, paw_xy = analyzed
        lefts.append(l_f)
        tops.append(t_f)
        rights.append(r_f)
        bottoms.append(b_f)
        if hw_f is not None and hw_f > 0.0:
            head_widths.append(hw_f)
        if paw_xy is not None:
            paw_xs.append(paw_xy[0])
            paw_ys.append(paw_xy[1])

    if not lefts:
        _SILHOUETTE_CACHE[cache_key] = DEFAULT_SILHOUETTE
        return DEFAULT_SILHOUETTE

    left_frac = max(0.0, min(1.0, min(lefts)))
    top_frac = max(0.0, min(1.0, min(tops)))
    right_frac = max(left_frac, min(1.0, max(rights)))
    bottom_frac = max(top_frac, min(1.0, max(bottoms)))
    body_w = max(1e-4, right_frac - left_frac)
    body_h = max(1e-4, bottom_frac - top_frac)

    if head_widths:
        head_w = max(1e-4, min(body_w, float(median(head_widths))))
    else:
        head_w = max(1e-4, body_w * 0.28)

    if paw_xs and paw_ys:
        paw_x = max(left_frac, min(right_frac, float(median(paw_xs))))
        paw_y = max(top_frac, min(bottom_frac, float(median(paw_ys))))
    else:
        paw_x = left_frac + body_w * (0.82 if facing_right else 0.18)
        paw_y = top_frac + body_h * 0.90

    metrics = SilhouetteMetrics(
        left_frac=left_frac,
        top_frac=top_frac,
        right_frac=right_frac,
        bottom_frac=bottom_frac,
        head_width_frac=head_w,
        paw_anchor_frac=(paw_x, paw_y),
    )
    _SILHOUETTE_CACHE[cache_key] = metrics
    return metrics


def get_manifest_silhouette(manifest: PetManifest, state_name: str) -> SilhouetteMetrics:
    """Resolve state_name in manifest and return its cached SilhouetteMetrics."""
    spec = manifest.resolve_state(state_name)
    return compute_state_silhouette(spec.frames, canvas_size=manifest.canvas_size)


def compute_screen_body_rect(
    win_x: float,
    win_y: float,
    draw_x: float,
    draw_y: float,
    draw_w: float,
    draw_h: float,
    metrics: SilhouetteMetrics,
) -> tuple[float, float, float, float]:
    """Map normalized SilhouetteMetrics to logical screen coordinates (left, top, right, bottom)."""
    left = float(win_x) + float(draw_x) + float(draw_w) * metrics.left_frac
    top = float(win_y) + float(draw_y) + float(draw_h) * metrics.top_frac
    right = float(win_x) + float(draw_x) + float(draw_w) * metrics.right_frac
    bottom = float(win_y) + float(draw_y) + float(draw_h) * metrics.bottom_frac
    return (left, top, right, bottom)


def _sample_dominant_fur_color(
    image: QImage,
    region: tuple[int, int, int, int] | None = None,
) -> QColor:
    """Sample median fur RGB from opaque pixels in region (or entire image)."""
    raw, w, h, bpl = _image_rgba_bytes(image)
    if region is not None:
        x0, y0, x1, y1 = region
        x0 = max(0, min(w, x0))
        y0 = max(0, min(h, y0))
        x1 = max(x0, min(w, x1))
        y1 = max(y0, min(h, y1))
    else:
        x0, y0, x1, y1 = 0, 0, w, h

    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    step_y = max(1, (y1 - y0) // 48)
    step_x = max(1, (x1 - x0) // 48)

    for y in range(y0, y1, step_y):
        row = raw[y * bpl : y * bpl + w * 4]
        for x in range(x0, x1, step_x):
            off = x * 4
            if row[off + 3] >= 200:
                rs.append(row[off])
                gs.append(row[off + 1])
                bs.append(row[off + 2])

    if not rs and region is not None:
        return _sample_dominant_fur_color(image, region=None)
    if not rs:
        return QColor(180, 158, 136, 255)
    return QColor(int(median(rs)), int(median(gs)), int(median(bs)), 255)


def _opaque_ratio(image: QImage) -> float:
    raw, w, h, bpl = _image_rgba_bytes(image)
    total = w * h
    if total <= 0:
        return 0.0
    opaque = 0
    for y in range(h):
        alphas = raw[y * bpl + 3 : y * bpl + w * 4 : 4]
        for a in alphas:
            if a >= ALPHA_BODY_THRESHOLD:
                opaque += 1
    return opaque / float(total)


def _build_paw_mask_path(width: int, height: int, *, facing_right: bool) -> QPainterPath:
    """Build a smooth foreleg + rounded cat paw silhouette path."""
    w = float(width)
    h = float(height)
    arm = QPainterPath()
    paw = QPainterPath()
    if facing_right:
        # Forearm enters from left and rounds into a soft cat paw on the right
        arm.addRoundedRect(QRectF(1.0, h * 0.22, w * 0.72, h * 0.56), h * 0.26, h * 0.26)
        paw.addEllipse(QRectF(w * 0.44, h * 0.14, w * 0.52, h * 0.72))
    else:
        arm.addRoundedRect(QRectF(w * 0.27, h * 0.22, w * 0.72, h * 0.56), h * 0.26, h * 0.26)
        paw.addEllipse(QRectF(w * 0.04, h * 0.14, w * 0.52, h * 0.72))
    merged = arm.united(paw)
    merged.setFillRule(Qt.FillRule.WindingFill)
    return merged


def extract_cat_paw_image(
    manifest: PetManifest,
    *,
    facing_right: bool = True,
    target_size: tuple[int, int] = (44, 34),
) -> QImage:
    """Extract a fur-matched RGBA cat paw QImage for mouse-chase pointer occlusion."""
    out_w = max(16, int(target_size[0]))
    out_h = max(12, int(target_size[1]))

    preferred_state = "walk_right" if facing_right else "walk_left"
    if manifest.has_state(preferred_state):
        spec = manifest.states[preferred_state]
    elif manifest.has_state("stand"):
        spec = manifest.states["stand"]
    else:
        spec = manifest.resolve_state(preferred_state)

    source_image: QImage | None = None
    for frame_path in spec.frames:
        source_image = _load_rgba_image(frame_path)
        if source_image is not None:
            break

    metrics = compute_state_silhouette(spec.frames, canvas_size=manifest.canvas_size)
    fur_color = QColor(180, 158, 136, 255)
    cropped_fur: QImage | None = None

    if source_image is not None:
        iw, ih = source_image.width(), source_image.height()
        px = int(round(metrics.paw_anchor_frac[0] * iw))
        py = int(round(metrics.paw_anchor_frac[1] * ih))
        crop_w = max(16, int(round(metrics.width_frac * iw * 0.24)))
        crop_h = max(14, int(round(metrics.height_frac * ih * 0.22)))

        # Center crop slightly inward from the leading paw edge so fur texture fills nicely
        shift_x = -int(crop_w * 0.35) if facing_right else int(crop_w * 0.35)
        cx = max(0, min(iw - crop_w, px + shift_x - crop_w // 2))
        cy = max(0, min(ih - crop_h, py - int(crop_h * 0.65)))

        fur_color = _sample_dominant_fur_color(source_image, region=(cx, cy, cx + crop_w, cy + crop_h))
        patch = source_image.copy(cx, cy, crop_w, crop_h)
        if not patch.isNull() and _opaque_ratio(patch) >= 0.22:
            cropped_fur = patch.scaled(
                out_w,
                out_h,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

    paw_img = QImage(out_w, out_h, QImage.Format.Format_RGBA8888)
    paw_img.fill(QColor(0, 0, 0, 0))

    paw_path = _build_paw_mask_path(out_w, out_h, facing_right=facing_right)
    outline_color = fur_color.darker(135)
    outline_color.setAlpha(210)
    toe_crease = fur_color.darker(150)
    toe_crease.setAlpha(155)

    painter = QPainter(paw_img)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setClipPath(paw_path)
        painter.fillRect(0, 0, out_w, out_h, fur_color)
        if cropped_fur is not None:
            painter.drawImage(0, 0, cropped_fur)

        # Subtle toe creases near the leading tip for clear cat-paw readability
        tip_x = out_w * 0.80 if facing_right else out_w * 0.20
        tip_end_x = out_w * 0.94 if facing_right else out_w * 0.06
        crease_pen = QPen(toe_crease, max(1.0, out_h * 0.045))
        crease_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(crease_pen)
        painter.drawLine(QPointF(tip_x, out_h * 0.38), QPointF(tip_end_x, out_h * 0.34))
        painter.drawLine(QPointF(tip_x, out_h * 0.62), QPointF(tip_end_x, out_h * 0.66))

        painter.setClipping(False)
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        painter.setPen(QPen(outline_color, max(1.0, out_h * 0.04)))
        painter.drawPath(paw_path)
    finally:
        painter.end()

    return paw_img
