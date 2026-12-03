"""Lightweight zero-dependency sound effects player for desktop (disabled by default).

- Never imports PyQt6.QtMultimedia or third-party audio packages.
- Supports user-recorded WAV overrides in `custom_dir` (e.g. `<data_dir>/sfx/purr.wav`),
  falling back cleanly to built-in `assets/sfx/<name>.wav`.
- Uses stdlib `winsound` on Windows and non-blocking `afplay` on macOS.
- Silently degrades under headless/offscreen Qt or missing audio hardware.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from app.config import DEFAULT_ASSETS_DIR

SFX_EVENT_NAMES: tuple[str, ...] = (
    "purr",
    "meow_soft",
    "crunch",
    "bell_soft",
)

DEFAULT_BUILTIN_SFX_DIR: Path = DEFAULT_ASSETS_DIR / "sfx"
_HEADLESS_QT_PLATFORMS: frozenset[str] = frozenset({"offscreen", "minimal", "minimalegl"})


def _is_headless_qt() -> bool:
    return os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in _HEADLESS_QT_PLATFORMS


def _normalize_event_name(event_name: str) -> str | None:
    if not isinstance(event_name, str):
        return None
    cleaned = event_name.strip()
    if cleaned.lower().endswith(".wav"):
        cleaned = cleaned[:-4]
    if not cleaned:
        return None
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or os.sep in cleaned:
        return None
    return cleaned


def _play_via_platform(path: Path) -> bool:
    """Play a WAV file asynchronously via OS built-in audio without blocking UI."""
    if _is_headless_qt():
        return False

    if sys.platform == "win32":
        try:
            import winsound

            flags = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
            winsound.PlaySound(str(path), flags)
            return True
        except Exception:
            return False

    if sys.platform == "darwin":
        try:
            subprocess.Popen(
                ["afplay", "-v", "0.45", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception:
            return False

    return False


class SoundFxPlayer:
    """Soft pet sound player with custom WAV override, DND/mute gating, and cooldown."""

    def __init__(
        self,
        enabled: bool = False,
        custom_dir: Path | str | None = None,
        cooldown_sec: float = 1.2,
        *,
        builtin_dir: Path | str | None = None,
        muted: bool = False,
        low_disturbance: bool = False,
        clock: Callable[[], float] | None = None,
        backend_play: Callable[[Path], bool] | None = None,
    ) -> None:
        self._enabled = bool(enabled)
        self._muted = bool(muted)
        self._low_disturbance = bool(low_disturbance)
        self._custom_dir = Path(custom_dir) if custom_dir is not None else None
        self._builtin_dir = (
            Path(builtin_dir) if builtin_dir is not None else DEFAULT_BUILTIN_SFX_DIR
        )
        self._cooldown_sec = self._sanitize_cooldown(cooldown_sec)
        self._clock = clock if clock is not None else time.monotonic
        self._backend_play = backend_play
        self._last_played: dict[str, float] = {}

    @staticmethod
    def _sanitize_cooldown(value: float) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 1.2
        numeric = float(value)
        if not math.isfinite(numeric) or numeric < 0.0:
            return 0.0
        return numeric

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = bool(value)

    @property
    def muted(self) -> bool:
        return self._muted

    @muted.setter
    def muted(self, value: bool) -> None:
        self._muted = bool(value)

    @property
    def low_disturbance(self) -> bool:
        return self._low_disturbance

    @low_disturbance.setter
    def low_disturbance(self, value: bool) -> None:
        self._low_disturbance = bool(value)

    @property
    def custom_dir(self) -> Path | None:
        return self._custom_dir

    @custom_dir.setter
    def custom_dir(self, value: Path | str | None) -> None:
        self._custom_dir = Path(value) if value is not None else None

    @property
    def builtin_dir(self) -> Path:
        return self._builtin_dir

    @property
    def cooldown_sec(self) -> float:
        return self._cooldown_sec

    @cooldown_sec.setter
    def cooldown_sec(self, value: float) -> None:
        self._cooldown_sec = self._sanitize_cooldown(value)

    def resolve_sound_path(self, event_name: str) -> Path | None:
        """Resolve WAV path: prefer user `custom_dir/<name>.wav`, fallback to builtin."""
        normalized = _normalize_event_name(event_name)
        if normalized is None:
            return None
        filename = f"{normalized}.wav"

        if self._custom_dir is not None:
            custom_path = self._custom_dir / filename
            if custom_path.is_file():
                return custom_path

        builtin_path = self._builtin_dir / filename
        if builtin_path.is_file():
            return builtin_path

        return None

    def is_on_cooldown(self, event_name: str, *, now: float | None = None) -> bool:
        normalized = _normalize_event_name(event_name)
        if normalized is None or self._cooldown_sec <= 0.0:
            return False
        last = self._last_played.get(normalized)
        if last is None:
            return False
        current = self._clock() if now is None else float(now)
        return (current - last) < self._cooldown_sec

    def play(self, event_name: str, *, ignore_cooldown: bool = False) -> bool:
        """Play a sound event if enabled, unmuted, not in low-disturbance, and off cooldown."""
        if not self._enabled or self._muted or self._low_disturbance:
            return False

        normalized = _normalize_event_name(event_name)
        if normalized is None:
            return False

        now = float(self._clock())
        if not ignore_cooldown and self.is_on_cooldown(normalized, now=now):
            return False

        sound_path = self.resolve_sound_path(normalized)
        if sound_path is None:
            return False

        try:
            if self._backend_play is not None:
                played = bool(self._backend_play(sound_path))
            else:
                played = _play_via_platform(sound_path)
        except Exception:
            played = False

        if played:
            self._last_played[normalized] = now
        return played

    def reset_cooldowns(self) -> None:
        """Clear per-event cooldown memory."""
        self._last_played.clear()
