"""Generate lightweight, gentle cat sound effects (.wav) for desktop and Android.

Outputs 4 mono 22050Hz 16-bit PCM WAV files into both:
- assets/sfx/
- android/app/src/main/res/raw/

Total size per directory stays strictly under 120 KB (~86 KB).
Uses only Python standard library (zero external dependencies).
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path
from typing import Callable

SAMPLE_RATE = 22050
SAMPLE_WIDTH_BYTES = 2  # 16-bit signed PCM
CHANNELS = 1
MAX_TOTAL_BYTES = 120 * 1024

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DESKTOP_SFX_DIR = PROJECT_ROOT / "assets" / "sfx"
ANDROID_RAW_DIR = PROJECT_ROOT / "android" / "app" / "src" / "main" / "res" / "raw"


def _clamp_sample(value: float) -> float:
    return max(-1.0, min(1.0, value))


def _fade_envelope(index: int, total: int, fade_in_sec: float, fade_out_sec: float) -> float:
    """Smooth raised-cosine fade-in and fade-out to avoid any click or pop."""
    fade_in = max(1, int(fade_in_sec * SAMPLE_RATE))
    fade_out = max(1, int(fade_out_sec * SAMPLE_RATE))
    env = 1.0
    if index < fade_in:
        env *= 0.5 * (1.0 - math.cos(math.pi * index / fade_in))
    rem = total - 1 - index
    if rem < fade_out:
        env *= 0.5 * (1.0 - math.cos(math.pi * rem / fade_out))
    return env


def _one_pole_lowpass(samples: list[float], cutoff_hz: float) -> list[float]:
    """Simple gentle one-pole low-pass filter to remove harsh high frequencies."""
    if not samples:
        return samples
    rc = 1.0 / (2.0 * math.pi * max(1.0, cutoff_hz))
    dt = 1.0 / SAMPLE_RATE
    alpha = dt / (rc + dt)
    out = [0.0] * len(samples)
    prev = samples[0] * alpha
    out[0] = prev
    for i in range(1, len(samples)):
        prev = prev + alpha * (samples[i] - prev)
        out[i] = prev
    return out


def _normalize_peak(samples: list[float], target_peak: float) -> list[float]:
    peak = max((abs(x) for x in samples), default=0.0)
    if peak <= 1e-9:
        return samples
    scale = target_peak / peak
    return [_clamp_sample(x * scale) for x in samples]


def synthesize_purr(duration_sec: float = 0.75) -> list[float]:
    """Warm, soft cat purr (~0.75s): 26Hz AM-modulated low warm tone + gentle breath."""
    total = int(round(duration_sec * SAMPLE_RATE))
    rng = random.Random(101)

    raw_noise = [rng.uniform(-1.0, 1.0) for _ in range(total)]
    soft_breath = _one_pole_lowpass(_one_pole_lowpass(raw_noise, 260.0), 220.0)

    samples: list[float] = []
    for i in range(total):
        t = i / SAMPLE_RATE
        # 26Hz rhythmic purr tremor with slight organic drift
        am = 0.55 + 0.45 * math.sin(2.0 * math.pi * 26.0 * t + 0.18 * math.sin(2.0 * math.pi * 2.1 * t))
        # Warm low vocal-fold harmonics (52Hz..156Hz)
        carrier = (
            0.52 * math.sin(2.0 * math.pi * 52.0 * t)
            + 0.30 * math.sin(2.0 * math.pi * 78.0 * t + 0.4)
            + 0.16 * math.sin(2.0 * math.pi * 104.0 * t + 0.9)
            + 0.08 * math.sin(2.0 * math.pi * 156.0 * t + 1.3)
        )
        # Subtle inhale/exhale swell across the 0.75s phrase
        phrase = 0.78 + 0.22 * math.sin(math.pi * t / duration_sec)
        env = _fade_envelope(i, total, fade_in_sec=0.11, fade_out_sec=0.18)
        sample = (carrier * am + 0.35 * soft_breath[i] * (0.65 + 0.35 * am)) * phrase * env
        samples.append(sample)

    smoothed = _one_pole_lowpass(samples, 650.0)
    return _normalize_peak(smoothed, target_peak=0.34)


def synthesize_meow_soft(duration_sec: float = 0.42) -> list[float]:
    """Gentle, melodic soft meow (~0.42s) with smooth formant-shaped pitch glide."""
    total = int(round(duration_sec * SAMPLE_RATE))
    rng = random.Random(202)
    breath_noise = _one_pole_lowpass([rng.uniform(-1.0, 1.0) for _ in range(total)], 900.0)

    samples: list[float] = []
    phase = 0.0
    for i in range(total):
        t = i / SAMPLE_RATE
        u = t / duration_sec  # normalized [0, 1]
        # Smooth rising-then-falling kitten pitch contour (450Hz -> 585Hz -> 415Hz)
        if u < 0.38:
            k = u / 0.38
            freq = 450.0 + 135.0 * (0.5 - 0.5 * math.cos(math.pi * k))
        else:
            k = (u - 0.38) / 0.62
            freq = 585.0 - 170.0 * (0.5 - 0.5 * math.cos(math.pi * k))
        # Subtle natural vibrato
        freq *= 1.0 + 0.008 * math.sin(2.0 * math.pi * 6.5 * t)

        phase += 2.0 * math.pi * freq / SAMPLE_RATE

        # Soft vowel opening ("m-e-a-o-w"): 2nd harmonic swells gently in the middle
        vowel_open = math.sin(math.pi * max(0.0, min(1.0, (u - 0.05) / 0.90)))
        tone = (
            0.70 * math.sin(phase)
            + (0.16 + 0.20 * vowel_open) * math.sin(2.0 * phase + 0.3)
            + (0.04 + 0.07 * vowel_open) * math.sin(3.0 * phase + 0.7)
            + 0.02 * math.sin(4.0 * phase + 1.1)
        )
        # Gentle envelope: soft onset, warm sustain, tender tail
        attack_release = math.sin(math.pi * (u ** 0.78))
        env = _fade_envelope(i, total, fade_in_sec=0.045, fade_out_sec=0.095) * attack_release
        sample = (tone + 0.04 * breath_noise[i] * (1.0 - 0.5 * u)) * env
        samples.append(sample)

    smoothed = _one_pole_lowpass(samples, 2200.0)
    return _normalize_peak(smoothed, target_peak=0.32)


def synthesize_crunch(duration_sec: float = 0.55) -> list[float]:
    """Soft kibble/treat nibble crunch (~0.55s): 3 gentle rounded grain bursts."""
    total = int(round(duration_sec * SAMPLE_RATE))
    rng = random.Random(303)

    # Filtered noise base for soft crispness without piercing hiss
    noise = [rng.uniform(-1.0, 1.0) for _ in range(total)]
    lp_hi = _one_pole_lowpass(noise, 1850.0)
    lp_lo = _one_pole_lowpass(noise, 240.0)
    band_noise = [hi - lo for hi, lo in zip(lp_hi, lp_lo)]

    # Three small nibble centers (seconds, width, amplitude)
    bites = (
        (0.08, 0.045, 0.85),
        (0.24, 0.052, 1.00),
        (0.41, 0.048, 0.78),
    )

    samples: list[float] = []
    for i in range(total):
        t = i / SAMPLE_RATE
        burst = 0.0
        for center, width, amp in bites:
            dt = t - center
            if abs(dt) < width * 2.5:
                # Asymmetric nibble grain (faster bite, softer crumble)
                sigma = width * (0.55 if dt < 0 else 1.0)
                g = math.exp(-0.5 * (dt / sigma) ** 2)
                # Micro-crackle modulation inside each bite
                crackle = 0.65 + 0.35 * math.sin(2.0 * math.pi * 68.0 * dt + center * 30.0)
                tap = (
                    0.32 * math.sin(2.0 * math.pi * 340.0 * t + center * 12.0)
                    + 0.22 * math.sin(2.0 * math.pi * 690.0 * t)
                )
                burst += amp * g * (band_noise[i] * crackle + 0.45 * tap)
        env = _fade_envelope(i, total, fade_in_sec=0.02, fade_out_sec=0.05)
        samples.append(burst * env)

    smoothed = _one_pole_lowpass(samples, 2000.0)
    return _normalize_peak(smoothed, target_peak=0.30)


def synthesize_bell_soft(duration_sec: float = 0.24) -> list[float]:
    """Delicate mini collar bell (~0.24s) with soft attack and gentle shimmer decay."""
    total = int(round(duration_sec * SAMPLE_RATE))
    samples: list[float] = []
    for i in range(total):
        t = i / SAMPLE_RATE
        # Soft bell partials kept well below harsh sibilance range
        decay_main = math.exp(-13.5 * t)
        decay_hi = math.exp(-22.0 * t)
        shimmer = 1.0 + 0.05 * math.sin(2.0 * math.pi * 18.0 * t)
        tone = (
            0.72 * math.sin(2.0 * math.pi * 1175.0 * t) * decay_main
            + 0.24 * math.sin(2.0 * math.pi * 1760.0 * t + 0.5) * decay_hi
            + 0.14 * math.sin(2.0 * math.pi * 2350.0 * t + 1.1) * decay_hi
        ) * shimmer
        env = _fade_envelope(i, total, fade_in_sec=0.009, fade_out_sec=0.045)
        samples.append(tone * env)

    smoothed = _one_pole_lowpass(samples, 2800.0)
    return _normalize_peak(smoothed, target_peak=0.26)


SFX_GENERATORS: dict[str, Callable[[], list[float]]] = {
    "purr": synthesize_purr,
    "meow_soft": synthesize_meow_soft,
    "crunch": synthesize_crunch,
    "bell_soft": synthesize_bell_soft,
}


def write_wav_pcm16(path: Path, samples: list[float], sample_rate: int = SAMPLE_RATE) -> int:
    """Write mono 16-bit signed PCM WAV and return file size in bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = bytearray(len(samples) * SAMPLE_WIDTH_BYTES)
    for idx, sample in enumerate(samples):
        val = int(round(_clamp_sample(sample) * 32767.0))
        struct.pack_into("<h", pcm, idx * 2, val)

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH_BYTES)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))

    return path.stat().st_size


