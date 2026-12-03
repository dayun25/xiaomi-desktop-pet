"""Block 06 pure geometry & anchor selection for edge and corner hiding."""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from app.silhouette import SilhouetteMetrics

ANCHOR_LEFT_EDGE = "left_edge"
ANCHOR_RIGHT_EDGE = "right_edge"
ANCHOR_BOTTOM_LEFT = "bottom_left_corner"
ANCHOR_BOTTOM_RIGHT = "bottom_right_corner"

ALL_ANCHORS: tuple[str, ...] = (
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    ANCHOR_BOTTOM_LEFT,
    ANCHOR_BOTTOM_RIGHT,
)

EDGE_ANCHORS: tuple[str, ...] = (ANCHOR_LEFT_EDGE, ANCHOR_RIGHT_EDGE)
CORNER_ANCHORS: tuple[str, ...] = (ANCHOR_BOTTOM_LEFT, ANCHOR_BOTTOM_RIGHT)

_ANCHOR_SIDE: dict[str, str] = {
    ANCHOR_LEFT_EDGE: "left",
    ANCHOR_BOTTOM_LEFT: "left",
    ANCHOR_RIGHT_EDGE: "right",
    ANCHOR_BOTTOM_RIGHT: "right",
}


@dataclass(frozen=True)
class EdgeHidePlacement:
    """Computed window position, tight clickable mask, and pose for an edge/corner hide."""

    anchor: str
    window_x: int
    window_y: int
    visible_rect_local: tuple[int, int, int, int]
    recommended_state: str
    exposed_ratio: float


def blocked_edges_for_screen(
    screen_geom: tuple[int, int, int, int],
    all_screen_geoms: Sequence[tuple[int, int, int, int]],
    *,
    seam_tolerance_px: int = 4,
) -> set[str]:
    """Detect left/right screen edges shared with an adjacent monitor."""
    sx, sy, sw, sh = screen_geom
    if sw <= 0 or sh <= 0:
        return set()

    left = sx
    right = sx + sw
    top = sy
    bottom = sy + sh
    tol = max(0, int(seam_tolerance_px))
    blocked: set[str] = set()

    for other in all_screen_geoms:
        ox, oy, ow, oh = other
        if ow <= 0 or oh <= 0:
            continue
        if (ox, oy, ow, oh) == (sx, sy, sw, sh):
            continue

        o_left = ox
        o_right = ox + ow
        o_top = oy
        o_bottom = oy + oh

        vertical_overlap = min(bottom, o_bottom) - max(top, o_top)
        if vertical_overlap <= 0:
            continue

        if abs(o_right - left) <= tol:
            blocked.add("left")
        if abs(o_left - right) <= tol:
            blocked.add("right")

    return blocked


PEEK_MAX_TILT_DEGREES = 4.5
DEDICATED_PEEK_MIN_TUCKED_EXPOSED_FRAC = 0.90
DEDICATED_PEEK_OUT_EXPOSED_FRAC = 1.0


def ease_out_cubic(t: float) -> float:
    """Cubic ease-out curve clamped to [0.0, 1.0]."""
    u = max(0.0, min(1.0, float(t)))
    inv = 1.0 - u
    return 1.0 - inv * inv * inv


def ease_in_out_cubic(t: float) -> float:
    """Symmetric cubic ease-in-out curve clamped to [0.0, 1.0]."""
    u = max(0.0, min(1.0, float(t)))
    if u < 0.5:
        return 4.0 * u * u * u
    inv = -2.0 * u + 2.0
    return 1.0 - (inv * inv * inv) / 2.0


def peek_tilt_degrees(anchor: str, progress: float) -> float:
    """Return subtle curious head-tilt toward screen center (±4.5°) during edge peek."""
    p = ease_out_cubic(progress)
    if p <= 0.0:
        return 0.0
    if anchor == ANCHOR_LEFT_EDGE:
        return PEEK_MAX_TILT_DEGREES * p
    if anchor == ANCHOR_RIGHT_EDGE:
        return -PEEK_MAX_TILT_DEGREES * p
    return 0.0


