"""Synthetic voice-like test signals for the voice check (#95).

No real voice recordings go in this public repo. Instead, "speech" is noise
with a voice-like spectrum (flat 100-500 Hz, rolling off above), switched on
and off in random 0.25-0.6 s bursts with 0.15-0.4 s pauses, over a quiet noise
floor. Each problem fixture adds one defect to that base. Everything is seeded,
so measurements are repeatable.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

RATE = 48000
Samples = NDArray[np.float64]


def _shaped_noise(
    n: int, rng: np.random.Generator, low_boost_db: float, high_boost_db: float
) -> Samples:
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1.0 / RATE)
    mag = np.ones_like(f)
    below = f < 100
    mag[below] = (np.maximum(f[below], 1.0) / 100.0) ** 2
    above = f > 500
    mag[above] = 500.0 / f[above]
    mag[f < 200] *= 10 ** (low_boost_db / 20)
    mag[f > 5000] *= 10 ** (high_boost_db / 20)
    y = np.fft.irfft(spec * mag, n)
    return y / np.sqrt(np.mean(y**2))


def speech_like(
    seconds: float = 8.0,
    *,
    seed: int = 0,
    level_dbfs: float = -20.0,
    floor_dbfs: float = -75.0,
    low_boost_db: float = 0.0,
    high_boost_db: float = 0.0,
) -> Samples:
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    env = np.zeros(n)
    t = int(0.3 * RATE)
    while t < n:
        on = int(rng.uniform(0.25, 0.6) * RATE)
        off = int(rng.uniform(0.15, 0.4) * RATE)
        env[t : min(n, t + on)] = 1.0
        t += on + off
    ramp = int(0.01 * RATE)
    env = np.convolve(env, np.ones(ramp) / ramp, mode="same")
    voice = _shaped_noise(n, rng, low_boost_db, high_boost_db) * env * 10 ** (level_dbfs / 20)
    return voice + rng.standard_normal(n) * 10 ** (floor_dbfs / 20)


def good() -> Samples:
    """On-target level, clean, balanced: every check should pass."""
    return speech_like(level_dbfs=-15.0)


def silent() -> Samples:
    return np.random.default_rng(3).standard_normal(8 * RATE) * 10 ** (-80 / 20)


def add_hum(x: Samples, base: int = 60, level_dbfs: float = -45.0) -> Samples:
    t = np.arange(len(x)) / RATE
    a = 10 ** (level_dbfs / 20) * np.sqrt(2)
    hum = (
        np.sin(2 * np.pi * base * t)
        + 0.5 * np.sin(2 * np.pi * 2 * base * t)
        + 0.3 * np.sin(2 * np.pi * 3 * base * t)
    )
    return x + a * hum


def add_reverb(x: Samples, rt60: float = 0.8, wet: float = 0.5, seed: int = 1) -> Samples:
    rng = np.random.default_rng(seed)
    n = int(rt60 * 1.5 * RATE)
    t = np.arange(n) / RATE
    ir = rng.standard_normal(n) * 10 ** (-3 * t / rt60)
    ir /= np.sqrt(np.sum(ir**2))
    size = len(x) + n
    tail = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[: len(x)]
    return x + wet * tail


def add_echo(x: Samples, delay_s: float = 0.25, gain: float = 0.5) -> Samples:
    d = int(delay_s * RATE)
    y = x.copy()
    y[d:] += gain * x[:-d]
    return y
