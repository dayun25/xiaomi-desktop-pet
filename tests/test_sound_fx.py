"""Unit tests for lightweight desktop sound effects player and WAV asset verification."""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from app.sound_fx import DEFAULT_BUILTIN_SFX_DIR, SFX_EVENT_NAMES, SoundFxPlayer
from scripts.generate_sfx import ANDROID_RAW_DIR, DESKTOP_SFX_DIR, MAX_TOTAL_BYTES, SAMPLE_RATE


@pytest.mark.parametrize("sfx_dir", [DESKTOP_SFX_DIR, ANDROID_RAW_DIR])
def test_generated_wav_assets_valid_and_under_budget(sfx_dir: Path) -> None:
    assert sfx_dir.is_dir(), f"Missing SFX directory: {sfx_dir}"
    total_size = 0
    for name in SFX_EVENT_NAMES:
        wav_path = sfx_dir / f"{name}.wav"
        assert wav_path.is_file(), f"Missing WAV file: {wav_path}"
        file_size = wav_path.stat().st_size
        assert file_size > 44
        total_size += file_size

        with wave.open(str(wav_path), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == SAMPLE_RATE
            nframes = wf.getnframes()
            assert nframes > int(0.15 * SAMPLE_RATE)
            raw = wf.readframes(nframes)
            samples = struct.unpack(f"<{nframes}h", raw)
            peak = max(abs(s) for s in samples)
            assert 1000 < peak < 26000  # audible, soft, non-clipping

    assert total_size < MAX_TOTAL_BYTES, (
        f"Total SFX size in {sfx_dir} is {total_size} bytes (>= {MAX_TOTAL_BYTES})"
    )


def test_sound_fx_module_does_not_import_qt_multimedia() -> None:
    import ast

    tree = ast.parse(Path("app/sound_fx.py").read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
            imported.extend(f"{node.module}.{alias.name}" for alias in node.names)
    assert all("QtMultimedia" not in name for name in imported)


def test_sound_fx_disabled_by_default_and_plays_when_enabled() -> None:
    played_paths: list[Path] = []
    now = [10.0]

    player = SoundFxPlayer(
        builtin_dir=DEFAULT_BUILTIN_SFX_DIR,
        clock=lambda: now[0],
        backend_play=lambda p: (played_paths.append(p) or True),
    )
    assert player.enabled is False
    assert player.play("purr") is False
    assert played_paths == []

    player.enabled = True
    assert player.play("purr") is True
    assert len(played_paths) == 1
    assert played_paths[0] == DEFAULT_BUILTIN_SFX_DIR / "purr.wav"


def test_sound_fx_prefers_custom_wav_override_and_falls_back(tmp_path: Path) -> None:
    custom_dir = tmp_path / "sfx"
    custom_dir.mkdir()
    custom_purr = custom_dir / "purr.wav"
    custom_purr.write_bytes((DEFAULT_BUILTIN_SFX_DIR / "purr.wav").read_bytes())

    played_paths: list[Path] = []
    player = SoundFxPlayer(
        enabled=True,
        custom_dir=custom_dir,
        builtin_dir=DEFAULT_BUILTIN_SFX_DIR,
        clock=lambda: 100.0,
        backend_play=lambda p: (played_paths.append(p) or True),
    )

    assert player.resolve_sound_path("purr") == custom_purr
    assert player.resolve_sound_path("meow_soft") == DEFAULT_BUILTIN_SFX_DIR / "meow_soft.wav"

    assert player.play("purr") is True
    assert player.play("meow_soft") is True
    assert played_paths == [custom_purr, DEFAULT_BUILTIN_SFX_DIR / "meow_soft.wav"]


def test_sound_fx_cooldown_mute_dnd_and_path_safety() -> None:
    played: list[str] = []
    now = [10.0]

    player = SoundFxPlayer(
        enabled=True,
        cooldown_sec=1.2,
        builtin_dir=DEFAULT_BUILTIN_SFX_DIR,
        clock=lambda: now[0],
        backend_play=lambda p: (played.append(p.stem) or True),
    )

    assert player.play("crunch") is True
    # Within 1.2s cooldown -> blocked
    now[0] = 10.6
    assert player.play("crunch") is False
    # Different event is independent of crunch cooldown
    assert player.play("bell_soft") is True
    # After 1.2s cooldown -> allowed again
    now[0] = 11.25
    assert player.play("crunch") is True
    assert played == ["crunch", "bell_soft", "crunch"]

    # Mute and low-disturbance suppress playback
    now[0] = 20.0
    player.muted = True
    assert player.play("purr") is False
    player.muted = False
    player.low_disturbance = True
    assert player.play("purr") is False
    player.low_disturbance = False
    assert player.play("purr") is True

    # Invalid / traversal names safely rejected
    assert player.play("../purr") is False
    assert player.play("") is False
    assert player.play("nonexistent_sfx") is False


def test_sound_fx_headless_offscreen_degrades_silently(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    player = SoundFxPlayer(enabled=True, builtin_dir=DEFAULT_BUILTIN_SFX_DIR)
    assert player.play("purr") is False
