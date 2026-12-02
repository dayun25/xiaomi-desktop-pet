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
    "edge_hide_left": ("edge_hide_left", "edge_hide_right", "stand", "sleep"),
    "edge_hide_right": ("edge_hide_right", "edge_hide_left", "stand", "sleep"),
    "edge_peek_left": ("edge_peek_left", "edge_peek_right", "stand", "sleep"),
    "edge_peek_right": ("edge_peek_right", "edge_peek_left", "stand", "sleep"),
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
    frames: tuple[Path, ...] = ()
    fps: float = 4.0
    loop: bool = True
    repeat: int = 1
    anchor_offset: tuple[int, int] = (0, 0)
    move_vx: float = 0.0
    clip: Path | None = None
    frame_count: int = 0
    mirror_of: str | None = None
    face_anchor: tuple[float, float] | None = None

    def __post_init__(self) -> None:
        if self.frame_count <= 0 and self.frames:
            object.__setattr__(self, "frame_count", len(self.frames))


@dataclass(frozen=True)
class TransitionSpec:
    """Directed transition clip specification resolved from manifest.json v2."""

    key: str
    from_state: str
    to_state: str
    clip: Path | None = None
    frames: tuple[Path, ...] = ()
    fps: float = 24.0
    frame_count: int = 0
    reverse_of: str | None = None
    mirror_of: str | None = None
    interruptible: bool = True
    weight: float = 1.0

    def __post_init__(self) -> None:
        if self.frame_count <= 0 and self.frames:
            object.__setattr__(self, "frame_count", len(self.frames))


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
    transitions: tuple[TransitionSpec, ...] = ()

    def has_state(self, state_name: str) -> bool:
        return state_name in self.states

    def available_easter_states(self) -> list[str]:
        return [name for name in EASTER_STATE_NAMES if name in self.states]

    def transition_by_key(self, key: str) -> TransitionSpec | None:
        for spec in self.transitions:
            if spec.key == key:
                return spec
        return None

    def get_transition(self, from_state: str, to_state: str) -> TransitionSpec | None:
        for spec in self.transitions:
            if spec.from_state == from_state and spec.to_state == to_state:
                return spec
        return None

    def transition_map(self) -> dict[tuple[str, str], TransitionSpec]:
        result: dict[tuple[str, str], TransitionSpec] = {}
        for spec in self.transitions:
            result.setdefault((spec.from_state, spec.to_state), spec)
        return result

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


def _parse_optional_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_int_pair_or_none(value: Any) -> tuple[int, int] | None:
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
    return None


def _parse_int_pair(value: Any, default: tuple[int, int]) -> tuple[int, int]:
    parsed = _parse_int_pair_or_none(value)
    return parsed if parsed is not None else default


def _parse_positive_int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


def _parse_positive_float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        return None
    return result


def _parse_positive_float(value: Any, default: float) -> float:
    parsed = _parse_positive_float_or_none(value)
    return parsed if parsed is not None else default


