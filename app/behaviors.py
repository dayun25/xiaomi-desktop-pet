"""Autonomous behavior scheduling and XiaoMi Chinese speech bubble lines."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from app.context_awareness import DayPeriod, adjust_behavior_weights, classify_day_period
from app.models import EASTER_STATE_NAMES, PetState

BUBBLE_LINES: dict[str, tuple[str, ...]] = {
    "pat": (
        "呼噜噜~ 好舒服呀",
        "蹭蹭你的手心~",
        "小咪最喜欢被顺毛啦",
        "再多摸两下嘛~",
        "眯起眼睛享受中…",
    ),
    "feed_fish": (
        "小鱼干！咔嚓咔嚓~",
        "真香呀，小咪干饭时间！",
        "谢谢投喂小鱼干~",
    ),
    "feed_treat": (
        "是猫条！舔舔舔~",
        "小咪最爱的猫条到啦！",
        "好吃到尾巴都在晃~",
    ),
    "feed_cucumber": (
        "清脆黄瓜粒！咔滋咔滋~",
        "小咪嚼黄瓜粒好开心！",
        "脆脆甜甜的黄瓜粒真清爽~",
    ),
    "beg": (
        "喵呜？在吃什么好吃的，给小咪分一口嘛~",
        "守在旁边眼巴巴等着小零食…",
    ),
    "groom": (
        "舔舔小爪子，把自己洗得香喷喷~",
        "饭后认真理毛中…",
    ),
    "play_fight": (
        "接招！猫猫拳出击~",
        "来玩扑腾摔跤呀！",
    ),
    "feed": (
        "啊呜啊呜，吃饱饱~",
        "小咪开心干饭中~",
    ),
    "drag": (
        "诶诶？小咪浮起来了！",
        "轻一点拎人家嘛~",
        "要带小咪去哪儿呀？",
    ),
    "fall": (
        "安全着陆！猫猫体操满分~",
        "喵呜，四脚稳稳着地",
        "落地成功，抖抖毛~",
    ),
    "sulk": (
        "摔了一下，背过去不理你两秒钟…",
        "哼，小咪有点委屈，摸摸才好",
        "空降太高啦！我要生一会儿小脾气",
    ),
    "hungry": (
        "肚子咕噜噜响了…想吃小鱼干",
        "有点饿了，先趴着省点力气~",
        "悄悄瞄一眼小鱼干罐子…",
    ),
    "easter_sploot": (
        "地板凉凉的，大字趴最舒服~",
        "变成一块摊平的小咪地毯",
    ),
    "easter_belly": (
        "翻个肚皮，今天心情特别好~",
        "雪白肚皮只给最信任的人看哦",
    ),
    "easter_pillow": (
        "枕着樱桃小枕头眯一会儿~",
        "小枕头刚刚好托住下巴~",
    ),
    "pomodoro_start": (
        "番茄钟开始啦，小咪乖乖陪你专注~",
    ),
    "pomodoro_work_done": (
        "专注时间到啦！伸个懒腰，休息一会儿吧~",
    ),
    "pomodoro_break_done": (
        "休息结束啦，和小咪一起继续加油~",
    ),
    "water_reminder": (
        "坐好久啦，起来喝口温水吧~",
        "小咪提醒：吨吨喝水时间到！",
        "歇一歇眼睛，顺便喝杯水呀~",
    ),
    "recall": (
        "小咪回来啦，就在右下角陪你~",
    ),
}

HIGH_FALL_THRESHOLD_PX = 260.0
HIGH_FALL_SULK_PROBABILITY = 0.30

# Block 00 minute-scale autonomous companionship rhythm ranges (seconds)
STAND_DURATION_RANGE: tuple[float, float] = (90.0, 210.0)
WALK_DURATION_RANGE: tuple[float, float] = (8.0, 20.0)
REST_DURATION_RANGE: tuple[float, float] = (120.0, 300.0)
SLEEP_DURATION_RANGE: tuple[float, float] = (180.0, 420.0)
SULK_DURATION_SEC: float = 2.0

REST_STATE_NAMES: tuple[str, ...] = EASTER_STATE_NAMES
WALK_STATE_NAMES: tuple[str, ...] = ("walk_left", "walk_right")
TRANSIENT_ACTION_STATES: tuple[str, ...] = ("patpat", "feed", "sulk", "drag", "fall")

HUNGER_LOW_THRESHOLD = 35
MOOD_HIGH_THRESHOLD = 80
DEFAULT_WALK_SPEED_PX_S = 45.0


@dataclass(frozen=True)
class BehaviorDecision:
    """Output of an autonomous scheduling tick."""

    next_state: str
    duration_sec: float
    bubble_text: str | None = None
    target_x: float | None = None
    extend_current: bool = False


@dataclass(frozen=True)
class SimulationRecord:
    """Single logged state interval produced by simulate_single_cat()."""

    start_sec: float
    end_sec: float
    state: str
    reason: str
    x: float
    extended: bool = False

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def affection_response_level(pet_state: PetState) -> int:
    """Map pet affection to player-interaction response richness level (1..3)."""
    affection = int(getattr(pet_state, "affection", 0))
    if affection >= 80:
        return 3
    if affection >= 30:
        return 2
    return 1


def resolve_missed_expiry(now: float, next_expiry_at: float) -> bool:
    """Return True if an autonomous schedule is due; callers execute at most ONE decision."""
    return (
        math.isfinite(now)
        and math.isfinite(next_expiry_at)
        and float(now) >= float(next_expiry_at)
    )


def resolve_walk_edge_arrival(
    state: str,
    x: float,
    width: float,
    min_x: float,
    max_x: float,
    rng: random.Random | None = None,
    *,
    available_states: Iterable[str] | None = None,
) -> tuple[str, float]:
    """Clamp x to screen bounds; on hitting an edge, settle into stand/easter_sploot instead of bouncing."""
    right_limit = float(max(min_x, max_x - width))
    left_limit = float(min_x)

    hit_left = state == "walk_left" and x <= left_limit
    hit_right = state == "walk_right" and x >= right_limit
    if not (hit_left or hit_right):
        clamped_x = max(left_limit, min(right_limit, float(x)))
        return state, clamped_x

    clamped_x = left_limit if hit_left else right_limit
    avail_set = set(available_states) if available_states is not None else None
    can_stand = avail_set is None or "stand" in avail_set
    can_sploot = avail_set is None or "easter_sploot" in avail_set

    if can_stand and can_sploot:
        picker = rng if rng is not None else random.Random()
        chosen = picker.choices(("stand", "easter_sploot"), weights=(0.55, 0.45), k=1)[0]
        return chosen, clamped_x
    if can_sploot:
        return "easter_sploot", clamped_x
    if can_stand:
        return "stand", clamped_x
    return state, clamped_x


class BehaviorScheduler:
    """Pure-logic autonomous state & speech scheduler for desktop cats (Block 00)."""

    def __init__(
        self,
        available_states: Iterable[str] | None = None,
        rng: random.Random | None = None,
        pet_name: str = "小咪",
        clock: Callable[[], float] | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._available: set[str] | None = (
            set(available_states) if available_states is not None else None
        )
        self.rng = rng if rng is not None else random.Random()
        self.pet_name = pet_name.strip() if isinstance(pet_name, str) and pet_name.strip() else "小咪"
        self.clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._now_provider: Callable[[], datetime] | None = now_provider

    def _resolve_day_period(
        self,
        *,
        now: datetime | None = None,
        day_period: DayPeriod | None = None,
    ) -> DayPeriod:
        if day_period is not None:
            return day_period
        current = now if now is not None else (
            self._now_provider() if self._now_provider is not None else None
        )
        return classify_day_period(current)

    def _is_available(self, state_name: str) -> bool:
        return self._available is None or state_name in self._available

    def _fallback_rest_state(self, preferred: str | None = None) -> str | None:
        """Resolve an available rest pose, preferring sploot or the current rest pose."""
        order: list[str] = []
        if preferred and preferred in REST_STATE_NAMES:
            order.append(preferred)
        for name in REST_STATE_NAMES:
            if name not in order:
                order.append(name)
        for candidate in order:
            if self._is_available(candidate):
                return candidate
        if self._is_available("sleep"):
            return "sleep"
        if self._is_available("stand"):
            return "stand"
        return None

    def pick_line(self, category: str) -> str:
        """Pick a natural Chinese speech line for the given category."""
        lines = BUBBLE_LINES.get(category) or BUBBLE_LINES["pat"]
        chosen = self.rng.choice(lines)
        if self.pet_name != "小咪":
            return chosen.replace("小咪", self.pet_name)
        return chosen

    def choose_easter_egg(self) -> tuple[str, str]:
        """Choose an available photo easter egg state and matching speech line."""
        candidates = [name for name in EASTER_STATE_NAMES if self._is_available(name)]
        if not candidates:
            fallback = "sleep" if self._is_available("sleep") else "stand"
            return fallback, self.pick_line("easter_pillow")
        chosen = self.rng.choice(candidates)
        return chosen, self.pick_line(chosen)

    def sample_duration(self, state_name: str) -> float:
        """Sample a Block 00 duration in seconds for the given state."""
        if state_name in WALK_STATE_NAMES:
            return self.rng.uniform(*WALK_DURATION_RANGE)
        if state_name in REST_STATE_NAMES:
            return self.rng.uniform(*REST_DURATION_RANGE)
        if state_name == "sleep":
            return self.rng.uniform(*SLEEP_DURATION_RANGE)
        if state_name == "sulk":
            return SULK_DURATION_SEC
        return self.rng.uniform(*STAND_DURATION_RANGE)

    def candidate_weights(
        self,
        current_state: str,
        pet_state: PetState,
        *,
        min_x: float | None = None,
        max_x: float | None = None,
        current_x: float | None = None,
        width: float | None = None,
        now_dt: datetime | None = None,
        day_period: DayPeriod | None = None,
    ) -> dict[str, float]:
        """Compute finite successor weights for current_state given PetState and optional walk room."""
        is_hungry = pet_state.hunger < HUNGER_LOW_THRESHOLD
        is_happy = pet_state.mood >= MOOD_HIGH_THRESHOLD
        period = self._resolve_day_period(now=now_dt, day_period=day_period)

        if current_state in TRANSIENT_ACTION_STATES:
            return {"stand": 1.0} if self._is_available("stand") else self._fallback_any_weights()

        if current_state in WALK_STATE_NAMES:
            rest_state = self._fallback_rest_state("easter_sploot")
            if is_hungry:
                raw = {"stand": 0.48, "easter_sploot": 0.52}
            elif is_happy:
                raw = {"stand": 0.62, "easter_sploot": 0.38}
            else:
                raw = {"stand": 0.65, "easter_sploot": 0.35}
            weights: dict[str, float] = {}
            if self._is_available("stand"):
                weights["stand"] = raw["stand"]
            if rest_state is not None:
                weights[rest_state] = weights.get(rest_state, 0.0) + raw["easter_sploot"]
            adjusted = {s: w for s, w in adjust_behavior_weights(weights, period).items() if w > 0.0}
            return adjusted or self._fallback_any_weights()

        if current_state in REST_STATE_NAMES:
            if is_hungry:
                stay_w, sleep_w, stand_w = 0.35, 0.45, 0.20
            elif is_happy:
                stay_w, sleep_w, stand_w = 0.35, 0.25, 0.40
            else:
                stay_w, sleep_w, stand_w = 0.35, 0.35, 0.30
            keep_pose = current_state if self._is_available(current_state) else self._fallback_rest_state()
            weights = {}
            if keep_pose is not None:
                weights[keep_pose] = weights.get(keep_pose, 0.0) + stay_w
            if self._is_available("sleep"):
                weights["sleep"] = weights.get("sleep", 0.0) + sleep_w
            if self._is_available("stand"):
                weights["stand"] = weights.get("stand", 0.0) + stand_w
            adjusted = {s: w for s, w in adjust_behavior_weights(weights, period).items() if w > 0.0}
            return adjusted or self._fallback_any_weights()

        if current_state == "sleep":
            if is_hungry:
                raw_sleep = {"sleep": 0.60, "stand": 0.40}
            elif is_happy:
                raw_sleep = {"sleep": 0.35, "stand": 0.65}
            else:
                raw_sleep = {"sleep": 0.45, "stand": 0.55}
            weights = {s: w for s, w in raw_sleep.items() if self._is_available(s)}
            adjusted = {s: w for s, w in adjust_behavior_weights(weights, period).items() if w > 0.0}
            return adjusted or self._fallback_any_weights()

        # Default / "stand" finite successor table
        if is_hungry:
            weights = {
                "stand": 0.39,
                "walk_left": 0.03,
                "walk_right": 0.03,
                "easter_sploot": 0.12,
                "easter_belly": 0.01,
                "easter_pillow": 0.03,
                "sleep": 0.39,
            }
        elif is_happy:
            weights = {
                "stand": 0.21,
                "walk_left": 0.19,
                "walk_right": 0.19,
                "easter_sploot": 0.16,
                "easter_belly": 0.13,
                "easter_pillow": 0.04,
                "sleep": 0.08,
            }
        else:
            weights = {
                "stand": 0.35,
                "walk_left": 0.14,
                "walk_right": 0.14,
                "easter_sploot": 0.11,
                "easter_belly": 0.03,
                "easter_pillow": 0.03,
                "sleep": 0.20,
            }

        # Redirect unavailable rest states to available rest pose or sleep/stand
        remapped: dict[str, float] = {}
        for state_name, weight in weights.items():
            if self._is_available(state_name):
                remapped[state_name] = remapped.get(state_name, 0.0) + weight
            elif state_name in REST_STATE_NAMES:
                fb = self._fallback_rest_state("easter_sploot")
                if fb is not None:
                    remapped[fb] = remapped.get(fb, 0.0) + weight

        remapped = adjust_behavior_weights(remapped, period)

        # Adjust walk direction weights using available horizontal screen room
        if (
            min_x is not None
            and max_x is not None
            and current_x is not None
            and width is not None
        ):
            self._apply_walk_room_bias(remapped, min_x, max_x, current_x, width)

        remapped = {s: w for s, w in remapped.items() if w > 0.0}
        return remapped or self._fallback_any_weights()

    def _fallback_any_weights(self) -> dict[str, float]:
        for fallback in ("stand", "sleep"):
            if self._is_available(fallback):
                return {fallback: 1.0}
        if self._available:
            return {next(iter(sorted(self._available))): 1.0}
        return {"stand": 1.0}

    @staticmethod
    def _apply_walk_room_bias(
        weights: dict[str, float],
        min_x: float,
        max_x: float,
        current_x: float,
        width: float,
    ) -> None:
        left_limit = float(min_x)
        right_limit = float(max(min_x, max_x - width))
        clamped_x = max(left_limit, min(right_limit, float(current_x)))
        room_left = max(0.0, clamped_x - left_limit)
        room_right = max(0.0, right_limit - clamped_x)
        min_room = max(40.0, float(width) * 0.35)

        wl = weights.get("walk_left", 0.0)
        wr = weights.get("walk_right", 0.0)
        total_walk = wl + wr
        if total_walk <= 0.0:
            return

        can_left = "walk_left" in weights and room_left >= min_room
        can_right = "walk_right" in weights and room_right >= min_room

        if can_left and not can_right:
            weights["walk_left"] = total_walk
            weights.pop("walk_right", None)
        elif can_right and not can_left:
            weights["walk_right"] = total_walk
            weights.pop("walk_left", None)
        elif not can_left and not can_right:
            best_room = max(room_left, room_right)
            if best_room <= 1.0:
                weights.pop("walk_left", None)
                weights.pop("walk_right", None)
                if "stand" in weights:
                    weights["stand"] += total_walk
                elif weights:
                    first_key = next(iter(weights))
                    weights[first_key] += total_walk
            elif room_left >= room_right and "walk_left" in weights:
                weights["walk_left"] = total_walk
                weights.pop("walk_right", None)
            elif "walk_right" in weights:
                weights["walk_right"] = total_walk
                weights.pop("walk_left", None)

    def _compute_walk_target(
        self,
        walk_state: str,
        duration_sec: float,
        min_x: float,
        max_x: float,
        current_x: float,
        width: float,
        walk_speed_px_s: float = DEFAULT_WALK_SPEED_PX_S,
    ) -> float:
        left_limit = float(min_x)
        right_limit = float(max(min_x, max_x - width))
        clamped_x = max(left_limit, min(right_limit, float(current_x)))
        avail_room = (clamped_x - left_limit) if walk_state == "walk_left" else (right_limit - clamped_x)
        avail_room = max(0.0, avail_room)

        speed = max(1.0, abs(float(walk_speed_px_s)))
        max_reachable = min(avail_room, max(0.0, duration_sec * speed))
        min_step = min(max_reachable, max(40.0, float(width) * 0.35))

        if max_reachable <= min_step:
            distance = max_reachable
        else:
            distance = self.rng.uniform(min_step, max_reachable)

        target = clamped_x - distance if walk_state == "walk_left" else clamped_x + distance
        return max(left_limit, min(right_limit, target))

    def next_decision(
        self,
        current_state: str,
        pet_state: PetState,
        *,
        min_x: float | None = None,
        max_x: float | None = None,
        current_x: float | None = None,
        width: float | None = None,
        walk_speed_px_s: float = DEFAULT_WALK_SPEED_PX_S,
        now_dt: datetime | None = None,
        day_period: DayPeriod | None = None,
    ) -> BehaviorDecision:
        """Decide the next autonomous state, duration, walk target, and continuation flag."""
        is_hungry = pet_state.hunger < HUNGER_LOW_THRESHOLD

        weights = self.candidate_weights(
            current_state,
            pet_state,
            min_x=min_x,
            max_x=max_x,
            current_x=current_x,
            width=width,
            now_dt=now_dt,
            day_period=day_period,
        )
        states = list(weights.keys())
        probs = [weights[s] for s in states]
        chosen = self.rng.choices(states, weights=probs, k=1)[0]

        extend_current = chosen == current_state and current_state not in WALK_STATE_NAMES
        duration = self.sample_duration(chosen)

        target_x: float | None = None
        if (
            chosen in WALK_STATE_NAMES
            and min_x is not None
            and max_x is not None
            and current_x is not None
            and width is not None
        ):
            target_x = self._compute_walk_target(
                chosen,
                duration,
                min_x=min_x,
                max_x=max_x,
                current_x=current_x,
                width=width,
                walk_speed_px_s=walk_speed_px_s,
            )

        bubble: str | None = None
        if not extend_current:
            if is_hungry and chosen in ("sleep", "stand", "easter_sploot") and self.rng.random() < 0.45:
                bubble = self.pick_line("hungry")
            elif chosen in EASTER_STATE_NAMES and self.rng.random() < 0.45:
                bubble = self.pick_line(chosen)

        return BehaviorDecision(
            next_state=chosen,
            duration_sec=duration,
            bubble_text=bubble,
            target_x=target_x,
            extend_current=extend_current,
        )

    def compute_next_expiry(self, duration_sec: float, now: float | None = None) -> float:
        """Compute the wall/monotonic timestamp when the current behavior expires."""
        base = self.clock() if now is None else float(now)
        return base + max(0.0, float(duration_sec))

    def consume_if_due(
        self,
        current_state: str,
        pet_state: PetState,
        next_expiry_at: float,
        *,
        now: float | None = None,
        min_x: float | None = None,
        max_x: float | None = None,
        current_x: float | None = None,
        width: float | None = None,
        walk_speed_px_s: float = DEFAULT_WALK_SPEED_PX_S,
    ) -> tuple[BehaviorDecision | None, float]:
        """Run at most ONE decision when now >= next_expiry_at, even after hours of sleep."""
        current_t = self.clock() if now is None else float(now)
        if not resolve_missed_expiry(current_t, next_expiry_at):
            return None, next_expiry_at
        decision = self.next_decision(
            current_state,
            pet_state,
            min_x=min_x,
            max_x=max_x,
            current_x=current_x,
            width=width,
            walk_speed_px_s=walk_speed_px_s,
        )
        return decision, current_t + decision.duration_sec

    @staticmethod
    def resolve_walk_boundary(
        state: str,
        x: float,
        width: int,
        min_x: int,
        max_x: int,
    ) -> tuple[str, float]:
        """Clamp horizontal coordinate to screen bounds and reverse walk direction at edges."""
        right_limit = float(max(min_x, max_x - width))
        left_limit = float(min_x)

        if state == "walk_left" and x <= left_limit:
            return "walk_right", left_limit
        if state == "walk_right" and x >= right_limit:
            return "walk_left", right_limit

        clamped_x = max(left_limit, min(right_limit, x))
        return state, clamped_x

    @staticmethod
    def resolve_walk_edge_arrival(
        state: str,
        x: float,
        width: float,
        min_x: float,
        max_x: float,
        rng: random.Random | None = None,
        *,
        available_states: Iterable[str] | None = None,
    ) -> tuple[str, float]:
        """Delegate to module-level edge arrival resolver (rest/sit instead of immediate bounce)."""
        return resolve_walk_edge_arrival(
            state,
            x,
            width,
            min_x,
            max_x,
            rng,
            available_states=available_states,
        )

    @staticmethod
    def resolve_missed_expiry(now: float, next_expiry_at: float) -> bool:
        return resolve_missed_expiry(now, next_expiry_at)

    @staticmethod
    def affection_response_level(pet_state: PetState) -> int:
        return affection_response_level(pet_state)

    def should_sulk_after_fall(self, drop_distance_px: float) -> bool:
        """Return True with 30% chance when dropped from higher than 260px."""
        if drop_distance_px <= HIGH_FALL_THRESHOLD_PX:
            return False
        return self.rng.random() < HIGH_FALL_SULK_PROBABILITY


def simulate_single_cat(
    duration_sec: float = 1800.0,
    seed: int = 42,
    *,
    available_states: Iterable[str] | None = None,
    pet_state: PetState | None = None,
    initial_state: str = "stand",
    initial_x: float = 500.0,
    min_x: float = 0.0,
    max_x: float = 1280.0,
    width: float = 184.0,
    walk_speed_px_s: float = DEFAULT_WALK_SPEED_PX_S,
) -> list[SimulationRecord]:
    """Deterministically simulate single-cat autonomous companionship over duration_sec."""
    total_duration = max(0.0, float(duration_sec))
    if total_duration <= 0.0:
        return []

    left_limit = float(min_x)
    right_limit = float(max(min_x, max_x - width))
    x = max(left_limit, min(right_limit, float(initial_x)))
    state_stats = pet_state if pet_state is not None else PetState(hunger=75, mood=70)

    now = 0.0
    rng = random.Random(seed)
    scheduler = BehaviorScheduler(
        available_states=available_states,
        rng=rng,
        clock=lambda: now,
        now_provider=lambda: datetime(2026, 1, 1, 12, 0),
    )

    current_state = initial_state
    remaining = scheduler.sample_duration(current_state)
    target_x: float | None = None
    extended = False
    speed = max(1.0, abs(float(walk_speed_px_s)))
    if current_state in WALK_STATE_NAMES:
        target_x = scheduler._compute_walk_target(
            current_state,
            remaining,
            min_x=min_x,
            max_x=max_x,
            current_x=x,
            width=width,
            walk_speed_px_s=speed,
        )

    records: list[SimulationRecord] = []
    eps = 1e-9

    while now < total_duration - eps:
        start_t = now
        time_left = total_duration - now

        if current_state in WALK_STATE_NAMES:
            direction = -1.0 if current_state == "walk_left" else 1.0
            edge_x = left_limit if direction < 0 else right_limit
            dist_to_edge = abs(edge_x - x)
            time_to_edge = dist_to_edge / speed if dist_to_edge > eps else 0.0

            if target_x is not None:
                dist_to_target = (x - target_x) if direction < 0 else (target_x - x)
                time_to_target = max(0.0, dist_to_target) / speed
            else:
                time_to_target = float("inf")

            step = min(remaining, time_to_edge, time_to_target, time_left)
            now = min(total_duration, start_t + step)
            x = max(left_limit, min(right_limit, x + direction * speed * step))

            if now >= total_duration - eps:
                reason = "simulation_end"
            elif time_to_edge <= remaining + eps and time_to_edge <= time_to_target + eps:
                reason = "edge_arrival"
                x = edge_x
            elif time_to_target <= remaining + eps:
                reason = "target_reached"
                if target_x is not None:
                    x = max(left_limit, min(right_limit, target_x))
            else:
                reason = "timer_expired"

            records.append(
                SimulationRecord(
                    start_sec=round(start_t, 4),
                    end_sec=round(now, 4),
                    state=current_state,
                    reason=reason,
                    x=round(x, 3),
                    extended=extended,
                )
            )
            if now >= total_duration - eps:
                break

            if reason == "edge_arrival":
                next_state, x = resolve_walk_edge_arrival(
                    current_state,
                    x,
                    width,
                    min_x,
                    max_x,
                    rng,
                    available_states=available_states,
                )
                current_state = next_state
                remaining = scheduler.sample_duration(current_state)
                target_x = None
                extended = False
            else:
                decision = scheduler.next_decision(
                    current_state,
                    state_stats,
                    min_x=min_x,
                    max_x=max_x,
                    current_x=x,
                    width=width,
                    walk_speed_px_s=speed,
                )
                current_state = decision.next_state
                remaining = decision.duration_sec
                target_x = decision.target_x
                extended = decision.extend_current
        else:
            step = min(remaining, time_left)
            now = min(total_duration, start_t + step)
            reason = "simulation_end" if now >= total_duration - eps else "timer_expired"

            records.append(
                SimulationRecord(
                    start_sec=round(start_t, 4),
                    end_sec=round(now, 4),
                    state=current_state,
                    reason=reason,
                    x=round(x, 3),
                    extended=extended,
                )
            )
            if now >= total_duration - eps:
                break

            decision = scheduler.next_decision(
                current_state,
                state_stats,
                min_x=min_x,
                max_x=max_x,
                current_x=x,
                width=width,
                walk_speed_px_s=speed,
            )
            current_state = decision.next_state
            remaining = decision.duration_sec
            target_x = decision.target_x
            extended = decision.extend_current

    return records
