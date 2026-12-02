"""Autonomous behavior scheduling and XiaoMi Chinese speech bubble lines."""

from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass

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


@dataclass(frozen=True)
class BehaviorDecision:
    """Output of an autonomous scheduling tick."""

    next_state: str
    duration_sec: float
    bubble_text: str | None = None


class BehaviorScheduler:
    """Pure-logic autonomous state & speech scheduler for XiaoMi."""

    def __init__(
        self,
        available_states: Iterable[str] | None = None,
        rng: random.Random | None = None,
        pet_name: str = "小咪",
    ) -> None:
        self._available: set[str] | None = (
            set(available_states) if available_states is not None else None
        )
        self.rng = rng if rng is not None else random.Random()
        self.pet_name = pet_name.strip() if isinstance(pet_name, str) and pet_name.strip() else "小咪"

    def _is_available(self, state_name: str) -> bool:
        return self._available is None or state_name in self._available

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

    def next_decision(self, current_state: str, pet_state: PetState) -> BehaviorDecision:
        """Decide the next autonomous state, duration, and optional bubble."""
        is_hungry = pet_state.hunger < 35
        is_happy = pet_state.mood >= 80

        if current_state != "stand":
            # After walking, sleeping, or an easter egg, gently return to stand.
            duration = self.rng.uniform(4.0, 8.0)
            bubble = None
            if is_hungry and self.rng.random() < 0.35:
                bubble = self.pick_line("hungry")
            return BehaviorDecision(
                next_state="stand",
                duration_sec=duration,
                bubble_text=bubble,
            )

        weights: dict[str, float] = {
            "stand": 0.22,
            "walk_left": 0.20,
            "walk_right": 0.20,
            "sleep": 0.16,
            "easter_sploot": 0.08,
            "easter_belly": 0.07,
            "easter_pillow": 0.07,
        }

        if is_hungry:
            weights["sleep"] = 0.52
            weights["stand"] = 0.20
            weights["walk_left"] = 0.07
            weights["walk_right"] = 0.07
            weights["easter_sploot"] = 0.05
            weights["easter_belly"] = 0.03
            weights["easter_pillow"] = 0.06
        elif is_happy:
            weights["easter_sploot"] = 0.17
            weights["easter_belly"] = 0.17
            weights["easter_pillow"] = 0.10
            weights["stand"] = 0.16
            weights["walk_left"] = 0.15
            weights["walk_right"] = 0.15
            weights["sleep"] = 0.10

        filtered_states = [s for s in weights if self._is_available(s)]
        if not filtered_states:
            return BehaviorDecision(next_state="stand", duration_sec=5.0)

        filtered_weights = [weights[s] for s in filtered_states]
        chosen = self.rng.choices(filtered_states, weights=filtered_weights, k=1)[0]

        if chosen in ("walk_left", "walk_right"):
            duration = self.rng.uniform(3.5, 7.5)
        elif chosen == "sleep":
            duration = self.rng.uniform(10.0, 18.0)
        elif chosen in EASTER_STATE_NAMES:
            duration = self.rng.uniform(8.0, 14.0)
        else:
            duration = self.rng.uniform(4.0, 8.5)

        bubble: str | None = None
        if is_hungry and chosen in ("sleep", "stand") and self.rng.random() < 0.45:
            bubble = self.pick_line("hungry")
        elif chosen in EASTER_STATE_NAMES and self.rng.random() < 0.45:
            bubble = self.pick_line(chosen)

        return BehaviorDecision(
            next_state=chosen,
            duration_sec=duration,
            bubble_text=bubble,
        )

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

    def should_sulk_after_fall(self, drop_distance_px: float) -> bool:
        """Return True with 30% chance when dropped from higher than 260px."""
        if drop_distance_px <= HIGH_FALL_THRESHOLD_PX:
            return False
        return self.rng.random() < HIGH_FALL_SULK_PROBABILITY
