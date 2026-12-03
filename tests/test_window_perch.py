"""Unit tests for `app.window_perch` (window-top perching geometry & enumeration)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.window_perch import (
    ExternalWindowRect,
    PerchCandidate,
    PerchState,
    enumerate_visible_windows,
    find_perch_candidate,
    is_window_fullscreen,
    resolve_perch_follow,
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


def test_find_perch_candidate_snaps_and_clamps_within_window_edges() -> None:
    win = ExternalWindowRect(hwnd=101, title="Notepad", left=200, top=400, right=800, bottom=900)
    # Cat feet at y + h = 380 -> 20px above top=400 (within default snap_margin_px=28)
    cand = find_perch_candidate(pet_x=350, pet_y=260, pet_w=120, pet_h=120, windows=[win])
    assert cand == PerchCandidate(window=win, perch_x=350, perch_y=280)

    # Cat partially overhanging left edge of window (overlap = 70 >= 36) -> clamped to win.left
    cand_left = find_perch_candidate(pet_x=150, pet_y=295, pet_w=120, pet_h=120, windows=[win])
    assert cand_left is not None
    assert cand_left.perch_x == 200
    assert cand_left.perch_y == 280

    # Cat partially overhanging right edge of window (overlap = 70 >= 36) -> clamped to win.right - pet_w
    cand_right = find_perch_candidate(pet_x=730, pet_y=270, pet_w=120, pet_h=120, windows=[win])
    assert cand_right is not None
    assert cand_right.perch_x == 800 - 120
    assert cand_right.perch_y == 280


def test_find_perch_candidate_rejects_out_of_margin_overlap_top_edge_and_excluded() -> None:
    win = ExternalWindowRect(hwnd=101, title="Browser", left=200, top=400, right=800, bottom=900)

    # Too far vertically (feet at 371 -> dist=29 > 28)
    assert find_perch_candidate(300, 251, 120, 120, [win], snap_margin_px=28) is None
    # Too far below top edge (feet at 429 -> dist=29 > 28)
    assert find_perch_candidate(300, 309, 120, 120, [win], snap_margin_px=28) is None

    # Horizontal overlap only 35 < 36
    assert find_perch_candidate(115, 280, 120, 120, [win], min_horizontal_overlap_px=36) is None

    # Excluded hwnd
    assert find_perch_candidate(300, 280, 120, 120, [win], exclude_hwnds=(101,)) is None

    # Window top at or above screen top edge (e.g. maximized / off-top)
    top_at_zero = ExternalWindowRect(hwnd=102, title="Maximized", left=0, top=0, right=1920, bottom=1040)
    top_negative = ExternalWindowRect(hwnd=103, title="DWM Max", left=-8, top=-8, right=1928, bottom=1048)
    assert find_perch_candidate(300, -120, 120, 120, [top_at_zero, top_negative]) is None
    assert (
        find_perch_candidate(
            300,
            -120,
            120,
            120,
            [ExternalWindowRect(hwnd=104, title="Top", left=0, top=100, right=800, bottom=600)],
            screen_rect=(0, 100, 1920, 980),
        )
        is None
    )


def test_find_perch_candidate_z_order_occlusion_and_narrow_or_tiny_cases() -> None:
    front = ExternalWindowRect(hwnd=201, title="Front", left=100, top=200, right=700, bottom=700)
    back_occluded = ExternalWindowRect(hwnd=202, title="Back", left=150, top=400, right=650, bottom=800)
    # Cat feet at y=400 right where `front` covers `back_occluded`'s top edge -> must NOT perch on hidden edge
    assert find_perch_candidate(300, 280, 120, 120, [front, back_occluded]) is None

    # Two unoccluded windows at exact same top -> frontmost Z-order wins
    w_front = ExternalWindowRect(hwnd=301, title="Front", left=200, top=400, right=600, bottom=800)
    w_back = ExternalWindowRect(hwnd=302, title="Back", left=200, top=400, right=600, bottom=800)
    cand = find_perch_candidate(300, 285, 120, 120, [w_front, w_back])
    assert cand is not None and cand.window.hwnd == 301

    # Narrow window (width 60 < pet_w 120) with overlap 60 >= 36 -> centered on window
    narrow = ExternalWindowRect(hwnd=401, title="Narrow", left=500, top=400, right=560, bottom=600)
    cand_narrow = find_perch_candidate(470, 280, 120, 120, [narrow])
    assert cand_narrow is not None
    assert cand_narrow.perch_x == 470

    # Tiny cat (pet_w=20 < default min_horizontal_overlap_px=36) still matches when fully over window
    wide = ExternalWindowRect(hwnd=501, title="Wide", left=200, top=400, right=800, bottom=700)
    cand_tiny = find_perch_candidate(300, 380, 20, 20, [wide])
    assert cand_tiny is not None
    assert cand_tiny.perch_y == 380


def test_resolve_perch_follow_tracks_movement_and_detects_drop_conditions() -> None:
    screen = (0, 0, 1920, 1040)
    win = ExternalWindowRect(hwnd=10, title="Editor", left=300, top=400, right=900, bottom=900)
    cand = find_perch_candidate(450, 280, 120, 120, [win], screen_rect=screen)
    assert cand is not None
    state = PerchState.from_candidate(cand, pet_w=120, pet_h=120)
    assert state.offset_x == 150

    # Window moves right by 100 and up by 50 -> cat follows cleanly
    moved = ExternalWindowRect(hwnd=10, title="Editor", left=400, top=350, right=1000, bottom=850)
    pos = resolve_perch_follow(state, [moved], _FakeQRect(*screen))
    assert pos == (550, 230)

    # Window shrinks narrower than offset_x + pet_w -> clamped inside window
    shrunk = ExternalWindowRect(hwnd=10, title="Editor", left=400, top=350, right=550, bottom=850)
    pos_shrunk = resolve_perch_follow(state, [shrunk], screen)
    assert pos_shrunk == (430, 230)

    # Window closed / minimized (absent from current_windows) -> None (fall)
    assert resolve_perch_follow(state, [], screen) is None

    # Window covered by fullscreen app in front -> None
    fs = ExternalWindowRect(hwnd=99, title="Game", left=0, top=0, right=1920, bottom=1040)
    assert is_window_fullscreen(fs, screen) is True
    assert resolve_perch_follow(state, [fs, moved], screen) is None

    # Window occluded at perched point by higher Z-order dialog -> None
    dialog = ExternalWindowRect(hwnd=88, title="Dialog", left=500, top=200, right=750, bottom=500)
    assert resolve_perch_follow(state, [dialog, moved], screen) is None

    # Window pushed to/above screen top (maximized) -> None
    maximized = ExternalWindowRect(hwnd=10, title="Editor", left=0, top=0, right=1920, bottom=1040)
    assert resolve_perch_follow(state, [maximized], screen) is None

    # Window dragged completely off right edge -> None
    offscreen = ExternalWindowRect(hwnd=10, title="Editor", left=1950, top=350, right=2400, bottom=850)
    assert resolve_perch_follow(state, [offscreen], screen) is None


def test_enumerate_visible_windows_provider_filtering_and_error_safety() -> None:
    valid_a = ExternalWindowRect(hwnd=1, title="A", left=10, top=100, right=500, bottom=600)
    valid_b = ExternalWindowRect(hwnd=2, title="B", left=50, top=150, right=600, bottom=700)
    invalid = ExternalWindowRect(hwnd=3, title="Zero", left=100, top=100, right=100, bottom=100)

    listed = enumerate_visible_windows(
        exclude_hwnds=(2,),
        window_provider=lambda: [valid_a, valid_b, invalid],
    )
    assert listed == [valid_a]

    def _boom() -> list[ExternalWindowRect]:
        raise RuntimeError("mock provider failure")

    assert enumerate_visible_windows(window_provider=_boom) == []

    # Real platform call must never crash and always return a list of ExternalWindowRect.
    real_windows = enumerate_visible_windows()
    assert isinstance(real_windows, list)
    assert all(isinstance(w, ExternalWindowRect) and w.is_valid for w in real_windows)
