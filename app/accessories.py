"""Lightweight companion statistics, affinity tiers, and vector sticker accessories."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen


@dataclass(frozen=True)
class AffinityTier:
    """Affinity milestone tier derived from cumulative companionship score."""

    level: int
    title: str
    min_score: int


AFFINITY_TIERS: tuple[AffinityTier, ...] = (
    AffinityTier(level=1, title="初次见面", min_score=0),
    AffinityTier(level=2, title="熟络伙伴", min_score=15),
    AffinityTier(level=3, title="粘人小跟班", min_score=50),
    AffinityTier(level=4, title="贴心小棉袄", min_score=120),
    AffinityTier(level=5, title="灵魂猫搭子", min_score=260),
)


@dataclass(frozen=True)
class AccessorySpec:
    """Sticker accessory catalog entry."""

    id: str
    label: str
    emoji: str
    unlock_level: int


@dataclass(frozen=True)
class InteractionFxSpec:
    """Unlocked floating interaction particle style (all unlocked by default at Lv.5)."""

    id: str
    label: str
    emoji: str


DEFAULT_INTERACTION_FX: str = "pink_hearts"

INTERACTION_FX_CATALOG: tuple[InteractionFxSpec, ...] = (
    InteractionFxSpec(id="pink_hearts", label="粉红爱心", emoji="💗"),
    InteractionFxSpec(id="gold_stars", label="暖金星光", emoji="✨"),
    InteractionFxSpec(id="sakura_petals", label="樱花花瓣", emoji="🌸"),
    InteractionFxSpec(id="rainbow_hearts", label="彩虹爱心", emoji="🌈"),
)

_INTERACTION_FX_BY_ID: dict[str, InteractionFxSpec] = {
    spec.id: spec for spec in INTERACTION_FX_CATALOG
}


def normalize_interaction_fx(fx_id: Any) -> str:
    """Resolve an interaction FX ID to a valid catalog entry (default pink_hearts)."""
    if isinstance(fx_id, str):
        key = fx_id.strip()
        if key in _INTERACTION_FX_BY_ID:
            return key
    return DEFAULT_INTERACTION_FX


def get_interaction_fx_spec(fx_id: Any) -> InteractionFxSpec:
    return _INTERACTION_FX_BY_ID[normalize_interaction_fx(fx_id)]


ACCESSORY_CATALOG: tuple[AccessorySpec, ...] = (
    AccessorySpec(id="none", label="无", emoji="", unlock_level=1),
    AccessorySpec(id="bow", label="小领结", emoji="🎀", unlock_level=1),
    AccessorySpec(id="sunglasses", label="酷墨镜", emoji="🕶️", unlock_level=3),
    AccessorySpec(id="crown", label="小皇冠", emoji="👑", unlock_level=4),
    AccessorySpec(id="santa_hat", label="圣诞帽", emoji="🎅", unlock_level=5),
)

_ACCESSORY_BY_ID: dict[str, AccessorySpec] = {spec.id: spec for spec in ACCESSORY_CATALOG}
VALID_INTERACTION_KINDS: frozenset[str] = frozenset({"pat", "feed", "catch"})


def _parse_iso_date(value: date | str | None) -> date | None:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _resolve_today(today: date | str | None) -> date:
    parsed = _parse_iso_date(today)
    return parsed if parsed is not None else date.today()


def _non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if isinstance(value, float) and not math.isfinite(value):
        return 0
    return max(0, min(10**9, int(value)))


def tier_for_score(score: int) -> AffinityTier:
    """Resolve the highest AffinityTier whose min_score <= score."""
    resolved = AFFINITY_TIERS[0]
    safe_score = max(0, int(score))
    for tier in AFFINITY_TIERS:
        if safe_score >= tier.min_score:
            resolved = tier
    return resolved


def get_accessory_spec(accessory_id: str) -> AccessorySpec:
    """Look up an AccessorySpec by ID, falling back to 'none'."""
    if isinstance(accessory_id, str):
        found = _ACCESSORY_BY_ID.get(accessory_id.strip())
        if found is not None:
            return found
    return _ACCESSORY_BY_ID["none"]


def unlocked_accessories(level: int) -> tuple[AccessorySpec, ...]:
    """Return all catalog accessories unlocked at or below `level`."""
    safe_level = max(1, int(level))
    return tuple(spec for spec in ACCESSORY_CATALOG if spec.unlock_level <= safe_level)


def is_accessory_unlocked(accessory_id: str, level: int) -> bool:
    """Return True if `accessory_id` exists in catalog and is unlocked at `level`."""
    if not isinstance(accessory_id, str):
        return False
    spec = _ACCESSORY_BY_ID.get(accessory_id.strip())
    if spec is None:
        return False
    return max(1, int(level)) >= spec.unlock_level


@dataclass(frozen=True)
class CompanionStats:
    """Immutable lightweight companionship counters and affinity progression."""

    first_seen_date: str = ""
    total_pats: int = 0
    total_feeds: int = 0
    total_catches: int = 0
    today_date: str = ""
    today_pats: int = 0
    today_feeds: int = 0
    today_catches: int = 0

    def companion_days(self, today: date | str | None = None) -> int:
        """Return inclusive companionship day count (minimum 1)."""
        current = _resolve_today(today)
        first = _parse_iso_date(self.first_seen_date)
        if first is None:
            return 1
        delta = (current - first).days
        return max(1, delta + 1)

    def affinity_score(self) -> int:
        """Compute cumulative affinity score: pats + feeds*2 + catches*2."""
        return (
            max(0, self.total_pats)
            + max(0, self.total_feeds) * 2
            + max(0, self.total_catches) * 2
        )

    def affinity_tier(self) -> AffinityTier:
        """Return the current AffinityTier for this companion."""
        return tier_for_score(self.affinity_score())

    def next_affinity_tier(self) -> AffinityTier | None:
        """Return the next AffinityTier, or None if already max level."""
        current_level = self.affinity_tier().level
        for tier in AFFINITY_TIERS:
            if tier.level > current_level:
                return tier
        return None

    def with_date_rollover(self, today: date | str | None = None) -> CompanionStats:
        """Reset `today_*` counters when the calendar date advances."""
        today_str = _resolve_today(today).isoformat()
        first_seen = self.first_seen_date if _parse_iso_date(self.first_seen_date) else today_str
        if self.today_date == today_str:
            if first_seen == self.first_seen_date:
                return self
            return CompanionStats(
                first_seen_date=first_seen,
                total_pats=self.total_pats,
                total_feeds=self.total_feeds,
                total_catches=self.total_catches,
                today_date=today_str,
                today_pats=self.today_pats,
                today_feeds=self.today_feeds,
                today_catches=self.today_catches,
            )
        return CompanionStats(
            first_seen_date=first_seen,
            total_pats=self.total_pats,
            total_feeds=self.total_feeds,
            total_catches=self.total_catches,
            today_date=today_str,
            today_pats=0,
            today_feeds=0,
            today_catches=0,
        )

    def record_interaction(
        self,
        kind: str,
        today: date | str | None = None,
    ) -> CompanionStats:
        """Record one interaction ('pat', 'feed', or 'catch') and return updated stats."""
        normalized = kind.strip().lower() if isinstance(kind, str) else ""
        if normalized not in VALID_INTERACTION_KINDS:
            raise ValueError(f"Unsupported interaction kind: {kind!r}")

        base = self.with_date_rollover(today)
        return CompanionStats(
            first_seen_date=base.first_seen_date,
            total_pats=base.total_pats + (1 if normalized == "pat" else 0),
            total_feeds=base.total_feeds + (1 if normalized == "feed" else 0),
            total_catches=base.total_catches + (1 if normalized == "catch" else 0),
            today_date=base.today_date,
            today_pats=base.today_pats + (1 if normalized == "pat" else 0),
            today_feeds=base.today_feeds + (1 if normalized == "feed" else 0),
            today_catches=base.today_catches + (1 if normalized == "catch" else 0),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> CompanionStats:
        if not isinstance(data, dict):
            return cls()
        raw_first = data.get("first_seen_date", "")
        raw_today = data.get("today_date", "")
        first_date = _parse_iso_date(raw_first)
        today_date = _parse_iso_date(raw_today)
        return cls(
            first_seen_date=first_date.isoformat() if first_date is not None else "",
            total_pats=_non_negative_int(data.get("total_pats")),
            total_feeds=_non_negative_int(data.get("total_feeds")),
            total_catches=_non_negative_int(data.get("total_catches")),
            today_date=today_date.isoformat() if today_date is not None else "",
            today_pats=_non_negative_int(data.get("today_pats")),
            today_feeds=_non_negative_int(data.get("today_feeds")),
            today_catches=_non_negative_int(data.get("today_catches")),
        )


ACCESSORY_VISIBLE_BASE_STATES: frozenset[str] = frozenset(
    {"stand", "patpat", "beg", "feed", "groom", "sleep"}
)


def is_accessory_visible_for_state(state_name: str) -> bool:
    """Return True when sticker accessories should be rendered for `state_name`."""
    if not isinstance(state_name, str):
        return False
    normalized = state_name.strip().lower()
    return normalized in ACCESSORY_VISIBLE_BASE_STATES or normalized.startswith("walk_")


@dataclass(frozen=True)
class AccessoryAnchor:
    """Proportional anchor points computed from the rendered cat rect."""

    head_cx: float
    head_cy: float
    eye_cx: float
    eye_cy: float
    neck_cx: float
    neck_cy: float
    unit: float
    tilt_deg: float


# Per-state normalized offsets (x_shift_when_facing_right, head_y, eye_y, neck_y, tilt_deg)
_STATE_ANCHOR_PROFILES: dict[str, tuple[float, float, float, float, float]] = {
    "stand": (0.04, 0.24, 0.36, 0.51, 0.0),
    "walk": (0.11, 0.27, 0.38, 0.52, 3.0),
    "patpat": (0.03, 0.25, 0.37, 0.52, -2.0),
    "beg": (0.04, 0.21, 0.33, 0.48, -3.0),
    "feed": (0.09, 0.36, 0.47, 0.58, 7.0),
    "groom": (0.07, 0.33, 0.44, 0.56, 6.0),
    "sleep": (0.10, 0.48, 0.58, 0.68, 9.0),
}


def compute_accessory_anchor(
    target_rect: QRectF,
    *,
    state_name: str,
    facing_right: bool = True,
) -> AccessoryAnchor | None:
    """Compute proportional head/eye/neck anchor points for vector accessory rendering."""
    if not is_accessory_visible_for_state(state_name):
        return None
    w = float(target_rect.width())
    h = float(target_rect.height())
    if not (math.isfinite(w) and math.isfinite(h)) or w <= 4.0 or h <= 4.0:
        return None

    normalized = state_name.strip().lower()
    profile_key = "walk" if normalized.startswith("walk_") else normalized
    x_shift, head_y_frac, eye_y_frac, neck_y_frac, base_tilt = _STATE_ANCHOR_PROFILES[
        profile_key
    ]

    direction = 1.0 if facing_right else -1.0
    cx = float(target_rect.left()) + w * (0.5 + x_shift * direction)
    neck_cx = float(target_rect.left()) + w * (0.5 + (x_shift * 0.65) * direction)
    top = float(target_rect.top())
    unit = min(w, h)

    return AccessoryAnchor(
        head_cx=cx,
        head_cy=top + h * head_y_frac,
        eye_cx=cx,
        eye_cy=top + h * eye_y_frac,
        neck_cx=neck_cx,
        neck_cy=top + h * neck_y_frac,
        unit=unit,
        tilt_deg=base_tilt * direction,
    )


def _paint_bow(painter: QPainter, anchor: AccessoryAnchor) -> None:
    u = anchor.unit
    painter.save()
    painter.translate(anchor.neck_cx, anchor.neck_cy)
    painter.rotate(anchor.tilt_deg * 0.45)

    wing_w = u * 0.135
    wing_h = u * 0.075
    outline = QPen(QColor("#A83354"), max(1.1, u * 0.011))
    outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    outline.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(outline)
    painter.setBrush(QBrush(QColor("#FF6B8B")))

    # Left wing
    left_wing = QPainterPath()
    left_wing.moveTo(0.0, 0.0)
    left_wing.cubicTo(-wing_w * 0.55, -wing_h * 1.1, -wing_w * 1.15, -wing_h * 0.75, -wing_w, 0.0)
    left_wing.cubicTo(-wing_w * 1.15, wing_h * 0.75, -wing_w * 0.55, wing_h * 1.1, 0.0, 0.0)
    left_wing.closeSubpath()
    painter.drawPath(left_wing)

    # Right wing
    right_wing = QPainterPath()
    right_wing.moveTo(0.0, 0.0)
    right_wing.cubicTo(wing_w * 0.55, -wing_h * 1.1, wing_w * 1.15, -wing_h * 0.75, wing_w, 0.0)
    right_wing.cubicTo(wing_w * 1.15, wing_h * 0.75, wing_w * 0.55, wing_h * 1.1, 0.0, 0.0)
    right_wing.closeSubpath()
    painter.drawPath(right_wing)

    # Soft ribbon tails
    tail_h = u * 0.085
    tail_w = u * 0.045
    left_tail = QPainterPath()
    left_tail.moveTo(-u * 0.012, u * 0.015)
    left_tail.lineTo(-tail_w * 1.25, tail_h)
    left_tail.lineTo(-tail_w * 0.35, tail_h * 0.85)
    left_tail.closeSubpath()
    painter.drawPath(left_tail)

    right_tail = QPainterPath()
    right_tail.moveTo(u * 0.012, u * 0.015)
    right_tail.lineTo(tail_w * 1.25, tail_h)
    right_tail.lineTo(tail_w * 0.35, tail_h * 0.85)
    right_tail.closeSubpath()
    painter.drawPath(right_tail)

    # Center knot
    knot_r = u * 0.028
    painter.setBrush(QBrush(QColor("#FF8FA8")))
    painter.drawEllipse(QPointF(0.0, 0.0), knot_r, knot_r * 0.9)
    painter.restore()


def _paint_sunglasses(painter: QPainter, anchor: AccessoryAnchor) -> None:
    u = anchor.unit
    painter.save()
    painter.translate(anchor.eye_cx, anchor.eye_cy)
    painter.rotate(anchor.tilt_deg * 0.6)

    lens_w = u * 0.125
    lens_h = u * 0.072
    gap = u * 0.032
    radius = u * 0.026

    frame_pen = QPen(QColor("#1A1D24"), max(1.3, u * 0.014))
    frame_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    frame_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(frame_pen)
    painter.setBrush(QBrush(QColor(24, 28, 36, 228)))

    left_rect = QRectF(-(gap * 0.5 + lens_w), -lens_h * 0.5, lens_w, lens_h)
    right_rect = QRectF(gap * 0.5, -lens_h * 0.5, lens_w, lens_h)
    painter.drawRoundedRect(left_rect, radius, radius)
    painter.drawRoundedRect(right_rect, radius, radius)

    # Bridge and subtle temples
    painter.drawLine(QPointF(-gap * 0.5, -lens_h * 0.12), QPointF(gap * 0.5, -lens_h * 0.12))
    painter.drawLine(
        QPointF(left_rect.left(), -lens_h * 0.18),
        QPointF(left_rect.left() - u * 0.028, -lens_h * 0.28),
    )
    painter.drawLine(
        QPointF(right_rect.right(), -lens_h * 0.18),
        QPointF(right_rect.right() + u * 0.028, -lens_h * 0.28),
    )

    # Subtle glossy diagonal lens highlights
    sheen_pen = QPen(QColor(255, 255, 255, 130), max(1.0, u * 0.010))
    sheen_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(sheen_pen)
    for rect in (left_rect, right_rect):
        painter.drawLine(
            QPointF(rect.left() + rect.width() * 0.22, rect.top() + rect.height() * 0.25),
            QPointF(rect.left() + rect.width() * 0.48, rect.top() + rect.height() * 0.68),
        )
    painter.restore()


def _paint_crown(painter: QPainter, anchor: AccessoryAnchor) -> None:
    u = anchor.unit
    painter.save()
    painter.translate(anchor.head_cx, anchor.head_cy - u * 0.025)
    painter.rotate(anchor.tilt_deg * 0.7)

    w = u * 0.20
    h = u * 0.125
    outline = QPen(QColor("#A36E08"), max(1.2, u * 0.012))
    outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    outline.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(outline)
    painter.setBrush(QBrush(QColor("#FFD24C")))

    crown = QPainterPath()
    crown.moveTo(-w * 0.44, h * 0.35)
    crown.lineTo(-w * 0.52, -h * 0.35)
    crown.lineTo(-w * 0.20, -h * 0.02)
    crown.lineTo(0.0, -h * 0.55)
    crown.lineTo(w * 0.20, -h * 0.02)
    crown.lineTo(w * 0.52, -h * 0.35)
    crown.lineTo(w * 0.44, h * 0.35)
    crown.closeSubpath()
    painter.drawPath(crown)

    # Soft base band
    band_rect = QRectF(-w * 0.44, h * 0.24, w * 0.88, h * 0.20)
    painter.setBrush(QBrush(QColor("#F4B829")))
    painter.drawRoundedRect(band_rect, u * 0.012, u * 0.012)

    # Crown tips pearls
    pearl_r = u * 0.015
    painter.setBrush(QBrush(QColor("#FFF6C9")))
    for px, py in ((-w * 0.52, -h * 0.38), (0.0, -h * 0.58), (w * 0.52, -h * 0.38)):
        painter.drawEllipse(QPointF(px, py), pearl_r, pearl_r)

    # Center ruby dot
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(QColor("#E84A5F")))
    painter.drawEllipse(QPointF(0.0, h * 0.08), u * 0.017, u * 0.017)
    painter.restore()


def _paint_santa_hat(painter: QPainter, anchor: AccessoryAnchor, *, facing_right: bool) -> None:
    u = anchor.unit
    direction = 1.0 if facing_right else -1.0
    painter.save()
    painter.translate(anchor.head_cx, anchor.head_cy - u * 0.015)
    painter.rotate(anchor.tilt_deg * 0.65 - 6.0 * direction)

    w = u * 0.25
    h = u * 0.18
    outline = QPen(QColor("#99212A"), max(1.2, u * 0.012))
    outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    outline.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(outline)
    painter.setBrush(QBrush(QColor("#E03E47")))

    # Drooping cozy red hat cone
    hat = QPainterPath()
    hat.moveTo(-w * 0.48, h * 0.22)
    hat.cubicTo(
        -w * 0.22,
        -h * 0.72,
        w * 0.25 * direction,
        -h * 0.88,
        w * 0.58 * direction,
        -h * 0.22,
    )
    hat.quadTo(w * 0.34 * direction, -h * 0.16, w * 0.48, h * 0.22)
    hat.closeSubpath()
    painter.drawPath(hat)

    # Fluffy white trim cuff
    trim_pen = QPen(QColor("#D5DCE4"), max(1.0, u * 0.010))
    painter.setPen(trim_pen)
    painter.setBrush(QBrush(QColor("#FAFBFC")))
    cuff = QRectF(-w * 0.52, h * 0.10, w * 1.04, h * 0.24)
    painter.drawRoundedRect(cuff, h * 0.12, h * 0.12)

    # Soft pom-pom at tip
    pom_r = u * 0.032
    painter.drawEllipse(QPointF(w * 0.58 * direction, -h * 0.20), pom_r, pom_r)
    painter.restore()


def paint_accessory(
    painter: QPainter,
    accessory_id: str,
    target_rect: QRectF,
    *,
    state_name: str,
    facing_right: bool = True,
) -> bool:
    """Render a vector sticker accessory over `target_rect` when appropriate for the pose.

    Returns True if an accessory was painted, or False when skipped (none/unknown/unsupported state).
    """
    spec = get_accessory_spec(accessory_id)
    if spec.id == "none":
        return False

    anchor = compute_accessory_anchor(
        target_rect,
        state_name=state_name,
        facing_right=facing_right,
    )
    if anchor is None:
        return False

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    try:
        if spec.id == "bow":
            _paint_bow(painter, anchor)
        elif spec.id == "sunglasses":
            _paint_sunglasses(painter, anchor)
        elif spec.id == "crown":
            _paint_crown(painter, anchor)
        elif spec.id == "santa_hat":
            _paint_santa_hat(painter, anchor, facing_right=facing_right)
        else:
            return False
    finally:
        painter.restore()
    return True
