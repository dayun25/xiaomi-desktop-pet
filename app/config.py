"""Configuration constants, path resolution, and user preference persistence."""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

APP_NAME = "小咪"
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


@dataclass
class UserConfig:
    """Persisted user preferences stored in data/config.json."""

    scale: float = 0.72
    always_on_top: bool = True
    last_pos: list[int] | None = None
    water_interval_min: int = 45
    pomodoro_work_min: int = 25
    pomodoro_break_min: int = 5

    def __post_init__(self) -> None:
        self.scale = _parse_float(self.scale, 0.72, 0.25, 3.0)
        self.always_on_top = (
            self.always_on_top if isinstance(self.always_on_top, bool) else True
        )
        self.last_pos = _parse_last_pos(self.last_pos)
        self.water_interval_min = _parse_int(self.water_interval_min, 45, 1, 480)
        self.pomodoro_work_min = _parse_int(self.pomodoro_work_min, 25, 1, 180)
        self.pomodoro_break_min = _parse_int(self.pomodoro_break_min, 5, 1, 60)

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
