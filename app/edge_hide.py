"""Block 06 pure geometry & anchor selection for edge and corner hiding."""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass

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


def compute_visible_mask_local(
    *,
    win_x: float,
    win_y: float,
    win_w: int,
    win_h: int,
    avail_rect: tuple[int, int, int, int],
    body_metrics: SilhouetteMetrics,
) -> tuple[tuple[int, int, int, int], float]:
    """Compute tight local clickable body rectangle inside avail_rect and exposed ratio."""
    ax, ay, aw, ah = avail_rect
    w_px = max(1, int(win_w))
    h_px = max(1, int(win_h))
    wx = round(float(win_x))
    wy = round(float(win_y))

    body_left = w_px * max(0.0, min(1.0, body_metrics.left_frac))
    body_right = w_px * max(body_metrics.left_frac, min(1.0, body_metrics.right_frac))
    body_top = h_px * max(0.0, min(1.0, body_metrics.top_frac))
    body_bottom = h_px * max(body_metrics.top_frac, min(1.0, body_metrics.bottom_frac))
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

    local_left = max(0, int(math.ceil(vis_left_scr - wx)))
    local_top = max(0, int(math.ceil(vis_top_scr - wy)))
    local_right = min(w_px, int(math.floor(vis_right_scr - wx)))
    local_bottom = min(h_px, int(math.floor(vis_bottom_scr - wy)))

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
) -> EdgeHidePlacement:
    """Compute window coordinates and tight visible-body local mask for an edge or corner anchor."""
    if anchor not in ALL_ANCHORS:
        raise ValueError(f"Unsupported hide anchor: {anchor!r}")

    ax, ay, aw, ah = avail_rect
    w_px = max(1, int(win_w))
    h_px = max(1, int(win_h))

    body_left = w_px * max(0.0, min(1.0, body_metrics.left_frac))
    body_right = w_px * max(body_metrics.left_frac, min(1.0, body_metrics.right_frac))
    body_top = h_px * max(0.0, min(1.0, body_metrics.top_frac))
    body_bottom = h_px * max(body_metrics.top_frac, min(1.0, body_metrics.bottom_frac))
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
            # Dedicated edge-aligned sprite: tucked shows ~52% body (ears/paws/partial face),
            # peeking slides out to ~88% visible body.
            tucked_exposed_frac = max(0.05, min(1.0, (1.0 - clamped_hide) + 0.02))
            target_exposed_frac = max(0.88, tucked_exposed_frac) if peek else tucked_exposed_frac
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

    visible_rect_local, exposed_ratio = compute_visible_mask_local(
        win_x=win_x,
        win_y=win_y,
        win_w=w_px,
        win_h=h_px,
        avail_rect=avail_rect,
        body_metrics=body_metrics,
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
