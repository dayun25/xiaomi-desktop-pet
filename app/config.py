"""Configuration constants, path resolution, and user preference persistence."""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "小咪"
APP_CENTER_TITLE = "猫咪中心"
SINGLE_INSTANCE_KEY = "xiaomi_desktop_pet_instance_v1"
SUPPORTED_SCALES: tuple[float, ...] = (0.5, 0.72, 0.9, 1.1)


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _default_resource_root() -> Path:
    if _is_frozen():
        candidates: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass).resolve())
        exe_dir = Path(sys.executable).resolve().parent
        if sys.platform == "darwin":
            candidates.append((exe_dir.parent / "Resources").resolve())
        candidates.append(exe_dir)
        for root in candidates:
            if (root / "assets" / "manifest.json").is_file():
                return root
        return candidates[0]
    return Path(__file__).resolve().parent.parent


def _default_user_data_dir(resource_root: Path) -> Path:
    if not _is_frozen():
        return resource_root / "data"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "XiaoMi"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "XiaoMi"
    return Path.home() / ".local" / "share" / "XiaoMi"


PROJECT_ROOT = _default_resource_root()
DEFAULT_ASSETS_DIR = PROJECT_ROOT / "assets"
DEFAULT_MANIFEST_PATH = DEFAULT_ASSETS_DIR / "manifest.json"
DEFAULT_DATA_DIR = _default_user_data_dir(PROJECT_ROOT)
DEFAULT_CONFIG_PATH = DEFAULT_DATA_DIR / "config.json"
DEFAULT_STATE_PATH = DEFAULT_DATA_DIR / "state.json"
DEFAULT_LOG_PATH = DEFAULT_DATA_DIR / "app.log"


@dataclass(frozen=True)
class AppPaths:
    """Resolved runtime paths for the XiaoMi desktop pet application."""

    project_root: Path
    manifest_path: Path
    data_dir: Path
    config_path: Path
    state_path: Path
    log_path: Path

    @property
    def assets_dir(self) -> Path:
        return self.manifest_path.parent


def resolve_paths(
    project_root: Path | None = None,
    manifest_path: Path | str | None = None,
    data_dir: Path | str | None = None,
) -> AppPaths:
    """Resolve project, manifest, and runtime data paths."""
    root = Path(project_root).resolve() if project_root is not None else _default_resource_root()
    resolved_manifest = (
        Path(manifest_path).resolve()
        if manifest_path is not None
        else (root / "assets" / "manifest.json")
    )
    resolved_data = (
        Path(data_dir).resolve()
        if data_dir is not None
        else (_default_user_data_dir(root) if project_root is None else (root / "data"))
    )
    return AppPaths(
        project_root=root,
        manifest_path=resolved_manifest,
        data_dir=resolved_data,
        config_path=resolved_data / "config.json",
        state_path=resolved_data / "state.json",
        log_path=resolved_data / "app.log",
    )


