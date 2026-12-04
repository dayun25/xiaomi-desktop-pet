"""Deterministic unit tests for Desktop Block 01 (follow_walk) and Block 02 (feed_spectate)."""

from __future__ import annotations

import os
import random
from dataclasses import dataclass, field
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication

from app.social import (
    DEFAULT_COOLDOWN_RANGE,
    FEED_SPECTATE_ARRIVE_TOLERANCE_PX,
    FEED_SPECTATE_WATCH_DURATION_SEC,
    JEALOUSY_SULK_DURATION_SEC,
    JEALOUSY_WINDOW_SEC,
    NUZZLE_DURATION_SEC,
    PEEK_PLAY_PAUSE_SEC,
    SocialCoordinator,
)


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@dataclass
class _ClearCall:
    wait_grounded_frame: bool
    resume_autonomous: bool


@dataclass
class _WalkOverride:
    state_name: str
    speed_px_per_sec: float
    target_x: float | None = None


class FakePetWindow:
    """Realistic duck-typed PetWindow matching the Wave 2 SocialCoordinator contract."""

    BASE_SIZE = 256.0
    WALK_SPEED_PX = 45.0

    def __init__(
        self,
        pet_id: str,
        *,
        x: float = 200.0,
        y: float | None = None,
        scale: float = 0.72,
        scale_pct: int | None = None,
        state: str = "stand",
        screen_rect: QRect | None = None,
        screen_id: str = "screen_0",
        visible: bool = True,
        mood: int | None = None,
    ) -> None:
        self.pet_id = pet_id
        self._screen_rect = screen_rect if screen_rect is not None else QRect(0, 0, 1920, 1080)
        self._screen_id = screen_id
        self.scale = float(scale)
        self.scale_pct = int(round(scale * 100)) if scale_pct is None else int(scale_pct)
        self.current_state = state
        self.current_spec = SimpleNamespace(move_vx=self.WALK_SPEED_PX)
        self.pet_state = SimpleNamespace(mood=mood) if mood is not None else None
        self._visible = visible
        self.is_dragging = False
        self.is_edge_hidden = False
        self.is_corner_hidden = False
        self.hide_anchor: str | None = None
        self.is_peeking = False
        self.is_in_mouse_game = False
        self.hearts_spawned = 0
        self.peek_calls = 0
        self.recall_calls = 0

        self._pos_x = float(x)
        if y is None:
            self._pos_y = float(self._screen_rect.bottom() - self.height() + 1)
        else:
            self._pos_y = float(y)

        self.active_override: _WalkOverride | None = None
        self.override_history: list[_WalkOverride] = []
        self.clear_calls: list[_ClearCall] = []
        self.state_history: list[str] = [state]
        self.autonomous_paused = False
        self.direct_move_calls = 0
        self.pending_grounded_stop = False
        self.social_facing_flip = False
        self.raise_count = 0

    def isVisible(self) -> bool:
        return self._visible

    def set_visible(self, flag: bool) -> None:
        self._visible = bool(flag)

    def x(self) -> int:
        return round(self._pos_x)

    def y(self) -> int:
        return round(self._pos_y)

    def width(self) -> int:
        return max(1, round(self.BASE_SIZE * max(0.0, self.scale)))

    def height(self) -> int:
        return max(1, round(self.BASE_SIZE * max(0.0, self.scale)))

    def move(self, x: int, y: int) -> None:
        # SocialCoordinator must NEVER call move() directly; only step_physics moves the window.
        self.direct_move_calls += 1
        self._pos_x = float(x)
        self._pos_y = float(y)

    def set_pos(self, x: float, y: float | None = None) -> None:
        self._pos_x = float(x)
        if y is not None:
            self._pos_y = float(y)

    def screen_key(self) -> str:
        return self._screen_id

    def _current_screen_geometry(self) -> QRect:
        return self._screen_rect

    def visible_body_bounds(self) -> tuple[float, float, float, float]:
        w = float(self.width())
        h = float(self.height())
        return (
            self._pos_x + w * 0.18,
            self._pos_y + h * 0.15,
            self._pos_x + w * 0.82,
            self._pos_y + h,
        )

    def estimated_head_width_px(self) -> float:
        left, _, right, _ = self.visible_body_bounds()
        return max(24.0, (right - left) * 0.34)

    def set_social_walk_override(
        self,
        state_name: str,
        speed_px_per_sec: float,
        target_x: float | None = None,
    ) -> None:
        self.pending_grounded_stop = False
        override = _WalkOverride(
            state_name=state_name,
            speed_px_per_sec=float(speed_px_per_sec),
            target_x=float(target_x) if target_x is not None else None,
        )
        self.active_override = override
        self.override_history.append(override)
        if self.current_state != state_name:
            self.current_state = state_name
            self.state_history.append(state_name)

    def clear_social_override(
        self,
        *,
        wait_grounded_frame: bool = False,
        resume_autonomous: bool = True,
    ) -> None:
        had_override = self.active_override is not None
        self.active_override = None
        self.clear_calls.append(
            _ClearCall(
                wait_grounded_frame=bool(wait_grounded_frame),
                resume_autonomous=bool(resume_autonomous),
            )
        )
        if resume_autonomous:
            self.autonomous_paused = False
        if had_override or self.current_state in ("walk_left", "walk_right"):
            if wait_grounded_frame:
                self.pending_grounded_stop = True
                # Natural grounded stop completes into stand.
                if self.current_state in ("walk_left", "walk_right"):
                    self.current_state = "stand"
                    self.state_history.append("stand")
            else:
                self.pending_grounded_stop = False
                if had_override and self.current_state in ("walk_left", "walk_right"):
                    self.current_state = "stand"
                    self.state_history.append("stand")

    def set_state(
        self,
        state_name: str,
        *,
        autonomous_duration_sec: float | None = None,
        **_: object,
    ) -> None:
        _ = autonomous_duration_sec
        self.current_state = state_name
        self.state_history.append(state_name)

    def pause_autonomous_behavior(self) -> None:
        self.autonomous_paused = True

    def resume_autonomous_behavior(self) -> None:
        self.autonomous_paused = False

    def set_social_facing_flip(self, flip_x: bool) -> None:
        self.social_facing_flip = bool(flip_x)

    def raise_(self) -> None:
        self.raise_count += 1

    def spawn_hearts(self, count: int = 3) -> None:
        self.hearts_spawned += max(1, int(count))

    def peek_from_edge(self, *, auto_tuck_ms: int = 2400) -> None:
        _ = auto_tuck_ms
        self.is_peeking = True
        self.peek_calls += 1

    def recall_from_hide(self, *, emit_interaction: bool = True) -> None:
        _ = emit_interaction
        self.is_edge_hidden = False
        self.is_corner_hidden = False
        self.is_peeking = False
        self.hide_anchor = None
        self.recall_calls += 1
        self.current_state = "stand"
        self.state_history.append("stand")

    def step_physics(self, dt: float) -> None:
        """Single-source physics update mimicking PetWindow.step_physics."""
        if dt <= 0 or self.is_dragging:
            return
        avail = self._screen_rect
        min_x = float(avail.left())
        max_x = float(max(avail.left(), avail.right() + 1 - self.width()))

        if self.active_override is not None:
            ov = self.active_override
            sign = 1.0 if ov.state_name == "walk_right" else -1.0
            cand_x = self._pos_x + sign * ov.speed_px_per_sec * dt
            if ov.target_x is not None:
                if sign > 0 and cand_x > ov.target_x:
                    cand_x = ov.target_x
                elif sign < 0 and cand_x < ov.target_x:
                    cand_x = ov.target_x
            self._pos_x = max(min_x, min(max_x, cand_x))
            return

        if self.current_state in ("walk_left", "walk_right"):
            vx = self.WALK_SPEED_PX if self.current_state == "walk_right" else -self.WALK_SPEED_PX
            cand_x = self._pos_x + vx * dt
            if cand_x <= min_x:
                self._pos_x = min_x
            elif cand_x >= max_x:
                self._pos_x = max_x
            else:
                self._pos_x = cand_x


