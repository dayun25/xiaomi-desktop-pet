"""Unit tests for companion statistics, affinity tiers, and vector sticker accessories."""

from __future__ import annotations

import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication

from app.accessories import (
    ACCESSORY_CATALOG,
    AFFINITY_TIERS,
    CompanionStats,
    compute_accessory_anchor,
    get_accessory_spec,
    is_accessory_unlocked,
    is_accessory_visible_for_state,
    paint_accessory,
    tier_for_score,
    unlocked_accessories,
)


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_companion_stats_days_score_and_tiers() -> None:
    stats = CompanionStats(
        first_seen_date="2026-11-27",
        total_pats=10,
        total_feeds=5,
        total_catches=3,
        today_date="2026-12-03",
        today_pats=2,
        today_feeds=1,
        today_catches=1,
    )
    assert stats.companion_days(date(2026, 12, 3)) == 7
    assert stats.companion_days("2026-11-27") == 1
    assert stats.companion_days("2026-11-20") == 1  # never < 1

    # 10 + 5*2 + 3*2 = 26 -> Lv.2 熟络伙伴
    assert stats.affinity_score() == 26
    assert stats.affinity_tier().level == 2
    assert stats.affinity_tier().title == "熟络伙伴"
    assert stats.next_affinity_tier() == AFFINITY_TIERS[2]

    # Exact tier thresholds
    assert tier_for_score(0).level == 1
    assert tier_for_score(14).level == 1
    assert tier_for_score(15).level == 2
    assert tier_for_score(49).level == 2
    assert tier_for_score(50).level == 3
    assert tier_for_score(119).level == 3
    assert tier_for_score(120).level == 4
    assert tier_for_score(259).level == 4
    assert tier_for_score(260).level == 5
    assert tier_for_score(260).title == "灵魂猫搭子"


def test_companion_stats_record_interaction_and_day_rollover() -> None:
    s0 = CompanionStats()
    s1 = s0.record_interaction("pat", today="2026-12-01")
    s2 = s1.record_interaction("feed", today="2026-12-01")
    s3 = s2.record_interaction("catch", today="2026-12-01")

    assert s3.first_seen_date == "2026-12-01"
    assert s3.today_date == "2026-12-01"
    assert (s3.total_pats, s3.total_feeds, s3.total_catches) == (1, 1, 1)
    assert (s3.today_pats, s3.today_feeds, s3.today_catches) == (1, 1, 1)
    assert s3.affinity_score() == 5

    # Next day rolls over today_* counters while preserving total_* and first_seen_date
    s4 = s3.record_interaction("pat", today="2026-12-02")
    assert s4.first_seen_date == "2026-12-01"
    assert s4.today_date == "2026-12-02"
    assert (s4.total_pats, s4.total_feeds, s4.total_catches) == (2, 1, 1)
    assert (s4.today_pats, s4.today_feeds, s4.today_catches) == (1, 0, 0)
    assert s4.companion_days("2026-12-02") == 2

    with pytest.raises(ValueError):
        s4.record_interaction("unknown", today="2026-12-02")


def test_companion_stats_serialization_roundtrip_and_resilience() -> None:
    original = CompanionStats(
        first_seen_date="2026-11-01",
        total_pats=42,
        total_feeds=15,
        total_catches=8,
        today_date="2026-12-03",
        today_pats=3,
        today_feeds=2,
        today_catches=1,
    )
    restored = CompanionStats.from_dict(original.to_dict())
    assert restored == original

    # Resilient against bad payloads
    assert CompanionStats.from_dict(None) == CompanionStats()
    bad = CompanionStats.from_dict(
        {
            "first_seen_date": "not-a-date",
            "total_pats": -5,
            "total_feeds": "oops",
            "total_catches": True,
        }
    )
    assert bad.first_seen_date == ""
    assert bad.total_pats == 0
    assert bad.total_feeds == 0
    assert bad.total_catches == 0


def test_accessory_catalog_unlock_levels() -> None:
    ids = [spec.id for spec in ACCESSORY_CATALOG]
    assert ids == ["none", "bow", "sunglasses", "crown", "santa_hat"]

    assert [s.id for s in unlocked_accessories(1)] == ["none", "bow"]
    assert [s.id for s in unlocked_accessories(2)] == ["none", "bow"]
    assert [s.id for s in unlocked_accessories(3)] == ["none", "bow", "sunglasses"]
    assert [s.id for s in unlocked_accessories(4)] == ["none", "bow", "sunglasses", "crown"]
    assert [s.id for s in unlocked_accessories(5)] == [
        "none",
        "bow",
        "sunglasses",
        "crown",
        "santa_hat",
    ]

    assert is_accessory_unlocked("bow", 1) is True
    assert is_accessory_unlocked("sunglasses", 2) is False
    assert is_accessory_unlocked("sunglasses", 3) is True
    assert is_accessory_unlocked("crown", 4) is True
    assert is_accessory_unlocked("santa_hat", 5) is True
    assert is_accessory_unlocked("unknown", 5) is False
    assert get_accessory_spec("unknown").id == "none"


def test_accessory_anchor_facing_and_pose_filtering() -> None:
    rect = QRectF(20.0, 10.0, 200.0, 200.0)
    center_x = rect.left() + rect.width() * 0.5

    right_anchor = compute_accessory_anchor(rect, state_name="walk_right", facing_right=True)
    left_anchor = compute_accessory_anchor(rect, state_name="walk_left", facing_right=False)
    assert right_anchor is not None and left_anchor is not None
    assert right_anchor.head_cx > center_x
    assert left_anchor.head_cx < center_x
    assert (right_anchor.head_cx - center_x) == pytest.approx(center_x - left_anchor.head_cx)

    for ok_state in ("stand", "walk_left", "walk_right", "patpat", "beg", "feed", "groom", "sleep"):
        assert is_accessory_visible_for_state(ok_state) is True
    for hidden_state in ("drag", "fall", "sulk", "edge_peek_right", "easter_sploot", ""):
        assert is_accessory_visible_for_state(hidden_state) is False
        assert compute_accessory_anchor(rect, state_name=hidden_state) is None


def _count_non_transparent_pixels(image: QImage) -> int:
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixelColor(x, y).alpha() > 0:
                count += 1
    return count


@pytest.mark.parametrize("accessory_id", ["bow", "sunglasses", "crown", "santa_hat"])
def test_paint_accessory_draws_vector_pixels_for_all_items(
    qt_app: QApplication,
    accessory_id: str,
) -> None:
    _ = qt_app
    img = QImage(200, 200, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)

    painter = QPainter(img)
    try:
        drawn = paint_accessory(
            painter,
            accessory_id,
            QRectF(10.0, 10.0, 180.0, 180.0),
            state_name="stand",
            facing_right=True,
        )
    finally:
        painter.end()

    assert drawn is True
    assert _count_non_transparent_pixels(img) > 40


def test_paint_accessory_skips_none_and_unsupported_states(qt_app: QApplication) -> None:
    _ = qt_app
    img = QImage(160, 160, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)

    painter = QPainter(img)
    try:
        assert (
            paint_accessory(
                painter,
                "none",
                QRectF(0.0, 0.0, 160.0, 160.0),
                state_name="stand",
                facing_right=True,
            )
            is False
        )
        assert (
            paint_accessory(
                painter,
                "crown",
                QRectF(0.0, 0.0, 160.0, 160.0),
                state_name="drag",
                facing_right=True,
            )
            is False
        )
    finally:
        painter.end()

    assert _count_non_transparent_pixels(img) == 0
