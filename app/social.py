"""Multi-cat social coordinator: 5 choreography scenes, mutual gaze, and soft anti-overlap."""

from __future__ import annotations

import math
import random
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

if TYPE_CHECKING:
    from app.config import UserConfig
    from app.pet_manager import PetManager
    from app.pet_window import PetWindow

NUZZLE_MIN_DIST_PX = 110.0
NUZZLE_MAX_DIST_PX = 185.0
NUZZLE_DURATION_SEC = 3.0

MEAL_CROWD_TARGET_GAP_PX = 125.0
MEAL_CROWD_DURATION_SEC = 3.5

GROUP_NAP_TARGET_GAP_PX = 115.0
GROUP_NAP_DURATION_SEC = 6.0

FOLLOW_WALK_MIN_GAP_PX = 135.0
FOLLOW_WALK_MAX_GAP_PX = 160.0
FOLLOW_WALK_DURATION_RANGE: tuple[float, float] = (6.0, 12.0)
FOLLOW_WALK_MAX_TRIGGER_DIST_PX = 480.0
FOLLOW_WALK_ADJUST_SPEED_PX_PER_SEC = 240.0

JEALOUSY_WINDOW_SEC = 8.0
JEALOUSY_PAT_THRESHOLD = 3
JEALOUSY_SULK_SEC = 2.5
JEALOUSY_MAX_DIST_PX = 800.0

SOFT_OVERLAP_THRESHOLD_PX = 95.0
SOFT_OVERLAP_TARGET_GAP_PX = 114.0
SAME_GROUND_BAND_Y_PX = 80.0

IDLE_SOCIAL_STATES: frozenset[str] = frozenset(
    {"stand", "easter_sploot", "easter_belly", "easter_pillow"}
)
STATIONARY_OVERLAP_STATES: frozenset[str] = frozenset(
    {"stand", "sleep", "easter_sploot", "easter_belly", "easter_pillow"}
)
WALK_STATES: frozenset[str] = frozenset({"walk_left", "walk_right"})
ENCOUNTER_STATES = IDLE_SOCIAL_STATES | WALK_STATES
INTERRUPTING_STATES: frozenset[str] = frozenset(
    {
        "drag",
        "fall",
        "edge_hide_left",
        "edge_hide_right",
        "edge_peek_left",
        "edge_peek_right",
    }
)


@dataclass
class SocialScene:
    """Metadata describing the currently active multi-cat social scene."""

    kind: str
    participants: tuple[str, ...]
    started_at: float
    ends_at: float
    primary_id: str = ""
    partner_id: str = ""
    direction: str = ""
    follow_gap_px: float = 148.0
    variant: str = ""
    approach_x: float | None = None
    settling: bool = False


class SocialCoordinator(QObject):
    """Coordinates independent transparent PetWindows for natural multi-cat interactions."""

    scene_started = pyqtSignal(str, tuple)
    scene_ended = pyqtSignal(str, str)

    def __init__(
        self,
        pet_manager: PetManager,
        *,
        config: UserConfig | None = None,
        rng: random.Random | None = None,
        scan_interval_ms: int = 250,
        cooldown_range: tuple[float, float] = (45.0, 90.0),
        group_nap_probability: float = 0.45,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_manager = pet_manager
        self._config = config if config is not None else pet_manager.config
        self._rng = rng if rng is not None else random.Random()
        self._scan_interval_ms = max(50, int(scan_interval_ms))
        low, high = cooldown_range
        low_f = max(0.0, float(low))
        high_f = max(low_f, float(high))
        self._cooldown_range: tuple[float, float] = (low_f, high_f)
        self._group_nap_probability = max(0.0, min(1.0, float(group_nap_probability)))

        self._active_scene: SocialScene | None = None
        self._cooldown_until: float | None = None
        self._pat_history: dict[str, deque[float]] = {}
        self._running = False

        self._timer = QTimer(self)
        self._timer.setInterval(self._scan_interval_ms)
        self._timer.timeout.connect(self._on_scan_tick)

    @property
    def enabled(self) -> bool:
        return bool(self._config.social_interactions_enabled)

    def set_enabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        self._config.social_interactions_enabled = flag
        if not flag:
            self._pat_history.clear()
            self.abort_active_scene(reason="disabled")
            self._clear_all_overrides()
            self._timer.stop()
        elif self._running and not self._timer.isActive():
            self._timer.start(self._scan_interval_ms)

    @property
    def active_scene(self) -> SocialScene | None:
        return self._active_scene

    def _resolve_now(self, now: float | None) -> float:
        return float(now) if now is not None else time.monotonic()

    def is_in_cooldown(self, now: float | None = None) -> bool:
        if self._cooldown_until is None:
            return False
        return self._resolve_now(now) < self._cooldown_until

    def start(self) -> None:
        self._running = True
        if self.enabled and not self._timer.isActive():
            self._timer.start(self._scan_interval_ms)

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self.abort_active_scene(reason="stopped")
        self._clear_all_overrides()

    def _clear_all_overrides(self) -> None:
        for win in self.pet_manager.windows.values():
            win.cancel_social_override()

    def _on_scan_tick(self) -> None:
        self.tick(self._scan_interval_ms / 1000.0)

    def _is_window_eligible(self, pet_id: str, win: PetWindow) -> bool:
        if not win.isVisible():
            return False
        if not self.pet_manager.is_pet_visible(pet_id):
            return False
        if win.is_edge_hidden or win.is_dragging:
            return False
        if win.current_state in ("drag", "fall"):
            return False
        return True

    def _eligible_windows(self) -> list[tuple[str, PetWindow]]:
        result: list[tuple[str, PetWindow]] = []
        for pid, win in self.pet_manager.windows.items():
            if self._is_window_eligible(pid, win):
                result.append((pid, win))
        return result

    @staticmethod
    def _is_idle_for_social(win: PetWindow) -> bool:
        return win.current_state in IDLE_SOCIAL_STATES and not win.is_transitioning and not win.is_waiting_loop_close

    @staticmethod
    def _is_stationary_non_interactive(win: PetWindow) -> bool:
        return win.current_state in STATIONARY_OVERLAP_STATES and not win.is_transitioning

    @staticmethod
    def _same_ground_band(a: PetWindow, b: PetWindow) -> bool:
        bottom_a = a.y() + a.height()
        bottom_b = b.y() + b.height()
        return abs(bottom_a - bottom_b) <= SAME_GROUND_BAND_Y_PX

    @staticmethod
    def _horizontal_center_dist(a: PetWindow, b: PetWindow) -> float:
        return abs(a.center_global_pos().x() - b.center_global_pos().x())

    def _find_nearest_idle_partner(
        self,
        source_id: str,
        source_win: PetWindow,
        *,
        max_dist: float | None = None,
    ) -> tuple[str, PetWindow] | None:
        best: tuple[float, str, PetWindow] | None = None
        for pid, win in self._eligible_windows():
            if pid == source_id:
                continue
            if not self._is_idle_for_social(win):
                continue
            if not self._same_ground_band(source_win, win):
                continue
            dist = self._horizontal_center_dist(source_win, win)
            if max_dist is not None and dist > max_dist:
                continue
            if best is None or dist < best[0]:
                best = (dist, pid, win)
        return (best[1], best[2]) if best is not None else None

    @staticmethod
    def _compute_side_target_x(
        mover: PetWindow,
        anchor: PetWindow,
        desired_center_gap: float,
    ) -> float:
        avail = mover._current_screen_geometry()
        min_x = float(avail.left())
        max_x = float(max(avail.left(), avail.right() + 1 - mover.width()))

        anchor_cx = anchor.center_global_pos().x()
        mover_cx = mover.center_global_pos().x()
        half_w = mover.width() * 0.5

        left_x = max(min_x, min(max_x, anchor_cx - desired_center_gap - half_w))
        right_x = max(min_x, min(max_x, anchor_cx + desired_center_gap - half_w))

        left_gap = abs((left_x + half_w) - anchor_cx)
        right_gap = abs((right_x + half_w) - anchor_cx)

        prefer_left = mover_cx <= anchor_cx
        if prefer_left:
            if left_gap < SOFT_OVERLAP_THRESHOLD_PX and right_gap > left_gap + 10.0:
                return right_x
            return left_x
        if right_gap < SOFT_OVERLAP_THRESHOLD_PX and left_gap > right_gap + 10.0:
            return left_x
        return right_x

    def _arrange_z_order(self, front_id: str, back_id: str) -> None:
        back_win = self.pet_manager.get_window(back_id)
        front_win = self.pet_manager.get_window(front_id)
        if back_win is not None:
            back_win.raise_()
        if front_win is not None:
            front_win.raise_()

    def _start_cooldown(self, now: float) -> None:
        low, high = self._cooldown_range
        self._cooldown_until = now + self._rng.uniform(low, high)

    def _end_scene(self, *, now: float, reason: str, enter_cooldown: bool,
                   acting_id: str | None = None) -> None:
        if self._active_scene is None:
            return
        scene = self._active_scene
        self._active_scene = None
        if enter_cooldown:
            self._start_cooldown(now)
        for pid in scene.participants:
            win = self.pet_manager.get_window(pid)
            if win is not None:
                win.cancel_social_override()
                if pid == acting_id or win.is_dragging:
                    continue
                stopping_walk = pid == scene.partner_id and (
                    scene.kind == "follow_walk" or scene.approach_x is not None
                )
                target = win.pending_target_state or win.current_state
                interrupted_pose = reason != "completed" and (
                    (scene.kind == "nuzzle" and (scene.settling or target == "patpat"))
                    or (pid == scene.partner_id and scene.kind == "group_nap" and scene.settling)
                    or (pid == scene.partner_id and scene.kind == "jealousy" and target == "sulk")
                )
                if interrupted_pose or (stopping_walk and target in WALK_STATES):
                    win.set_state("stand")
        self.scene_ended.emit(scene.kind, reason)

    def abort_active_scene(self, reason: str = "", now: float | None = None) -> None:
        """Immediately abort the current social scene and clear all participants' overrides."""
        if self._active_scene is None:
            return
        t = self._resolve_now(now)
        enter_cd = reason not in ("disabled", "stopped")
        self._end_scene(now=t, reason=reason or "aborted", enter_cooldown=enter_cd)

    # ------------------------------------------------------------------
    # Event Hooks
    # ------------------------------------------------------------------

    def on_pet_drag_started(self, pet_id: str, now: float | None = None) -> None:
        """Abort any active social scene immediately if a participating cat is dragged."""
        t = self._resolve_now(now)
        self._pat_history.pop(pet_id, None)
        if self._active_scene is not None and pet_id in self._active_scene.participants:
            self._end_scene(now=t, reason="drag_interrupted", enter_cooldown=True, acting_id=pet_id)
        win = self.pet_manager.get_window(pet_id)
        if win is not None:
            win.cancel_social_override()

    def on_pet_visibility_changed(
        self,
        pet_id: str,
        visible: bool,
        now: float | None = None,
    ) -> None:
        """Abort active scene if a participating cat is hidden."""
        if visible:
            return
        t = self._resolve_now(now)
        if self._active_scene is not None and pet_id in self._active_scene.participants:
            self._end_scene(now=t, reason="participant_hidden", enter_cooldown=True)

    def on_pet_patted(self, pet_id: str, now: float | None = None) -> bool:
        """Track pats for the jealousy scene, or cheer up a currently jealous cat."""
        t = self._resolve_now(now)

        # If the jealous cat itself is patted, immediately cheer it up!
        if (
            self._active_scene is not None
            and self._active_scene.kind == "jealousy"
            and pet_id == self._active_scene.partner_id
        ):
            self._pat_history.clear()
            self._end_scene(now=t, reason="cheered_up", enter_cooldown=True)
            win = self.pet_manager.get_window(pet_id)
            if win is not None:
                win.set_look_target(None)
                if win.current_state != "patpat":
                    win.set_state("patpat", interrupt=True)
                if "heart" not in win.active_particle_kinds:
                    win.spawn_symbol_particle("heart", count=3)
            return True

        if not self.enabled:
            return False

        self._interrupt_social_action(pet_id, t)
        for other_id in tuple(self._pat_history):
            if other_id != pet_id:
                del self._pat_history[other_id]
        hist = self._pat_history.setdefault(pet_id, deque())
        if hist and t < hist[-1]:
            hist.clear()
        cutoff = t - JEALOUSY_WINDOW_SEC
        while hist and hist[0] < cutoff:
            hist.popleft()
        hist.append(t)

        if len(hist) < JEALOUSY_PAT_THRESHOLD:
            return False
        if self._active_scene is not None or self.is_in_cooldown(t):
            return False

        patted_win = self.pet_manager.get_window(pet_id)
        if patted_win is None or not self._is_window_eligible(pet_id, patted_win):
            return False

        partner = self._find_nearest_idle_partner(
            pet_id, patted_win, max_dist=JEALOUSY_MAX_DIST_PX
        )
        if partner is None:
            return False

        jealous_id, jealous_win = partner
        hist.clear()

        scene = SocialScene(
            kind="jealousy",
            participants=(pet_id, jealous_id),
            started_at=t,
            ends_at=t + JEALOUSY_SULK_SEC,
            primary_id=pet_id,
            partner_id=jealous_id,
        )
        self._active_scene = scene

        jealous_win.set_state("sulk", auto_return_sec=JEALOUSY_SULK_SEC, interrupt=True)
        jealous_win.set_look_target(patted_win.center_global_pos())
        jealous_win.spawn_symbol_particle("anger", count=2)
        self._arrange_z_order(jealous_id, pet_id)
        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _interrupt_social_action(self, pet_id: str, now: float) -> None:
        scene = self._active_scene
        if scene is None or pet_id not in scene.participants:
            return
        if scene.kind == "group_nap" or (scene.kind == "nuzzle" and scene.settling) or (
            pet_id == scene.partner_id and scene.kind in {"meal_crowd", "follow_walk"}
        ):
            self._end_scene(now=now, reason="user_interaction", enter_cooldown=True, acting_id=pet_id)

    def on_pet_fed(
        self,
        pet_id: str,
        snack_type: str = "fish",
        now: float | None = None,
    ) -> bool:
        """Trigger `meal_crowd` when one cat is fed and an idle companion is visible."""
        _ = snack_type
        t = self._resolve_now(now)
        self._pat_history.pop(pet_id, None)
        self._interrupt_social_action(pet_id, t)
        if not self.enabled or self._active_scene is not None or self.is_in_cooldown(t):
            return False

        feeder = self.pet_manager.get_window(pet_id)
        if feeder is None or not self._is_window_eligible(pet_id, feeder):
            return False

        partner = self._find_nearest_idle_partner(pet_id, feeder)
        if partner is None:
            return False

        partner_id, partner_win = partner
        variant = "watch" if self._rng.random() < 0.5 else "share"
        scene = SocialScene(
            kind="meal_crowd",
            participants=(pet_id, partner_id),
            started_at=t,
            ends_at=t + MEAL_CROWD_DURATION_SEC,
            primary_id=pet_id,
            partner_id=partner_id,
            variant=variant,
        )
        self._active_scene = scene

        target_x = self._compute_side_target_x(partner_win, feeder, MEAL_CROWD_TARGET_GAP_PX)
        self._start_approach(scene, partner_win, target_x, t)
        partner_win.set_look_target(feeder.center_global_pos())
        self._arrange_z_order(pet_id, partner_id)
        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def on_pet_state_changed(
        self,
        pet_id: str,
        state_name: str,
        now: float | None = None,
    ) -> bool:
        """React to cat state changes: interrupt checks, `group_nap`, or `follow_walk`."""
        t = self._resolve_now(now)

        if self._active_scene is not None and pet_id in self._active_scene.participants:
            if state_name in INTERRUPTING_STATES:
                self._end_scene(now=t, reason=f"state_{state_name}", enter_cooldown=True, acting_id=pet_id)
                return False
            if (pet_id == self._active_scene.partner_id and state_name in WALK_STATES
                    and self._active_scene.approach_x is not None):
                partner = self.pet_manager.get_window(pet_id)
                if partner is not None:
                    partner.start_social_slide(self._active_scene.approach_x)
            if (
                self._active_scene.kind == "follow_walk"
                and pet_id == self._active_scene.primary_id
                and state_name not in WALK_STATES
            ):
                self._end_scene(now=t, reason="leader_stopped", enter_cooldown=True)
                return False

        if not self.enabled or self._active_scene is not None or self.is_in_cooldown(t):
            return False

        if state_name == "sleep":
            return self._try_start_group_nap(pet_id, t)
        if state_name in WALK_STATES:
            return self._try_start_nuzzle(t) or self._try_start_follow_walk(pet_id, state_name, t)
        return False

    # ------------------------------------------------------------------
    # Scene Starters & Tick Loop
    # ------------------------------------------------------------------

    def _try_start_nuzzle(self, now: float) -> bool:
        eligible = self._eligible_windows()
        if len(eligible) < 2:
            return False

        for i in range(len(eligible)):
            id_a, win_a = eligible[i]
            if win_a.current_state not in ENCOUNTER_STATES or win_a.is_transitioning or win_a.is_waiting_loop_close:
                continue
            for j in range(i + 1, len(eligible)):
                id_b, win_b = eligible[j]
                if win_b.current_state not in ENCOUNTER_STATES or win_b.is_transitioning or win_b.is_waiting_loop_close:
                    continue
                if not self._same_ground_band(win_a, win_b):
                    continue
                dist = self._horizontal_center_dist(win_a, win_b)
                if NUZZLE_MIN_DIST_PX <= dist <= NUZZLE_MAX_DIST_PX:
                    self._start_nuzzle(id_a, win_a, id_b, win_b, now)
                    return True
        return False

    def _start_nuzzle(
        self,
        id_a: str,
        win_a: PetWindow,
        id_b: str,
        win_b: PetWindow,
        now: float,
    ) -> None:
        scene = SocialScene(
            kind="nuzzle",
            participants=(id_a, id_b),
            started_at=now,
            ends_at=math.inf,
            settling=True,
            primary_id=id_a,
            partner_id=id_b,
        )
        self._active_scene = scene

        win_a.set_look_target(win_b.center_global_pos())
        win_b.set_look_target(win_a.center_global_pos())

        win_a.face_social_partner(win_b.center_global_pos().x())
        win_b.face_social_partner(win_a.center_global_pos().x())
        self._finish_nuzzle_turn(scene, win_a, win_b, now)

        self._arrange_z_order(id_a, id_b)
        self.scene_started.emit(scene.kind, scene.participants)

    @staticmethod
    def _finish_nuzzle_turn(scene: SocialScene, a: PetWindow, b: PetWindow, now: float) -> None:
        if scene.settling and not a.is_transitioning and not b.is_transitioning:
            scene.settling = False
            scene.ends_at = now + NUZZLE_DURATION_SEC
            for win in (a, b):
                win.set_state("patpat", auto_return_sec=NUZZLE_DURATION_SEC)
                win.spawn_symbol_particle("heart", count=2)

    def _try_start_group_nap(self, sleeper_id: str, now: float) -> bool:
        sleeper = self.pet_manager.get_window(sleeper_id)
        if sleeper is None or not self._is_window_eligible(sleeper_id, sleeper):
            return False

        partner = self._find_nearest_idle_partner(sleeper_id, sleeper)
        if partner is None:
            return False

        if self._rng.random() >= self._group_nap_probability:
            return False

        partner_id, partner_win = partner
        scene = SocialScene(
            kind="group_nap",
            participants=(sleeper_id, partner_id),
            started_at=now,
            ends_at=now + GROUP_NAP_DURATION_SEC,
            primary_id=sleeper_id,
            partner_id=partner_id,
        )
        self._active_scene = scene

        target_x = self._compute_side_target_x(partner_win, sleeper, GROUP_NAP_TARGET_GAP_PX)
        self._start_approach(scene, partner_win, target_x, now)
        sleeper.spawn_symbol_particle("zzz", count=2)
        self._arrange_z_order(sleeper_id, partner_id)
        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _start_approach(self, scene: SocialScene, partner: PetWindow, target_x: float, now: float) -> None:
        scene.approach_x = target_x
        # Start the interaction's dwell time only once the partner arrives.
        scene.ends_at = math.inf
        if abs(partner.x() - target_x) > 12:
            direction = "walk_right" if partner.x() < target_x else "walk_left"
            partner.set_state(direction, autonomous_duration_sec=60)
        self._advance_approach(scene, partner, now)

    def _advance_approach(self, scene: SocialScene, partner: PetWindow, now: float) -> None:
        if partner.is_transitioning:
            return
        if scene.approach_x is not None:
            if abs(partner.x() - scene.approach_x) > 1:
                partner.start_social_slide(scene.approach_x)
                return
            partner.cancel_social_override()
            scene.approach_x = None
            if scene.kind == "group_nap":
                if partner.manifest.has_state("easter_sploot"):
                    partner.set_state("easter_sploot")
                scene.settling = True
            elif scene.variant == "watch":
                partner.set_state("stand")
                scene.settling = True
            else:
                partner.set_state("feed", auto_return_sec=3)
                partner.spawn_symbol_particle("note", count=2)
                scene.ends_at = now + MEAL_CROWD_DURATION_SEC
        if scene.settling and not partner.is_transitioning and scene.kind == "meal_crowd":
            scene.settling = False
            partner.spawn_symbol_particle("question")
            scene.ends_at = now + MEAL_CROWD_DURATION_SEC
        if scene.settling and not partner.is_transitioning and scene.kind == "group_nap":
            if partner.current_state != "sleep":
                partner.set_state("sleep")
            if partner.is_transitioning:
                return
            scene.settling = False
            partner.spawn_symbol_particle("zzz", count=2)
            scene.ends_at = now + GROUP_NAP_DURATION_SEC

    def _try_start_follow_walk(self, leader_id: str, direction: str, now: float) -> bool:
        if direction not in WALK_STATES:
            return False
        leader = self.pet_manager.get_window(leader_id)
        if leader is None or not self._is_window_eligible(leader_id, leader):
            return False

        partner = self._find_nearest_idle_partner(
            leader_id, leader, max_dist=FOLLOW_WALK_MAX_TRIGGER_DIST_PX
        )
        if partner is None:
            return False

        follower_id, follower_win = partner
        duration = self._rng.uniform(*FOLLOW_WALK_DURATION_RANGE)
        follow_gap = self._rng.uniform(FOLLOW_WALK_MIN_GAP_PX, FOLLOW_WALK_MAX_GAP_PX)

        scene = SocialScene(
            kind="follow_walk",
            participants=(leader_id, follower_id),
            started_at=now,
            ends_at=now + duration,
            primary_id=leader_id,
            partner_id=follower_id,
            direction=direction,
            follow_gap_px=follow_gap,
        )
        self._active_scene = scene

        follower_win.set_state(
            direction,
            autonomous_duration_sec=duration + 1.0,
            interrupt=True,
        )
        scene.settling = follower_win.is_transitioning
        follower_win.set_look_target(leader.center_global_pos())
        self._arrange_z_order(leader_id, follower_id)
        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _try_scan_follow_walk(self, now: float) -> bool:
        for pid, win in self._eligible_windows():
            if win.current_state in WALK_STATES and not win.is_transitioning and not win.is_waiting_loop_close:
                if self._try_start_follow_walk(pid, win.current_state, now):
                    return True
        return False

    def _update_active_scene(self, dt: float, now: float) -> None:
        scene = self._active_scene
        if scene is None:
            return

        primary = self.pet_manager.get_window(scene.primary_id)
        partner = self.pet_manager.get_window(scene.partner_id)
        if primary is None or partner is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True)
            return

        if scene.kind in {"group_nap", "meal_crowd"} and (scene.approach_x is not None or scene.settling):
            self._advance_approach(scene, partner, now)
        if scene.kind == "nuzzle":
            self._finish_nuzzle_turn(scene, primary, partner, now)
            primary.set_look_target(partner.center_global_pos())
            partner.set_look_target(primary.center_global_pos())
        elif scene.kind in ("meal_crowd", "jealousy"):
            partner.set_look_target(primary.center_global_pos())
        elif scene.kind == "follow_walk":
            if primary.current_state in WALK_STATES:
                scene.direction = primary.current_state
                if partner.current_state != scene.direction and not partner.is_transitioning:
                    remaining = max(1.0, scene.ends_at - now + 0.5)
                    partner.set_state(
                        scene.direction,
                        autonomous_duration_sec=remaining,
                        interrupt=True,
                    )
            elif not primary.is_transitioning:
                self._end_scene(now=now, reason="leader_stopped", enter_cooldown=True)
                return

            if partner.is_transitioning:
                return
            if scene.settling:
                scene.ends_at += now - scene.started_at
                scene.settling = False
            partner.set_look_target(primary.center_global_pos())

            # Maintain 135-160px trailing gap behind the walking leader
            leader_cx = primary.center_global_pos().x()
            half_w = partner.width() * 0.5
            if scene.direction == "walk_right":
                desired_cx = leader_cx - scene.follow_gap_px
            else:
                desired_cx = leader_cx + scene.follow_gap_px

            avail = partner._current_screen_geometry()
            min_x = float(avail.left())
            max_x = float(max(avail.left(), avail.right() + 1 - partner.width()))
            desired_x = max(min_x, min(max_x, desired_cx - half_w))

            current_x = float(partner.x())
            err_x = desired_x - current_x
            if abs(err_x) > 2.0:
                max_step = FOLLOW_WALK_ADJUST_SPEED_PX_PER_SEC * max(0.05, dt)
                if abs(err_x) <= max_step:
                    next_x = desired_x
                else:
                    next_x = current_x + math.copysign(max_step, err_x)
                partner._set_position(next_x, float(partner.y()))

    def _apply_soft_anti_overlap(self) -> bool:
        """Gently nudge overlapping stationary non-interactive cats apart within screen bounds."""
        eligible = self._eligible_windows()
        if len(eligible) < 2:
            return False

        nudged = False
        for i in range(len(eligible)):
            _, win_a = eligible[i]
            if not self._is_stationary_non_interactive(win_a):
                continue
            for j in range(i + 1, len(eligible)):
                _, win_b = eligible[j]
                if not self._is_stationary_non_interactive(win_b):
                    continue
                if not self._same_ground_band(win_a, win_b):
                    continue
                ca = win_a.center_global_pos().x()
                cb = win_b.center_global_pos().x()
                if abs(cb - ca) >= SOFT_OVERLAP_THRESHOLD_PX:
                    continue

                if ca <= cb:
                    left_win, right_win = win_a, win_b
                    left_c, right_c = ca, cb
                else:
                    left_win, right_win = win_b, win_a
                    left_c, right_c = cb, ca

                avail_l = left_win._current_screen_geometry()
                avail_r = right_win._current_screen_geometry()
                min_l = float(avail_l.left())
                max_l = float(max(avail_l.left(), avail_l.right() + 1 - left_win.width()))
                min_r = float(avail_r.left())
                max_r = float(max(avail_r.left(), avail_r.right() + 1 - right_win.width()))

                half_l = left_win.width() * 0.5
                half_r = right_win.width() * 0.5
                mid = (left_c + right_c) * 0.5

                target_l_x = max(min_l, min(max_l, mid - SOFT_OVERLAP_TARGET_GAP_PX * 0.5 - half_l))
                target_r_x = max(min_r, min(max_r, mid + SOFT_OVERLAP_TARGET_GAP_PX * 0.5 - half_r))

                actual_l_c = target_l_x + half_l
                actual_r_c = target_r_x + half_r
                if actual_r_c - actual_l_c < SOFT_OVERLAP_TARGET_GAP_PX - 1.0:
                    # Push whichever side still has screen room
                    pushed_r_x = max(
                        min_r, min(max_r, actual_l_c + SOFT_OVERLAP_TARGET_GAP_PX - half_r)
                    )
                    target_r_x = pushed_r_x
                    actual_r_c = target_r_x + half_r
                    if actual_r_c - actual_l_c < SOFT_OVERLAP_TARGET_GAP_PX - 1.0:
                        target_l_x = max(
                            min_l, min(max_l, actual_r_c - SOFT_OVERLAP_TARGET_GAP_PX - half_l)
                        )

                left_win.start_social_slide(target_l_x)
                right_win.start_social_slide(target_r_x)
                nudged = True
        return nudged

    def tick(self, dt: float = 0.25, now: float | None = None) -> SocialScene | None:
        """Deterministic scan/update tick for social scenes and soft anti-overlap."""
        t = self._resolve_now(now)
        if not self.enabled:
            return None

        if self._active_scene is not None:
            for pid in self._active_scene.participants:
                win = self.pet_manager.get_window(pid)
                if win is None or not self._is_window_eligible(pid, win):
                    self._end_scene(now=t, reason="participant_unavailable", enter_cooldown=True)
                    return None

            if not self._active_scene.settling and t >= self._active_scene.ends_at:
                self._end_scene(now=t, reason="completed", enter_cooldown=True)
                return None

            self._update_active_scene(max(0.0, float(dt)), t)
            return self._active_scene

        if not self.is_in_cooldown(t):
            if not self._try_start_nuzzle(t):
                self._try_scan_follow_walk(t)

        if self._active_scene is None:
            self._apply_soft_anti_overlap()

        return self._active_scene