class FakePetManager:
    def __init__(self, windows: dict[str, FakePetWindow], *, low_disturbance_mode: bool = False) -> None:
        self.windows = dict(windows)
        self.config = SimpleNamespace(
            low_disturbance_mode=low_disturbance_mode,
            social_interactions_enabled=True,
        )
        self._visible_map: dict[str, bool] = {pid: w.isVisible() for pid, w in windows.items()}

    def get_window(self, pet_id: str) -> FakePetWindow | None:
        return self.windows.get(pet_id)

    def is_pet_visible(self, pet_id: str) -> bool:
        return self._visible_map.get(pet_id, True)

    def set_pet_visible(self, pet_id: str, visible: bool) -> None:
        self._visible_map[pet_id] = bool(visible)
        win = self.windows.get(pet_id)
        if win is not None:
            win.set_visible(visible)


def _advance(
    coord: SocialCoordinator,
    manager: FakePetManager,
    *,
    start_now: float,
    steps: int,
    dt: float = 0.25,
    substeps: int = 5,
) -> float:
    """Advance physics and coordinator ticks deterministically."""
    now = start_now
    sub_dt = dt / substeps
    for _ in range(steps):
        for _ in range(substeps):
            for win in manager.windows.values():
                win.step_physics(sub_dt)
        now += dt
        coord.tick(dt=dt, now=now)
    return now


# ======================================================================
# Block 01 · 双猫结伴散步 (`follow_walk`)
# ======================================================================


@pytest.mark.parametrize(
    ("leader_id", "follower_id", "direction", "leader_x", "follower_x"),
    [
        ("xiaomi", "xiaohui", "walk_right", 600.0, 260.0),
        ("xiaomi", "xiaohui", "walk_left", 900.0, 1240.0),
        ("xiaohui", "xiaomi", "walk_right", 600.0, 260.0),
        ("xiaohui", "xiaomi", "walk_left", 900.0, 1240.0),
    ],
)
def test_follow_walk_symmetric_roles_and_directions(
    qapp: QApplication,
    leader_id: str,
    follower_id: str,
    direction: str,
    leader_x: float,
    follower_x: float,
) -> None:
    _ = qapp
    leader = FakePetWindow(leader_id, x=leader_x, state=direction)
    follower = FakePetWindow(follower_id, x=follower_x, state="stand")
    mgr = FakePetManager({leader_id: leader, follower_id: follower})
    coord = SocialCoordinator(mgr, rng=random.Random(7))

    started: list[tuple[str, tuple[str, ...]]] = []
    coord.scene_started.connect(lambda kind, parts: started.append((kind, parts)))

    # Walk for 0.75s -> not yet triggered (< 1.0s)
    now = _advance(coord, mgr, start_now=10.0, steps=3, dt=0.25)
    assert coord.active_scene is None

    # 4th tick reaches 1.0s continuous walk -> triggers follow_walk!
    now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
    scene = coord.active_scene
    assert scene is not None
    assert scene.kind == "follow_walk"
    assert scene.primary_id == leader_id
    assert scene.partner_id == follower_id
    assert scene.direction == direction
    assert started == [("follow_walk", (leader_id, follower_id))]
    assert follower.autonomous_paused is True
    assert follower.active_override is not None
    assert follower.active_override.state_name == direction

    # Coordinator never calls win.move() directly (single-source physics)
    assert leader.direct_move_calls == 0
    assert follower.direct_move_calls == 0

    # Follower actually moves in leader's direction over next 2s
    follower_start_x = follower._pos_x
    _advance(coord, mgr, start_now=now, steps=8, dt=0.25)
    if direction == "walk_right":
        assert follower._pos_x > follower_start_x + 40.0
    else:
        assert follower._pos_x < follower_start_x - 40.0
    assert follower.direct_move_calls == 0


def test_follow_walk_requires_continuous_1s_walk(qapp: QApplication) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=500.0, state="walk_right")
    xiaohui = FakePetWindow("xiaohui", x=200.0, state="stand")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(1), leader_walk_trigger_sec=1.0)

    coord.on_pet_state_changed("xiaomi", "walk_right", now=0.0)
    coord.tick(0.25, now=0.25)
    coord.tick(0.25, now=0.50)
    coord.tick(0.25, now=0.75)
    assert coord.active_scene is None

    # Brief pause resets continuous walk duration!
    xiaomi.set_state("stand")
    coord.on_pet_state_changed("xiaomi", "stand", now=0.80)
    coord.tick(0.20, now=1.00)
    assert coord.active_scene is None

    # Resume walking: 0.75s still insufficient
    xiaomi.set_state("walk_right")
    coord.on_pet_state_changed("xiaomi", "walk_right", now=1.00)
    coord.tick(0.25, now=1.25)
    coord.tick(0.25, now=1.50)
    coord.tick(0.25, now=1.75)
    assert coord.active_scene is None

    # Full 1.0s continuous walk triggers
    coord.tick(0.25, now=2.00)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "follow_walk"


@pytest.mark.parametrize("busy_state", ["sleep", "patpat", "feed", "sulk", "walk_right", "drag", "fall"])
def test_follow_walk_skips_sleeping_and_busy_partner(qapp: QApplication, busy_state: str) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=600.0, state="walk_right")
    xiaohui = FakePetWindow("xiaohui", x=250.0, state=busy_state)
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(2))

    _advance(coord, mgr, start_now=0.0, steps=8, dt=0.25)
    assert coord.active_scene is None
    assert xiaohui.current_state == busy_state
    assert xiaohui.active_override is None


@pytest.mark.parametrize(
    ("direction", "leader_x", "partner_x"),
    [
        ("walk_right", 400.0, 750.0),  # partner ahead (to the right)
        ("walk_left", 900.0, 500.0),   # partner ahead (to the left)
    ],
)
def test_follow_walk_does_not_trigger_when_partner_is_ahead(
    qapp: QApplication,
    direction: str,
    leader_x: float,
    partner_x: float,
) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=leader_x, state=direction)
    xiaohui = FakePetWindow("xiaohui", x=partner_x, state="stand")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(3))

    _advance(coord, mgr, start_now=0.0, steps=6, dt=0.25)
    assert coord.active_scene is None


