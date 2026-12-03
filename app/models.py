"""Manifest loading with graceful state fallbacks and pet care state persistence."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.config import APP_NAME, DEFAULT_STATE_PATH

STATE_FALLBACK_CHAINS: dict[str, tuple[str, ...]] = {
    "stand": ("stand", "sleep"),
    "walk_left": ("walk_left", "walk_right", "stand", "sleep"),
    "walk_right": ("walk_right", "walk_left", "stand", "sleep"),
    "patpat": ("patpat", "stand", "sleep"),
    "sleep": ("sleep", "stand"),
    "drag": ("drag", "fall", "stand", "sleep"),
    "fall": ("fall", "drag", "stand", "sleep"),
    "feed": ("feed", "patpat", "stand", "sleep"),
    "sulk": ("sulk", "stand", "sleep"),
    "easter_sploot": ("easter_sploot", "sleep", "stand"),
    "easter_belly": ("easter_belly", "sleep", "stand"),
    "easter_pillow": ("easter_pillow", "sleep", "stand"),
    "edge_peek_right": ("edge_peek_right", "edge_peek_left", "stand", "sleep"),
    "edge_peek_left": ("edge_peek_left", "edge_peek_right", "stand", "sleep"),
    "beg": ("beg", "stand", "sleep"),
    "groom": ("groom", "patpat", "stand", "sleep"),
    "play_fight": ("play_fight", "patpat", "stand", "sleep"),
    "pounce_leap_right": ("pounce_leap_right", "pounce_leap_left", "play_fight", "fall", "stand"),
    "pounce_leap_left": ("pounce_leap_left", "pounce_leap_right", "play_fight", "fall", "stand"),
    "pounce_reach_right": ("pounce_reach_right", "pounce_reach_left", "play_fight", "fall", "stand"),
    "pounce_reach_left": ("pounce_reach_left", "pounce_reach_right", "play_fight", "fall", "stand"),
}

EASTER_STATE_NAMES: tuple[str, ...] = (
    "easter_sploot",
    "easter_belly",
    "easter_pillow",
)


class ManifestError(RuntimeError):
    """Friendly error raised when assets/manifest.json cannot be used."""


class ManifestNotFoundError(ManifestError):
    """Raised when assets/manifest.json has not been generated yet."""


@dataclass(frozen=True)
class StateSpec:
    """Single animation state specification resolved from manifest.json."""

    name: str
    label: str
    frames: tuple[Path, ...]
    fps: float = 4.0
    loop: bool = True
    repeat: int = 1
    anchor_offset: tuple[int, int] = (0, 0)
    move_vx: float = 0.0
    display_scale: float = 1.0


@dataclass(frozen=True)
class PetManifest:
    """Parsed assets/manifest.json with safe fallback resolution."""

    version: int
    pet_name: str
    canvas_size: tuple[int, int]
    default_scale: float
    icon: Path | None
    states: dict[str, StateSpec]
    assets_dir: Path

    def has_state(self, state_name: str) -> bool:
        return state_name in self.states

    def available_easter_states(self) -> list[str]:
        return [name for name in EASTER_STATE_NAMES if name in self.states]

    def resolve_state(self, state_name: str) -> StateSpec:
        """Resolve a state name with graceful fallback; never raises if manifest is valid."""
        if state_name in self.states:
            return self.states[state_name]

        chain = STATE_FALLBACK_CHAINS.get(state_name, (state_name, "stand", "sleep"))
        for candidate in chain:
            if candidate in self.states:
                return self.states[candidate]

        for default_name in ("stand", "sleep"):
            if default_name in self.states:
                return self.states[default_name]

        return next(iter(self.states.values()))


def _resolve_posix_asset(assets_dir: Path, raw_rel: Any) -> Path | None:
    if not isinstance(raw_rel, str) or not raw_rel.strip():
        return None
    posix_path = PurePosixPath(raw_rel.replace("\\", "/"))
    return assets_dir.joinpath(*posix_path.parts)


def _parse_int_pair(value: Any, default: tuple[int, int]) -> tuple[int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        a, b = value
        if (
            not isinstance(a, bool)
            and not isinstance(b, bool)
            and isinstance(a, (int, float))
            and isinstance(b, (int, float))
            and math.isfinite(float(a))
            and math.isfinite(float(b))
        ):
            return (int(a), int(b))
    return default


def _parse_positive_float(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        return default
    return result


def _parse_float(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    result = float(value)
    if not math.isfinite(result):
        return default
    return result


class ManifestLoader:
    """Loader for assets/manifest.json following PLAN.md section 4 contract."""

    @classmethod
    def load(cls, manifest_path: Path | str) -> PetManifest:
        path = Path(manifest_path)
        if not path.is_file():
            raise ManifestNotFoundError(
                f"未找到小咪素材清单：{path}\n"
                "请先运行素材流水线生成素材包（例如："
                "uv run python -m pipeline.build_assets 或 "
                "uv run python -m pipeline.make_placeholders --out assets）。"
            )

        try:
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise ManifestError(
                f"小咪素材清单读取失败（JSON 格式异常）：{path}（{exc}）"
            ) from exc

        if not isinstance(data, dict):
            raise ManifestError(f"小咪素材清单格式无效（根节点必须为对象）：{path}")

        assets_dir = path.parent.resolve()
        version = int(data.get("version", 1)) if isinstance(data.get("version"), int) else 1
        pet_name_raw = data.get("pet_name")
        pet_name = (
            pet_name_raw.strip()
            if isinstance(pet_name_raw, str) and pet_name_raw.strip()
            else APP_NAME
        )
        canvas_w, canvas_h = _parse_int_pair(data.get("canvas_size"), (256, 256))
        canvas_size = (max(32, canvas_w), max(32, canvas_h))
        default_scale = _parse_positive_float(data.get("default_scale"), 0.72)

        icon_candidate = _resolve_posix_asset(assets_dir, data.get("icon"))
        icon_path = icon_candidate if (icon_candidate and icon_candidate.is_file()) else None

        raw_states = data.get("states")
        if not isinstance(raw_states, dict) or not raw_states:
            raise ManifestError(f"小咪素材清单缺少有效的 states 定义：{path}")

        parsed_states: dict[str, StateSpec] = {}
        for state_name, entry in raw_states.items():
            if not isinstance(state_name, str) or not isinstance(entry, dict):
                continue
            raw_frames = entry.get("frames")
            if not isinstance(raw_frames, list):
                continue

            frame_paths: list[Path] = []
            for item in raw_frames:
                resolved = _resolve_posix_asset(assets_dir, item)
                if resolved is not None and resolved.is_file():
                    frame_paths.append(resolved)

            if not frame_paths:
                continue

            label_raw = entry.get("label")
            label = (
                label_raw.strip()
                if isinstance(label_raw, str) and label_raw.strip()
                else state_name
            )
            fps = _parse_positive_float(entry.get("fps"), 4.0)
            loop = entry.get("loop") if isinstance(entry.get("loop"), bool) else True
            repeat_raw = entry.get("repeat", 1)
            repeat = (
                max(1, int(repeat_raw))
                if not isinstance(repeat_raw, bool) and isinstance(repeat_raw, int)
                else 1
            )
            anchor_offset = _parse_int_pair(entry.get("anchor_offset"), (0, 0))
            move_vx = _parse_float(entry.get("move_vx"), 0.0)

            parsed_states[state_name] = StateSpec(
                name=state_name,
                label=label,
                frames=tuple(frame_paths),
                fps=fps,
                loop=loop,
                repeat=repeat,
                anchor_offset=anchor_offset,
                move_vx=move_vx,
                display_scale=_parse_positive_float(entry.get("display_scale"), 1.0),
            )

        if not parsed_states:
            raise ManifestError(
                f"素材清单中没有任何可用的 PNG 序列帧：{path}\n"
                "请确认 assets/sprites/ 下的帧文件已生成。"
            )

        return PetManifest(
            version=version,
            pet_name=pet_name,
            canvas_size=canvas_size,
            default_scale=default_scale,
            icon=icon_path,
            states=parsed_states,
            assets_dir=assets_dir,
        )

    @classmethod
    def try_load(cls, manifest_path: Path | str) -> tuple[PetManifest | None, str | None]:
        """Attempt to load manifest and return (manifest, friendly_error_message)."""
        try:
            return cls.load(manifest_path), None
        except ManifestError as exc:
            return None, str(exc)


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return max(low, min(high, int(value)))


@dataclass
class PetState:
    """Lightweight pet status & care stats persisted to data/state.json."""

    hunger: int = 85
    mood: int = 85
    affection: int = 10
    total_pats: int = 0
    total_feeds: int = 0

    def __post_init__(self) -> None:
        self._clamp()

    def _clamp(self) -> None:
        self.hunger = _clamp_int(self.hunger, 85, 0, 100)
        self.mood = _clamp_int(self.mood, 85, 0, 100)
        self.affection = _clamp_int(self.affection, 10, 0, 9999)
        self.total_pats = _clamp_int(self.total_pats, 0, 0, 10**9)
        self.total_feeds = _clamp_int(self.total_feeds, 0, 0, 10**9)

    def pat(self) -> None:
        """Record a head pat: boosts mood and affection."""
        self.mood += 6
        self.affection += 2
        self.total_pats += 1
        self._clamp()

    def feed(self, amount: int = 18) -> None:
        """Record feeding: restores hunger and gently boosts mood & affection."""
        gain = max(0, int(amount))
        self.hunger += gain
        self.mood += 4
        self.affection += 3
        self.total_feeds += 1
        self._clamp()

    def tick_decay(self, hunger_delta: int = 2, mood_delta: int = 1) -> None:
        """Apply gentle periodic decay without harsh punishment."""
        self.hunger -= max(0, int(hunger_delta))
        effective_mood_delta = max(0, int(mood_delta))
        if self.hunger < 35:
            effective_mood_delta = max(effective_mood_delta, 2)
        self.mood -= effective_mood_delta
        self._clamp()

    def to_dict(self) -> dict[str, int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> PetState:
        if not isinstance(data, dict):
            return cls()
        return cls(
            hunger=_clamp_int(data.get("hunger"), 85, 0, 100),
            mood=_clamp_int(data.get("mood"), 85, 0, 100),
            affection=_clamp_int(data.get("affection"), 10, 0, 9999),
            total_pats=_clamp_int(data.get("total_pats"), 0, 0, 10**9),
            total_feeds=_clamp_int(data.get("total_feeds"), 0, 0, 10**9),
        )

    @classmethod
    def load(cls, path: Path = DEFAULT_STATE_PATH) -> PetState:
        """Load persisted pet stats; gracefully fall back to defaults on error."""
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError, ValueError):
            return cls()
        return cls.from_dict(data)

    def save(self, path: Path = DEFAULT_STATE_PATH) -> None:
        """Persist pet stats to UTF-8 JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        path.write_text(payload, encoding="utf-8")