def peek_tilt_pivot_local(
    anchor: str | None,
    *,
    draw_x: float,
    draw_y: float,
    draw_w: float,
    draw_h: float,
    body_metrics: SilhouetteMetrics | None = None,
    use_dedicated_peek_sprite: bool = False,
) -> tuple[float, float]:
    """Return local rotation pivot (px, py) for curious peek tilt.

    Dedicated edge_peek sprites are pre-cropped flush against x=0 (left edge) or x=W
    (right edge). Anchoring the pivot at the wall-side top of the visible silhouette
    keeps the neck/paw edge pressed firmly against the screen wall (zero gap) while
    preventing the upper ear tip from rotating upward out of the silhouette top bound.
    """
    if use_dedicated_peek_sprite and anchor in EDGE_ANCHORS and body_metrics is not None:
        left_f = max(0.0, min(1.0, body_metrics.left_frac))
        right_f = max(left_f, min(1.0, body_metrics.right_frac))
        top_f = max(0.0, min(1.0, body_metrics.top_frac))
        wall_x = draw_x + draw_w * (left_f if anchor == ANCHOR_LEFT_EDGE else right_f)
        wall_top_y = draw_y + draw_h * top_f
        return (wall_x, wall_top_y)
    return (draw_x + draw_w * 0.5, draw_y + draw_h * 0.5)


def _rotated_rect_bounds(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    pivot_x: float,
    pivot_y: float,
    degrees: float,
) -> tuple[float, float, float, float]:
    """Return axis-aligned bounding box of (x0, y0, x1, y1) rotated clockwise by degrees."""
    rad = math.radians(float(degrees))
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    xs: list[float] = []
    ys: list[float] = []
    for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
        dx = cx - pivot_x
        dy = cy - pivot_y
        xs.append(pivot_x + dx * cos_a - dy * sin_a)
        ys.append(pivot_y + dx * sin_a + dy * cos_a)
    return (min(xs), min(ys), max(xs), max(ys))