def test_follow_walk_does_not_trigger_without_room_ahead_or_different_ground_band(
    qapp: QApplication,
) -> None:
    _ = qapp
    # Case 1: leader near right edge (< 60px room ahead)
    xiaomi = FakePetWindow("xiaomi", x=1710.0, state="walk_right", scale=0.72)  # width ~184 -> right=1894, room=26px
    xiaohui = FakePetWindow("xiaohui", x=1300.0, state="stand", scale=0.72)
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(4))
    for i in range(1, 7):
        coord.tick(0.25, now=i * 0.25)
    assert coord.active_scene is None

    # Case 2: different ground height band (> 80px apart)
    xiaomi2 = FakePetWindow("xiaomi", x=600.0, y=500.0, state="walk_right")
    xiaohui2 = FakePetWindow("xiaohui", x=250.0, y=800.0, state="stand")
    mgr2 = FakePetManager({"xiaomi": xiaomi2, "xiaohui": xiaohui2})
    coord2 = SocialCoordinator(mgr2, rng=random.Random(4))
    _advance(coord2, mgr2, start_now=0.0, steps=6, dt=0.25)
    assert coord2.active_scene is None


def test_follow_walk_target_gap_scales_with_cat_display_size(qapp: QApplication) -> None:
    _ = qapp

    def _run_and_get_gap(scale_a: float, scale_b: float) -> tuple[float, float]:
        leader = FakePetWindow("xiaomi", x=800.0, state="walk_right", scale=scale_a)
        follower = FakePetWindow("xiaohui", x=200.0, state="stand", scale=scale_b)
        mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
        coord = SocialCoordinator(mgr, rng=random.Random(5))
        for i in range(1, 5):
            coord.tick(0.25, now=i * 0.25)
        assert coord.active_scene is not None
        avg_head = 0.5 * (leader.estimated_head_width_px() + follower.estimated_head_width_px())
        return coord.active_scene.target_gap_px, avg_head

    gap_small, head_small = _run_and_get_gap(0.50, 0.50)
    gap_mixed, head_mixed = _run_and_get_gap(0.50, 1.50)
    gap_large, head_large = _run_and_get_gap(1.50, 1.50)

    for gap, head in ((gap_small, head_small), (gap_mixed, head_mixed), (gap_large, head_large)):
        assert 0.5 * head <= gap <= 1.0 * head

    assert gap_small < gap_mixed < gap_large


def test_follow_walk_smooth_deceleration_and_stop_at_target_gap(qapp: QApplication) -> None:
    _ = qapp
    # Leader walks very slowly (10 px/s) so follower catches up smoothly and stops at target gap.
    leader = FakePetWindow("xiaomi", x=620.0, state="walk_right")
    leader.WALK_SPEED_PX = 10.0
    leader.current_spec = SimpleNamespace(move_vx=10.0)
    follower = FakePetWindow("xiaohui", x=220.0, state="stand")
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
    coord = SocialCoordinator(mgr, rng=random.Random(6), follow_duration_range=(20.0, 20.0))

    now = _advance(coord, mgr, start_now=0.0, steps=4, dt=0.25)
    assert coord.active_scene is not None
    speeds: list[float] = []
    paused_seen = False

    for _ in range(40):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        scene = coord.active_scene
        assert scene is not None
        if scene.follower_paused:
            paused_seen = True
            assert follower.current_state == "stand"
            assert follower.active_override is None
            # Body gap is near target_gap_px (no overlap!)
            l_left, _, _, _ = leader.visible_body_bounds()
            _, _, f_right, _ = follower.visible_body_bounds()
            body_gap = l_left - f_right
            assert body_gap >= scene.target_gap_px - 10.0
            break
        speeds.append(scene.last_speed_px_per_sec)

    assert paused_seen is True
    # Speed decelerated smoothly as follower approached target gap
    assert len(speeds) >= 3
    assert speeds[0] > speeds[-1]
    assert all(speeds[i] >= speeds[i + 1] - 1e-6 for i in range(len(speeds) - 1))


@pytest.mark.parametrize("end_kind", ["stop", "turn", "edge", "screen", "timeout"])
def test_follow_walk_natural_ends_use_grounded_stop_and_enter_cooldown(
    qapp: QApplication,
    end_kind: str,
) -> None:
    _ = qapp
    leader = FakePetWindow("xiaomi", x=700.0, state="walk_right")
    follower = FakePetWindow("xiaohui", x=300.0, state="stand")
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(10),
        cooldown_range=(45.0, 90.0),
        follow_duration_range=(6.0, 6.0),
    )

    ended: list[tuple[str, str]] = []
    coord.scene_ended.connect(lambda kind, reason: ended.append((kind, reason)))

    now = _advance(coord, mgr, start_now=0.0, steps=4, dt=0.25)
    assert coord.active_scene is not None
    follower.clear_calls.clear()

    if end_kind == "stop":
        leader.set_state("stand")
        coord.on_pet_state_changed("xiaomi", "stand", now=now + 0.25)
        expected_reason = "leader_stopped"
    elif end_kind == "turn":
        leader.set_state("walk_left")
        coord.on_pet_state_changed("xiaomi", "walk_left", now=now + 0.25)
        expected_reason = "leader_turned"
    elif end_kind == "edge":
        leader.set_pos(float(leader._screen_rect.right() + 1 - leader.width()))
        coord.tick(0.25, now=now + 0.25)
        expected_reason = "leader_reached_edge"
    elif end_kind == "screen":
        leader._screen_id = "screen_1"
        leader._screen_rect = QRect(1920, 0, 1920, 1080)
        coord.tick(0.25, now=now + 0.25)
        expected_reason = "screen_changed"
    else:
        coord.tick(0.25, now=now + 6.5)
        expected_reason = "completed"

    assert coord.active_scene is None
    assert ended == [("follow_walk", expected_reason)]
    # Natural end uses wait_grounded_frame=True on follower and resumes autonomous
    assert follower.clear_calls
    assert follower.clear_calls[-1].wait_grounded_frame is True
    assert follower.clear_calls[-1].resume_autonomous is True
    assert follower.autonomous_paused is False
    # Cooldown 45-90s entered
    assert coord.cooldown_until is not None
    assert 45.0 <= (coord.cooldown_until - (now + (6.5 if end_kind == "timeout" else 0.25))) <= 90.0


