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
from datetime import datetime
from typing import Any, Callable

from PyQt6.QtCore import QObject, QRect, QTimer, pyqtSignal

from app.social_anchors import (
    DUO_MAX_SCALE_RATIO,
    DUO_MIN_SCALE_RATIO,
    FEED_SPECTATE_OVERLAP_FRAC,
    GROUP_NAP_OVERLAP_FRAC,
    NUZZLE_OVERLAP_FRAC,
    PLAY_FIGHT_OVERLAP_FRAC,
    can_trigger_duo_easter,
    choose_z_front_for_nap,
    compute_contact_aligned_x,
    compute_facing_flips,
    duo_average_scale,
)

logger = logging.getLogger("xiaomi_pet")

SCAN_INTERVAL_MS = 250
LEADER_WALK_TRIGGER_SEC = 1.0
DEFAULT_COOLDOWN_RANGE: tuple[float, float] = (120.0, 240.0)
LATE_NIGHT_COOLDOWN_RANGE: tuple[float, float] = (180.0, 360.0)
INITIAL_QUIET_RANGE: tuple[float, float] = (45.0, 90.0)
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
FEED_SPECTATE_LICK_PROBABILITY = 0.35
FEED_SPECTATE_LICK_DELAY_SEC = 0.5
FEED_SPECTATE_LICK_DURATION_SEC = 1.5

NUZZLE_TRIGGER_DIST_PX = 260.0
NUZZLE_GAP_HEAD_RATIO = 0.5
NUZZLE_MIN_GAP_HEAD_RATIO = 0.35
NUZZLE_APPROACH_SPEED_PX_PER_SEC = 68.0
NUZZLE_ARRIVE_TOLERANCE_PX = 8.0
NUZZLE_DURATION_SEC = 4.5
NUZZLE_APPROACH_TIMEOUT_SEC = 14.0

GROUP_NAP_PROBABILITY = 0.55
GROUP_NAP_GAP_HEAD_RATIO = 0.6
GROUP_NAP_MIN_GAP_HEAD_RATIO = 0.45
GROUP_NAP_APPROACH_SPEED_PX_PER_SEC = 64.0
GROUP_NAP_DURATION_RANGE: tuple[float, float] = (90.0, 180.0)
GROUP_NAP_APPROACH_TIMEOUT_SEC = 16.0
NAP_TRIGGER_STATES: frozenset[str] = frozenset({"sleep", "easter_sploot"})

JEALOUSY_WINDOW_SEC = 8.0
JEALOUSY_PAT_THRESHOLD = 3
JEALOUSY_SULK_DURATION_SEC = 2.5

PLAY_CHASE_PROBABILITY = 0.35
PLAY_CHASE_MIN_MOOD = 80
PLAY_CHASE_MIN_FLOOR_WIDTH_PX = 420.0
PLAY_CHASE_SPEED_MULTIPLIER = 1.45
PLAY_CHASE_DURATION_RANGE: tuple[float, float] = (4.0, 6.0)
PLAY_CHASE_EDGE_STOP_MARGIN_PX = 24.0
PLAY_CHASE_SPAR_PROBABILITY = 0.45

PLAY_FIGHT_PROBABILITY = 0.25
PLAY_FIGHT_DURATION_SEC = 4.5
PLAY_FIGHT_Z_TOGGLE_SEC = 0.45
PLAY_FIGHT_APPROACH_SPEED_PX_PER_SEC = 78.0
PLAY_FIGHT_APPROACH_TIMEOUT_SEC = 14.0

DUO_EASTER_PROBABILITY = 1.0
DUO_SCENE_DEFAULT_DURATION_SEC = 7.0
DUO_SCENE_DURATION_RANGE: tuple[float, float] = (6.0, 8.0)

