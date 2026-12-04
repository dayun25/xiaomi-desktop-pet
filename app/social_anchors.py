"""Pure contact-anchor alignment, facing-flip, Z-order, and scale-ratio math for v1.3.0.

Zero Qt dependencies so every boundary case can be deterministically unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

DUO_MIN_SCALE_RATIO: float = 0.65
DUO_MAX_SCALE_RATIO: float = 1.55
DUO_SPLIT_MESH_COLS: int = 24
DUO_SPLIT_MESH_BLEND_HALF: float = 0.14
DUO_SPLIT_MESH_FLOOR_V: float = 246.0 / 256.0
DUO_SPLIT_MESH_MIN_REL: float = 0.70
DUO_SPLIT_MESH_MAX_REL: float = 1.30
DUO_SPLIT_MESH_IDENTITY_EPS: float = 0.015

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


def resolve_duo_left_right_scales(
    primary_id: str,
    scale_pct_primary: int,
    partner_id: str,
    scale_pct_partner: int,
) -> tuple[int, int]:
    """Return `(left_scale_pct, right_scale_pct)` matching XiaoMi (left) and XiaoHui (right) in duo art."""
    p_id = str(primary_id or "").strip().lower()
    q_id = str(partner_id or "").strip().lower()
    if p_id == "xiaohui" and q_id == "xiaomi":
        return (int(scale_pct_partner), int(scale_pct_primary))
    if p_id == "xiaomi" and q_id == "xiaohui":
        return (int(scale_pct_primary), int(scale_pct_partner))
    return (int(scale_pct_primary), int(scale_pct_partner))


@dataclass(frozen=True)
class SplitScaleColumn:
    """Single column vertex sample along horizontal normalized coordinate `u` in [0, 1]."""

    u: float
    x: float
    y_top: float
    y_bot: float
    rel_scale: float


@dataclass(frozen=True)
class SplitScaleMeshSpec:
    """Bottom-anchored split-scale mesh geometry for rendering asymmetric duo cat sizes."""

    win_w: int
    win_h: int
    rel_left: float
    rel_right: float
    is_identity: bool
    floor_y: float
    columns: tuple[SplitScaleColumn, ...]


def compute_split_scale_mesh(
    base_w: float,
    base_h: float,
    left_scale_pct: int | None,
    right_scale_pct: int | None,
    *,
    cols: int = DUO_SPLIT_MESH_COLS,
    blend_half_width: float = DUO_SPLIT_MESH_BLEND_HALF,
    floor_v: float = DUO_SPLIT_MESH_FLOOR_V,
    center_plateau_half: float = 0.0,
) -> SplitScaleMeshSpec:
    """Compute a C1-smooth bottom-anchored mesh scaling left/right halves independently.

    Both cats stay planted on the exact same horizontal floor line `v = floor_v`, while
    the taller side grows cleanly upward inside `[0, win_h]` with zero top clipping.
    When `center_plateau_half > 0` (e.g. for `duo_meal` with a rigid center bowl),
    the central `[0.5 - p, 0.5 + p]` band stays strictly horizontal at scale 1.0.
    """
    safe_w = max(32.0, float(base_w))
    safe_h = max(32.0, float(base_h))
    safe_cols = max(2, int(cols))
    fv = max(0.5, min(0.995, float(floor_v)))
    bhw = max(0.02, min(0.45, float(blend_half_width)))
    plateau = max(0.0, min(0.18, float(center_plateau_half)))

    if (
        left_scale_pct is None
        or right_scale_pct is None
        or left_scale_pct <= 0
        or right_scale_pct <= 0
    ):
        rel_l = 1.0
        rel_r = 1.0
    else:
        avg = 0.5 * (float(left_scale_pct) + float(right_scale_pct))
        rel_l = max(DUO_SPLIT_MESH_MIN_REL, min(DUO_SPLIT_MESH_MAX_REL, float(left_scale_pct) / avg))
        rel_r = max(DUO_SPLIT_MESH_MIN_REL, min(DUO_SPLIT_MESH_MAX_REL, float(right_scale_pct) / avg))

    is_identity = abs(rel_l - rel_r) < DUO_SPLIT_MESH_IDENTITY_EPS
    if is_identity:
        rel_l = 1.0
        rel_r = 1.0

    max_rel = max(1.0, rel_l, rel_r)
    win_w = max(32, round(safe_w))
    win_h = max(32, round(safe_h * max_rel))
    floor_y = float(win_h) - (1.0 - fv) * safe_h * max_rel

    def _rel_at(u: float) -> float:
        if plateau > 0.0:
            p_left = 0.5 - plateau
            p_right = 0.5 + plateau
            if u <= p_left:
                t = max(0.0, min(1.0, (u - (p_left - bhw)) / bhw))
                smooth = t * t * (3.0 - 2.0 * t)
                return rel_l + (1.0 - rel_l) * smooth
            if u >= p_right:
                t = max(0.0, min(1.0, (u - p_right) / bhw))
                smooth = t * t * (3.0 - 2.0 * t)
                return 1.0 + (rel_r - 1.0) * smooth
            return 1.0
        t = max(0.0, min(1.0, (u - (0.5 - bhw)) / (2.0 * bhw)))
        smooth = t * t * (3.0 - 2.0 * t)
        return rel_l + (rel_r - rel_l) * smooth

    us = [i / safe_cols for i in range(safe_cols + 1)]
    rels = [_rel_at(u) for u in us]
    cum_x = [0.0]
    for i in range(safe_cols):
        du = us[i + 1] - us[i]
        cum_x.append(cum_x[-1] + 0.5 * (rels[i] + rels[i + 1]) * du)
    total_x = max(1e-6, cum_x[-1])

    columns: list[SplitScaleColumn] = []
    for u, s, cx in zip(us, rels, cum_x):
        dx = (cx / total_x) * float(win_w)
        y_top = floor_y - fv * safe_h * s
        y_bot = floor_y + (1.0 - fv) * safe_h * s
        columns.append(
            SplitScaleColumn(
                u=u,
                x=dx,
                y_top=max(0.0, y_top),
                y_bot=min(float(win_h), y_bot),
                rel_scale=s,
            )
        )

    return SplitScaleMeshSpec(
        win_w=win_w,
        win_h=win_h,
        rel_left=rel_l,
        rel_right=rel_r,
        is_identity=is_identity,
        floor_y=floor_y,
        columns=tuple(columns),
    )