@pytest.mark.parametrize(
    "interrupt_kind",
    [
        "drag_follower",
        "drag_leader",
        "hide_follower",
        "hide_leader",
        "scale_zero",
        "edge_hide",
        "corner_hide",
        "dnd",
        "mouse_game_follower",
        "mouse_game_leader",
        "user_pat_follower",
        "user_pose_follower",
    ],
)
def test_follow_walk_immediate_interruptions_clear_both_cats_with_zero_pullback(
    qapp: QApplication,
    interrupt_kind: str,
) -> None:
    _ = qapp
    leader = FakePetWindow("xiaomi", x=700.0, state="walk_right")
    follower = FakePetWindow("xiaohui", x=300.0, state="stand")
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
    coord = SocialCoordinator(mgr, rng=random.Random(11))

    now = _advance(coord, mgr, start_now=0.0, steps=4, dt=0.25)
    assert coord.active_scene is not None
    leader.clear_calls.clear()
    follower.clear_calls.clear()

    t_int = now + 0.25
    if interrupt_kind == "drag_follower":
        follower.is_dragging = True
        follower.set_state("drag")
        coord.on_pet_drag_started("xiaohui", now=t_int)
    elif interrupt_kind == "drag_leader":
        leader.is_dragging = True
        leader.set_state("drag")
        coord.on_pet_drag_started("xiaomi", now=t_int)
    elif interrupt_kind == "hide_follower":
        mgr.set_pet_visible("xiaohui", False)
        coord.on_pet_hidden("xiaohui", now=t_int)
    elif interrupt_kind == "hide_leader":
        mgr.set_pet_visible("xiaomi", False)
        coord.on_pet_hidden("xiaomi", now=t_int)
    elif interrupt_kind == "scale_zero":
        follower.scale = 0.0
        follower.scale_pct = 0
        coord.on_pet_hidden("xiaohui", now=t_int)
    elif interrupt_kind == "edge_hide":
        follower.is_edge_hidden = True
        coord.on_pet_hidden("xiaohui", now=t_int)
    elif interrupt_kind == "corner_hide":
        follower.is_corner_hidden = True
        coord.on_pet_hidden("xiaohui", now=t_int)
    elif interrupt_kind == "dnd":
        mgr.config.low_disturbance_mode = True
        coord.on_low_disturbance_changed(True, now=t_int)
    elif interrupt_kind == "mouse_game_follower":
        follower.is_in_mouse_game = True
        coord.on_mouse_game_started("xiaohui", now=t_int)
    elif interrupt_kind == "mouse_game_leader":
        leader.is_in_mouse_game = True
        coord.on_mouse_game_started("xiaomi", now=t_int)
    elif interrupt_kind == "user_pat_follower":
        follower.set_state("patpat")
        coord.on_user_interaction("xiaohui", "pat", now=t_int)
    elif interrupt_kind == "user_pose_follower":
        follower.set_state("easter_belly")
        coord.on_pet_state_changed("xiaohui", "easter_belly", now=t_int)

    assert coord.active_scene is None
    assert leader.active_override is None
    assert follower.active_override is None
    # BOTH cats received immediate clear_social_override(wait_grounded_frame=False)
    assert leader.clear_calls and all(not c.wait_grounded_frame for c in leader.clear_calls)
    assert follower.clear_calls and all(not c.wait_grounded_frame for c in follower.clear_calls)

    # Specifically verify zero pull-back when user releases dragged follower at a new spot
    if interrupt_kind == "drag_follower":
        follower.set_pos(120.0)
        follower.is_dragging = False
        follower.set_state("stand")
        _advance(coord, mgr, start_now=t_int, steps=8, dt=0.25)
        assert follower._pos_x == pytest.approx(120.0)
        assert follower.active_override is None


def test_follow_walk_scale_zero_and_mouse_game_excluded_on_tick(qapp: QApplication) -> None:
    _ = qapp
    leader = FakePetWindow("xiaomi", x=600.0, state="walk_right")
    follower = FakePetWindow("xiaohui", x=250.0, state="stand", scale=0.0, scale_pct=0)
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
    coord = SocialCoordinator(mgr, rng=random.Random(12))

    _advance(coord, mgr, start_now=0.0, steps=6, dt=0.25)
    assert coord.active_scene is None

    # Restore scale, but put xiaohui in mouse game -> still excluded!
    follower.scale = 0.72
    follower.scale_pct = 72
    follower.is_in_mouse_game = True
    coord.on_mouse_game_started("xiaohui", now=2.0)
    _advance(coord, mgr, start_now=2.0, steps=6, dt=0.25)
    assert coord.active_scene is None


def test_follow_walk_cooldown_45_to_90s_and_retrigger(qapp: QApplication) -> None:
    _ = qapp
    leader = FakePetWindow("xiaomi", x=600.0, state="walk_right")
    follower = FakePetWindow("xiaohui", x=250.0, state="stand")
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
    coord = SocialCoordinator(mgr, rng=random.Random(13), cooldown_range=(45.0, 90.0))

    now = _advance(coord, mgr, start_now=0.0, steps=4, dt=0.25)
    assert coord.active_scene is not None

    # End scene at t=2.0
    leader.set_state("stand")
    coord.on_pet_state_changed("xiaomi", "stand", now=2.0)
    assert coord.active_scene is None
    assert coord.cooldown_until is not None
    cd_duration = coord.cooldown_until - 2.0
    assert 45.0 <= cd_duration <= 90.0

    # Walk again during cooldown (at t=20.0) -> must NOT trigger
    leader.set_pos(600.0)
    follower.set_pos(250.0)
    leader.set_state("walk_right")
    coord.on_pet_state_changed("xiaomi", "walk_right", now=20.0)
    _advance(coord, mgr, start_now=20.0, steps=6, dt=0.25)
    assert coord.active_scene is None

    # After cooldown expires -> triggers again!
    after_cd = coord.cooldown_until + 1.0
    leader.set_pos(600.0)
    follower.set_pos(250.0)
    leader.set_state("walk_right")
    coord.on_pet_state_changed("xiaomi", "walk_right", now=after_cd)
    _advance(coord, mgr, start_now=after_cd, steps=5, dt=0.25)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "follow_walk"


def test_single_cat_and_empty_workspace_never_errors(qapp: QApplication) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=500.0, state="walk_right")
    mgr_one = FakePetManager({"xiaomi": xiaomi})
    coord_one = SocialCoordinator(mgr_one, rng=random.Random(14))
    _advance(coord_one, mgr_one, start_now=0.0, steps=8, dt=0.25)
    assert coord_one.active_scene is None
    assert coord_one.on_pet_fed("xiaomi", now=3.0) is False

    mgr_empty = FakePetManager({})
    coord_empty = SocialCoordinator(mgr_empty, rng=random.Random(14))
    assert coord_empty.tick(0.25, now=1.0) is None
    assert coord_empty.on_pet_fed("xiaomi", now=2.0) is False


def test_at_most_one_active_scene_with_three_cats(qapp: QApplication) -> None:
    _ = qapp
    leader = FakePetWindow("xiaomi", x=800.0, state="walk_right")
    near_partner = FakePetWindow("xiaohui", x=500.0, state="stand")
    far_partner = FakePetWindow("mimi", x=200.0, state="stand")
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": near_partner, "mimi": far_partner})
    coord = SocialCoordinator(mgr, rng=random.Random(15))

    _advance(coord, mgr, start_now=0.0, steps=5, dt=0.25)
    assert coord.active_scene is not None
    assert coord.active_scene.participants == ("xiaomi", "xiaohui")
    assert far_partner.active_override is None
    assert far_partner.autonomous_paused is False


# ======================================================================
# Block 02 · 喂食围观 (`feed_spectate`)
# ======================================================================