PEEK_PLAY_INWARD_HEAD_RATIO = 1.2
PEEK_PLAY_APPROACH_SPEED_PX_PER_SEC = 68.0
PEEK_PLAY_PAUSE_SEC = 1.8
PEEK_PLAY_APPROACH_TIMEOUT_SEC = 18.0
EDGE_ANCHOR_LEFT = "left_edge"
EDGE_ANCHOR_RIGHT = "right_edge"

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

    kind: str  # follow_walk | feed_spectate | nuzzle | group_nap | jealousy | play_chase | play_fight | peek_play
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
    nap_state: str = "sleep"
    nap_duration_sec: float = 25.0
    lick_rolled: bool = False
    lick_until: float | None = None
    peek_anchor: str = ""
    z_front_is_primary: bool = False
    next_z_toggle_at: float | None = None
    duo_scene_key: str = ""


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
        feed_lick_probability: float = FEED_SPECTATE_LICK_PROBABILITY,
        group_nap_probability: float = GROUP_NAP_PROBABILITY,
        group_nap_duration_range: tuple[float, float] = GROUP_NAP_DURATION_RANGE,
        play_chase_probability: float = PLAY_CHASE_PROBABILITY,
        play_chase_duration_range: tuple[float, float] = PLAY_CHASE_DURATION_RANGE,
        play_chase_spar_probability: float = PLAY_CHASE_SPAR_PROBABILITY,
        play_fight_probability: float = PLAY_FIGHT_PROBABILITY,
        nuzzle_probability: float = 1.0,
        peek_play_probability: float = 1.0,
        duo_easter_probability: float = DUO_EASTER_PROBABILITY,
        hour_provider: Callable[[], int] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_manager = pet_manager
        self._config = config if config is not None else getattr(pet_manager, "config", None)
        self._rng = rng if rng is not None else random.Random()
        self._hour_provider: Callable[[], int] = (
            hour_provider if hour_provider is not None else (lambda: datetime.now().hour)
        )
        self._custom_cooldown = cooldown_range != DEFAULT_COOLDOWN_RANGE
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
        self._feed_lick_probability = max(0.0, min(1.0, float(feed_lick_probability)))
        self._group_nap_probability = max(0.0, min(1.0, float(group_nap_probability)))
        nap_low, nap_high = group_nap_duration_range
        nap_low_f = max(1.0, float(nap_low))
        nap_high_f = max(nap_low_f, float(nap_high))
        self._group_nap_duration_range: tuple[float, float] = (nap_low_f, nap_high_f)

        self._play_chase_probability = max(0.0, min(1.0, float(play_chase_probability)))
        chase_low, chase_high = play_chase_duration_range
        chase_low_f = max(1.0, float(chase_low))
        chase_high_f = max(chase_low_f, float(chase_high))
        self._play_chase_duration_range: tuple[float, float] = (chase_low_f, chase_high_f)

        self._nuzzle_probability = max(0.0, min(1.0, float(nuzzle_probability)))
        self._peek_play_probability = max(0.0, min(1.0, float(peek_play_probability)))
        self._play_chase_spar_probability = max(0.0, min(1.0, float(play_chase_spar_probability)))
        self._play_fight_probability = max(0.0, min(1.0, float(play_fight_probability)))
        self._duo_easter_probability = max(0.0, min(1.0, float(duo_easter_probability)))
        self._in_duo_finish_callback = False

        cfg_dnd = bool(getattr(self._config, "low_disturbance_mode", False))
        self._low_disturbance: bool = cfg_dnd
        self._last_config_dnd: bool = cfg_dnd

        self._active_scene: SocialScene | None = None
        self._cooldown_until: float | None = None
        self._walk_tracks: dict[str, _WalkTrack] = {}
        self._pat_history: dict[str, list[float]] = {}
        self._group_nap_checked_ids: set[str] = set()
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

    def _is_late_night(self) -> bool:
        hour = int(self._hour_provider()) % 24
        return hour >= 23 or hour < 6

    def clear_cooldown(self) -> None:
        self._cooldown_until = None

    def start(self) -> None:
        self._running = True
        if self._cooldown_until is None:
            # Give cats a calm 45-90s startup grace period before the first autonomous duo scene.
            self._cooldown_until = time.monotonic() + self._rng.uniform(*INITIAL_QUIET_RANGE)
        if self.enabled and not self._timer.isActive():
            self._timer.start(self._scan_interval_ms)

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self._walk_tracks.clear()
        self._pat_history.clear()
        self._group_nap_checked_ids.clear()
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

    @staticmethod
    def _win_hide_anchor(win: Any) -> str | None:
        anchor = getattr(win, "hide_anchor", None)
        if isinstance(anchor, str) and anchor:
            return anchor
        return None

    @staticmethod
    def _win_mood(win: Any) -> int | None:
        pet_state = getattr(win, "pet_state", None)
        if pet_state is None:
            return None
        mood = getattr(pet_state, "mood", None)
        if mood is None:
            return None
        try:
            return int(mood)
        except (TypeError, ValueError):
            return None

    def _spawn_hearts_safe(self, win: Any, count: int = 2) -> None:
        if self.low_disturbance_mode:
            return
        fn = getattr(win, "spawn_hearts", None)
        if callable(fn):
            try:
                fn(count=count)
            except TypeError:
                fn(count)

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

    @classmethod
    def _win_scale_pct(cls, win: Any) -> int:
        scale_pct = getattr(win, "scale_pct", None)
        if scale_pct is not None and not isinstance(scale_pct, bool):
            try:
                return max(0, int(round(float(scale_pct))))
            except (TypeError, ValueError):
                pass
        return max(0, int(round(cls._win_effective_scale(win) * 100.0)))

    @staticmethod
    def _win_has_state(win: Any, state_name: str) -> bool:
        manifest = getattr(win, "manifest", None)
        if manifest is not None and callable(getattr(manifest, "has_state", None)):
            return bool(manifest.has_state(state_name))
        return False

    @staticmethod
    def _set_facing_flip(win: Any, flip_x: bool) -> None:
        fn = getattr(win, "set_social_facing_flip", None)
        if callable(fn):
            fn(bool(flip_x))

    @staticmethod
    def _raise_window(win: Any) -> None:
        fn = getattr(win, "raise_", None)
        if callable(fn):
            fn()

    @classmethod
    def _apply_facing_each_other(cls, win_a: Any, win_b: Any) -> tuple[bool, bool]:
        a_left, _, a_right, _ = cls._win_body_bounds(win_a)
        b_left, _, b_right, _ = cls._win_body_bounds(win_b)
        a_center = (a_left + a_right) * 0.5
        b_center = (b_left + b_right) * 0.5
        flip_a, flip_b = compute_facing_flips(a_center, b_center)
        cls._set_facing_flip(win_a, flip_a)
        cls._set_facing_flip(win_b, flip_b)
        return flip_a, flip_b

    @classmethod
    def _compute_contact_approach_x(
        cls,
        mover: Any,
        anchor: Any,
        *,
        overlap_frac: float,
    ) -> float | None:
        """Compute contact-aligned window X for `mover` beside `anchor` (trying closer side first)."""
        avail = cls._win_screen_geometry(mover)
        screen_min_x = float(avail.left())
        screen_max_x = float(avail.right() + 1)
        mover_win_w = float(mover.width())

        m_left, _, m_right, _ = cls._win_body_bounds(mover)
        a_left, _, a_right, _ = cls._win_body_bounds(anchor)
        m_x = float(mover.x())
        mover_body_local = (m_left - m_x, m_right - m_x)
        anchor_body_screen = (a_left, a_right)

        m_center = (m_left + m_right) * 0.5
        a_center = (a_left + a_right) * 0.5
        prefer_left = m_center <= a_center

        primary = compute_contact_aligned_x(
            mover_win_w,
            mover_body_local,
            anchor_body_screen,
            place_on_left=prefer_left,
            overlap_frac=overlap_frac,
            screen_min_x=screen_min_x,
            screen_max_x=screen_max_x,
        )
        if primary is not None:
            return primary
        return compute_contact_aligned_x(
            mover_win_w,
            mover_body_local,
            anchor_body_screen,
            place_on_left=not prefer_left,
            overlap_frac=overlap_frac,
            screen_min_x=screen_min_x,
            screen_max_x=screen_max_x,
        )

    def _try_launch_duo_easter(
        self,
        scene: SocialScene,
        duo_key: str,
        primary_win: Any,
        partner_win: Any,
        now: float,
        *,
        duration_sec: float = DUO_SCENE_DEFAULT_DURATION_SEC,
        force: bool = False,
    ) -> bool:
        """Attempt to launch Plan 2 combined Duo Easter overlay with strict scale-ratio guard."""
        start_fn = getattr(self.pet_manager, "start_duo_easter_scene", None)
        if not callable(start_fn):
            return False

        scale_a = self._win_scale_pct(primary_win)
        scale_b = self._win_scale_pct(partner_win)
        duo_manifest = getattr(self.pet_manager, "duo_manifest", None)
        min_ratio = float(getattr(duo_manifest, "min_scale_ratio", DUO_MIN_SCALE_RATIO)) if duo_manifest is not None else DUO_MIN_SCALE_RATIO
        max_ratio = float(getattr(duo_manifest, "max_scale_ratio", DUO_MAX_SCALE_RATIO)) if duo_manifest is not None else DUO_MAX_SCALE_RATIO
        if not can_trigger_duo_easter(scale_a, scale_b, min_ratio=min_ratio, max_ratio=max_ratio):
            return False

        if not force and self._rng.random() >= self._duo_easter_probability:
            return False

        try:
            started = bool(
                start_fn(
                    duo_key,
                    scene.primary_id,
                    scene.partner_id,
                    duration_sec=duration_sec,
                )
            )
        except TypeError:
            started = bool(start_fn(duo_key, scene.primary_id, scene.partner_id, duration_sec))

        if not started:
            return False

        self._clear_override(scene.primary_id, primary_win, wait_grounded_frame=False, resume_autonomous=False)
        self._clear_override(scene.partner_id, partner_win, wait_grounded_frame=False, resume_autonomous=False)
        scene.phase = "duo_easter"
        scene.duo_scene_key = duo_key
        scene.ends_at = now + float(duration_sec) + 0.5
        scene.last_speed_px_per_sec = 0.0
        return True

    def _stop_duo_if_active(self, reason: str) -> None:
        stop_fn = getattr(self.pet_manager, "stop_duo_easter_scene", None)
        if callable(stop_fn):
            try:
                stop_fn(reason)
            except TypeError:
                stop_fn()

    def _hide_shared_bowl_safe(self) -> None:
        hide_fn = getattr(self.pet_manager, "hide_shared_bowl", None)
        if callable(hide_fn):
            try:
                hide_fn()
            except Exception:
                pass

    @staticmethod
    def _spawn_sparks_safe(win: Any, count: int = 3) -> None:
        fn = getattr(win, "spawn_sparks", None)
        if callable(fn):
            try:
                fn(count=count)
            except TypeError:
                fn(count)
            except Exception:
                pass

    def on_duo_scene_finished(self, reason: str = "completed", now: float | None = None) -> None:
        """Finalize an active Plan 2 Duo Easter scene once DuoSceneWindow hides/stops."""
        if self._active_scene is None or self._active_scene.phase != "duo_easter":
            return
        t = self._resolve_now(now)
        self._in_duo_finish_callback = True
        try:
            self._end_scene(
                now=t,
                reason=reason or "completed",
                enter_cooldown=reason not in ("low_disturbance", "stopped", "disabled"),
                immediate=reason != "completed",
            )
        finally:
            self._in_duo_finish_callback = False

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
            self._set_facing_flip(win, False)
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

    def _is_edge_hidden_peek_target(self, pet_id: str, win: Any) -> bool:
        """Eligibility check exclusively for `peek_play` hidden partner."""
        if win is None or self.low_disturbance_mode:
            return False
        if not self._win_is_visible(win) or not self._manager_is_pet_visible(pet_id):
            return False
        if self._win_effective_scale(win) <= 0.0:
            return False
        if self._win_is_dragging(win) or self._win_is_in_mouse_game(pet_id, win):
            return False
        if not self._win_is_edge_hidden(win) or self._win_is_corner_hidden(win):
            return False
        anchor = self._win_hide_anchor(win)
        if anchor is not None and anchor not in (EDGE_ANCHOR_LEFT, EDGE_ANCHOR_RIGHT):
            return False
        return True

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
        if not self._custom_cooldown and self._is_late_night():
            low, high = LATE_NIGHT_COOLDOWN_RANGE
        else:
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
        if scene.phase == "duo_easter" and not self._in_duo_finish_callback:
            self._stop_duo_if_active(reason)
        if scene.kind == "feed_spectate":
            self._hide_shared_bowl_safe()
        if enter_cooldown:
            self._start_cooldown(now)

        dnd = self.low_disturbance_mode
        if not immediate:
            # Natural end: let participants settle cleanly.
            if scene.kind in ("nuzzle", "play_chase", "play_fight"):
                for pid in scene.participants:
                    win = self._get_window(pid)
                    if win is None:
                        self._paused_autonomous_pets.discard(pid)
                        continue
                    resume_auto = not dnd and self._is_window_eligible(pid, win)
                    self._clear_override(
                        pid,
                        win,
                        wait_grounded_frame=False,
                        resume_autonomous=False,
                    )
                    if scene.kind == "nuzzle" and self._win_state(win) in ("patpat", "groom"):
                        self._set_state_guarded(pid, win, "stand")
                    elif scene.kind in ("play_fight", "play_chase") and self._win_state(win) in (
                        "play_fight",
                        "patpat",
                    ):
                        self._set_state_guarded(pid, win, "stand")
                    if resume_auto:
                        self._resume_autonomous(pid, win)
                    else:
                        self._paused_autonomous_pets.discard(pid)
            else:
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
                    if scene.kind == "jealousy" and self._win_state(partner) == "sulk":
                        self._set_state_guarded(scene.partner_id, partner, "stand")
                    if (
                        scene.kind == "feed_spectate"
                        and self._win_state(partner) in ("feed", "beg")
                    ):
                        self._set_state_guarded(scene.partner_id, partner, "stand")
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
                if pid != acting_id and can_resume:
                    st = self._win_state(win)
                    if (scene.kind == "jealousy" and st == "sulk") or (
                        scene.kind == "nuzzle" and st in ("patpat", "groom")
                    ) or (
                        scene.kind in ("play_fight", "play_chase") and st in ("play_fight", "patpat")
                    ) or (
                        scene.kind == "feed_spectate"
                        and pid == scene.partner_id
                        and st in ("feed", "beg")
                    ):
                        self._set_state_guarded(pid, win, "stand")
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
            self._pat_history.clear()
            self._group_nap_checked_ids.clear()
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
        if reason == "pat":
            if scene is not None and scene.kind == "jealousy":
                if scene.primary_id == pet_id:
                    return
                if scene.partner_id == pet_id:
                    self._walk_tracks.pop(pet_id, None)
                    self._end_scene(
                        now=t,
                        reason="cheered_up",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )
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

        if state_name not in NAP_TRIGGER_STATES:
            self._group_nap_checked_ids.discard(pet_id)

        if pet_id in self._internal_state_guard:
            return

        scene = self._active_scene
        if scene is None:
            if (
                state_name in NAP_TRIGGER_STATES
                and self.enabled
                and not self.low_disturbance_mode
                and not self.is_in_cooldown(t)
            ):
                self._try_start_group_nap_for(pet_id, state_name, t)
            return

        if pet_id not in scene.participants:
            return

        if scene.phase == "duo_easter":
            return

        if state_name in HARD_INTERRUPT_STATES:
            if (
                scene.kind == "feed_spectate"
                and pet_id == scene.primary_id
                and state_name == "feed"
            ):
                return
            if (
                scene.kind == "feed_spectate"
                and pet_id == scene.partner_id
                and state_name == "feed"
                and scene.lick_until is not None
            ):
                return
            if scene.kind == "nuzzle" and scene.phase == "nuzzling" and state_name in ("patpat", "groom"):
                return
            if (
                scene.kind in ("play_fight", "play_chase")
                and scene.phase == "sparring"
                and state_name in ("play_fight", "patpat")
            ):
                return
            if scene.kind == "jealousy":
                if pet_id == scene.primary_id and state_name == "patpat":
                    return
                if pet_id == scene.partner_id and state_name == "sulk":
                    return
            if (
                scene.kind == "peek_play"
                and pet_id == scene.primary_id
                and state_name in ("edge_peek_left", "edge_peek_right")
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
                elif scene.phase == "watching" and state_name not in ("stand", "beg"):
                    if not (state_name == "feed" and scene.lick_until is not None):
                        self._end_scene(
                            now=t,
                            reason=f"partner_state_{state_name}",
                            enter_cooldown=True,
                            immediate=True,
                            acting_id=pet_id,
                        )
        elif scene.kind == "nuzzle":
            if scene.phase == "approaching" and pet_id == scene.partner_id and state_name not in WALK_STATES:
                self._end_scene(
                    now=t,
                    reason=f"partner_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
            elif scene.phase == "nuzzling" and state_name not in ("patpat", "groom"):
                self._end_scene(
                    now=t,
                    reason=f"nuzzle_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
        elif scene.kind == "group_nap":
            if pet_id == scene.primary_id and state_name not in NAP_TRIGGER_STATES:
                self._end_scene(
                    now=t,
                    reason="primary_woke_up",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
            elif pet_id == scene.partner_id:
                if scene.phase == "approaching" and state_name not in WALK_STATES:
                    self._end_scene(
                        now=t,
                        reason=f"partner_state_{state_name}",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )
                elif scene.phase == "napping" and state_name != scene.nap_state:
                    self._end_scene(
                        now=t,
                        reason=f"partner_woke_{state_name}",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )
        elif scene.kind == "jealousy":
            if pet_id == scene.partner_id and state_name != "sulk":
                self._end_scene(
                    now=t,
                    reason=f"partner_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
        elif scene.kind == "play_chase":
            if scene.phase == "chasing" and state_name != scene.direction:
                self._end_scene(
                    now=t,
                    reason=f"chase_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
            elif (
                scene.phase == "spar_approach"
                and pet_id == scene.partner_id
                and state_name not in WALK_STATES
            ):
                self._end_scene(
                    now=t,
                    reason=f"partner_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
            elif scene.phase == "sparring" and state_name not in ("play_fight", "patpat"):
                self._end_scene(
                    now=t,
                    reason=f"spar_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
        elif scene.kind == "play_fight":
            if (
                scene.phase == "approaching"
                and pet_id == scene.partner_id
                and state_name not in WALK_STATES
            ):
                self._end_scene(
                    now=t,
                    reason=f"partner_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
            elif scene.phase == "sparring" and state_name not in ("play_fight", "patpat"):
                self._end_scene(
                    now=t,
                    reason=f"fight_state_{state_name}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
        elif scene.kind == "peek_play":
            if pet_id == scene.partner_id:
                if scene.phase == "approaching" and state_name not in WALK_STATES:
                    self._end_scene(
                        now=t,
                        reason=f"partner_state_{state_name}",
                        enter_cooldown=True,
                        immediate=True,
                        acting_id=pet_id,
                    )
                elif scene.phase == "peeking" and state_name != "stand":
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
    def _compute_adjacent_x(
        cls,
        partner: Any,
        target: Any,
        *,
        desired_gap_ratio: float,
        min_gap_ratio: float,
    ) -> float | None:
        """Find an x outside target's visible body on the closer side with room."""
        avail = cls._win_screen_geometry(partner)
        avail_left = float(avail.left())
        avail_right = float(avail.right() + 1)
        partner_w = float(partner.width())
        if partner_w > (avail_right - avail_left) + 1.0:
            return None

        min_win_x = avail_left
        max_win_x = avail_right - partner_w

        f_left, _, f_right, _ = cls._win_body_bounds(target)
        p_left, _, p_right, _ = cls._win_body_bounds(partner)
        p_x = float(partner.x())
        p_left_offset = p_left - p_x
        p_right_offset = p_right - p_x

        avg_head_w = 0.5 * (cls._win_head_width(target) + cls._win_head_width(partner))
        desired_gap = desired_gap_ratio * avg_head_w
        min_gap = min_gap_ratio * avg_head_w

        # Candidate on the LEFT of target: partner body right <= f_left - gap
        raw_left_x = (f_left - desired_gap) - p_right_offset
        cand_left_x = max(min_win_x, min(max_win_x, raw_left_x))
        left_body_left = cand_left_x + p_left_offset
        left_body_right = cand_left_x + p_right_offset
        left_gap = f_left - left_body_right
        left_valid = (
            left_body_left >= avail_left - 1.0
            and left_gap >= min_gap - 1.0
        )

        # Candidate on the RIGHT of target: partner body left >= f_right + gap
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

    @classmethod
    def _compute_feed_approach_x(cls, partner: Any, feeder: Any) -> float | None:
        """Find a cozy shoulder-to-shoulder spectate x beside feeder's visible body."""
        return cls._compute_contact_approach_x(
            partner,
            feeder,
            overlap_frac=FEED_SPECTATE_OVERLAP_FRAC,
        )

    def _apply_approach_walk(
        self,
        scene: SocialScene,
        partner: Any,
        *,
        max_speed: float,
        arrive_tol: float = FEED_SPECTATE_ARRIVE_TOLERANCE_PX,
    ) -> None:
        if scene.approach_x is None:
            return
        dist = scene.approach_x - float(partner.x())
        direction = "walk_right" if dist >= 0.0 else "walk_left"
        scene.direction = direction

        abs_dist = abs(dist)
        decel_dist = 48.0
        if abs_dist >= decel_dist:
            speed = max_speed
        else:
            ratio = max(0.0, (abs_dist - arrive_tol) / max(1.0, decel_dist - arrive_tol))
            speed = FOLLOW_MIN_SPEED_PX_PER_SEC + (max_speed - FOLLOW_MIN_SPEED_PX_PER_SEC) * ratio

        scene.last_speed_px_per_sec = speed
        scene.last_target_x = scene.approach_x
        self._set_walk_override(
            scene.partner_id,
            partner,
            direction,
            speed,
            scene.approach_x,
        )

    def _enter_feed_watching_phase(self, scene: SocialScene, partner: Any, now: float) -> None:
        feeder = self._get_window(scene.primary_id)
        if feeder is not None and self._win_state(feeder) == "feed":
            if self._try_launch_duo_easter(
                scene,
                "duo_meal",
                feeder,
                partner,
                now,
                duration_sec=scene.watch_duration_sec,
            ):
                return

        was_walking = (
            scene.phase == "approaching"
            or self._win_state(partner) in WALK_STATES
        )
        scene.phase = "watching"
        scene.watch_started_at = now
        scene.ends_at = now + scene.watch_duration_sec
        scene.last_speed_px_per_sec = 0.0

        watch_pose = "beg" if self._win_has_state(partner, "beg") else "stand"
        has_clear = callable(getattr(partner, "clear_social_override", None))
        if was_walking:
            self._clear_override(
                scene.partner_id,
                partner,
                wait_grounded_frame=(watch_pose == "stand"),
                resume_autonomous=False,
            )
            if watch_pose != "stand" or (not has_clear and self._win_state(partner) != "stand"):
                self._set_state_guarded(
                    scene.partner_id,
                    partner,
                    watch_pose,
                    autonomous_duration_sec=scene.watch_duration_sec + 1.0,
                )
        elif self._win_state(partner) != watch_pose:
            self._set_state_guarded(
                scene.partner_id,
                partner,
                watch_pose,
                autonomous_duration_sec=scene.watch_duration_sec + 1.0,
            )

        if feeder is not None:
            p_left, _, p_right, p_bottom = self._win_body_bounds(partner)
            f_left, _, f_right, f_bottom = self._win_body_bounds(feeder)
            flip_partner, _ = compute_facing_flips(
                (p_left + p_right) * 0.5,
                (f_left + f_right) * 0.5,
            )
            self._set_facing_flip(partner, flip_partner)
            show_bowl = getattr(self.pet_manager, "show_shared_bowl", None)
            if callable(show_bowl):
                if (p_left + p_right) <= (f_left + f_right):
                    bowl_cx = 0.5 * (p_right + f_left)
                else:
                    bowl_cx = 0.5 * (f_right + p_left)
                avg_scale = duo_average_scale(self._win_scale_pct(feeder), self._win_scale_pct(partner))
                avail = self._win_screen_geometry(feeder)
                try:
                    show_bowl(
                        bowl_cx,
                        round(max(p_bottom, f_bottom)),
                        avg_scale,
                        avail,
                        scene.watch_duration_sec + 0.5,
                    )
                except Exception:
                    pass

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
        if scene.phase == "duo_easter":
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)
            return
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
            if not (partner_state == "feed" and scene.lick_until is not None):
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
            if scene.lick_until is not None and now >= scene.lick_until:
                scene.lick_until = None
                if self._win_state(partner) == "feed":
                    self._set_state_guarded(
                        scene.partner_id,
                        partner,
                        "stand",
                        autonomous_duration_sec=max(1.0, scene.ends_at - now + 1.0),
                    )
            elif (
                not scene.lick_rolled
                and scene.watch_started_at is not None
                and now >= scene.watch_started_at + FEED_SPECTATE_LICK_DELAY_SEC
                and feeder_state == "feed"
                and now < scene.ends_at - 0.25
            ):
                scene.lick_rolled = True
                if self._rng.random() < self._feed_lick_probability:
                    scene.lick_until = min(scene.ends_at, now + FEED_SPECTATE_LICK_DURATION_SEC)
                    self._set_state_guarded(
                        scene.partner_id,
                        partner,
                        "feed",
                        autonomous_duration_sec=FEED_SPECTATE_LICK_DURATION_SEC + 1.0,
                    )

            if now >= scene.ends_at:
                self._end_scene(
                    now=now,
                    reason="completed",
                    enter_cooldown=True,
                    immediate=False,
                )

    # ------------------------------------------------------------------
    # Scene 3: Nuzzle (贴贴蹭蹭)
    # ------------------------------------------------------------------

    def _is_pending_follow_walk_pair(self, win_a: Any, win_b: Any) -> bool:
        """Return True if either cat is walking away from an eligible idle partner behind it."""
        for walker, other in ((win_a, win_b), (win_b, win_a)):
            w_state = self._win_state(walker)
            o_state = self._win_state(other)
            if w_state in WALK_STATES and o_state in IDLE_PARTNER_STATES:
                min_room = max(60.0, self._win_head_width(walker) * 1.5)
                if (
                    self._is_partner_behind_leader(walker, other, w_state)
                    and self._leader_room_ahead(walker, w_state) >= min_room
                ):
                    return True
        return False

    def _try_scan_nuzzle(self, now: float) -> bool:
        windows = self._iter_windows()
        if len(windows) < 2:
            return False

        eligible_states = IDLE_PARTNER_STATES | WALK_STATES
        best: tuple[float, str, Any, str, Any, float] | None = None

        for i in range(len(windows)):
            id_a, win_a = windows[i]
            if not self._is_window_eligible(id_a, win_a):
                continue
            state_a = self._win_state(win_a)
            if state_a not in eligible_states:
                continue
            a_left, _, a_right, _ = self._win_body_bounds(win_a)
            a_center = (a_left + a_right) * 0.5

            for j in range(i + 1, len(windows)):
                id_b, win_b = windows[j]
                if not self._is_window_eligible(id_b, win_b):
                    continue
                state_b = self._win_state(win_b)
                if state_b not in eligible_states:
                    continue
                if not self._same_screen(win_a, win_b) or not self._same_ground_band(win_a, win_b):
                    continue

                b_left, _, b_right, _ = self._win_body_bounds(win_b)
                b_center = (b_left + b_right) * 0.5
                dist = abs(a_center - b_center)
                max_trigger_dist = max(
                    NUZZLE_TRIGGER_DIST_PX,
                    0.5 * ((a_right - a_left) + (b_right - b_left)) + 142.0,
                )
                if dist > max_trigger_dist:
                    continue
                if self._is_pending_follow_walk_pair(win_a, win_b):
                    continue

                # Prefer an idle cat as primary (stationary) and the other as partner.
                if state_a in WALK_STATES and state_b in IDLE_PARTNER_STATES:
                    primary_id, primary_win, partner_id, partner_win = id_b, win_b, id_a, win_a
                else:
                    primary_id, primary_win, partner_id, partner_win = id_a, win_a, id_b, win_b

                approach_x = self._compute_contact_approach_x(
                    partner_win,
                    primary_win,
                    overlap_frac=NUZZLE_OVERLAP_FRAC,
                )
                if approach_x is None:
                    continue
                if best is None or dist < best[0]:
                    best = (dist, primary_id, primary_win, partner_id, partner_win, approach_x)

        if best is None:
            return False
        if self._rng.random() >= self._nuzzle_probability:
            return False

        _, primary_id, primary_win, partner_id, partner_win, approach_x = best
        scene = SocialScene(
            kind="nuzzle",
            participants=(primary_id, partner_id),
            started_at=now,
            ends_at=now + NUZZLE_APPROACH_TIMEOUT_SEC,
            primary_id=primary_id,
            partner_id=partner_id,
            phase="approaching",
            approach_x=approach_x,
        )
        self._active_scene = scene
        self._pause_autonomous(primary_id, primary_win)
        self._pause_autonomous(partner_id, partner_win)
        if self._win_state(primary_win) in WALK_STATES:
            self._clear_override(
                primary_id,
                primary_win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )
            if self._win_state(primary_win) != "stand":
                self._set_state_guarded(primary_id, primary_win, "stand")

        if abs(float(partner_win.x()) - approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX:
            self._enter_nuzzle_purring_phase(scene, primary_win, partner_win, now)
        else:
            self._apply_approach_walk(
                scene,
                partner_win,
                max_speed=NUZZLE_APPROACH_SPEED_PX_PER_SEC,
                arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
            )

        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _enter_nuzzle_purring_phase(
        self,
        scene: SocialScene,
        primary_win: Any,
        partner_win: Any,
        now: float,
        *,
        allow_duo: bool = True,
    ) -> None:
        if allow_duo and self._try_launch_duo_easter(
            scene,
            "duo_groom",
            primary_win,
            partner_win,
            now,
            duration_sec=NUZZLE_DURATION_SEC,
        ):
            return

        scene.phase = "nuzzling"
        scene.ends_at = now + NUZZLE_DURATION_SEC
        scene.last_speed_px_per_sec = 0.0
        self._clear_override(
            scene.partner_id,
            partner_win,
            wait_grounded_frame=False,
            resume_autonomous=False,
        )
        self._apply_facing_each_other(primary_win, partner_win)
        _, front_id = choose_z_front_for_nap(
            scene.primary_id,
            self._win_effective_scale(primary_win),
            scene.partner_id,
            self._win_effective_scale(partner_win),
        )
        self._raise_window(primary_win if front_id == scene.primary_id else partner_win)
        primary_nuzzle_state = "groom" if self._win_has_state(primary_win, "groom") else "patpat"
        partner_nuzzle_state = "groom" if self._win_has_state(partner_win, "groom") else "patpat"
        self._set_state_guarded(
            scene.primary_id,
            primary_win,
            primary_nuzzle_state,
            autonomous_duration_sec=NUZZLE_DURATION_SEC + 1.0,
        )
        self._set_state_guarded(
            scene.partner_id,
            partner_win,
            partner_nuzzle_state,
            autonomous_duration_sec=NUZZLE_DURATION_SEC + 1.0,
        )
        self._spawn_hearts_safe(primary_win, count=2)
        self._spawn_hearts_safe(partner_win, count=2)

    def _update_active_nuzzle(self, scene: SocialScene, now: float) -> None:
        if scene.phase == "duo_easter":
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)
            return
        primary = self._get_window(scene.primary_id)
        partner = self._get_window(scene.partner_id)
        if primary is None or partner is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True, immediate=True)
            return

        if not self._is_window_eligible(scene.primary_id, primary):
            self._end_scene(
                now=now,
                reason="primary_unavailable",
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

        if not self._same_screen(primary, partner) or not self._same_ground_band(primary, partner):
            self._end_scene(now=now, reason="screen_changed", enter_cooldown=True, immediate=True)
            return

        p_state = self._win_state(primary)
        q_state = self._win_state(partner)
        allowed_hard = {"patpat", "groom"} if scene.phase == "nuzzling" else set()
        if p_state in HARD_INTERRUPT_STATES and p_state not in allowed_hard:
            self._end_scene(
                now=now,
                reason=f"primary_state_{p_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if q_state in HARD_INTERRUPT_STATES and q_state not in allowed_hard:
            self._end_scene(
                now=now,
                reason=f"partner_state_{q_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return

        if scene.phase == "approaching":
            if scene.approach_x is None or abs(float(partner.x()) - scene.approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX:
                self._enter_nuzzle_purring_phase(scene, primary, partner, now)
                return
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="approach_timeout", enter_cooldown=True, immediate=False)
                return
            self._apply_approach_walk(
                scene,
                partner,
                max_speed=NUZZLE_APPROACH_SPEED_PX_PER_SEC,
                arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
            )
        elif scene.phase == "nuzzling":
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)

    # ------------------------------------------------------------------
    # Scene 4: Group Nap (挨着一起打盹)
    # ------------------------------------------------------------------

    def _try_start_group_nap_for(self, sleeper_id: str, sleeper_state: str, now: float) -> bool:
        if sleeper_id in self._group_nap_checked_ids:
            return False
        if not self.enabled or self.low_disturbance_mode:
            return False
        if self._active_scene is not None or self.is_in_cooldown(now):
            return False

        sleeper = self._get_window(sleeper_id)
        if sleeper is None or not self._is_window_eligible(sleeper_id, sleeper):
            return False
        if self._win_state(sleeper) not in NAP_TRIGGER_STATES:
            return False

        s_left, _, s_right, _ = self._win_body_bounds(sleeper)
        s_center = (s_left + s_right) * 0.5

        best: tuple[float, str, Any, float] | None = None
        for pid, win in self._iter_windows():
            if pid == sleeper_id:
                continue
            if not self._is_partner_idle(pid, win):
                continue
            if not self._same_screen(sleeper, win) or not self._same_ground_band(sleeper, win):
                continue
            approach_x = self._compute_contact_approach_x(
                win,
                sleeper,
                overlap_frac=GROUP_NAP_OVERLAP_FRAC,
            )
            if approach_x is None:
                continue
            p_left, _, p_right, _ = self._win_body_bounds(win)
            dist = abs(((p_left + p_right) * 0.5) - s_center)
            if best is None or dist < best[0]:
                best = (dist, pid, win, approach_x)

        if best is None:
            return False

        self._group_nap_checked_ids.add(sleeper_id)
        if self._rng.random() >= self._group_nap_probability:
            return False

        _, partner_id, partner_win, approach_x = best
        nap_state = "easter_sploot" if sleeper_state == "easter_sploot" else "sleep"
        nap_duration = self._rng.uniform(*self._group_nap_duration_range)
        scene = SocialScene(
            kind="group_nap",
            participants=(sleeper_id, partner_id),
            started_at=now,
            ends_at=now + GROUP_NAP_APPROACH_TIMEOUT_SEC,
            primary_id=sleeper_id,
            partner_id=partner_id,
            phase="approaching",
            approach_x=approach_x,
            nap_state=nap_state,
            nap_duration_sec=nap_duration,
        )
        self._active_scene = scene
        self._pause_autonomous(partner_id, partner_win)

        if abs(float(partner_win.x()) - approach_x) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX:
            self._enter_group_nap_sleeping_phase(scene, partner_win, now)
        else:
            self._apply_approach_walk(
                scene,
                partner_win,
                max_speed=GROUP_NAP_APPROACH_SPEED_PX_PER_SEC,
            )

        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _try_scan_group_nap(self, now: float) -> bool:
        for pid, win in self._iter_windows():
            state = self._win_state(win)
            if state not in NAP_TRIGGER_STATES:
                self._group_nap_checked_ids.discard(pid)
                continue
            if self._try_start_group_nap_for(pid, state, now):
                return True
        return False

    def _enter_group_nap_sleeping_phase(
        self,
        scene: SocialScene,
        partner_win: Any,
        now: float,
    ) -> None:
        scene.phase = "napping"
        scene.ends_at = now + scene.nap_duration_sec
        scene.last_speed_px_per_sec = 0.0
        self._clear_override(
            scene.partner_id,
            partner_win,
            wait_grounded_frame=False,
            resume_autonomous=False,
        )
        self._set_state_guarded(
            scene.partner_id,
            partner_win,
            scene.nap_state,
            autonomous_duration_sec=scene.nap_duration_sec + 1.0,
        )
        sleeper_win = self._get_window(scene.primary_id)
        if sleeper_win is not None:
            _, front_id = choose_z_front_for_nap(
                scene.primary_id,
                self._win_effective_scale(sleeper_win),
                scene.partner_id,
                self._win_effective_scale(partner_win),
            )
            front_win = self._get_window(front_id)
            if front_win is not None:
                self._raise_window(front_win)

    def _update_active_group_nap(self, scene: SocialScene, now: float) -> None:
        sleeper = self._get_window(scene.primary_id)
        partner = self._get_window(scene.partner_id)
        if sleeper is None or partner is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True, immediate=True)
            return

        if not self._is_window_eligible(scene.primary_id, sleeper):
            self._end_scene(
                now=now,
                reason="sleeper_unavailable",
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

        if self._win_state(sleeper) not in NAP_TRIGGER_STATES:
            self._end_scene(
                now=now,
                reason="primary_woke_up",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if not self._same_screen(sleeper, partner) or not self._same_ground_band(sleeper, partner):
            self._end_scene(now=now, reason="screen_changed", enter_cooldown=True, immediate=True)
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

        if scene.phase == "approaching":
            if scene.approach_x is None or abs(float(partner.x()) - scene.approach_x) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX:
                self._enter_group_nap_sleeping_phase(scene, partner, now)
                return
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="approach_timeout", enter_cooldown=True, immediate=False)
                return
            self._apply_approach_walk(
                scene,
                partner,
                max_speed=GROUP_NAP_APPROACH_SPEED_PX_PER_SEC,
            )
        elif scene.phase == "napping":
            if partner_state != scene.nap_state:
                self._end_scene(
                    now=now,
                    reason=f"partner_woke_{partner_state}",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=scene.partner_id,
                )
                return
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)

    # ------------------------------------------------------------------
    # Scene 5: Jealousy (吃醋生闷气)
    # ------------------------------------------------------------------

    def on_pet_patted(self, pet_id: str, now: float | None = None) -> bool:
        """Track head pats and trigger neglected-partner `jealousy` sulk, or cheer up a sulking cat."""
        t = self._resolve_now(now)
        if not self.enabled or self.low_disturbance_mode:
            return False

        # If the user pats the sulking cat, immediately cheer it up & hand control to pat()!
        scene = self._active_scene
        if scene is not None and scene.kind == "jealousy":
            if pet_id == scene.partner_id:
                self._pat_history.pop(pet_id, None)
                self._end_scene(
                    now=t,
                    reason="cheered_up",
                    enter_cooldown=True,
                    immediate=True,
                    acting_id=pet_id,
                )
                return False
            if pet_id == scene.primary_id:
                return True

        history = [ts for ts in self._pat_history.get(pet_id, []) if (t - ts) <= JEALOUSY_WINDOW_SEC]
        history.append(t)
        self._pat_history[pet_id] = history

        if len(history) < JEALOUSY_PAT_THRESHOLD:
            return False

        if self._active_scene is not None:
            return False

        patted_win = self._get_window(pet_id)
        if patted_win is None or not self._is_window_eligible(pet_id, patted_win):
            return False

        p_left, _, p_right, _ = self._win_body_bounds(patted_win)
        p_center = (p_left + p_right) * 0.5

        best: tuple[float, str, Any] | None = None
        for pid, win in self._iter_windows():
            if pid == pet_id:
                continue
            if not self._is_partner_idle(pid, win):
                continue
            if not self._same_screen(patted_win, win):
                continue
            o_left, _, o_right, _ = self._win_body_bounds(win)
            dist = abs(((o_left + o_right) * 0.5) - p_center)
            if best is None or dist < best[0]:
                best = (dist, pid, win)

        if best is None:
            return False

        self._pat_history[pet_id] = []
        _, partner_id, partner_win = best
        jealousy_scene = SocialScene(
            kind="jealousy",
            participants=(pet_id, partner_id),
            started_at=t,
            ends_at=t + JEALOUSY_SULK_DURATION_SEC,
            primary_id=pet_id,
            partner_id=partner_id,
            phase="sulking",
        )
        self._active_scene = jealousy_scene
        self._pause_autonomous(partner_id, partner_win)
        self._set_state_guarded(
            partner_id,
            partner_win,
            "sulk",
            auto_return_sec=JEALOUSY_SULK_DURATION_SEC + 0.5,
            autonomous_duration_sec=JEALOUSY_SULK_DURATION_SEC + 1.0,
        )
        self.scene_started.emit(jealousy_scene.kind, jealousy_scene.participants)
        return True

    def _update_active_jealousy(self, scene: SocialScene, now: float) -> None:
        primary = self._get_window(scene.primary_id)
        partner = self._get_window(scene.partner_id)
        if primary is None or partner is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True, immediate=True)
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
        if not self._is_window_eligible(scene.primary_id, primary):
            self._end_scene(
                now=now,
                reason="primary_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if self._win_state(partner) != "sulk":
            self._end_scene(
                now=now,
                reason=f"partner_state_{self._win_state(partner)}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return
        if now >= scene.ends_at:
            self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)

    # ------------------------------------------------------------------
    # Scene 6: Play Chase (高心情追跑玩耍)
    # ------------------------------------------------------------------

    def _try_scan_play_chase(self, now: float) -> bool:
        windows = self._iter_windows()
        if len(windows) < 2:
            return False

        candidates: list[tuple[str, Any, str, Any, str]] = []
        for i in range(len(windows)):
            id_a, win_a = windows[i]
            if not self._is_partner_idle(id_a, win_a):
                continue
            mood_a = self._win_mood(win_a)
            if mood_a is None or mood_a < PLAY_CHASE_MIN_MOOD:
                continue

            avail = self._win_screen_geometry(win_a)
            if float(avail.width()) < PLAY_CHASE_MIN_FLOOR_WIDTH_PX:
                continue

            for j in range(i + 1, len(windows)):
                id_b, win_b = windows[j]
                if not self._is_partner_idle(id_b, win_b):
                    continue
                mood_b = self._win_mood(win_b)
                if mood_b is None or mood_b < PLAY_CHASE_MIN_MOOD:
                    continue
                if not self._same_screen(win_a, win_b) or not self._same_ground_band(win_a, win_b):
                    continue

                a_left, _, a_right, _ = self._win_body_bounds(win_a)
                b_left, _, b_right, _ = self._win_body_bounds(win_b)
                room_left = min(a_left, b_left) - float(avail.left())
                room_right = float(avail.right() + 1) - max(a_right, b_right)
                direction = "walk_right" if room_right >= room_left else "walk_left"

                a_center = (a_left + a_right) * 0.5
                b_center = (b_left + b_right) * 0.5
                if direction == "walk_right":
                    leader_id, leader_win, chaser_id, chaser_win = (
                        (id_a, win_a, id_b, win_b) if a_center >= b_center else (id_b, win_b, id_a, win_a)
                    )
                else:
                    leader_id, leader_win, chaser_id, chaser_win = (
                        (id_a, win_a, id_b, win_b) if a_center <= b_center else (id_b, win_b, id_a, win_a)
                    )

                if self._leader_room_ahead(leader_win, direction) < 80.0:
                    alt_dir = "walk_left" if direction == "walk_right" else "walk_right"
                    leader_id, leader_win, chaser_id, chaser_win = chaser_id, chaser_win, leader_id, leader_win
                    if self._leader_room_ahead(leader_win, alt_dir) < 80.0:
                        continue
                    direction = alt_dir

                candidates.append((leader_id, leader_win, chaser_id, chaser_win, direction))

        if not candidates:
            return False
        if self._rng.random() >= self._play_chase_probability:
            return False

        leader_id, leader_win, chaser_id, chaser_win, direction = candidates[0]
        duration = self._rng.uniform(*self._play_chase_duration_range)
        avg_head_w = 0.5 * (self._win_head_width(leader_win) + self._win_head_width(chaser_win))
        scene = SocialScene(
            kind="play_chase",
            participants=(leader_id, chaser_id),
            started_at=now,
            ends_at=now + duration,
            primary_id=leader_id,
            partner_id=chaser_id,
            direction=direction,
            phase="chasing",
            target_gap_px=avg_head_w * 0.7,
        )
        self._active_scene = scene
        self._pause_autonomous(leader_id, leader_win)
        self._pause_autonomous(chaser_id, chaser_win)
        self._update_play_chase_overrides(scene, leader_win, chaser_win)
        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _update_play_chase_overrides(
        self,
        scene: SocialScene,
        leader: Any,
        chaser: Any,
    ) -> None:
        base_speed = self._estimate_walk_speed(leader)
        leader_speed = max(55.0, min(145.0, base_speed * PLAY_CHASE_SPEED_MULTIPLIER))
        avail = self._win_screen_geometry(leader)
        if scene.direction == "walk_right":
            leader_target = float(max(avail.left(), avail.right() + 1 - leader.width()))
        else:
            leader_target = float(avail.left())

        self._set_walk_override(
            scene.primary_id,
            leader,
            scene.direction,
            leader_speed,
            leader_target,
        )

        desired_x, forward_dist = self._compute_follow_target(
            leader,
            chaser,
            scene.direction,
            scene.target_gap_px,
        )
        chaser_speed = (
            min(150.0, leader_speed * 1.05)
            if forward_dist > 16.0
            else max(FOLLOW_MIN_SPEED_PX_PER_SEC, leader_speed * 0.8)
        )
        scene.last_speed_px_per_sec = chaser_speed
        scene.last_target_x = desired_x
        self._set_walk_override(
            scene.partner_id,
            chaser,
            scene.direction,
            chaser_speed,
            desired_x,
        )

    def _finish_play_chase_flop(
        self,
        scene: SocialScene,
        leader: Any,
        chaser: Any,
        now: float,
    ) -> None:
        flop_pose = self._rng.choice(("easter_sploot", "easter_belly"))
        for pid, win in ((scene.primary_id, leader), (scene.partner_id, chaser)):
            self._clear_override(pid, win, wait_grounded_frame=False, resume_autonomous=False)
            chosen = flop_pose
            manifest = getattr(win, "manifest", None)
            if manifest is not None and callable(getattr(manifest, "has_state", None)):
                if not manifest.has_state(chosen):
                    alt = "easter_belly" if chosen == "easter_sploot" else "easter_sploot"
                    chosen = alt if manifest.has_state(alt) else "stand"
            self._set_state_guarded(pid, win, chosen)
        self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)

    def _enter_play_fight_sparring_phase(
        self,
        scene: SocialScene,
        primary_win: Any,
        partner_win: Any,
        now: float,
        *,
        allow_duo: bool = True,
    ) -> None:
        if allow_duo and self._try_launch_duo_easter(
            scene,
            "duo_wrestle",
            primary_win,
            partner_win,
            now,
            duration_sec=PLAY_FIGHT_DURATION_SEC,
        ):
            return

        scene.phase = "sparring"
        scene.ends_at = now + PLAY_FIGHT_DURATION_SEC
        scene.last_speed_px_per_sec = 0.0
        scene.z_front_is_primary = False
        scene.next_z_toggle_at = now + PLAY_FIGHT_Z_TOGGLE_SEC

        self._clear_override(
            scene.primary_id,
            primary_win,
            wait_grounded_frame=False,
            resume_autonomous=False,
        )
        self._clear_override(
            scene.partner_id,
            partner_win,
            wait_grounded_frame=False,
            resume_autonomous=False,
        )
        self._apply_facing_each_other(primary_win, partner_win)
        self._raise_window(partner_win)
        self._spawn_sparks_safe(partner_win, count=3)

        for pid, win in ((scene.primary_id, primary_win), (scene.partner_id, partner_win)):
            fight_state = "play_fight" if self._win_has_state(win, "play_fight") else "patpat"
            self._set_state_guarded(
                pid,
                win,
                fight_state,
                autonomous_duration_sec=PLAY_FIGHT_DURATION_SEC + 1.0,
            )

    def _step_sparring_z_order(
        self,
        scene: SocialScene,
        primary_win: Any,
        partner_win: Any,
        now: float,
    ) -> None:
        if scene.next_z_toggle_at is not None and now >= scene.next_z_toggle_at:
            scene.z_front_is_primary = not scene.z_front_is_primary
            scene.next_z_toggle_at = now + PLAY_FIGHT_Z_TOGGLE_SEC
            front_win = primary_win if scene.z_front_is_primary else partner_win
            self._raise_window(front_win)
            self._spawn_sparks_safe(front_win, count=3)

    def _update_active_play_chase(self, scene: SocialScene, now: float) -> None:
        if scene.phase == "duo_easter":
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)
            return

        leader = self._get_window(scene.primary_id)
        chaser = self._get_window(scene.partner_id)
        if leader is None or chaser is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True, immediate=True)
            return

        if not self._is_window_eligible(scene.primary_id, leader):
            self._end_scene(
                now=now,
                reason="leader_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if not self._is_window_eligible(scene.partner_id, chaser):
            self._end_scene(
                now=now,
                reason="chaser_unavailable",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return

        if not self._same_screen(leader, chaser) or not self._same_ground_band(leader, chaser):
            self._end_scene(now=now, reason="screen_changed", enter_cooldown=True, immediate=True)
            return

        if scene.phase == "spar_approach":
            if (
                scene.approach_x is None
                or abs(float(chaser.x()) - scene.approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX
            ):
                self._enter_play_fight_sparring_phase(scene, leader, chaser, now)
                return
            if now >= scene.ends_at:
                self._finish_play_chase_flop(scene, leader, chaser, now)
                return
            self._apply_approach_walk(
                scene,
                chaser,
                max_speed=PLAY_FIGHT_APPROACH_SPEED_PX_PER_SEC,
                arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
            )
            return

        if scene.phase == "sparring":
            self._step_sparring_z_order(scene, leader, chaser, now)
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)
            return

        if (
            now >= scene.ends_at
            or self._leader_room_ahead(leader, scene.direction) <= PLAY_CHASE_EDGE_STOP_MARGIN_PX
        ):
            if self._rng.random() < self._play_chase_spar_probability:
                approach_x = self._compute_contact_approach_x(
                    chaser,
                    leader,
                    overlap_frac=PLAY_FIGHT_OVERLAP_FRAC,
                )
                if approach_x is not None:
                    self._clear_override(
                        scene.primary_id,
                        leader,
                        wait_grounded_frame=False,
                        resume_autonomous=False,
                    )
                    if self._win_state(leader) != "stand":
                        self._set_state_guarded(scene.primary_id, leader, "stand")
                    scene.approach_x = approach_x
                    if abs(float(chaser.x()) - approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX:
                        self._enter_play_fight_sparring_phase(scene, leader, chaser, now)
                    else:
                        scene.phase = "spar_approach"
                        scene.ends_at = now + PLAY_FIGHT_APPROACH_TIMEOUT_SEC
                        self._apply_approach_walk(
                            scene,
                            chaser,
                            max_speed=PLAY_FIGHT_APPROACH_SPEED_PX_PER_SEC,
                            arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
                        )
                    return
            self._finish_play_chase_flop(scene, leader, chaser, now)
            return

        self._update_play_chase_overrides(scene, leader, chaser)

    # ------------------------------------------------------------------
    # Scene 8: Play Fight (面对面打闹 · 近距离高心情 / 手动彩蛋)
    # ------------------------------------------------------------------

    def _try_scan_play_fight(self, now: float) -> bool:
        windows = self._iter_windows()
        if len(windows) < 2:
            return False

        best: tuple[float, str, Any, str, Any, float] | None = None
        for i in range(len(windows)):
            id_a, win_a = windows[i]
            if not self._is_partner_idle(id_a, win_a):
                continue
            mood_a = self._win_mood(win_a)
            if mood_a is None or mood_a < PLAY_CHASE_MIN_MOOD:
                continue
            avail = self._win_screen_geometry(win_a)
            if float(avail.width()) < PLAY_CHASE_MIN_FLOOR_WIDTH_PX:
                continue
            a_left, _, a_right, _ = self._win_body_bounds(win_a)
            a_center = (a_left + a_right) * 0.5

            for j in range(i + 1, len(windows)):
                id_b, win_b = windows[j]
                if not self._is_partner_idle(id_b, win_b):
                    continue
                mood_b = self._win_mood(win_b)
                if mood_b is None or mood_b < PLAY_CHASE_MIN_MOOD:
                    continue
                if not self._same_screen(win_a, win_b) or not self._same_ground_band(win_a, win_b):
                    continue
                b_left, _, b_right, _ = self._win_body_bounds(win_b)
                b_center = (b_left + b_right) * 0.5
                dist = abs(a_center - b_center)
                max_trigger_dist = max(
                    NUZZLE_TRIGGER_DIST_PX,
                    0.5 * ((a_right - a_left) + (b_right - b_left)) + 142.0,
                )
                if dist > max_trigger_dist:
                    continue
                approach_x = self._compute_contact_approach_x(
                    win_b,
                    win_a,
                    overlap_frac=PLAY_FIGHT_OVERLAP_FRAC,
                )
                if approach_x is None:
                    continue
                if best is None or dist < best[0]:
                    best = (dist, id_a, win_a, id_b, win_b, approach_x)

        if best is None:
            return False
        if self._rng.random() >= self._play_fight_probability:
            return False

        _, primary_id, primary_win, partner_id, partner_win, approach_x = best
        return self._start_play_fight_scene(
            primary_id,
            primary_win,
            partner_id,
            partner_win,
            approach_x,
            now,
            allow_duo=True,
        )

    def _start_play_fight_scene(
        self,
        primary_id: str,
        primary_win: Any,
        partner_id: str,
        partner_win: Any,
        approach_x: float,
        now: float,
        *,
        allow_duo: bool = True,
    ) -> bool:
        scene = SocialScene(
            kind="play_fight",
            participants=(primary_id, partner_id),
            started_at=now,
            ends_at=now + PLAY_FIGHT_APPROACH_TIMEOUT_SEC,
            primary_id=primary_id,
            partner_id=partner_id,
            phase="approaching",
            approach_x=approach_x,
        )
        self._active_scene = scene
        self._pause_autonomous(primary_id, primary_win)
        self._pause_autonomous(partner_id, partner_win)
        if self._win_state(primary_win) in WALK_STATES:
            self._clear_override(
                primary_id,
                primary_win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )
            if self._win_state(primary_win) != "stand":
                self._set_state_guarded(primary_id, primary_win, "stand")

        if abs(float(partner_win.x()) - approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX:
            self._enter_play_fight_sparring_phase(
                scene, primary_win, partner_win, now, allow_duo=allow_duo
            )
        else:
            self._apply_approach_walk(
                scene,
                partner_win,
                max_speed=PLAY_FIGHT_APPROACH_SPEED_PX_PER_SEC,
                arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
            )

        self.scene_started.emit(scene.kind, scene.participants)
        return True

    def _update_active_play_fight(self, scene: SocialScene, now: float) -> None:
        if scene.phase == "duo_easter":
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)
            return

        primary = self._get_window(scene.primary_id)
        partner = self._get_window(scene.partner_id)
        if primary is None or partner is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True, immediate=True)
            return

        if not self._is_window_eligible(scene.primary_id, primary):
            self._end_scene(
                now=now,
                reason="primary_unavailable",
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
        if not self._same_screen(primary, partner) or not self._same_ground_band(primary, partner):
            self._end_scene(now=now, reason="screen_changed", enter_cooldown=True, immediate=True)
            return

        p_state = self._win_state(primary)
        q_state = self._win_state(partner)
        allowed_hard = {"play_fight", "patpat"} if scene.phase == "sparring" else set()
        if p_state in HARD_INTERRUPT_STATES and p_state not in allowed_hard:
            self._end_scene(
                now=now,
                reason=f"primary_state_{p_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.primary_id,
            )
            return
        if q_state in HARD_INTERRUPT_STATES and q_state not in allowed_hard:
            self._end_scene(
                now=now,
                reason=f"partner_state_{q_state}",
                enter_cooldown=True,
                immediate=True,
                acting_id=scene.partner_id,
            )
            return

        if scene.phase == "approaching":
            if (
                scene.approach_x is None
                or abs(float(partner.x()) - scene.approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX
            ):
                self._enter_play_fight_sparring_phase(scene, primary, partner, now)
                return
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="approach_timeout", enter_cooldown=True, immediate=False)
                return
            self._apply_approach_walk(
                scene,
                partner,
                max_speed=PLAY_FIGHT_APPROACH_SPEED_PX_PER_SEC,
                arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
            )
        elif scene.phase == "sparring":
            self._step_sparring_z_order(scene, primary, partner, now)
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)

    # ------------------------------------------------------------------
    # Manual Trigger: Dual-Cat Interaction / Duo Easter Egg
    # ------------------------------------------------------------------

    def trigger_manual_duo_interaction(
        self,
        pet_id: str,
        now: float | None = None,
        *,
        preferred_duo_key: str | None = None,
    ) -> bool:
        """Manually trigger the best dual-cat interaction: Plan 2 Duo Easter or Plan 1 overlap."""
        t = self._resolve_now(now)
        if not self.enabled or self.low_disturbance_mode:
            return False

        if self._active_scene is not None:
            self._end_scene(
                now=t,
                reason="manual_duo_override",
                enter_cooldown=False,
                immediate=True,
            )

        windows = self._iter_windows()
        if len(windows) < 2:
            return False

        primary_win = self._get_window(pet_id)
        primary_id = pet_id
        if primary_win is None or not self._is_window_eligible(primary_id, primary_win):
            chosen = next(
                ((pid, win) for pid, win in windows if self._is_window_eligible(pid, win)),
                None,
            )
            if chosen is None:
                return False
            primary_id, primary_win = chosen

        p_left, _, p_right, _ = self._win_body_bounds(primary_win)
        p_center = (p_left + p_right) * 0.5

        best_partner: tuple[int, float, str, Any] | None = None
        for pid, win in windows:
            if pid == primary_id:
                continue
            if not self._is_window_eligible(pid, win):
                continue
            if not self._same_screen(primary_win, win):
                continue
            o_left, _, o_right, _ = self._win_body_bounds(win)
            dist = abs(((o_left + o_right) * 0.5) - p_center)
            band_penalty = 0 if self._same_ground_band(primary_win, win) else 1
            cand = (band_penalty, dist, pid, win)
            if best_partner is None or cand < best_partner:
                best_partner = cand

        if best_partner is None:
            return False

        _, _, partner_id, partner_win = best_partner

        # Plan 2: Try combined Duo Easter overlay if scales pass strict 0.85..1.15 guard.
        duo_manifest = getattr(self.pet_manager, "duo_manifest", None)
        if duo_manifest is not None and callable(getattr(self.pet_manager, "start_duo_easter_scene", None)):
            preferred_keys = [
                key for key in ("duo_groom", "duo_wrestle", "duo_meal") if duo_manifest.has_scene(key)
            ]
            if preferred_keys:
                if preferred_duo_key and preferred_duo_key in preferred_keys:
                    duo_key = preferred_duo_key
                else:
                    duo_key = self._rng.choice(preferred_keys)
                kind_map = {
                    "duo_groom": "nuzzle",
                    "duo_wrestle": "play_fight",
                    "duo_meal": "feed_spectate",
                }
                scene = SocialScene(
                    kind=kind_map.get(duo_key, "nuzzle"),
                    participants=(primary_id, partner_id),
                    started_at=t,
                    ends_at=t + DUO_SCENE_DEFAULT_DURATION_SEC + 0.5,
                    primary_id=primary_id,
                    partner_id=partner_id,
                    phase="approaching",
                )
                if self._try_launch_duo_easter(
                    scene,
                    duo_key,
                    primary_win,
                    partner_win,
                    t,
                    duration_sec=DUO_SCENE_DEFAULT_DURATION_SEC,
                    force=True,
                ):
                    self._active_scene = scene
                    self._pause_autonomous(primary_id, primary_win)
                    self._pause_autonomous(partner_id, partner_win)
                    self.scene_started.emit(scene.kind, scene.participants)
                    return True

        # Plan 1 fallback: contact-aligned nuzzle or play_fight works for ANY 1%-200% scale combo!
        fallback_kind_map = {
            "duo_groom": "nuzzle",
            "duo_wrestle": "play_fight",
        }
        kind = fallback_kind_map.get(preferred_duo_key or "", self._rng.choice(("nuzzle", "play_fight")))
        overlap = NUZZLE_OVERLAP_FRAC if kind == "nuzzle" else PLAY_FIGHT_OVERLAP_FRAC
        approach_x = self._compute_contact_approach_x(partner_win, primary_win, overlap_frac=overlap)
        if approach_x is None:
            return False

        if kind == "play_fight":
            return self._start_play_fight_scene(
                primary_id,
                primary_win,
                partner_id,
                partner_win,
                approach_x,
                t,
                allow_duo=False,
            )

        scene = SocialScene(
            kind="nuzzle",
            participants=(primary_id, partner_id),
            started_at=t,
            ends_at=t + NUZZLE_APPROACH_TIMEOUT_SEC,
            primary_id=primary_id,
            partner_id=partner_id,
            phase="approaching",
            approach_x=approach_x,
        )
        self._active_scene = scene
        self._pause_autonomous(primary_id, primary_win)
        self._pause_autonomous(partner_id, partner_win)
        if self._win_state(primary_win) in WALK_STATES:
            self._clear_override(
                primary_id,
                primary_win,
                wait_grounded_frame=False,
                resume_autonomous=False,
            )
            if self._win_state(primary_win) != "stand":
                self._set_state_guarded(primary_id, primary_win, "stand")

        if abs(float(partner_win.x()) - approach_x) <= NUZZLE_ARRIVE_TOLERANCE_PX:
            self._enter_nuzzle_purring_phase(
                scene, primary_win, partner_win, t, allow_duo=False
            )
        else:
            self._apply_approach_walk(
                scene,
                partner_win,
                max_speed=NUZZLE_APPROACH_SPEED_PX_PER_SEC,
                arrive_tol=NUZZLE_ARRIVE_TOLERANCE_PX,
            )
        self.scene_started.emit(scene.kind, scene.participants)
        return True

    # ------------------------------------------------------------------
    # Scene 7: Peek Play (捉迷藏找伙伴)
    # ------------------------------------------------------------------

    @classmethod
    def _compute_peek_play_approach_x(cls, partner: Any, hidden_win: Any, anchor: str) -> float:
        avail = cls._win_screen_geometry(partner)
        avail_left = float(avail.left())
        avail_right = float(avail.right() + 1)
        min_x = avail_left
        max_x = max(avail_left, avail_right - float(partner.width()))

        p_left, _, p_right, _ = cls._win_body_bounds(partner)
        p_x = float(partner.x())
        p_left_offset = p_left - p_x
        p_right_offset = p_right - p_x

        head_w = max(cls._win_head_width(partner), cls._win_head_width(hidden_win))
        inward_px = PEEK_PLAY_INWARD_HEAD_RATIO * head_w

        if anchor == EDGE_ANCHOR_LEFT:
            raw_x = (avail_left + inward_px) - p_left_offset
        else:
            raw_x = (avail_right - inward_px) - p_right_offset
        return max(min_x, min(max_x, raw_x))

    def _try_scan_peek_play(self, now: float) -> bool:
        if self.low_disturbance_mode:
            return False
        windows = self._iter_windows()
        if len(windows) < 2:
            return False

        for hidden_id, hidden_win in windows:
            if not self._is_edge_hidden_peek_target(hidden_id, hidden_win):
                continue

            anchor = self._win_hide_anchor(hidden_win)
            if anchor not in (EDGE_ANCHOR_LEFT, EDGE_ANCHOR_RIGHT):
                avail = self._win_screen_geometry(hidden_win)
                mid_x = float(avail.left()) + float(avail.width()) * 0.5
                anchor = EDGE_ANCHOR_LEFT if float(hidden_win.x()) < mid_x else EDGE_ANCHOR_RIGHT

            best_partner: tuple[float, str, Any, float] | None = None
            for pid, win in windows:
                if pid == hidden_id:
                    continue
                if not self._is_partner_idle(pid, win):
                    continue
                if not self._same_screen(hidden_win, win):
                    continue
                approach_x = self._compute_peek_play_approach_x(win, hidden_win, anchor)
                dist = abs(float(win.x()) - approach_x)
                if best_partner is None or dist < best_partner[0]:
                    best_partner = (dist, pid, win, approach_x)

            if best_partner is None:
                continue
            if self._rng.random() >= self._peek_play_probability:
                return False

            _, partner_id, partner_win, approach_x = best_partner
            scene = SocialScene(
                kind="peek_play",
                participants=(hidden_id, partner_id),
                started_at=now,
                ends_at=now + PEEK_PLAY_APPROACH_TIMEOUT_SEC,
                primary_id=hidden_id,
                partner_id=partner_id,
                phase="approaching",
                approach_x=approach_x,
                peek_anchor=anchor,
            )
            self._active_scene = scene
            self._pause_autonomous(partner_id, partner_win)

            if abs(float(partner_win.x()) - approach_x) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX:
                self._enter_peek_play_peeking_phase(scene, hidden_win, partner_win, now)
            else:
                self._apply_approach_walk(
                    scene,
                    partner_win,
                    max_speed=PEEK_PLAY_APPROACH_SPEED_PX_PER_SEC,
                )

            self.scene_started.emit(scene.kind, scene.participants)
            return True
        return False

    def _enter_peek_play_peeking_phase(
        self,
        scene: SocialScene,
        hidden_win: Any,
        partner_win: Any,
        now: float,
    ) -> None:
        scene.phase = "peeking"
        scene.ends_at = now + PEEK_PLAY_PAUSE_SEC
        scene.last_speed_px_per_sec = 0.0
        self._clear_override(
            scene.partner_id,
            partner_win,
            wait_grounded_frame=False,
            resume_autonomous=False,
        )
        if self._win_state(partner_win) != "stand":
            self._set_state_guarded(
                scene.partner_id,
                partner_win,
                "stand",
                autonomous_duration_sec=PEEK_PLAY_PAUSE_SEC + 1.0,
            )
        peek_fn = getattr(hidden_win, "peek_from_edge", None)
        if callable(peek_fn):
            self._internal_state_guard.add(scene.primary_id)
            try:
                try:
                    peek_fn(auto_tuck_ms=0)
                except TypeError:
                    peek_fn()
            finally:
                self._internal_state_guard.discard(scene.primary_id)

    def _update_active_peek_play(self, scene: SocialScene, now: float) -> None:
        hidden_win = self._get_window(scene.primary_id)
        partner = self._get_window(scene.partner_id)
        if hidden_win is None or partner is None:
            self._end_scene(now=now, reason="participant_missing", enter_cooldown=True, immediate=True)
            return

        if not self._is_edge_hidden_peek_target(scene.primary_id, hidden_win):
            self._end_scene(
                now=now,
                reason="hidden_unavailable",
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
        if not self._same_screen(hidden_win, partner):
            self._end_scene(now=now, reason="screen_changed", enter_cooldown=True, immediate=True)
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

        if scene.phase == "approaching":
            if scene.approach_x is None or abs(float(partner.x()) - scene.approach_x) <= FEED_SPECTATE_ARRIVE_TOLERANCE_PX:
                self._enter_peek_play_peeking_phase(scene, hidden_win, partner, now)
                return
            if now >= scene.ends_at:
                self._end_scene(now=now, reason="approach_timeout", enter_cooldown=True, immediate=False)
                return
            self._apply_approach_walk(
                scene,
                partner,
                max_speed=PEEK_PLAY_APPROACH_SPEED_PX_PER_SEC,
            )
        elif scene.phase == "peeking":
            if now >= scene.ends_at:
                recall_fn = getattr(hidden_win, "recall_from_hide", None)
                if callable(recall_fn):
                    self._internal_state_guard.add(scene.primary_id)
                    try:
                        try:
                            recall_fn(emit_interaction=False)
                        except TypeError:
                            recall_fn()
                    finally:
                        self._internal_state_guard.discard(scene.primary_id)
                self._end_scene(now=now, reason="completed", enter_cooldown=True, immediate=False)

    # ------------------------------------------------------------------
    # Deterministic Main Tick
    # ------------------------------------------------------------------

    def tick(self, dt: float = 0.25, now: float | None = None) -> SocialScene | None:
        """Deterministic scan and update tick for all 7 dual-cat social scenes."""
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
            kind = self._active_scene.kind
            if kind == "follow_walk":
                self._update_active_follow_walk(self._active_scene, t)
            elif kind == "feed_spectate":
                self._update_active_feed_spectate(self._active_scene, t)
            elif kind == "nuzzle":
                self._update_active_nuzzle(self._active_scene, t)
            elif kind == "group_nap":
                self._update_active_group_nap(self._active_scene, t)
            elif kind == "jealousy":
                self._update_active_jealousy(self._active_scene, t)
            elif kind == "play_chase":
                self._update_active_play_chase(self._active_scene, t)
            elif kind == "play_fight":
                self._update_active_play_fight(self._active_scene, t)
            elif kind == "peek_play":
                self._update_active_peek_play(self._active_scene, t)
            return self._active_scene

        if not self.is_in_cooldown(t):
            late_night = self._is_late_night()
            if self._try_scan_follow_walk(t):
                return self._active_scene
            if self._try_scan_group_nap(t):
                return self._active_scene
            if self._try_scan_peek_play(t):
                return self._active_scene
            if not late_night and self._try_scan_play_fight(t):
                return self._active_scene
            if self._try_scan_nuzzle(t):
                return self._active_scene
            if not late_night:
                self._try_scan_play_chase(t)

        return self._active_scene
