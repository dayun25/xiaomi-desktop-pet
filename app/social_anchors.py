"""Pure contact-anchor alignment, facing-flip, Z-order, and scale-ratio math for v1.3.0.

Zero Qt dependencies so every boundary case can be deterministically unit-tested.
"""

from __future__ import annotations

import math

DUO_MIN_SCALE_RATIO: float = 0.85
DUO_MAX_SCALE_RATIO: float = 1.15

# Gentle overlap fractions of the smaller cat's visible body width for Plan 1 scenes.
NUZZLE_OVERLAP_FRAC: float = 0.18
PLAY_FIGHT_OVERLAP_FRAC: float = 0.18
GROUP_NAP_OVERLAP_FRAC: float = 0.18
FEED_SPECTATE_OVERLAP_FRAC: float = 0.08

# Maximum allowed actual overlap fraction (of smaller body width) after screen-edge clamping
# before rejecting a side as having insufficient room without heavy body stacking.
_MAX_CLAMPED_OVERLAP_FRAC: float = 0.35
_FLOAT_EPS: float = 1e-9


def can_trigger_duo_easter(
    scale_pct_a: int,
    scale_pct_b: int,
    *,
    min_ratio: float = DUO_MIN_SCALE_RATIO,
    max_ratio: float = DUO_MAX_SCALE_RATIO,
) -> bool:
    """Return True only when both scales are positive and their ratio lies in [min_ratio, max_ratio]."""
    if isinstance(scale_pct_a, bool) or isinstance(scale_pct_b, bool):
        return False
    if scale_pct_a <= 0 or scale_pct_b <= 0:
        return False
    if not (math.isfinite(min_ratio) and math.isfinite(max_ratio)):
        return False
    if min_ratio <= 0.0 or max_ratio < min_ratio:
        return False
    ratio = float(scale_pct_a) / float(scale_pct_b)
    return (min_ratio - _FLOAT_EPS) <= ratio <= (max_ratio + _FLOAT_EPS)


def duo_average_scale(scale_pct_a: int, scale_pct_b: int) -> float:
    """Return the combined average rendering scale (e.g. (80, 85) -> 0.825)."""
    avg_pct = (max(0.0, float(scale_pct_a)) + max(0.0, float(scale_pct_b))) / 2.0
    return avg_pct / 100.0


def compute_facing_flips(
    left_x: float,
    right_x: float,
    *,
    sprite_default_faces_right: bool = True,
) -> tuple[bool, bool]:
    """Return (flip_first_cat, flip_second_cat) so the two cats face each other."""
    first_is_left = float(left_x) <= float(right_x)
    if sprite_default_faces_right:
        # Left cat wants right (no flip); right cat wants left (flip).
        return (False, True) if first_is_left else (True, False)
    # Default sprite faces left: left cat must flip to face right; right cat keeps default.
    return (True, False) if first_is_left else (False, True)


def compute_contact_aligned_x(
    mover_win_w: float,
    mover_body_local: tuple[float, float],
    anchor_body_screen: tuple[float, float],
    *,
    place_on_left: bool,
    overlap_frac: float,
    screen_min_x: float,
    screen_max_x: float,
) -> float | None:
    """Compute exact window X for `mover` to overlap `anchor` by `overlap_frac` of smaller body width.

    Returns a clamped window X within `[screen_min_x, screen_max_x - mover_win_w]`, or `None` if
    the mover cannot fit on the requested side without exceeding safe body stacking bounds.
    """
    win_w = float(mover_win_w)
    m_left_off, m_right_off = float(mover_body_local[0]), float(mover_body_local[1])
    a_left, a_right = float(anchor_body_screen[0]), float(anchor_body_screen[1])
    min_x = float(screen_min_x)
    max_x_edge = float(screen_max_x)

    mover_body_w = m_right_off - m_left_off
    anchor_body_w = a_right - a_left
    if (
        win_w <= 0.0
        or mover_body_w <= 0.0
        or anchor_body_w <= 0.0
        or not math.isfinite(overlap_frac)
    ):
        return None

    max_win_x = max_x_edge - win_w
    if max_win_x < min_x - 1.0:
        return None
    max_win_x = max(min_x, max_win_x)

    min_body_w = min(mover_body_w, anchor_body_w)
    overlap_px = min_body_w * float(overlap_frac)

    if place_on_left:
        # Mover body right edge = anchor body left edge + overlap_px
        raw_x = (a_left + overlap_px) - m_right_off
    else:
        # Mover body left edge = anchor body right edge - overlap_px
        raw_x = (a_right - overlap_px) - m_left_off

    clamped_x = max(min_x, min(max_win_x, raw_x))

    # Reject this side if screen clamping forces excessive body stacking over anchor.
    mover_body_left = clamped_x + m_left_off
    mover_body_right = clamped_x + m_right_off
    if place_on_left:
        actual_overlap = mover_body_right - a_left
    else:
        actual_overlap = a_right - mover_body_left

    max_allowed_overlap = max(overlap_px + 8.0, min_body_w * _MAX_CLAMPED_OVERLAP_FRAC)
    if actual_overlap > max_allowed_overlap + 1e-6:
        return None

    return clamped_x


def choose_z_front_for_nap(
    id_a: str,
    scale_a: float,
    id_b: str,
    scale_b: float,
) -> tuple[str, str]:
    """Return `(back_id, front_id)` placing the larger cat in back and smaller cat snuggled in front."""
    if float(scale_b) > float(scale_a):
        return (id_b, id_a)
    return (id_a, id_b)