@pytest.mark.parametrize(
    ("fed_id", "partner_id", "fed_x", "partner_x", "expected_approach_dir"),
    [
        ("xiaomi", "xiaohui", 800.0, 350.0, "walk_right"),
        ("xiaomi", "xiaohui", 800.0, 1250.0, "walk_left"),
        ("xiaohui", "xiaomi", 800.0, 350.0, "walk_right"),
        ("xiaohui", "xiaomi", 800.0, 1250.0, "walk_left"),
    ],
)
def test_feed_spectate_full_lifecycle_symmetric(
    qapp: QApplication,
    fed_id: str,
    partner_id: str,
    fed_x: float,
    partner_x: float,
    expected_approach_dir: str,
) -> None:
    _ = qapp
    feeder = FakePetWindow(fed_id, x=fed_x, state="feed")
    partner = FakePetWindow(partner_id, x=partner_x, state="stand")
    mgr = FakePetManager({fed_id: feeder, partner_id: partner})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(20),
        feed_watch_duration_sec=FEED_SPECTATE_WATCH_DURATION_SEC,
    )

    events: list[tuple[str, str]] = []
    coord.scene_started.connect(lambda kind, parts: events.append(("start", kind)))
    coord.scene_ended.connect(lambda kind, reason: events.append(("end", reason)))

    ok = coord.on_pet_fed(fed_id, now=10.0)
    assert ok is True
    scene = coord.active_scene
    assert scene is not None
    assert scene.kind == "feed_spectate"
    assert scene.primary_id == fed_id
    assert scene.partner_id == partner_id
    assert scene.phase == "approaching"
    assert scene.approach_x is not None
    assert partner.autonomous_paused is True
    assert partner.active_override is not None
    assert partner.active_override.state_name == expected_approach_dir

    # Advance until partner arrives and enters "watching"
    now = 10.0
    for _ in range(40):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "watching":
            break

    scene = coord.active_scene
    assert scene is not None
    assert scene.phase == "watching"
    assert partner.current_state == "stand"
    assert partner.active_override is None
    assert abs(partner._pos_x - scene.approach_x) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX + 1.0

    # Verify partner stopped in cozy shoulder-to-shoulder contact proximity (~4% body overlap)
    # and faces the feeder.
    f_left, _, f_right, _ = feeder.visible_body_bounds()
    p_left, _, p_right, _ = partner.visible_body_bounds()
    min_body_w = min(f_right - f_left, p_right - p_left)
    if expected_approach_dir == "walk_right":
        overlap = p_right - f_left
        assert partner.social_facing_flip is False
    else:
        overlap = f_right - p_left
        assert partner.social_facing_flip is True
    expected_overlap = min_body_w * 0.04
    assert abs(overlap - expected_overlap) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX + 1.5

    # Still watching at +3.0s
    now = _advance(coord, mgr, start_now=now, steps=12, dt=0.25)
    assert coord.active_scene is not None
    assert coord.active_scene.phase == "watching"

    # Completes after ~4.0s total watch duration and resumes autonomous behavior
    now = _advance(coord, mgr, start_now=now, steps=6, dt=0.25)
    assert coord.active_scene is None
    assert partner.autonomous_paused is False
    assert events == [("start", "feed_spectate"), ("end", "completed")]
    assert partner.direct_move_calls == 0


def test_feed_spectate_repeated_feeds_do_not_cancel_or_reset_partner(qapp: QApplication) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=800.0, state="feed")
    xiaohui = FakePetWindow("xiaohui", x=300.0, state="stand")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(21))

    assert coord.on_pet_fed("xiaomi", now=10.0) is True
    scene_initial = coord.active_scene
    assert scene_initial is not None
    initial_approach_x = scene_initial.approach_x
    initial_started_at = scene_initial.started_at

    # Move partway, then feed xiaomi again twice
    now = _advance(coord, mgr, start_now=10.0, steps=4, dt=0.25)
    mid_x = xiaohui._pos_x
    assert mid_x > 300.0

    assert coord.on_pet_fed("xiaomi", now=now + 0.1) is True
    coord.on_pet_state_changed("xiaomi", "feed", now=now + 0.1)
    assert coord.active_scene is scene_initial
    assert coord.active_scene.approach_x == initial_approach_x
    assert coord.active_scene.started_at == initial_started_at
    assert xiaohui.active_override is not None

    # Continue until watching, then feed xiaomi again -> watch_ends_at not reset
    for _ in range(40):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "watching":
            break
    assert coord.active_scene is not None
    assert coord.active_scene.phase == "watching"
    watch_ends_before = coord.active_scene.ends_at

    assert coord.on_pet_fed("xiaomi", now=now + 0.5) is True
    assert coord.active_scene is scene_initial
    assert coord.active_scene.phase == "watching"
    assert coord.active_scene.ends_at == watch_ends_before


def test_feed_spectate_aborts_follow_walk_first(qapp: QApplication) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=700.0, state="walk_right")
    xiaohui = FakePetWindow("xiaohui", x=300.0, state="stand")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(22))

    now = _advance(coord, mgr, start_now=0.0, steps=4, dt=0.25)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "follow_walk"

    # Feed xiaomi mid-follow_walk -> aborts follow_walk and starts feed_spectate
    xiaomi.set_state("feed")
    ok = coord.on_pet_fed("xiaomi", now=now + 0.25)
    assert ok is True
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "feed_spectate"
    assert coord.active_scene.primary_id == "xiaomi"
    assert coord.active_scene.partner_id == "xiaohui"


def test_feed_spectate_abandons_when_insufficient_screen_space(qapp: QApplication) -> None:
    _ = qapp
    # Narrow screen (320px) with two 184px cats: neither left nor right fits outside feeder body
    narrow = QRect(0, 0, 320, 720)
    xiaomi = FakePetWindow("xiaomi", x=68.0, state="feed", screen_rect=narrow)
    xiaohui = FakePetWindow("xiaohui", x=0.0, state="stand", screen_rect=narrow)
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(23))

    ok = coord.on_pet_fed("xiaomi", now=5.0)
    assert ok is False
    assert coord.active_scene is None
    assert xiaohui.active_override is None


@pytest.mark.parametrize("phase_target", ["approaching", "watching"])
@pytest.mark.parametrize(
    "interruption",
    ["pat", "drag", "hide", "scale_zero", "pose", "mouse_game"],
)
def test_feed_spectate_partner_interruption_hands_control_to_user(
    qapp: QApplication,
    phase_target: str,
    interruption: str,
) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=800.0, state="feed")
    xiaohui = FakePetWindow("xiaohui", x=420.0, state="stand")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(24))

    assert coord.on_pet_fed("xiaomi", now=0.0) is True
    now = 0.0
    if phase_target == "watching":
        for _ in range(40):
            now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
            if coord.active_scene is not None and coord.active_scene.phase == "watching":
                break
        assert coord.active_scene is not None
        assert coord.active_scene.phase == "watching"
    else:
        now = _advance(coord, mgr, start_now=0.0, steps=1, dt=0.25)
        assert coord.active_scene is not None
        assert coord.active_scene.phase == "approaching"

    t_int = now + 0.1
    if interruption == "pat":
        xiaohui.set_state("patpat")
        coord.on_user_interaction("xiaohui", "pat", now=t_int)
        expected_state = "patpat"
    elif interruption == "drag":
        xiaohui.is_dragging = True
        xiaohui.set_state("drag")
        coord.on_pet_drag_started("xiaohui", now=t_int)
        expected_state = "drag"
    elif interruption == "hide":
        mgr.set_pet_visible("xiaohui", False)
        coord.on_pet_hidden("xiaohui", now=t_int)
        expected_state = None
    elif interruption == "scale_zero":
        xiaohui.scale = 0.0
        xiaohui.scale_pct = 0
        coord.on_pet_hidden("xiaohui", now=t_int)
        expected_state = None
    elif interruption == "pose":
        xiaohui.set_state("easter_sploot")
        coord.on_pet_state_changed("xiaohui", "easter_sploot", now=t_int)
        expected_state = "easter_sploot"
    else:
        xiaohui.is_in_mouse_game = True
        coord.on_mouse_game_started("xiaohui", now=t_int)
        expected_state = None

    assert coord.active_scene is None
    assert xiaohui.active_override is None
    assert xiaohui.clear_calls and xiaohui.clear_calls[-1].wait_grounded_frame is False
    if expected_state is not None:
        assert xiaohui.current_state == expected_state