def _parse_float(value: Any, default: float, min_val: float, max_val: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    result = float(value)
    if not math.isfinite(result):
        return default
    return max(min_val, min(max_val, result))


def _parse_int(value: Any, default: int, min_val: int, max_val: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return max(min_val, min(max_val, int(value)))


def _parse_last_pos(value: Any) -> list[int] | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        x, y = value
        if (
            not isinstance(x, bool)
            and not isinstance(y, bool)
            and isinstance(x, (int, float))
            and isinstance(y, (int, float))
            and math.isfinite(float(x))
            and math.isfinite(float(y))
        ):
            return [int(x), int(y)]
    return None


def _parse_pets_map(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for pet_id, entry in value.items():
        if not isinstance(pet_id, str) or not pet_id.strip() or not isinstance(entry, dict):
            continue
        pid = pet_id.strip()
        norm: dict[str, Any] = {
            "visible": entry["visible"] if isinstance(entry.get("visible"), bool) else True,
        }
        if entry.get("scale") is not None:
            norm["scale"] = _parse_float(entry.get("scale"), 0.72, 0.25, 3.0)
        parsed_pos = _parse_last_pos(entry.get("last_pos"))
        if parsed_pos is not None:
            norm["last_pos"] = parsed_pos
        cleaned[pid] = norm
    return cleaned


@dataclass
class UserConfig:
    """Persisted user preferences stored in data/config.json."""

    scale: float = 0.72
    always_on_top: bool = True
    last_pos: list[int] | None = None
    water_interval_min: int = 45
    pomodoro_work_min: int = 25
    pomodoro_break_min: int = 5
    state_duration_scale: float = 1.0
    micro_look_enabled: bool = True
    edge_hide_enabled: bool = True
    social_interactions_enabled: bool = True
    pets: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.scale = _parse_float(self.scale, 0.72, 0.25, 3.0)
        self.always_on_top = (
            self.always_on_top if isinstance(self.always_on_top, bool) else True
        )
        self.last_pos = _parse_last_pos(self.last_pos)
        self.water_interval_min = _parse_int(self.water_interval_min, 45, 1, 480)
        self.pomodoro_work_min = _parse_int(self.pomodoro_work_min, 25, 1, 180)
        self.pomodoro_break_min = _parse_int(self.pomodoro_break_min, 5, 1, 60)
        self.state_duration_scale = _parse_float(self.state_duration_scale, 1.0, 0.02, 5.0)
        self.micro_look_enabled = (
            self.micro_look_enabled if isinstance(self.micro_look_enabled, bool) else True
        )
        self.edge_hide_enabled = (
            self.edge_hide_enabled if isinstance(self.edge_hide_enabled, bool) else True
        )
        self.social_interactions_enabled = (
            self.social_interactions_enabled
            if isinstance(self.social_interactions_enabled, bool)
            else True
        )
        self.pets = _parse_pets_map(self.pets)

    def get_pet_entry(self, pet_id: str) -> dict[str, Any]:
        entry = self.pets.get(pet_id)
        if not isinstance(entry, dict):
            entry = {"visible": True}
            self.pets[pet_id] = entry
        return entry

    def is_pet_visible(self, pet_id: str, default: bool = True) -> bool:
        entry = self.pets.get(pet_id)
        if isinstance(entry, dict) and isinstance(entry.get("visible"), bool):
            return entry["visible"]
        return default

    def set_pet_visible(self, pet_id: str, visible: bool) -> None:
        entry = self.get_pet_entry(pet_id)
        entry["visible"] = bool(visible)

    def get_pet_scale(self, pet_id: str, fallback: float | None = None) -> float:
        entry = self.pets.get(pet_id)
        if isinstance(entry, dict) and entry.get("scale") is not None:
            return _parse_float(entry.get("scale"), self.scale, 0.25, 3.0)
        if pet_id == "xiaomi":
            return self.scale
        return _parse_float(fallback, self.scale, 0.25, 3.0) if fallback is not None else self.scale

    def set_pet_scale(self, pet_id: str, scale: float) -> None:
        clamped = _parse_float(scale, 0.72, 0.25, 3.0)
        entry = self.get_pet_entry(pet_id)
        entry["scale"] = clamped
        if pet_id == "xiaomi":
            self.scale = clamped

    def get_pet_last_pos(self, pet_id: str) -> list[int] | None:
        entry = self.pets.get(pet_id)
        if isinstance(entry, dict):
            pos = _parse_last_pos(entry.get("last_pos"))
            if pos is not None:
                return pos
        if pet_id == "xiaomi":
            return self.last_pos
        return None

    def set_pet_last_pos(self, pet_id: str, pos: list[int] | None) -> None:
        parsed = _parse_last_pos(pos)
        entry = self.get_pet_entry(pet_id)
        if parsed is None:
            entry.pop("last_pos", None)
        else:
            entry["last_pos"] = parsed
        if pet_id == "xiaomi":
            self.last_pos = parsed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> UserConfig:
        if not isinstance(data, dict):
            return cls()
        return cls(
            scale=_parse_float(data.get("scale"), 0.72, 0.25, 3.0),
            always_on_top=(
                data["always_on_top"]
                if isinstance(data.get("always_on_top"), bool)
                else True
            ),
            last_pos=_parse_last_pos(data.get("last_pos")),
            water_interval_min=_parse_int(data.get("water_interval_min"), 45, 1, 480),
            pomodoro_work_min=_parse_int(data.get("pomodoro_work_min"), 25, 1, 180),
            pomodoro_break_min=_parse_int(data.get("pomodoro_break_min"), 5, 1, 60),
            state_duration_scale=_parse_float(data.get("state_duration_scale"), 1.0, 0.02, 5.0),
            micro_look_enabled=(
                data["micro_look_enabled"]
                if isinstance(data.get("micro_look_enabled"), bool)
                else True
            ),
            edge_hide_enabled=(
                data["edge_hide_enabled"]
                if isinstance(data.get("edge_hide_enabled"), bool)
                else True
            ),
            social_interactions_enabled=(
                data["social_interactions_enabled"]
                if isinstance(data.get("social_interactions_enabled"), bool)
                else True
            ),
            pets=_parse_pets_map(data.get("pets")),
        )

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG_PATH) -> UserConfig:
        """Load config from JSON; gracefully fall back to defaults on any error."""
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError, ValueError):
            return cls()
        return cls.from_dict(data)

    def save(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        """Persist config as UTF-8 JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        path.write_text(payload, encoding="utf-8")


def setup_logging(log_path: Path = DEFAULT_LOG_PATH) -> logging.Logger:
    """Configure UTF-8 file logging for the desktop pet app."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("xiaomi_pet")
    logger.setLevel(logging.INFO)
    if not any(
        isinstance(h, logging.FileHandler) and Path(h.baseFilename) == log_path.resolve()
        for h in logger.handlers
    ):
        handler = logging.FileHandler(log_path, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger
