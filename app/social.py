"""Low-fps dual-cat social coordinator for Block 01 (follow_walk) and Block 02 (feed_spectate).

Designed for independent transparent PyQt6 PetWindows using v1 PNG animations:
- Block 01 (`follow_walk`): After a leader cat walks continuously for ~1.0s, an eligible idle
  partner positioned behind it on the same screen and ground band follows in the same
  direction, keeping a scale-aware body gap (0.5-1.0 head width) with smooth deceleration.
- Block 02 (`feed_spectate`): When a cat is fed, an eligible idle partner on the same screen
  and ground band approaches a spot outside the fed cat's visible body silhouette, stops to
  watch briefly (~4.0s), then returns to autonomous behavior.

Single-source physics guarantee:
`SocialCoordinator` NEVER mutates window positions (`move()` / `_set_position()`) directly.
All movement is delegated to `PetWindow.set_social_walk_override(...)` so `step_physics`
remains the sole position updater.
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QObject, QRect, QTimer, pyqtSignal

logger = logging.getLogger("xiaomi_pet")

SCAN_INTERVAL_MS = 250
LEADER_WALK_TRIGGER_SEC = 1.0
DEFAULT_COOLDOWN_RANGE: tuple[float, float] = (45.0, 90.0)
SAME_GROUND_BAND_Y_PX = 80.0

FOLLOW_WALK_DURATION_RANGE: tuple[float, float] = (8.0, 16.0)
FOLLOW_GAP_HEAD_RATIO_MIN = 0.5
FOLLOW_GAP_HEAD_RATIO_MAX = 1.0
FOLLOW_GAP_HEAD_RATIO_DEFAULT = 0.75
FOLLOW_STOP_TOLERANCE_PX = 8.0
FOLLOW_DEFAULT_WALK_SPEED_PX_PER_SEC = 45.0
FOLLOW_MIN_SPEED_PX_PER_SEC = 18.0
FOLLOW_MAX_SPEED_PX_PER_SEC = 135.0
FOLLOW_EDGE_MARGIN_PX = 2.0

FEED_SPECTATE_GAP_HEAD_RATIO_MIN = 0.6
FEED_SPECTATE_GAP_HEAD_RATIO_DEFAULT = 0.8
FEED_SPECTATE_APPROACH_SPEED_PX_PER_SEC = 72.0
FEED_SPECTATE_ARRIVE_TOLERANCE_PX = 8.0
FEED_SPECTATE_WATCH_DURATION_SEC = 4.0
FEED_SPECTATE_APPROACH_TIMEOUT_SEC = 18.0

WALK_STATES: frozenset[str] = frozenset({"walk_left", "walk_right"})
IDLE_PARTNER_STATES: frozenset[str] = frozenset(
    {"stand", "easter_sploot", "easter_belly", "easter_pillow"}
)
HARD_INTERRUPT_STATES: frozenset[str] = frozenset(
    {
        "drag",
        "fall",
        "patpat",
        "feed",
        "sulk",
        "edge_hide_left",
        "edge_hide_right",
        "edge_peek_left",
        "edge_peek_right",
        "corner_hide_left",
        "corner_hide_right",
    }
)


@dataclass
class _WalkTrack:
    """Tracks continuous walking time in one direction for a single cat."""

    direction: str
    started_at: float
    last_seen_at: float
    elapsed: float = 0.0


@dataclass
class SocialScene:
    """Metadata describing the currently active dual-cat social scene."""

    kind: str  # "follow_walk" | "feed_spectate"
    participants: tuple[str, ...]
    started_at: float
    ends_at: float
    primary_id: str
    partner_id: str
    direction: str = ""
    phase: str = ""
    target_gap_px: float = 0.0
    approach_x: float | None = None
    watch_duration_sec: float = FEED_SPECTATE_WATCH_DURATION_SEC
    watch_started_at: float | None = None
    follower_paused: bool = False
    last_speed_px_per_sec: float = 0.0
    last_target_x: float | None = None


class SocialCoordinator(QObject):
    """Coordinates at most one dual-cat social interaction per desktop."""

    scene_started = pyqtSignal(str, tuple)
    scene_ended = pyqtSignal(str, str)

    def __init__(
        self,
        pet_manager: Any,
        *,
        config: Any | None = None,
        rng: random.Random | None = None,
        scan_interval_ms: int = SCAN_INTERVAL_MS,
        leader_walk_trigger_sec: float = LEADER_WALK_TRIGGER_SEC,
        cooldown_range: tuple[float, float] = DEFAULT_COOLDOWN_RANGE,
        follow_duration_range: tuple[float, float] = FOLLOW_WALK_DURATION_RANGE,
        follow_gap_head_ratio: float = FOLLOW_GAP_HEAD_RATIO_DEFAULT,
        feed_watch_duration_sec: float = FEED_SPECTATE_WATCH_DURATION_SEC,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_manager = pet_manager
        self._config = config if config is not None else getattr(pet_manager, "config", None)
        self._rng = rng if rng is not None else random.Random()
        self._scan_interval_ms = max(50, int(scan_interval_ms))
        self._leader_walk_trigger_sec = max(0.0, float(leader_walk_trigger_sec))

        cd_low, cd_high = cooldown_range
        cd_low_f = max(0.0, float(cd_low))
        cd_high_f = max(cd_low_f, float(cd_high))
        self._cooldown_range: tuple[float, float] = (cd_low_f, cd_high_f)

        dur_low, dur_high = follow_duration_range
        dur_low_f = max(1.0, float(dur_low))
        dur_high_f = max(dur_low_f, float(dur_high))
        self._follow_duration_range: tuple[float, float] = (dur_low_f, dur_high_f)

        self._follow_gap_head_ratio = max(
            FOLLOW_GAP_HEAD_RATIO_MIN,
            min(FOLLOW_GAP_HEAD_RATIO_MAX, float(follow_gap_head_ratio)),
        )
        self._feed_watch_duration_sec = max(0.5, float(feed_watch_duration_sec))

        cfg_dnd = bool(getattr(self._config, "low_disturbance_mode", False))
        self._low_disturbance: bool = cfg_dnd
        self._last_config_dnd: bool = cfg_dnd

        self._active_scene: SocialScene | None = None
        self._cooldown_until: float | None = None
        self._walk_tracks: dict[str, _WalkTrack] = {}
        self._mouse_game_pets: set[str] = set()
        self._mouse_game_attr_seen_true: set[str] = set()
        self._paused_autonomous_pets: set[str] = set()
        self._internal_state_guard: set[str] = set()
        self._running = False

        self._timer = QTimer(self)
        self._timer.setInterval(self._scan_interval_ms)
        self._timer.timeout.connect(self._on_scan_tick)

    # ------------------------------------------------------------------
    # Properties & Lifecycle
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        if self._config is None:
            return True
        return bool(getattr(self._config, "social_interactions_enabled", True))

    @property
    def low_disturbance_mode(self) -> bool:
        cfg_val = bool(getattr(self._config, "low_disturbance_mode", False))
        if cfg_val != self._last_config_dnd:
            self._low_disturbance = cfg_val
            self._last_config_dnd = cfg_val
        return self._low_disturbance

    @property
    def active_scene(self) -> SocialScene | None:
        return self._active_scene

    @property
    def cooldown_until(self) -> float | None:
        return self._cooldown_until

    @property
    def is_running(self) -> bool:
        return self._running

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
        self._walk_tracks.clear()
        self.abort_active_scene(reason="stopped", enter_cooldown=False)
        self._clear_all_overrides(resume_autonomous=False)

    def _on_scan_tick(self) -> None:
        self.tick(self._scan_interval_ms / 1000.0)

    # ------------------------------------------------------------------
    # Safe Duck-Typed PetManager / PetWindow Helpers
    # ------------------------------------------------------------------

    def _iter_windows(self) -> list[tuple[str, Any]]:
        windows = getattr(self.pet_manager, "windows", None)
        if not isinstance(windows, dict):
            return []
        return list(windows.items())

    def _get_window(self, pet_id: str) -> Any | None:
        getter = getattr(self.pet_manager, "get_window", None)
        if callable(getter):
            return getter(pet_id)
        windows = getattr(self.pet_manager, "windows", None)
        if isinstance(windows, dict):
            return windows.get(pet_id)
        return None

    def _manager_is_pet_visible(self, pet_id: str) -> bool:
        checker = getattr(self.pet_manager, "is_pet_visible", None)
        if callable(checker):
            return bool(checker(pet_id))
        return True

    @staticmethod
    def _win_is_visible(win: Any) -> bool:
        fn = getattr(win, "isVisible", None)
        if callable(fn):
            return bool(fn())
        return bool(getattr(win, "visible", True))

    @staticmethod
    def _win_effective_scale(win: Any) -> float:
        scale_pct = getattr(win, "scale_pct", None)
        if scale_pct is not None:
            try:
                if float(scale_pct) <= 0.0:
                    return 0.0
            except (TypeError, ValueError):
                pass
        raw_scale = getattr(win, "scale", 1.0)
        if callable(raw_scale):
            raw_scale = raw_scale()
        try:
            return float(raw_scale)
        except (TypeError, ValueError):
            return 1.0

    @staticmethod
    def _win_state(win: Any) -> str:
        state = getattr(win, "current_state", None)
        if state is None:
            state = getattr(win, "_current_state_name", "stand")
        return str(state)

    @staticmethod
    def _win_is_dragging(win: Any) -> bool:
        return bool(getattr(win, "is_dragging", getattr(win, "_dragging", False)))

    @staticmethod
    def _win_is_edge_hidden(win: Any) -> bool:
        return bool(getattr(win, "is_edge_hidden", False))

    @staticmethod
    def _win_is_corner_hidden(win: Any) -> bool:
        return bool(getattr(win, "is_corner_hidden", False))

    def _win_is_in_mouse_game(self, pet_id: str, win: Any) -> bool:
        attr_val = bool(getattr(win, "is_in_mouse_game", False))
        if attr_val:
            self._mouse_game_attr_seen_true.add(pet_id)
            return True
        if pet_id in self._mouse_game_attr_seen_true:
            # Attribute transitioned True -> False; auto-clear tracked mouse game flag.
            self._mouse_game_attr_seen_true.discard(pet_id)
            self._mouse_game_pets.discard(pet_id)
        return pet_id in self._mouse_game_pets

    @staticmethod
    def _win_screen_geometry(win: Any) -> QRect:
        getter = getattr(win, "_current_screen_geometry", None)
        if callable(getter):
            rect = getter()
            if isinstance(rect, QRect):
                return rect
        return QRect(0, 0, 1280, 720)

    @classmethod
    def _win_screen_key(cls, win: Any) -> Any:
        key_fn = getattr(win, "screen_key", None)
        if callable(key_fn):
            key = key_fn()
            if key is not None:
                return ("key", key)
        geom = cls._win_screen_geometry(win)
        return ("geom", geom.left(), geom.top(), geom.width(), geom.height())

    @classmethod
    def _same_screen(cls, a: Any, b: Any) -> bool:
        return cls._win_screen_key(a) == cls._win_screen_key(b)

    @staticmethod
    def _win_body_bounds(win: Any) -> tuple[float, float, float, float]:
        fn = getattr(win, "visible_body_bounds", None)
        if callable(fn):
            bounds = fn()
            if bounds is not None and len(bounds) == 4:
                left, top, right, bottom = (float(v) for v in bounds)
                return (left, top, right, bottom)
        x = float(win.x())
        y = float(win.y())
        w = float(win.width())
        h = float(win.height())
        return (x + w * 0.18, y + h * 0.15, x + w * 0.82, y + h)

    @classmethod
    def _win_head_width(cls, win: Any) -> float:
        fn = getattr(win, "estimated_head_width_px", None)
        if callable(fn):
            try:
                val = float(fn())
                if val > 0.0:
                    return val
            except (TypeError, ValueError):
                pass
        left, _, right, _ = cls._win_body_bounds(win)
        return max(24.0, (right - left) * 0.34)

    @classmethod
    def _same_ground_band(cls, a: Any, b: Any) -> bool:
        _, _, _, bottom_a = cls._win_body_bounds(a)
        _, _, _, bottom_b = cls._win_body_bounds(b)
        return abs(bottom_a - bottom_b) <= SAME_GROUND_BAND_Y_PX

    @staticmethod
    def _estimate_walk_speed(win: Any) -> float:
        spec = getattr(win, "current_spec", None)
        if spec is not None:
            vx = getattr(spec, "move_vx", 0.0)
            try:
                speed = abs(float(vx))
                if speed > 1.0:
                    return speed
            except (TypeError, ValueError):
                pass
        return FOLLOW_DEFAULT_WALK_SPEED_PX_PER_SEC

    def _pause_autonomous(self, pet_id: str, win: Any) -> None:
        fn = getattr(win, "pause_autonomous_behavior", None)
        if callable(fn):
            fn()
        self._paused_autonomous_pets.add(pet_id)

    def _resume_autonomous(self, pet_id: str, win: Any) -> None:
        if pet_id in self._paused_autonomous_pets:
            self._paused_autonomous_pets.discard(pet_id)
            fn = getattr(win, "resume_autonomous_behavior", None)
            if callable(fn):
                fn()

    def _set_walk_override(
        self,
        pet_id: str,
        win: Any,
        state_name: str,
        speed_px_per_sec: float,
        target_x: float | None = None,
    ) -> None:
        self._internal_state_guard.add(pet_id)
        try:
            fn = getattr(win, "set_social_walk_override", None)
            if callable(fn):
                fn(state_name, float(speed_px_per_sec), target_x)
            else:
                set_state = getattr(win, "set_state", None)
                if callable(set_state) and self._win_state(win) != state_name:
                    set_state(state_name)
        finally:
            self._internal_state_guard.discard(pet_id)

    def _clear_override(
        self,
        pet_id: str,
        win: Any,
        *,
        wait_grounded_frame: bool = False,
        resume_autonomous: bool = True,
    ) -> None:
        self._internal_state_guard.add(pet_id)
        try:
            fn = getattr(win, "clear_social_override", None)
            if callable(fn):
                fn(
                    wait_grounded_frame=wait_grounded_frame,
                    resume_autonomous=resume_autonomous,
                )
            elif self._win_state(win) in WALK_STATES and resume_autonomous:
                set_state = getattr(win, "set_state", None)
                if callable(set_state):
                    set_state("stand")
        finally:
            self._internal_state_guard.discard(pet_id)

    def _set_state_guarded(self, pet_id: str, win: Any, state_name: str, **kwargs: Any) -> None:
        set_state = getattr(win, "set_state", None)
        if not callable(set_state):
            return
        self._internal_state_guard.add(pet_id)
        try:
            set_state(state_name, **kwargs)
        finally:
            self._internal_state_guard.discard(pet_id)

    def _clear_all_overrides(self, *, resume_autonomous: bool = False) -> None:
        for pid, win in self._iter_windows():
            self._clear_override(
                pid,
                win,
                wait_grounded_frame=False,
                resume_autonomous=resume_autonomous,
            )
            if resume_autonomous:
                self._resume_autonomous(pid, win)
            else:
                self._paused_autonomous_pets.discard(pid)

    # ------------------------------------------------------------------
    # Eligibility Checks
    # ------------------------------------------------------------------

    def _is_window_eligible(self, pet_id: str, win: Any) -> bool:
        if win is None:
            return False
        if not self._win_is_visible(win):
            return False
        if not self._manager_is_pet_visible(pet_id):
            return False
        if self._win_effective_scale(win) <= 0.0:
            return False
        if self._win_is_dragging(win):
            return False
        if self._win_is_edge_hidden(win) or self._win_is_corner_hidden(win):
            return False
        if self._win_is_in_mouse_game(pet_id, win):
            return False
        if self._win_state(win) in ("drag", "fall"):
            return False
        return True

    def _is_partner_idle(self, pet_id: str, win: Any) -> bool:
        if not self._is_window_eligible(pet_id, win):
            return False
        return self._win_state(win) in IDLE_PARTNER_STATES

    @classmethod
    def _leader_room_ahead(cls, leader: Any, direction: str) -> float:
        avail = cls._win_screen_geometry(leader)
        avail_left = float(avail.left())
        avail_right = float(avail.right() + 1)
        win_left = float(leader.x())
        win_right = win_left + float(leader.width())
        body_left, _, body_right, _ = cls._win_body_bounds(leader)
        if direction == "walk_right":
            return min(avail_right - win_right, avail_right - body_right)
        return min(win_left - avail_left, body_left - avail_left)

    @classmethod
    def _is_partner_behind_leader(cls, leader: Any, partner: Any, direction: str) -> bool:
        l_left, _, l_right, _ = cls._win_body_bounds(leader)
        p_left, _, p_right, _ = cls._win_body_bounds(partner)
        l_center = (l_left + l_right) * 0.5
        p_center = (p_left + p_right) * 0.5
        if direction == "walk_right":
            return p_center < l_center
        return p_center > l_center

    # ------------------------------------------------------------------
    # Cooldown & Scene Termination
    # ------------------------------------------------------------------

    def _start_cooldown(self, now: float) -> None:
        low, high = self._cooldown_range
        self._cooldown_until = now + self._rng.uniform(low, high)

    def _end_scene(
        self,
        *,
        now: float,
        reason: str,
        enter_cooldown: bool,
        immediate: bool,
        acting_id: str | None = None,
    ) -> None:
        if self._active_scene is None:
            return
        scene = self._active_scene
        self._active_scene = None
        if enter_cooldown:
            self._start_cooldown(now)

        dnd = self.low_disturbance_mode
        if not immediate:
            # Natural end: let partner settle cleanly (grounded walk frame if walking).
            partner = self._get_window(scene.partner_id)
            if partner is not None:
                wait_grounded = scene.kind == "follow_walk" or (
                    scene.kind == "feed_spectate" and scene.phase == "approaching"
                )
                resume_auto = not dnd and self._is_window_eligible(scene.partner_id, partner)
                self._clear_override(
                    scene.partner_id,
                    partner,
                    wait_grounded_frame=wait_grounded,
                    resume_autonomous=resume_auto,
                )
                if resume_auto:
                    self._resume_autonomous(scene.partner_id, partner)
                else:
                    self._paused_autonomous_pets.discard(scene.partner_id)
            else:
                self._paused_autonomous_pets.discard(scene.partner_id)
            self._paused_autonomous_pets.discard(scene.primary_id)
        else:
            # Immediate interruption: clear overrides immediately on BOTH participants.
            for pid in scene.participants:
                win = self._get_window(pid)
                if win is None:
                    self._paused_autonomous_pets.discard(pid)
                    continue
                can_resume = (
                    not dnd
                    and reason not in ("low_disturbance", "stopped", "disabled")
                    and pid != acting_id
                    and self._is_window_eligible(pid, win)
                )
                self._clear_override(
                    pid,
                    win,
                    wait_grounded_frame=False,
                    resume_autonomous=can_resume,
                )
                if can_resume:
                    self._resume_autonomous(pid, win)
                else:
                    self._paused_autonomous_pets.discard(pid)

        self.scene_ended.emit(scene.kind, reason)

    def abort_active_scene(
        self,
        reason: str = "cancelled",
        now: float | None = None,
        acting_id: str | None = None,
        enter_cooldown: bool = True,
    ) -> None:
        """Immediately abort the current social scene and clear overrides on both cats."""
        if self._active_scene is None:
            return
        t = self._resolve_now(now)
        self._end_scene(
            now=t,
            reason=reason or "cancelled",
            enter_cooldown=enter_cooldown,
            immediate=True,
            acting_id=acting_id,
        )

    # ------------------------------------------------------------------
    # Coordinator Event Hooks
    # ------------------------------------------------------------------

    def on_pet_drag_started(self, pet_id: str, now: float | None = None) -> None:
        """Immediately cancel active scene and clear overrides if a cat starts dragging."""
        t = self._resolve_now(now)
        self._walk_tracks.pop(pet_id, None)
        if self._active_scene is not None and pet_id in self._active_scene.participants:
            self._end_scene(
                now=t,
                reason="drag_interrupted",
                enter_cooldown=True,
                immediate=True,
                acting_id=pet_id,
            )
        win = self._get_window(pet_id)
        if win is not None:
            self._clear_override(
                pet_id,
                win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )

    def on_pet_hidden(self, pet_id: str, now: float | None = None) -> None:
        """Immediately cancel active scene when a cat is hidden, scaled to 0%, or edge/corner hidden."""
        t = self._resolve_now(now)
        self._walk_tracks.pop(pet_id, None)
        if self._active_scene is not None and pet_id in self._active_scene.participants:
            self._end_scene(
                now=t,
                reason="participant_hidden",
                enter_cooldown=True,
                immediate=True,
                acting_id=pet_id,
            )
        win = self._get_window(pet_id)
        if win is not None:
            self._clear_override(
                pet_id,
                win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )

    def on_pet_visibility_changed(
        self,
        pet_id: str,
        visible: bool,
        now: float | None = None,
    ) -> None:
        """Convenience adapter for PetManager.pet_visibility_changed."""
        if not visible:
            self.on_pet_hidden(pet_id, now=now)

    def on_low_disturbance_changed(
        self,
        enabled: bool,
        now: float | None = None,
    ) -> None:
        """Immediately abort active scene & clear overrides when low-disturbance mode turns on."""
        t = self._resolve_now(now)
        flag = bool(enabled)
        self._low_disturbance = flag
        self._last_config_dnd = bool(getattr(self._config, "low_disturbance_mode", False))
        if flag:
            self._walk_tracks.clear()
            if self._active_scene is not None:
                self._end_scene(
                    now=t,
                    reason="low_disturbance",
                    enter_cooldown=False,
                    immediate=True,
                )
            self._clear_all_overrides(resume_autonomous=False)

    def on_mouse_game_started(self, pet_id: str, now: float | None = None) -> None:
        """Immediately abort active scene if pet_id is involved, and exclude pet_id during game."""
        t = self._resolve_now(now)
        self._mouse_game_pets.add(pet_id)
        win = self._get_window(pet_id)
        if win is not None and bool(getattr(win, "is_in_mouse_game", False)):
            self._mouse_game_attr_seen_true.add(pet_id)
        self._walk_tracks.pop(pet_id, None)
        if self._active_scene is not None and pet_id in self._active_scene.participants:
            self._end_scene(
                now=t,
                reason="mouse_game_started",
                enter_cooldown=True,
                immediate=True,
                acting_id=pet_id,
            )
        if win is not None:
            self._clear_override(
                pet_id,
                win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )

    def on_mouse_game_ended(self, pet_id: str, now: float | None = None) -> None:
        """Mark a cat as no longer playing the mouse game."""
        _ = now
        self._mouse_game_pets.discard(pet_id)
        self._mouse_game_attr_seen_true.discard(pet_id)

    def on_user_interaction(
        self,
        pet_id: str,
        reason: str,
        now: float | None = None,
    ) -> None:
        """Handle explicit user interactions (pat, pose, drag, hide, feed, mouse_game, etc.)."""
        t = self._resolve_now(now)
        scene = self._active_scene
        if reason == "feed":
            # Repeated feed on the already-fed primary cat must NOT cancel partner's spectate.
            if scene is not None and scene.kind == "feed_spectate" and scene.primary_id == pet_id:
                return
        self._walk_tracks.pop(pet_id, None)
        if scene is not None and pet_id in scene.participants:
            self._end_scene(
                now=t,
                reason=f"user_{reason}" if reason else "user_interaction",
                enter_cooldown=True,
                immediate=True,
                acting_id=pet_id,
            )
        win = self._get_window(pet_id)
        if win is not None:
            self._clear_override(
                pet_id,
                win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )

    def on_pet_state_changed(
        self,
        pet_id: str,
        state_name: str,
        now: float | None = None,
    ) -> None:
        """Track continuous walk durations and react to participant state transitions."""
        t = self._resolve_now(now)

        # Keep continuous walk tracking updated.
        if state_name in WALK_STATES:
            track = self._walk_tracks.get(pet_id)
            if track is None or track.direction != state_name:
                self._walk_tracks[pet_id] = _WalkTrack(
                    direction=state_name,
                    started_at=t,
                    last_seen_at=t,
                    elapsed=0.0,
                )
        else:
            self._walk_tracks.pop(pet_id, None)

        if pet_id in self._internal_state_guard:
            return

        scene = self._active_scene
        if scene is None or pet_id not in scene.participants:
            return

        if state_name in HARD_INTERRUPT_STATES:
            if (
                scene.kind == "feed_spectate"
                and pet_id == scene.primary_id
                and state_name == "feed"
            ):
                return
            self._end_scene(
                now=t,
                reason=f"state_{state_name}",
                enter_cooldown=True,
                immediate=True,
                acting_id=pet_id,
            )
            return

        if scene.kind == "follow_walk":
            if pet_id == scene.primary_id:
                if state_name not in WALK_STATES:
                    self._end_scene(
                        now=t,
                        reason="leader_stopped",
                        enter_cooldown=True,
                        immediate=False,
                    )
                elif state_name != scene.direction:
                    self._end_scene(
                        now=t,
                        reason="leader_turned",
                        enter_cooldown=True,
                        immediate=False,
                    )
            elif pet_id == scene.partner_id:
                if state_name == "stand" and scene.follower_paused:
                    return
                if state_name != scene.direction:
                    self._end_scene(
                        now=t,
                        reason=f"partner_state_{state_name}",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )
        elif scene.kind == "feed_spectate":
            if pet_id == scene.partner_id:
                if scene.phase == "approaching" and state_name not in WALK_STATES:
                    self._end_scene(
                        now=t,
                        reason=f"partner_state_{state_name}",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )
                elif scene.phase == "watching" and state_name != "stand":
                    self._end_scene(
                        now=t,
                        reason=f"partner_state_{state_name}",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )

    # ------------------------------------------------------------------
    # Block 02: Feed Spectate
    # ------------------------------------------------------------------

    @classmethod
    def _compute_feed_approach_x(cls, partner: Any, feeder: Any) -> float | None:
        """Find a spectate x outside feeder's visible body on the closer side with room."""
        avail = cls._win_screen_geometry(partner)
        avail_left = float(avail.left())
        avail_right = float(avail.right() + 1)
        partner_w = float(partner.width())
        if partner_w > (avail_right - avail_left) + 1.0:
            return None

        min_win_x = avail_left
        max_win_x = avail_right - partner_w

        f_left, _, f_right, _ = cls._win_body_bounds(feeder)
        p_left, _, p_right, _ = cls._win_body_bounds(partner)
        p_x = float(partner.x())
        p_left_offset = p_left - p_x
        p_right_offset = p_right - p_x

        avg_head_w = 0.5 * (cls._win_head_width(feeder) + cls._win_head_width(partner))
        desired_gap = FEED_SPECTATE_GAP_HEAD_RATIO_DEFAULT * avg_head_w
        min_gap = FEED_SPECTATE_GAP_HEAD_RATIO_MIN * avg_head_w

        # Candidate on the LEFT of feeder: partner body right <= f_left - gap
        raw_left_x = (f_left - desired_gap) - p_right_offset
        cand_left_x = max(min_win_x, min(max_win_x, raw_left_x))
        left_body_left = cand_left_x + p_left_offset
        left_body_right = cand_left_x + p_right_offset
        left_gap = f_left - left_body_right
        left_valid = (
            left_body_left >= avail_left - 1.0
            and left_gap >= min_gap - 1.0
        )

        # Candidate on the RIGHT of feeder: partner body left >= f_right + gap
        raw_right_x = (f_right + desired_gap) - p_left_offset
        cand_right_x = max(min_win_x, min(max_win_x, raw_right_x))
        right_body_left = cand_right_x + p_left_offset
        right_body_right = cand_right_x + p_right_offset
        right_gap = right_body_left - f_right
        right_valid = (
            right_body_right <= avail_right + 1.0
            and right_gap >= min_gap - 1.0
        )

        f_center = (f_left + f_right) * 0.5
        p_center = (p_left + p_right) * 0.5
        prefer_left = p_center <= f_center

        if prefer_left:
            if left_valid:
                return cand_left_x
            if right_valid:
                return cand_right_x
            return None
        if right_valid:
            return cand_right_x
        if left_valid:
            return cand_left_x
        return None

    def _enter_feed_watching_phase(self, scene: SocialScene, partner: Any, now: float) -> None:
        was_walking = (
            scene.phase == "approaching"
            or self._win_state(partner) in WALK_STATES
        )
        scene.phase = "watching"
        scene.watch_started_at = now
        scene.ends_at = now + scene.watch_duration_sec
        scene.last_speed_px_per_sec = 0.0

        has_clear = callable(getattr(partner, "clear_social_override", None))
        if was_walking:
            self._clear_override(
                scene.partner_id,
                partner,
                wait_grounded_frame=True,
                resume_autonomous=False,
            )
            if not has_clear and self._win_state(partner) != "stand":
                self._set_state_guarded(
                    scene.partner_id,
                    partner,
                    "stand",
                    autonomous_duration_sec=scene.watch_duration_sec + 1.0,
                )
        elif self._win_state(partner) != "stand":
            self._set_state_guarded(
                scene.partner_id,
                partner,
                "stand",
                autonomous_duration_sec=scene.watch_duration_sec + 1.0,
            )

    def _apply_feed_approach_override(self, scene: SocialScene, partner: Any) -> None:
        if scene.approach_x is None:
            return
        dist = scene.approach_x - float(partner.x())
        direction = "walk_right" if dist >= 0.0 else "walk_left"
        scene.direction = direction

        abs_dist = abs(dist)
        decel_dist = 48.0
        if abs_dist >= decel_dist:
            speed = FEED_SPECTATE_APPROACH_SPEED_PX_PER_SEC
        else:
            ratio = max(0.0, (abs_dist - FEED_SPECTATE_ARRIVE_TOLERANCE_PX) / max(1.0, decel_dist - FEED_SPECTATE_ARRIVE_TOLERANCE_PX))
            speed = FOLLOW_MIN_SPEED_PX_PER_SEC + (
                FEED_SPECTATE_APPROACH_SPEED_PX_PER_SEC - FOLLOW_MIN_SPEED_PX_PER_SEC
            ) * ratio

        scene.last_speed_px_per_sec = speed
        scene.last_target_x = scene.approach_x
        self._set_walk_override(
            scene.partner_id,
            partner,
            direction,
            speed,
            scene.approach_x,
        )

    def on_pet_fed(
        self,
        pet_id: str,
        now: float | None = None,
        *,
        snack_type: str = "fish",
    ) -> bool:
        """Start or preserve Block 02 (`feed_spectate`) when `pet_id` is fed."""
        _ = snack_type
        t = self._resolve_now(now)
        self._walk_tracks.pop(pet_id, None)

        if not self.enabled or self.low_disturbance_mode:
            if self._active_scene is not None and pet_id in self._active_scene.participants:
                self._end_scene(
                    now=t,
                    reason="low_disturbance" if self.low_disturbance_mode else "disabled",
                    enter_cooldown=False,
                    immediate=True,
                    acting_id=pet_id,
                )
            return False

        # Repeated feeds on the same primary cat must NOT cancel or reset partner's spectate.
        if (
            self._active_scene is not None
            and self._active_scene.kind == "feed_spectate"
            and self._active_scene.primary_id == pet_id
        ):
            return True

        # Any other active scene (e.g. follow_walk or spectate on another cat) is aborted first.
        if self._active_scene is not None:
            self._end_scene(
                now=t,
                reason="interrupted_by_feed",
                enter_cooldown=False,
                immediate=True,
                acting_id=pet_id,
            )

        feeder = self._get_window(pet_id)
        if feeder is None or not self._is_window_eligible(pet_id, feeder):
            return False

        f_left, _, f_right, _ = self._win_body_bounds(feeder)
        f_center = (f_left + f_right) * 0.5

        best: tuple[float, str, Any, float] | None = None
        for pid, win in self._iter_windows():
            if pid == pet_id:
                continue
            if not self._is_partner_idle(pid, win):
                continue
            if not self._same_screen(feeder, win):
                continue
            if not self._same_ground_band(feeder, win):
                continue
            approach_x = self._compute_feed_approach_x(win, feeder)
            if approach_x is None:
                continue
            p_left, _, p_right, _ = self._win_body_bounds(win)
            dist = abs(((p_left + p_right) * 0.5) - f_center)
            if best is None or dist < best[0]:
                best = (dist, pid, win, approach_x)

        if best is None:
            return False

        _, partner_id, partner_win, approach_x = best
        scene = SocialScene(
            kind="feed_spectate",
            participants=(pet_id, partner_id),
            started_at=t,
            ends_at=t + FEED_SPECTATE_APPROACH_TIMEOUT_SEC,
            primary_id=pet_id,
            partner_id=partner_id,
            phase="approaching",
            approach_x=approach_x,
            watch_duration_sec=self._feed_watch_duration_sec,
        )
        self._active_scene = scene
        self._pause_autonomous(partner_id, partner_win)

        if abs(float(partner_win.x()) - approach_x) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX:
            # Already standing at the approach spot -> go straight into watching phase.
            scene.phase = "watching"
            self._enter_feed_watching_phase(scene, partner_win, t)
        else:
            self._apply_feed_approach_override(scene, partner_win)

        self.scene_started.emit(scene.kind, scene.participants)
        return True

    # ------------------------------------------------------------------
    # Block 01: Follow Walk Scanning & Updating
    # ------------------------------------------------------------------

    def _update_walk_tracks(self, dt: float, now: float) -> None:
        seen_ids: set[str] = set()
        for pid, win in self._iter_windows():
            seen_ids.add(pid)
            if not self._is_window_eligible(pid, win):
                self._walk_tracks.pop(pid, None)
                continue
            state = self._win_state(win)
            if state not in WALK_STATES:
                self._walk_tracks.pop(pid, None)
                continue
            track = self._walk_tracks.get(pid)
            if track is None or track.direction != state:
                self._walk_tracks[pid] = _WalkTrack(
                    direction=state,
                    started_at=now,
                    last_seen_at=now,
                    elapsed=max(0.0, dt),
                )
            else:
                delta = max(0.0, now - track.last_seen_at)
                track.elapsed += delta
                track.last_seen_at = now

        for stale in list(self._walk_tracks):
            if stale not in seen_ids:
                self._walk_tracks.pop(stale, None)

    def _try_scan_follow_walk(self, now: float) -> bool:
        windows = self._iter_windows()
        if len(windows) < 2:
            return False

        for leader_id, leader_win in windows:
            track = self._walk_tracks.get(leader_id)
            if track is None:
                continue
            if track.elapsed + 1e-6 < self._leader_walk_trigger_sec:
                continue
            if not self._is_window_eligible(leader_id, leader_win):
                continue
            direction = self._win_state(leader_win)
            if direction not in WALK_STATES or direction != track.direction:
                continue

            leader_head_w = self._win_head_width(leader_win)
            min_room = max(60.0, leader_head_w * 1.5)
            if self._leader_room_ahead(leader_win, direction) < min_room:
                continue

            l_left, _, l_right, _ = self._win_body_bounds(leader_win)
            l_center = (l_left + l_right) * 0.5

            best_partner: tuple[float, str, Any] | None = None
            for pid, win in windows:
                if pid == leader_id:
                    continue
                if not self._is_partner_idle(pid, win):
                    continue
                if not self._same_screen(leader_win, win):
                    continue
                if not self._same_ground_band(leader_win, win):
                    continue
                if not self._is_partner_behind_leader(leader_win, win, direction):
                    continue
                p_left, _, p_right, _ = self._win_body_bounds(win)
                dist = abs(((p_left + p_right) * 0.5) - l_center)
                if best_partner is None or dist < best_partner[0]:
                    best_partner = (dist, pid, win)

            if best_partner is not None:
                _, follower_id, follower_win = best_partner
                self._start_follow_walk(
                    leader_id, leader_win, follower_id, follower_win, direction, now
                )
                return True
        return False

    def _compute_follow_target(
        self,
        leader: Any,
        follower: Any,
        direction: str,
        target_gap_px: float,
    ) -> tuple[float, float]:
        """Return (desired_follower_win_x, forward_distance_px) using stable body bounds."""
        l_left, _, l_right, _ = self._win_body_bounds(leader)
        f_left, _, f_right, _ = self._win_body_bounds(follower)
        f_x = float(follower.x())
        f_left_offset = f_left - f_x
        f_right_offset = f_right - f_x

        avail = self._win_screen_geometry(follower)
        min_x = float(avail.left())
        max_x = float(max(avail.left(), avail.right() + 1 - follower.width()))

        if direction == "walk_right":
            desired_f_right = l_left - target_gap_px
            raw_x = desired_f_right - f_right_offset
            desired_x = max(min_x, min(max_x, raw_x))
            forward_dist = desired_x - f_x
        else:
            desired_f_left = l_right + target_gap_px
            raw_x = desired_f_left - f_left_offset
            desired_x = max(min_x, min(max_x, raw_x))
            forward_dist = f_x - desired_x

        return desired_x, forward_dist

    def _start_follow_walk(
        self,
        leader_id: str,
        leader_win: Any,
        follower_id: str,
        follower_win: Any,
        direction: str,
        now: float,
    ) -> None:
        avg_head_w = 0.5 * (
            self._win_head_width(leader_win) + self._win_head_width(follower_win)
        )
        target_gap_px = self._follow_gap_head_ratio * avg_head_w
        duration = self._rng.uniform(*self._follow_duration_range)

        scene = SocialScene(
            kind="follow_walk",
            participants=(leader_id, follower_id),
            started_at=now,
            ends_at=now + duration,
            primary_id=leader_id,
            partner_id=follower_id,
            direction=direction,
            phase="following",
            target_gap_px=target_gap_px,
        )
        self._active_scene = scene
        self._pause_autonomous(follower_id, follower_win)
        self._update_follow_walk_override(scene, leader_win, follower_win)
        self.scene_started.emit(scene.kind, scene.participants)

    def _update_follow_walk_override(
        self,
        scene: SocialScene,
        leader: Any,
        follower: Any,
    ) -> None:
        avg_head_w = 0.5 * (self._win_head_width(leader) + self._win_head_width(follower))
        target_gap_px = self._follow_gap_head_ratio * avg_head_w
        scene.target_gap_px = target_gap_px

        desired_x, forward_dist = self._compute_follow_target(
            leader, follower, scene.direction, target_gap_px
        )
        scene.last_target_x = desired_x

        stop_tol = min(FOLLOW_STOP_TOLERANCE_PX, max(4.0, target_gap_px * 0.2))
        resume_tol = stop_tol * 1.5

        should_pause = (
            forward_dist <= stop_tol
            if not scene.follower_paused
            else forward_dist <= resume_tol
        )
        if should_pause:
            if not scene.follower_paused:
                scene.follower_paused = True
                scene.phase = "paused"
                scene.last_speed_px_per_sec = 0.0
                self._clear_override(
                    scene.partner_id,
                    follower,
                    wait_grounded_frame=True,
                    resume_autonomous=False,
                )
            return

        scene.follower_paused = False
        scene.phase = "following"

        leader_speed = self._estimate_walk_speed(leader)
        cruise_speed = min(FOLLOW_MAX_SPEED_PX_PER_SEC, leader_speed + 35.0)
        decel_zone = max(48.0, avg_head_w * 2.0)

        if forward_dist >= decel_zone:
            extra = min(60.0, (forward_dist - decel_zone) * 0.35)
            speed = min(FOLLOW_MAX_SPEED_PX_PER_SEC, cruise_speed + extra)
        else:
            ratio = (forward_dist - stop_tol) / max(1.0, decel_zone - stop_tol)
            ratio = max(0.0, min(1.0, ratio))
            speed = FOLLOW_MIN_SPEED_PX_PER_SEC + (
                cruise_speed - FOLLOW_MIN_SPEED_PX_PER_SEC
            ) * ratio

        scene.last_speed_px_per_sec = speed
        self._set_walk_override(
            scene.partner_id,
            follower,
            scene.direction,
            speed,
            desired_x,
        )

    def _update_active_follow_walk(self, scene: SocialScene, now: float) -> None:
        leader = self._get_window(scene.primary_id)
        follower = self._get_window(scene.partner_id)
        if leader is None or follower is None:
            self._end_scene(
                now=now,
                reason="participant_missing",
                enter_cooldown=True,
                immediate=True,
            )
            return

        # Hard interruption checks (drag, hide, 0% scale, edge/corner hide, mouse game).
        if not self._is_window_eligible(scene.primary_id, leader):
            self._end_scene(
                now=now,
                reason="leader_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if not self._is_window_eligible(scene.partner_id, follower):
            self._end_scene(
                now=now,
                reason="follower_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return

        leader_state = self._win_state(leader)
        follower_state = self._win_state(follower)
        if leader_state in HARD_INTERRUPT_STATES:
            self._end_scene(
                now=now,
                reason=f"leader_state_{leader_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if follower_state in HARD_INTERRUPT_STATES:
            self._end_scene(
                now=now,
                reason=f"follower_state_{follower_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return

        # Natural end checks.
        if now >= scene.ends_at:
            self._end_scene(
                now=now,
                reason="completed",
                enter_cooldown=True,
                immediate=False,
            )
            return
        if leader_state not in WALK_STATES:
            self._end_scene(
                now=now,
                reason="leader_stopped",
                enter_cooldown=True,
                immediate=False,
            )
            return
        if leader_state != scene.direction:
            self._end_scene(
                now=now,
                reason="leader_turned",
                enter_cooldown=True,
                immediate=False,
            )
            return
        if not self._same_screen(leader, follower):
            self._end_scene(
                now=now,
                reason="screen_changed",
                enter_cooldown=True,
                immediate=False,
            )
            return
        if not self._same_ground_band(leader, follower):
            self._end_scene(
                now=now,
                reason="ground_band_changed",
                enter_cooldown=True,
                immediate=False,
            )
            return
        if self._leader_room_ahead(leader, scene.direction) <= FOLLOW_EDGE_MARGIN_PX:
            self._end_scene(
                now=now,
                reason="leader_reached_edge",
                enter_cooldown=True,
                immediate=False,
            )
            return
        if not self._is_partner_behind_leader(leader, follower, scene.direction):
            self._end_scene(
                now=now,
                reason="position_inverted",
                enter_cooldown=True,
                immediate=False,
            )
            return

        self._update_follow_walk_override(scene, leader, follower)

    def _update_active_feed_spectate(self, scene: SocialScene, now: float) -> None:
        feeder = self._get_window(scene.primary_id)
        partner = self._get_window(scene.partner_id)
        if feeder is None or partner is None:
            self._end_scene(
                now=now,
                reason="participant_missing",
                enter_cooldown=True,
                immediate=True,
            )
            return

        if not self._is_window_eligible(scene.primary_id, feeder):
            self._end_scene(
                now=now,
                reason="feeder_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if not self._is_window_eligible(scene.partner_id, partner):
            self._end_scene(
                now=now,
                reason="partner_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return

        partner_state = self._win_state(partner)
        if partner_state in HARD_INTERRUPT_STATES:
            self._end_scene(
                now=now,
                reason=f"partner_state_{partner_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return
        feeder_state = self._win_state(feeder)
        if feeder_state in HARD_INTERRUPT_STATES and feeder_state != "feed":
            self._end_scene(
                now=now,
                reason=f"feeder_state_{feeder_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return

        if not self._same_screen(feeder, partner) or not self._same_ground_band(feeder, partner):
            self._end_scene(
                now=now,
                reason="screen_changed",
                enter_cooldown=True,
                immediate=False,
            )
            return

        if scene.phase == "approaching":
            if scene.approach_x is None:
                self._enter_feed_watching_phase(scene, partner, now)
                return
            dist = abs(float(partner.x()) - scene.approach_x)
            if dist <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX:
                self._enter_feed_watching_phase(scene, partner, now)
                return
            if now >= scene.ends_at:
                self._end_scene(
                    now=now,
                    reason="approach_timeout",
                    enter_cooldown=True,
                    immediate=False,
                )
                return
            self._apply_feed_approach_override(scene, partner)
        elif scene.phase == "watching":
            if now >= scene.ends_at:
                self._end_scene(
                    now=now,
                    reason="completed",
                    enter_cooldown=True,
                    immediate=False,
                )

    # ------------------------------------------------------------------
    # Deterministic Main Tick
    # ------------------------------------------------------------------

    def tick(self, dt: float = 0.25, now: float | None = None) -> SocialScene | None:
        """Deterministic scan and update tick for dual-cat social scenes."""
        t = self._resolve_now(now)
        dt_f = max(0.0, float(dt))

        if not self.enabled or self.low_disturbance_mode:
            self._walk_tracks.clear()
            if self._active_scene is not None:
                self._end_scene(
                    now=t,
                    reason="low_disturbance" if self.low_disturbance_mode else "disabled",
                    enter_cooldown=False,
                    immediate=True,
                )
            return None

        self._update_walk_tracks(dt_f, t)

        if self._active_scene is not None:
            if self._active_scene.kind == "follow_walk":
                self._update_active_follow_walk(self._active_scene, t)
            elif self._active_scene.kind == "feed_spectate":
                self._update_active_feed_spectate(self._active_scene, t)
            return self._active_scene

        if not self.is_in_cooldown(t):
            self._try_scan_follow_walk(t)

        return self._active_scene