def compute_visible_mask_local(
    *,
    win_x: float,
    win_y: float,
    win_w: int,
    win_h: int,
    avail_rect: tuple[int, int, int, int],
    body_metrics: SilhouetteMetrics,
    tilt_degrees: float = 0.0,
    pivot_local: tuple[float, float] | None = None,
    draw_rect: tuple[float, float, float, float] | None = None,
) -> tuple[tuple[int, int, int, int], float]:
    """Compute tight local clickable body rectangle inside avail_rect and exposed ratio."""
    ax, ay, aw, ah = avail_rect
    w_px = max(1, int(win_w))
    h_px = max(1, int(win_h))
    wx = round(float(win_x))
    wy = round(float(win_y))

    if draw_rect is not None:
        dx, dy, dw, dh = draw_rect
        dw = max(1.0, float(dw))
        dh = max(1.0, float(dh))
    else:
        dx, dy, dw, dh = 0.0, 0.0, float(w_px), float(h_px)

    body_left = dx + dw * max(0.0, min(1.0, body_metrics.left_frac))
    body_right = dx + dw * max(body_metrics.left_frac, min(1.0, body_metrics.right_frac))
    body_top = dy + dh * max(0.0, min(1.0, body_metrics.top_frac))
    body_bottom = dy + dh * max(body_metrics.top_frac, min(1.0, body_metrics.bottom_frac))
    body_w = max(1.0, body_right - body_left)
    body_h = max(1.0, body_bottom - body_top)

    sb_left = wx + body_left
    sb_top = wy + body_top
    sb_right = wx + body_right
    sb_bottom = wy + body_bottom

    vis_left_scr = max(float(ax), sb_left)
    vis_top_scr = max(float(ay), sb_top)
    vis_right_scr = min(float(ax + aw), sb_right)
    vis_bottom_scr = min(float(ay + ah), sb_bottom)

    # Expand the visual/hit mask for active peek rotation + 1px anti-alias fringe margin
    # so tilted ear tips and whiskers are never shaved flat by QWidget.setMask().
    if abs(float(tilt_degrees)) > 1e-6:
        px, py = (
            pivot_local
            if pivot_local is not None
            else (dx + dw * 0.5, dy + dh * 0.5)
        )
        mask_left, mask_top, mask_right, mask_bottom = _rotated_rect_bounds(
            body_left,
            body_top,
            body_right,
            body_bottom,
            px,
            py,
            tilt_degrees,
        )
    else:
        mask_left, mask_top, mask_right, mask_bottom = (
            body_left,
            body_top,
            body_right,
            body_bottom,
        )

    aa_pad = 1.0 if (w_px >= 8 and h_px >= 8) else 0.0
    min_screen_lx = max(0, ax - wx)
    min_screen_ly = max(0, ay - wy)
    max_screen_rx = min(w_px, (ax + aw) - wx)
    max_screen_ry = min(h_px, (ay + ah) - wy)

    local_left = max(min_screen_lx, int(math.floor(mask_left - aa_pad)))
    local_top = max(min_screen_ly, int(math.floor(mask_top - aa_pad)))
    local_right = min(max_screen_rx, int(math.ceil(mask_right + aa_pad)))
    local_bottom = min(max_screen_ry, int(math.ceil(mask_bottom + aa_pad)))

    # Guard tiny 1% windows where sub-pixel ceil/floor could collapse width/height to 0.
    if local_right <= local_left:
        min_valid_lx = max(0, ax - wx)
        max_valid_lx = min(w_px - 1, (ax + aw - 1) - wx)
        if min_valid_lx <= max_valid_lx:
            local_left = max(min_valid_lx, min(max_valid_lx, round(vis_left_scr - wx)))
            local_right = min(w_px, local_left + 1, (ax + aw) - wx)
        else:
            local_left = 0
            local_right = 1

    if local_bottom <= local_top:
        min_valid_ly = max(0, ay - wy)
        max_valid_ly = min(h_px - 1, (ay + ah - 1) - wy)
        if min_valid_ly <= max_valid_ly:
            local_top = max(min_valid_ly, min(max_valid_ly, round(vis_top_scr - wy)))
            local_bottom = min(h_px, local_top + 1, (ay + ah) - wy)
        else:
            local_top = 0
            local_bottom = 1

    vis_w = max(0.0, vis_right_scr - vis_left_scr)
    vis_h = max(0.0, vis_bottom_scr - vis_top_scr)
    exposed_ratio = max(0.0, min(1.0, (vis_w * vis_h) / (body_w * body_h)))

    return (
        (
            int(local_left),
            int(local_top),
            max(1, int(local_right - local_left)),
            max(1, int(local_bottom - local_top)),
        ),
        exposed_ratio,
    )