def generate_all_sfx(
    target_dirs: tuple[Path, ...] = (DESKTOP_SFX_DIR, ANDROID_RAW_DIR),
) -> dict[Path, dict[str, int]]:
    """Generate all 4 WAV files into each target directory and verify size budget."""
    rendered: dict[str, list[float]] = {
        name: generator() for name, generator in SFX_GENERATORS.items()
    }
    report: dict[Path, dict[str, int]] = {}
    for directory in target_dirs:
        dir_sizes: dict[str, int] = {}
        for name, samples in rendered.items():
            wav_path = directory / f"{name}.wav"
            dir_sizes[wav_path.name] = write_wav_pcm16(wav_path, samples)
        total_bytes = sum(dir_sizes.values())
        if total_bytes >= MAX_TOTAL_BYTES:
            raise RuntimeError(
                f"SFX total size in {directory} ({total_bytes} B) exceeds budget ({MAX_TOTAL_BYTES} B)"
            )
        report[directory] = dir_sizes
    return report


def main() -> None:
    report = generate_all_sfx()
    for directory, sizes in report.items():
        total = sum(sizes.values())
        print(f"[generate_sfx] {directory} -> total {total} bytes ({total / 1024:.2f} KB)")
        for filename, size in sizes.items():
            print(f"  - {filename}: {size} bytes ({size / 1024:.2f} KB)")


if __name__ == "__main__":
    main()