def _parse_float(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    result = float(value)
    if not math.isfinite(result):
        return default
    return result


def _parse_face_anchor(value: Any) -> tuple[float, float] | None:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        x, y = value
        if (
            not isinstance(x, bool)
            and not isinstance(y, bool)
            and isinstance(x, (int, float))
            and isinstance(y, (int, float))
        ):
            fx, fy = float(x), float(y)
            if math.isfinite(fx) and math.isfinite(fy) and 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0:
                return (fx, fy)
    return None


def _parse_existing_frames(assets_dir: Path, raw_frames: Any) -> tuple[Path, ...]:
    if not isinstance(raw_frames, list):
        return ()
    frame_paths: list[Path] = []
    for item in raw_frames:
        resolved = _resolve_posix_asset(assets_dir, item)
        if resolved is not None and resolved.is_file():
            frame_paths.append(resolved)
    return tuple(frame_paths)


def _parse_existing_clip(assets_dir: Path, raw_clip: Any) -> Path | None:
    resolved = _resolve_posix_asset(assets_dir, raw_clip)
    if resolved is not None and resolved.is_file():
        return resolved
    return None


class ManifestLoader:
    """Loader for assets/manifest.json supporting v1 PNG sequences and v2 WebP clips."""

    @classmethod
    def _parse_states(
        cls,
        raw_states: dict[str, Any],
        assets_dir: Path,
    ) -> dict[str, StateSpec]:
        raw_entries: dict[str, dict[str, Any]] = {
            state_name: entry
            for state_name, entry in raw_states.items()
            if isinstance(state_name, str) and state_name.strip() and isinstance(entry, dict)
        }
        resolved_cache: dict[str, StateSpec | None] = {}
        visiting: set[str] = set()

        def resolve_one(state_name: str) -> StateSpec | None:
            if state_name in resolved_cache:
                return resolved_cache[state_name]
            if state_name in visiting:
                return None
            entry = raw_entries.get(state_name)
            if entry is None:
                return None

            visiting.add(state_name)
            try:
                frame_paths = _parse_existing_frames(assets_dir, entry.get("frames"))
                clip_path = _parse_existing_clip(assets_dir, entry.get("clip"))
                mirror_of = _parse_optional_str(entry.get("mirror_of"))

                source_spec: StateSpec | None = None
                if mirror_of is not None:
                    if mirror_of == state_name:
                        resolved_cache[state_name] = None
                        return None
                    source_spec = resolve_one(mirror_of)
                    if source_spec is None:
                        resolved_cache[state_name] = None
                        return None
                elif not frame_paths and clip_path is None:
                    resolved_cache[state_name] = None
                    return None

                label = _parse_optional_str(entry.get("label")) or state_name

                explicit_fps = _parse_positive_float_or_none(entry.get("fps"))
                if explicit_fps is not None:
                    fps = explicit_fps
                elif source_spec is not None:
                    fps = source_spec.fps
                else:
                    fps = 4.0

                loop_raw = entry.get("loop")
                if isinstance(loop_raw, bool):
                    loop = loop_raw
                elif source_spec is not None:
                    loop = source_spec.loop
                else:
                    loop = True

                explicit_repeat = _parse_positive_int_or_none(entry.get("repeat"))
                if explicit_repeat is not None:
                    repeat = explicit_repeat
                elif source_spec is not None:
                    repeat = source_spec.repeat
                else:
                    repeat = 1

                explicit_anchor = _parse_int_pair_or_none(entry.get("anchor_offset"))
                if explicit_anchor is not None:
                    anchor_offset = explicit_anchor
                elif source_spec is not None:
                    anchor_offset = source_spec.anchor_offset
                else:
                    anchor_offset = (0, 0)

                move_vx = _parse_float(entry.get("move_vx"), 0.0)

                explicit_fc = _parse_positive_int_or_none(entry.get("frame_count"))
                if explicit_fc is not None:
                    frame_count = explicit_fc
                elif frame_paths:
                    frame_count = len(frame_paths)
                elif source_spec is not None:
                    frame_count = source_spec.frame_count
                else:
                    frame_count = 0

                if "face_anchor" in entry:
                    face_anchor = _parse_face_anchor(entry.get("face_anchor"))
                elif source_spec is not None:
                    face_anchor = source_spec.face_anchor
                else:
                    face_anchor = None

                spec = StateSpec(
                    name=state_name,
                    label=label,
                    frames=frame_paths,
                    fps=fps,
                    loop=loop,
                    repeat=repeat,
                    anchor_offset=anchor_offset,
                    move_vx=move_vx,
                    clip=clip_path,
                    frame_count=frame_count,
                    mirror_of=mirror_of,
                    face_anchor=face_anchor,
                )
                resolved_cache[state_name] = spec
                return spec
            finally:
                visiting.discard(state_name)

        parsed_states: dict[str, StateSpec] = {}
        for state_name in raw_entries:
            spec = resolve_one(state_name)
            if spec is not None:
                parsed_states[state_name] = spec
        return parsed_states

    @classmethod
    def _parse_transitions(
        cls,
        raw_transitions: Any,
        assets_dir: Path,
    ) -> tuple[TransitionSpec, ...]:
        raw_entries: dict[str, tuple[str, str, dict[str, Any]]] = {}

        def _extract_endpoints(
            entry: dict[str, Any],
            key_hint: str | None = None,
        ) -> tuple[str | None, str | None, str | None]:
            from_state = _parse_optional_str(entry.get("from_state")) or _parse_optional_str(
                entry.get("from")
            )
            to_state = _parse_optional_str(entry.get("to_state")) or _parse_optional_str(
                entry.get("to")
            )
            key = _parse_optional_str(entry.get("key")) or _parse_optional_str(key_hint)
            if (from_state is None or to_state is None) and key is not None and "->" in key:
                lhs, rhs = key.split("->", 1)
                from_state = from_state or _parse_optional_str(lhs)
                to_state = to_state or _parse_optional_str(rhs)
            if key is None and from_state is not None and to_state is not None:
                key = f"{from_state}->{to_state}"
            return key, from_state, to_state

        if isinstance(raw_transitions, dict):
            for raw_key, entry in raw_transitions.items():
                if not isinstance(raw_key, str) or not isinstance(entry, dict):
                    continue
                key, from_state, to_state = _extract_endpoints(entry, key_hint=raw_key)
                if key and from_state and to_state:
                    raw_entries[key] = (from_state, to_state, entry)
        elif isinstance(raw_transitions, list):
            for entry in raw_transitions:
                if not isinstance(entry, dict):
                    continue
                key, from_state, to_state = _extract_endpoints(entry)
                if key and from_state and to_state:
                    raw_entries[key] = (from_state, to_state, entry)
        else:
            return ()

        resolved_cache: dict[str, TransitionSpec | None] = {}
        visiting: set[str] = set()

        def resolve_one(trans_key: str) -> TransitionSpec | None:
            if trans_key in resolved_cache:
                return resolved_cache[trans_key]
            if trans_key in visiting:
                return None
            record = raw_entries.get(trans_key)
            if record is None:
                return None

            from_state, to_state, entry = record
            visiting.add(trans_key)
            try:
                frame_paths = _parse_existing_frames(assets_dir, entry.get("frames"))
                clip_path = _parse_existing_clip(assets_dir, entry.get("clip"))
                reverse_of = _parse_optional_str(entry.get("reverse_of"))
                mirror_of = _parse_optional_str(entry.get("mirror_of"))

                if reverse_of is not None and mirror_of is not None and reverse_of != mirror_of:
                    resolved_cache[trans_key] = None
                    return None

                parent_key = reverse_of if reverse_of is not None else mirror_of
                source_spec: TransitionSpec | None = None
                if parent_key is not None:
                    if parent_key == trans_key:
                        resolved_cache[trans_key] = None
                        return None
                    source_spec = resolve_one(parent_key)
                    if source_spec is None:
                        resolved_cache[trans_key] = None
                        return None
                elif not frame_paths and clip_path is None:
                    resolved_cache[trans_key] = None
                    return None

                explicit_fps = _parse_positive_float_or_none(entry.get("fps"))
                if explicit_fps is not None:
                    fps = explicit_fps
                elif source_spec is not None:
                    fps = source_spec.fps
                else:
                    fps = 24.0

                explicit_fc = _parse_positive_int_or_none(entry.get("frame_count"))
                if explicit_fc is not None:
                    frame_count = explicit_fc
                elif frame_paths:
                    frame_count = len(frame_paths)
                elif source_spec is not None:
                    frame_count = source_spec.frame_count
                else:
                    frame_count = 0

                interruptible_raw = entry.get("interruptible")
                if isinstance(interruptible_raw, bool):
                    interruptible = interruptible_raw
                elif source_spec is not None:
                    interruptible = source_spec.interruptible
                else:
                    interruptible = True

                explicit_weight = _parse_positive_float_or_none(entry.get("weight"))
                if explicit_weight is not None:
                    weight = explicit_weight
                elif source_spec is not None:
                    weight = source_spec.weight
                else:
                    weight = 1.0

                spec = TransitionSpec(
                    key=trans_key,
                    from_state=from_state,
                    to_state=to_state,
                    clip=clip_path,
                    frames=frame_paths,
                    fps=fps,
                    frame_count=frame_count,
                    reverse_of=reverse_of,
                    mirror_of=mirror_of,
                    interruptible=interruptible,
                    weight=weight,
                )
                resolved_cache[trans_key] = spec
                return spec
            finally:
                visiting.discard(trans_key)

        parsed_transitions: list[TransitionSpec] = []
        for trans_key in raw_entries:
            spec = resolve_one(trans_key)
            if spec is not None:
                parsed_transitions.append(spec)
        return tuple(parsed_transitions)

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
        version_raw = data.get("version", 1)
        version = (
            int(version_raw)
            if not isinstance(version_raw, bool) and isinstance(version_raw, int)
            else 1
        )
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

        parsed_states = cls._parse_states(raw_states, assets_dir)
        if not parsed_states:
            raise ManifestError(
                f"素材清单中没有任何可用的序列帧或动画 WebP 素材：{path}\n"
                "请确认 assets/sprites/ 或 clips/ 下的素材文件已生成。"
            )

        parsed_transitions = cls._parse_transitions(data.get("transitions"), assets_dir)

        return PetManifest(
            version=version,
            pet_name=pet_name,
            canvas_size=canvas_size,
            default_scale=default_scale,
            icon=icon_path,
            states=parsed_states,
            assets_dir=assets_dir,
            transitions=parsed_transitions,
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