def test_coordinator_start_stop_timer_and_dnd_blocks_feed(qapp: QApplication) -> None:
    _ = qapp
    xiaomi = FakePetWindow("xiaomi", x=800.0, state="feed")
    xiaohui = FakePetWindow("xiaohui", x=400.0, state="stand")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui}, low_disturbance_mode=True)
    coord = SocialCoordinator(mgr, rng=random.Random(25))

    assert coord.on_pet_fed("xiaomi", now=1.0) is False
    assert coord.active_scene is None

    coord.start()
    assert coord.is_running is True
    coord.stop()
    assert coord.is_running is False


def test_feed_spectate_ineligible_partners_and_fallback_side(qapp: QApplication) -> None:
    _ = qapp
    # Sleeping partner does not wake to spectate
    xiaomi = FakePetWindow("xiaomi", x=800.0, state="feed")
    xiaohui = FakePetWindow("xiaohui", x=450.0, state="sleep")
    mgr = FakePetManager({"xiaomi": xiaomi, "xiaohui": xiaohui})
    coord = SocialCoordinator(mgr, rng=random.Random(26))
    assert coord.on_pet_fed("xiaomi", now=1.0) is False
    assert xiaohui.current_state == "sleep"

    # Different screen does not spectate
    xiaohui.set_state("stand")
    xiaohui._screen_id = "screen_1"
    xiaohui._screen_rect = QRect(1920, 0, 1920, 1080)
    assert coord.on_pet_fed("xiaomi", now=2.0) is False

    # Feeder near right edge, partner slightly right -> falls back to left side with room
    xiaohui._screen_id = "screen_0"
    xiaohui._screen_rect = QRect(0, 0, 1920, 1080)
    xiaomi.set_pos(1730.0)
    xiaohui.set_pos(1735.0)
    assert coord.on_pet_fed("xiaomi", now=3.0) is True
    assert coord.active_scene is not None
    assert coord.active_scene.approach_x is not None
    assert coord.active_scene.approach_x < xiaomi._pos_x


def test_duck_typed_minimal_window_fallbacks_and_delayed_grounded_frame(
    qapp: QApplication,
) -> None:
    """Verify fallback accessors when optional PetWindow helpers are absent."""
    _ = qapp

    class _BareWindow:
        def __init__(self, pet_id: str, x: float, state: str) -> None:
            self.pet_id = pet_id
            self.scale = 0.72
            self.current_state = state
            self._dragging = False
            self._x = float(x)
            self._y = 896.0
            self.overrides: list[tuple[str, float, float | None]] = []
            self.clears: list[tuple[bool, bool]] = []

        def isVisible(self) -> bool:
            return True

        def x(self) -> int:
            return round(self._x)

        def y(self) -> int:
            return round(self._y)

        def width(self) -> int:
            return 184

        def height(self) -> int:
            return 184

        def _current_screen_geometry(self) -> QRect:
            return QRect(0, 0, 1920, 1080)

        def set_social_walk_override(
            self, state_name: str, speed_px_per_sec: float, target_x: float | None = None
        ) -> None:
            self.current_state = state_name
            self.overrides.append((state_name, speed_px_per_sec, target_x))

        def clear_social_override(
            self, *, wait_grounded_frame: bool = False, resume_autonomous: bool = True
        ) -> None:
            self.clears.append((wait_grounded_frame, resume_autonomous))
            # Simulate 1-frame grounded wait: stay in walk_right until external frame finishes!
            if not wait_grounded_frame and self.current_state in ("walk_left", "walk_right"):
                self.current_state = "stand"

        def set_state(self, state_name: str, **_: object) -> None:
            self.current_state = state_name

    leader = _BareWindow("xiaomi", 620.0, "walk_right")
    follower = _BareWindow("xiaohui", 430.0, "stand")
    mgr = SimpleNamespace(
        windows={"xiaomi": leader, "xiaohui": follower},
        config=SimpleNamespace(low_disturbance_mode=False),
        get_window=lambda pid: {"xiaomi": leader, "xiaohui": follower}.get(pid),
        is_pet_visible=lambda pid: True,
    )
    coord = SocialCoordinator(mgr, rng=random.Random(27))
    for i in range(1, 5):
        coord.tick(0.25, now=i * 0.25)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "follow_walk"
    assert follower.overrides

    # Move follower right onto target_x so it pauses with wait_grounded_frame=True
    assert coord.active_scene.last_target_x is not None
    follower._x = coord.active_scene.last_target_x
    coord.tick(0.25, now=1.25)
    assert coord.active_scene is not None
    assert coord.active_scene.follower_paused is True
    assert follower.clears == [(True, False)]
    # Next tick while still waiting ~91ms for grounded frame must NOT spam clear_social_override
    coord.tick(0.05, now=1.30)
    assert len(follower.clears) == 1
    # Grounded frame arrives -> transitions to stand -> scene remains active (not aborted)
    follower.current_state = "stand"
    coord.on_pet_state_changed("xiaohui", "stand", now=1.34)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "follow_walk"


# ======================================================================
# Expanded 7-Scene Dual-Cat Social Interactions
# ======================================================================


def test_default_cooldown_is_120_to_240s_and_late_night_quiets_social(qapp: QApplication) -> None:
    _ = qapp
    assert DEFAULT_COOLDOWN_RANGE == (120.0, 240.0)
    leader = FakePetWindow("xiaomi", x=700.0, state="walk_right")
    follower = FakePetWindow("xiaohui", x=300.0, state="stand")
    mgr = FakePetManager({"xiaomi": leader, "xiaohui": follower})
    coord = SocialCoordinator(mgr, rng=random.Random(30), hour_provider=lambda: 14)

    now = _advance(coord, mgr, start_now=0.0, steps=4, dt=0.25)
    assert coord.active_scene is not None
    leader.set_state("stand")
    coord.on_pet_state_changed("xiaomi", "stand", now=now + 0.25)
    assert coord.active_scene is None
    assert coord.cooldown_until is not None
    cd = coord.cooldown_until - (now + 0.25)
    assert 120.0 <= cd <= 240.0

    # Late-night (23:00-06:00) uses extended 180-360s cooldown and blocks autonomous play_fight/play_chase
    night_a = FakePetWindow("xiaomi", x=400.0, state="stand", mood=95)
    night_b = FakePetWindow("xiaohui", x=560.0, state="stand", mood=95)
    night_mgr = FakePetManager({"xiaomi": night_a, "xiaohui": night_b})
    night_coord = SocialCoordinator(
        night_mgr,
        rng=random.Random(1),
        hour_provider=lambda: 23,
        nuzzle_probability=0.0,
        play_fight_probability=1.0,
        play_chase_probability=1.0,
    )
    night_coord.tick(0.25, now=10.0)
    assert night_coord.active_scene is None
    night_coord._start_cooldown(100.0)
    assert night_coord.cooldown_until is not None
    assert 180.0 <= (night_coord.cooldown_until - 100.0) <= 360.0