def compute_edge_hide_placement(
    anchor: str,
    *,
    avail_rect: tuple[int, int, int, int],
    win_w: int,
    win_h: int,
    body_metrics: SilhouetteMetrics,
    hide_fraction: float = 0.5,
    peek: bool = False,
    min_exposed_px: int = 24,
    current_window_y: int | None = None,
    use_dedicated_peek_sprite: bool = False,
    draw_rect: tuple[float, float, float, float] | None = None,
) -> EdgeHidePlacement:
    """Compute window coordinates and tight visible-body local mask for an edge or corner anchor."""
    if anchor not in ALL_ANCHORS:
        raise ValueError(f"Unsupported hide anchor: {anchor!r}")

    ax, ay, aw, ah = avail_rect
    w_px = max(1, int(win_w))
    h_px = max(1, int(win_h))

    if draw_rect is not None:
        dx, dy, dw, dh = (
            float(draw_rect[0]),
            float(draw_rect[1]),
            max(1.0, float(draw_rect[2])),
            max(1.0, float(draw_rect[3])),
        )
    else:
        dx, dy, dw, dh = 0.0, 0.0, float(w_px), float(h_px)

    body_left = dx + dw * max(0.0, min(1.0, body_metrics.left_frac))
    body_right = dx + dw * max(body_metrics.left_frac, min(1.0, body_metrics.right_frac))
    body_top = dy + dh * max(0.0, min(1.0, body_metrics.top_frac))
    body_bottom = dy + dh * max(body_metrics.top_frac, min(1.0, body_metrics.bottom_frac))
    body_w = max(1.0, body_right - body_left)

    # Vertical placement: keep visible body within avail_rect (above taskbar / Dock).
    ground_wy = math.floor((ay + ah) - body_bottom)
    top_limit_wy = math.ceil(ay - body_top)
    if anchor in EDGE_ANCHORS and current_window_y is not None:
        if top_limit_wy <= ground_wy:
            win_y = round(max(float(top_limit_wy), min(float(ground_wy), float(current_window_y))))
        else:
            win_y = int(ground_wy)
    else:
        win_y = int(ground_wy)

    if anchor in EDGE_ANCHORS:
        clamped_hide = max(0.0, min(0.95, float(hide_fraction)))
        if use_dedicated_peek_sprite:
            # Dedicated edge-aligned sprites are already pre-cropped flush with the wall edge
            # (x=0 or x=W) showing a half-body peek with both ears intact. Tucking by 50%
            # again would slice off the inner ear and half the face, so keep >= 90% exposed
            # when tucked and slide out to 100% (wall-flush, zero gap) when peeking.
            tucked_exposed_frac = max(
                DEDICATED_PEEK_MIN_TUCKED_EXPOSED_FRAC,
                min(1.0, 1.0 - clamped_hide * 0.20),
            )
            target_exposed_frac = (
                DEDICATED_PEEK_OUT_EXPOSED_FRAC if peek else tucked_exposed_frac
            )
            recommended_state = (
                "edge_peek_right" if anchor == ANCHOR_LEFT_EDGE else "edge_peek_left"
            )
        else:
            base_exposed_frac = 1.0 - clamped_hide
            target_exposed_frac = max(0.78, base_exposed_frac) if peek else base_exposed_frac
            recommended_state = "stand"

        desired_exposed = body_w * target_exposed_frac
        effective_min = min(body_w, float(max(1, min_exposed_px)))
        exposed_px = min(body_w, float(max(1, aw)), max(desired_exposed, effective_min))

        if exposed_px >= body_w - 1e-6:
            # Tiny cat or fully exposed: place body strictly inside avail_rect without clipping.
            win_x = (
                int(math.ceil(ax - body_left))
                if anchor == ANCHOR_LEFT_EDGE
                else int(math.floor((ax + aw) - body_right))
            )
        elif anchor == ANCHOR_LEFT_EDGE:
            win_x = round(ax + exposed_px - body_right)
        else:
            win_x = round((ax + aw) - exposed_px - body_left)
    else:
        if anchor == ANCHOR_BOTTOM_LEFT:
            win_x = int(math.ceil(ax - body_left))
        else:
            win_x = int(math.floor((ax + aw) - body_right))
        recommended_state = "sleep"

    tilt_deg = peek_tilt_degrees(anchor, 1.0) if (peek and anchor in EDGE_ANCHORS) else 0.0
    pivot = peek_tilt_pivot_local(
        anchor,
        draw_x=dx,
        draw_y=dy,
        draw_w=dw,
        draw_h=dh,
        body_metrics=body_metrics,
        use_dedicated_peek_sprite=use_dedicated_peek_sprite,
    )
    visible_rect_local, exposed_ratio = compute_visible_mask_local(
        win_x=win_x,
        win_y=win_y,
        win_w=w_px,
        win_h=h_px,
        avail_rect=avail_rect,
        body_metrics=body_metrics,
        tilt_degrees=tilt_deg,
        pivot_local=pivot,
        draw_rect=(dx, dy, dw, dh),
    )

    return EdgeHidePlacement(
        anchor=anchor,
        window_x=int(win_x),
        window_y=int(win_y),
        visible_rect_local=visible_rect_local,
        recommended_state=recommended_state,
        exposed_ratio=exposed_ratio,
    )


def _anchor_distance(
    anchor: str,
    cx: float,
    cy: float,
    avail_rect: tuple[int, int, int, int],
) -> float:
    ax, ay, aw, ah = avail_rect
    clamped_y = max(float(ay), min(float(ay + ah), cy))
    if anchor == ANCHOR_LEFT_EDGE:
        tx, ty = float(ax), clamped_y
    elif anchor == ANCHOR_RIGHT_EDGE:
        tx, ty = float(ax + aw), clamped_y
    elif anchor == ANCHOR_BOTTOM_LEFT:
        tx, ty = float(ax), float(ay + ah)
    else:
        tx, ty = float(ax + aw), float(ay + ah)
    return math.hypot(cx - tx, cy - ty)


