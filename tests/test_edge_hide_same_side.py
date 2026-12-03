"""Unit tests for same-side vertical staggering in `app.edge_hide`."""

from __future__ import annotations

from dataclasses import dataclass

from app.edge_hide import (
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    choose_nearest_free_anchor,
    nearest_side_edge_anchor,
    resolve_non_overlapping_side_y,
)


@dataclass
class _FakeQRect:
    _x: int
    _y: int
    _w: int
    _h: int

    def left(self) -> int:
        return self._x

    def top(self) -> int:
        return self._y

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h


def test_nearest_side_edge_anchor_keeps_both_cats_on_nearest_side() -> None:
    screen = (0, 0, 1920, 1040)

    # Left half -> "left"
    assert nearest_side_edge_anchor(200, 600, 160, 160, screen) == "left"
    # Right half -> "right" (both cats near right stay on right!)
    assert nearest_side_edge_anchor(1200, 500, 160, 160, screen) == "right"
    assert nearest_side_edge_anchor(1600, 520, 160, 160, screen) == "right"

    # Supports QRect-like object and negative multi-monitor origin
    assert nearest_side_edge_anchor(-1800, 300, 160, 160, _FakeQRect(-1920, 0, 1920, 1080)) == "left"
    assert nearest_side_edge_anchor(-400, 300, 160, 160, _FakeQRect(-1920, 0, 1920, 1080)) == "right"

    # preferred_side overrides when unblocked (also normalizes anchor names)
    assert nearest_side_edge_anchor(1600, 500, 160, 160, screen, preferred_side="left") == "left"
    assert nearest_side_edge_anchor(100, 500, 160, 160, screen, preferred_side=ANCHOR_RIGHT_EDGE) == "right"

    # Blocked seam falls back to opposite side
    assert (
        nearest_side_edge_anchor(
            1600,
            500,
            160,
            160,
            screen,
            preferred_side="right",
            blocked_edges={"right"},
        )
        == "left"
    )


def test_resolve_non_overlapping_side_y_staggers_cleanly_without_overlap() -> None:
    screen = (0, 0, 1920, 1040)
    win_h = 160

    # No occupied ranges -> clamped to [0, 880]
    assert resolve_non_overlapping_side_y(500, win_h, screen, []) == 500
    assert resolve_non_overlapping_side_y(-50, win_h, screen, []) == 0
    assert resolve_non_overlapping_side_y(999, win_h, screen, []) == 880

    # Clear of existing cat at [500, 660] -> keeps preferred_y
    assert resolve_non_overlapping_side_y(200, win_h, screen, [(500, 660)], min_gap_px=12) == 200

    # Overlapping near bottom edge [880, 1040] -> moves directly above with 12px gap
    y_above = resolve_non_overlapping_side_y(880, win_h, screen, [(880, 1040)], min_gap_px=12)
    assert y_above == 880 - 12 - win_h
    assert y_above + win_h + 12 <= 880

    # Overlapping near top edge [0, 160] -> moves directly below with 12px gap
    y_below = resolve_non_overlapping_side_y(10, win_h, screen, [(0, 160)], min_gap_px=12)
    assert y_below == 160 + 12
    assert y_below >= 160 + 12

    # Overlapping middle cat [400, 560] slightly below center -> picks below (closest)
    y_mid = resolve_non_overlapping_side_y(490, win_h, screen, [(400, 560)], min_gap_px=12)
    assert y_mid == 560 + 12

    # Two occupied ranges leaving a gap in between -> fits inside gap or nearest free slot
    y_multi = resolve_non_overlapping_side_y(
        400,
        win_h,
        _FakeQRect(*screen),
        [(0, 160), (400, 560)],
        min_gap_px=12,
    )
    assert y_multi == 400 - 12 - win_h  # 228, fits cleanly between 172 and 388!
    assert y_multi >= 160 + 12 and y_multi + win_h + 12 <= 400


def test_resolve_non_overlapping_side_y_tight_screen_fallback_and_backcompat() -> None:
    # Tight screen (height=240) cannot fit two 160px cats without overlap -> picks minimal overlap
    tight_screen = (0, 0, 800, 240)
    y = resolve_non_overlapping_side_y(0, 160, tight_screen, [(0, 160)], min_gap_px=12)
    assert y == 80  # max_y = 240 - 160 = 80 minimizes overlap (80px instead of 160px)

    # Reversed range tuple handled identically
    y_rev = resolve_non_overlapping_side_y(0, 160, tight_screen, [(160, 0)], min_gap_px=12)
    assert y_rev == 80

    # Existing API backward compatibility check
    assert choose_nearest_free_anchor(100, 400, (0, 0, 1920, 1040), {ANCHOR_LEFT_EDGE}) in (
        "bottom_left_corner",
        ANCHOR_RIGHT_EDGE,
    )