def test_feed_spectate_optional_lick_reaction_probabilistic(qapp: QApplication) -> None:
    _ = qapp
    # Deterministic lick enabled (p=1.0)
    feeder = FakePetWindow("xiaomi", x=800.0, state="feed")
    partner = FakePetWindow("xiaohui", x=560.0, state="stand")
    mgr = FakePetManager({"xiaomi": feeder, "xiaohui": partner})
    coord = SocialCoordinator(mgr, rng=random.Random(31), feed_lick_probability=1.0)

    assert coord.on_pet_fed("xiaomi", now=0.0) is True
    now = 0.0
    for _ in range(30):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "watching":
            break
    assert coord.active_scene is not None
    assert partner.current_state == "stand"

    # After 0.5s glance while feeder still eating -> partner licks ("feed") for ~1.5s
    now = _advance(coord, mgr, start_now=now, steps=3, dt=0.25)
    assert partner.current_state == "feed"

    # After 1.5s lick finishes -> returns to stand, then scene completes
    now = _advance(coord, mgr, start_now=now, steps=7, dt=0.25)
    assert partner.current_state == "stand"
    now = _advance(coord, mgr, start_now=now, steps=10, dt=0.25)
    assert coord.active_scene is None

    # Deterministic lick disabled (p=0.0) -> partner never enters "feed"
    feeder2 = FakePetWindow("xiaomi", x=800.0, state="feed")
    partner2 = FakePetWindow("xiaohui", x=560.0, state="stand")
    mgr2 = FakePetManager({"xiaomi": feeder2, "xiaohui": partner2})
    coord2 = SocialCoordinator(mgr2, rng=random.Random(31), feed_lick_probability=0.0)
    assert coord2.on_pet_fed("xiaomi", now=0.0) is True
    _advance(coord2, mgr2, start_now=0.0, steps=40, dt=0.25)
    assert "feed" not in partner2.state_history