def choose_nearest_free_anchor(
    current_center_x: float,
    current_center_y: float,
    avail_rect: tuple[int, int, int, int],
    occupied_anchors: Collection[str],
    *,
    blocked_edges: Collection[str] = frozenset(),
    prefer_corner: bool = False,
) -> str:
    """Pick the nearest free edge/corner anchor while avoiding occupied slots and monitor seams."""
    occupied = set(occupied_anchors)
    blocked = set(blocked_edges)

    def _is_unblocked(anchor: str) -> bool:
        return _ANCHOR_SIDE[anchor] not in blocked

    def _pick_nearest(candidates: Sequence[str]) -> str:
        return min(
            candidates,
            key=lambda a: (
                _anchor_distance(a, current_center_x, current_center_y, avail_rect),
                ALL_ANCHORS.index(a),
            ),
        )

    free_unblocked = [a for a in ALL_ANCHORS if a not in occupied and _is_unblocked(a)]
    if prefer_corner:
        free_unblocked_corners = [a for a in free_unblocked if a in CORNER_ANCHORS]
        if free_unblocked_corners:
            return _pick_nearest(free_unblocked_corners)
    if free_unblocked:
        return _pick_nearest(free_unblocked)

    # Fallback 1: corners stay strictly inside avail_rect (safe even on 3-monitor middle screens).
    free_corners = [a for a in CORNER_ANCHORS if a not in occupied]
    if free_corners:
        return _pick_nearest(free_corners)

    # Fallback 2: any unoccupied anchor.
    free_any = [a for a in ALL_ANCHORS if a not in occupied]
    if free_any:
        return _pick_nearest(free_any)

    # Fallback 3: all 4 occupied -> nearest unblocked (or nearest overall).
    unblocked_any = [a for a in ALL_ANCHORS if _is_unblocked(a)]
    return _pick_nearest(unblocked_any or ALL_ANCHORS)


def should_snap_to_edge_on_drop(
    win_x: float,
    win_w: float,
    body_metrics: SilhouetteMetrics,
    avail_rect: tuple[int, int, int, int],
    blocked_edges: Collection[str] = frozenset(),
    threshold_px: float = 24.0,
) -> str | None:
    """Return left_edge / right_edge when the cat's visible body is released close to an unblocked edge."""
    ax, _, aw, _ = avail_rect
    blocked = set(blocked_edges)
    w_px = max(1.0, float(win_w))

    body_left_scr = float(win_x) + w_px * body_metrics.left_frac
    body_right_scr = float(win_x) + w_px * body_metrics.right_frac

    dist_left = body_left_scr - float(ax)
    dist_right = float(ax + aw) - body_right_scr

    left_ok = "left" not in blocked and dist_left <= threshold_px
    right_ok = "right" not in blocked and dist_right <= threshold_px

    if left_ok and right_ok:
        return ANCHOR_LEFT_EDGE if dist_left <= dist_right else ANCHOR_RIGHT_EDGE
    if left_ok:
        return ANCHOR_LEFT_EDGE
    if right_ok:
        return ANCHOR_RIGHT_EDGE
    return None


def _unpack_screen_xywh(screen_rect: tuple[int, int, int, int] | Any) -> tuple[int, int, int, int]:
    """Extract `(x, y, w, h)` from a 4-tuple or QRect-like object."""
    if (
        hasattr(screen_rect, "left")
        and hasattr(screen_rect, "top")
        and hasattr(screen_rect, "width")
        and hasattr(screen_rect, "height")
    ):
        return (
            int(screen_rect.left()),
            int(screen_rect.top()),
            int(screen_rect.width()),
            int(screen_rect.height()),
        )
    sx, sy, sw, sh = screen_rect
    return (int(sx), int(sy), int(sw), int(sh))