def test_nuzzle_proximity_purr_hearts_completion_and_interrupts(qapp: QApplication) -> None:
    _ = qapp
    # Far apart (> 260px) -> does not trigger nuzzle
    a = FakePetWindow("xiaomi", x=400.0, state="stand")
    b = FakePetWindow("xiaohui", x=800.0, state="stand")
    mgr = FakePetManager({"xiaomi": a, "xiaohui": b})
    coord = SocialCoordinator(mgr, rng=random.Random(40))
    coord.tick(0.25, now=1.0)
    assert coord.active_scene is None

    # Within 260px -> triggers nuzzle!
    b.set_pos(610.0)  # center delta = 210px <= 260px
    ended: list[tuple[str, str]] = []
    coord.scene_ended.connect(lambda k, r: ended.append((k, r)))
    coord.tick(0.25, now=2.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "nuzzle"

    # Advance until both enter nuzzling ("patpat") + spawn hearts
    now = 2.0
    for _ in range(25):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "nuzzling":
            break
    assert coord.active_scene is not None
    assert coord.active_scene.phase == "nuzzling"
    assert a.current_state == "patpat"
    assert b.current_state == "patpat"
    assert a.hearts_spawned == 2
    assert b.hearts_spawned == 2

    # Completes after 3.0s -> both return to stand and enter cooldown
    now = _advance(coord, mgr, start_now=now, steps=int(NUZZLE_DURATION_SEC / 0.25) + 1, dt=0.25)
    assert coord.active_scene is None
    assert a.current_state == "stand"
    assert b.current_state == "stand"
    assert a.autonomous_paused is False
    assert b.autonomous_paused is False
    assert ended == [("nuzzle", "completed")]
    assert coord.cooldown_until is not None

    # DND immediately cancels an active nuzzle
    coord._cooldown_until = None
    coord.tick(0.25, now=now + 1.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "nuzzle"
    mgr.config.low_disturbance_mode = True
    coord.on_low_disturbance_changed(True, now=now + 1.25)
    assert coord.active_scene is None


def test_group_nap_matches_sleep_or_sploot_and_cancels_on_wake_or_drag(qapp: QApplication) -> None:
    _ = qapp
    # Probability 0.0 never triggers
    sleeper0 = FakePetWindow("xiaomi", x=800.0, state="sleep")
    partner0 = FakePetWindow("xiaohui", x=400.0, state="stand")
    mgr0 = FakePetManager({"xiaomi": sleeper0, "xiaohui": partner0})
    coord0 = SocialCoordinator(mgr0, rng=random.Random(50), group_nap_probability=0.0)
    coord0.on_pet_state_changed("xiaomi", "sleep", now=1.0)
    _advance(coord0, mgr0, start_now=1.0, steps=6, dt=0.25)
    assert coord0.active_scene is None

    # Trigger via on_pet_state_changed("easter_sploot") with p=1.0 -> partner approaches & sploots!
    sleeper = FakePetWindow("xiaomi", x=800.0, state="easter_sploot")
    partner = FakePetWindow("xiaohui", x=480.0, state="stand")
    mgr = FakePetManager({"xiaomi": sleeper, "xiaohui": partner})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(51),
        group_nap_probability=1.0,
        group_nap_duration_range=(20.0, 20.0),
    )
    coord.on_pet_state_changed("xiaomi", "easter_sploot", now=10.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "group_nap"
    assert coord.active_scene.phase == "approaching"

    now = 10.0
    for _ in range(40):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "napping":
            break
    assert coord.active_scene is not None
    assert coord.active_scene.phase == "napping"
    assert partner.current_state == "easter_sploot"

    # Waking primary cancels group_nap cleanly
    sleeper.set_state("stand")
    coord.on_pet_state_changed("xiaomi", "stand", now=now + 0.5)
    assert coord.active_scene is None
    assert partner.autonomous_paused is False

    # Trigger via scan tick for "sleep", then drag partner -> immediate cancel
    coord._cooldown_until = None
    sleeper.set_state("sleep")
    partner.set_state("stand")
    partner.set_pos(480.0)
    coord.tick(0.25, now=now + 2.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "group_nap"
    assert coord.active_scene.nap_state == "sleep"
    partner.is_dragging = True
    coord.on_pet_drag_started("xiaohui", now=now + 2.5)
    assert coord.active_scene is None
    assert partner.active_override is None


def test_jealousy_pat_threshold_window_sulk_and_cheer_up(qapp: QApplication) -> None:
    _ = qapp
    patted = FakePetWindow("xiaomi", x=800.0, state="patpat")
    neglected = FakePetWindow("xiaohui", x=300.0, state="stand")
    mgr = FakePetManager({"xiaomi": patted, "xiaohui": neglected})
    coord = SocialCoordinator(mgr, rng=random.Random(60))

    # 2 pats inside window -> not enough
    assert coord.on_pet_patted("xiaomi", now=10.0) is False
    assert coord.on_pet_patted("xiaomi", now=12.0) is False
    assert coord.active_scene is None

    # Old pats outside 8.0s window expire -> 3rd pat at t=21.0 only has 1 recent pat
    assert coord.on_pet_patted("xiaomi", now=21.0) is False
    assert coord.active_scene is None

    # 2 more pats within 8.0s -> hits threshold 3 -> neglected cat sulks for 2.5s!
    assert coord.on_pet_patted("xiaomi", now=23.0) is False
    assert coord.on_pet_patted("xiaomi", now=25.0) is True
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "jealousy"
    assert coord.active_scene.primary_id == "xiaomi"
    assert coord.active_scene.partner_id == "xiaohui"
    assert neglected.current_state == "sulk"

    # Patting primary again does NOT cancel jealousy
    coord.on_user_interaction("xiaomi", "pat", now=25.5)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "jealousy"

    # Patting the sulking cat immediately cheers it up & hands control to pat()!
    ended: list[tuple[str, str]] = []
    coord.scene_ended.connect(lambda k, r: ended.append((k, r)))
    neglected.set_state("patpat")
    coord.on_pet_patted("xiaohui", now=26.0)
    assert coord.active_scene is None
    assert ended == [("jealousy", "cheered_up")]
    assert neglected.current_state == "patpat"

    # Natural completion after 2.5s returns neglected cat to stand
    coord._cooldown_until = None
    neglected.set_state("stand")
    assert coord.on_pet_patted("xiaomi", now=40.0) is False
    assert coord.on_pet_patted("xiaomi", now=41.0) is False
    assert coord.on_pet_patted("xiaomi", now=42.0) is True
    assert neglected.current_state == "sulk"
    _advance(coord, mgr, start_now=42.0, steps=int(JEALOUSY_SULK_DURATION_SEC / 0.25) + 1, dt=0.25)
    assert coord.active_scene is None
    assert neglected.current_state == "stand"
    assert neglected.autonomous_paused is False


def test_play_chase_high_mood_sprint_flop_and_guards(qapp: QApplication) -> None:
    _ = qapp
    # Low mood (< 80) does NOT trigger play_chase
    a_low = FakePetWindow("xiaomi", x=200.0, state="stand", mood=70)
    b_low = FakePetWindow("xiaohui", x=520.0, state="stand", mood=95)
    mgr_low = FakePetManager({"xiaomi": a_low, "xiaohui": b_low})
    coord_low = SocialCoordinator(mgr_low, rng=random.Random(70), play_chase_probability=1.0)
    coord_low.tick(0.25, now=1.0)
    assert coord_low.active_scene is None

    # Narrow screen (< 420px) does NOT trigger play_chase
    narrow = QRect(0, 0, 380, 720)
    a_nar = FakePetWindow("xiaomi", x=10.0, state="stand", mood=90, screen_rect=narrow)
    b_nar = FakePetWindow("xiaohui", x=195.0, state="stand", mood=90, screen_rect=narrow)
    mgr_nar = FakePetManager({"xiaomi": a_nar, "xiaohui": b_nar})
    coord_nar = SocialCoordinator(
        mgr_nar,
        rng=random.Random(70),
        play_chase_probability=1.0,
        nuzzle_probability=0.0,
    )
    coord_nar.tick(0.25, now=1.0)
    assert coord_nar.active_scene is None

    # High mood (>= 80) on wide screen -> sprints at ~1.45x speed, then BOTH flop down!
    a = FakePetWindow("xiaomi", x=220.0, state="stand", mood=88)
    b = FakePetWindow("xiaohui", x=560.0, state="stand", mood=92)
    mgr = FakePetManager({"xiaomi": a, "xiaohui": b})
    coord = SocialCoordinator(
        mgr,
        rng=random.Random(71),
        play_chase_probability=1.0,
        play_chase_duration_range=(4.0, 4.0),
        play_chase_spar_probability=0.0,
    )
    coord.tick(0.25, now=1.0)
    scene = coord.active_scene
    assert scene is not None
    assert scene.kind == "play_chase"
    assert scene.direction == "walk_right"
    assert a.active_override is not None and b.active_override is not None
    assert b.active_override.speed_px_per_sec >= FakePetWindow.WALK_SPEED_PX * 1.4

    start_a, start_b = a._pos_x, b._pos_x
    _advance(coord, mgr, start_now=1.0, steps=17, dt=0.25)
    assert coord.active_scene is None
    assert a._pos_x > start_a + 120.0
    assert b._pos_x > start_b + 120.0
    assert a.current_state in ("easter_sploot", "easter_belly")
    assert b.current_state in ("easter_sploot", "easter_belly")
    assert a.active_override is None and b.active_override is None
    assert a.autonomous_paused is False and b.autonomous_paused is False

    # Scaling one cat to 0% mid-chase immediately aborts both
    coord._cooldown_until = None
    a.set_pos(220.0)
    b.set_pos(560.0)
    a.set_state("stand")
    b.set_state("stand")
    coord.tick(0.25, now=100.0)
    assert coord.active_scene is not None and coord.active_scene.kind == "play_chase"
    a.scale = 0.0
    a.scale_pct = 0
    coord.on_pet_hidden("xiaomi", now=100.5)
    assert coord.active_scene is None
    assert b.active_override is None


def test_peek_play_approaches_peeks_pauses_recalls_and_respects_dnd_and_corner(
    qapp: QApplication,
) -> None:
    _ = qapp
    # Corner-hidden cat does NOT trigger peek_play
    corner_cat = FakePetWindow("xiaomi", x=0.0, state="sleep")
    corner_cat.is_edge_hidden = False
    corner_cat.is_corner_hidden = True
    corner_cat.hide_anchor = "bottom_left_corner"
    partner = FakePetWindow("xiaohui", x=700.0, state="stand")
    mgr_c = FakePetManager({"xiaomi": corner_cat, "xiaohui": partner})
    coord_c = SocialCoordinator(mgr_c, rng=random.Random(80))
    coord_c.tick(0.25, now=1.0)
    assert coord_c.active_scene is None

    # DND blocks peek_play even for edge-hidden cat
    hidden = FakePetWindow("xiaomi", x=-60.0, state="edge_peek_right")
    hidden.is_edge_hidden = True
    hidden.hide_anchor = "left_edge"
    mgr_dnd = FakePetManager({"xiaomi": hidden, "xiaohui": partner}, low_disturbance_mode=True)
    coord_dnd = SocialCoordinator(mgr_dnd, rng=random.Random(80))
    coord_dnd.tick(0.25, now=1.0)
    assert coord_dnd.active_scene is None

    # Normal mode: partner approaches left edge, triggers peek_from_edge(), pauses ~1.8s, recalls!
    mgr = FakePetManager({"xiaomi": hidden, "xiaohui": partner}, low_disturbance_mode=False)
    coord = SocialCoordinator(mgr, rng=random.Random(81))
    ended: list[tuple[str, str]] = []
    coord.scene_ended.connect(lambda k, r: ended.append((k, r)))

    coord.tick(0.25, now=1.0)
    assert coord.active_scene is not None
    assert coord.active_scene.kind == "peek_play"
    assert coord.active_scene.phase == "approaching"
    assert partner.active_override is not None
    assert partner.active_override.state_name == "walk_left"

    now = 1.0
    for _ in range(60):
        now = _advance(coord, mgr, start_now=now, steps=1, dt=0.25)
        if coord.active_scene is not None and coord.active_scene.phase == "peeking":
            break
    assert coord.active_scene is not None
    assert coord.active_scene.phase == "peeking"
    assert partner.current_state == "stand"
    assert hidden.peek_calls == 1
    assert hidden.is_peeking is True
    assert hidden.recall_calls == 0

    # After 1.8s pause -> recalls hidden cat onto desktop and completes cleanly
    now = _advance(coord, mgr, start_now=now, steps=int(PEEK_PLAY_PAUSE_SEC / 0.25) + 2, dt=0.25)
    assert coord.active_scene is None
    assert hidden.recall_calls == 1
    assert hidden.is_edge_hidden is False
    assert partner.autonomous_paused is False
    assert ended == [("peek_play", "completed")]