def _normalize_side(side: str | None) -> str | None:
    if side is None:
        return None
    s = str(side).strip().lower()
    if s in ("left", ANCHOR_LEFT_EDGE, ANCHOR_BOTTOM_LEFT):
        return "left"
    if s in ("right", ANCHOR_RIGHT_EDGE, ANCHOR_BOTTOM_RIGHT):
        return "right"
    return None


def nearest_side_edge_anchor(
    x: float,
    y: float,
    win_w: float,
    win_h: float,
    screen_rect: tuple[int, int, int, int] | Any,
    *,
    preferred_side: str | None = None,
    blocked_edges: Collection[str] = frozenset(),
) -> str:
    """Return `"left"` or `"right"` for the side edge nearest the cat's horizontal center.

    Allows multiple cats to peek from the same side edge (stacked vertically via
    `resolve_non_overlapping_side_y`) rather than kicking a cat across the screen.
    """
    _ = (y, win_h)
    sx, _sy, sw, _sh = _unpack_screen_xywh(screen_rect)
    blocked = {str(edge).strip().lower() for edge in blocked_edges}

    pref = _normalize_side(preferred_side)
    if pref is not None and pref not in blocked:
        return pref

    mid_x = float(sx) + max(0.0, float(sw)) * 0.5
    cat_center_x = float(x) + max(0.0, float(win_w)) * 0.5
    nearest = "left" if cat_center_x < mid_x else "right"
    if nearest not in blocked:
        return nearest
    opposite = "right" if nearest == "left" else "left"
    if opposite not in blocked:
        return opposite
    return nearest


def resolve_non_overlapping_side_y(
    preferred_y: int,
    win_h: int,
    screen_rect: tuple[int, int, int, int] | Any,
    occupied_ranges: Sequence[tuple[int, int]],
    *,
    min_gap_px: int = 12,
) -> int:
    """Resolve a vertical Y coordinate on a side edge without overlapping other hiding cats.

    Aligns with Android `EdgeHideController.resolveNonOverlappingSideY`: keeps
    `preferred_y` if clear; otherwise searches above/below existing occupied
    ranges and screen bounds for the closest non-overlapping slot, falling back
    to minimal vertical overlap in tight screen heights.
    """
    _sx, sy, _sw, sh = _unpack_screen_xywh(screen_rect)
    safe_h = max(1, int(win_h))
    min_y = int(sy)
    max_y = max(min_y, int(sy) + int(sh) - safe_h)
    clamped = max(min_y, min(max_y, round(float(preferred_y))))

    normalized: list[tuple[int, int]] = []
    for item in occupied_ranges:
        lo, hi = int(item[0]), int(item[1])
        if hi < lo:
            lo, hi = hi, lo
        normalized.append((lo, hi))

    if not normalized:
        return clamped

    safe_gap = max(0, int(min_gap_px))

    def _overlaps_any(cand_y: int) -> bool:
        top = cand_y
        bottom = cand_y + safe_h
        return any(
            top < (r_bottom + safe_gap) and bottom > (r_top - safe_gap)
            for r_top, r_bottom in normalized
        )

    if not _overlaps_any(clamped):
        return clamped

    candidates: list[int] = []
    seen: set[int] = set()

    def _add_candidate(val: int) -> None:
        if min_y <= val <= max_y and val not in seen:
            seen.add(val)
            candidates.append(val)

    for r_top, r_bottom in normalized:
        _add_candidate(r_top - safe_gap - safe_h)
        _add_candidate(r_bottom + safe_gap)
    _add_candidate(min_y)
    _add_candidate(max_y)

    valid = [c for c in candidates if not _overlaps_any(c)]
    if valid:
        return min(valid, key=lambda c: (abs(c - clamped), c))

    if not candidates:
        return clamped

    def _overlap_area(cand_y: int) -> int:
        top = cand_y
        bottom = cand_y + safe_h
        return sum(
            max(0, min(bottom, r_bottom) - max(top, r_top))
            for r_top, r_bottom in normalized
        )

    return min(candidates, key=lambda c: (_overlap_area(c), abs(c - clamped), c))
