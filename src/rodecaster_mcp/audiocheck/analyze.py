"""Measure a mono voice clip (voice check, #95).

Pure numpy, plus pyloudnorm for ITU-R BS.1770 loudness. No hardware, no
judgement: the pass/warn/fail thresholds live in ``grade.py``.

The clip is cut into short frames. Loud frames ("speech") give the level and
tone; the quietest frames ("pauses") give the noise floor and hum, so the
voice's own harmonics don't read as mains hum.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import numpy as np
import pyloudnorm
from numpy.typing import NDArray

Samples = NDArray[np.float64]

MIN_SECONDS: Final = 1.0
FLOOR_DB: Final = -120.0
"""Reported instead of -inf for digital silence."""
CLIP_LEVEL: Final = 0.999
SILENCE_DBFS: Final = -60.0
"""A speech level at or below this means there is no usable voice in the clip."""

_FRAME_MS: Final = 50
_DECAY_FRAME_MS: Final = 10
_SPEECH_BELOW_P90_DB: Final = 15.0
_DECAY_DROP_DB: Final = 20.0
_DECAY_CAP_MS: Final = 1000
_ECHO_LAG_S: Final = (0.05, 0.5)
_HUM_BASES: Final = (50, 60)
_HUM_HARMONICS: Final = (1, 2, 3)


class ClipTooShortError(ValueError):
    """The clip is shorter than :data:`MIN_SECONDS`."""


@dataclass(frozen=True)
class Measurements:
    duration_s: float
    rate: int
    integrated_lufs: float | None
    """BS.1770 integrated loudness; None when gating leaves nothing (near silence)."""
    true_peak_dbtp: float
    """Peak of the 4x-oversampled signal, dB relative to full scale."""
    clipped_fraction: float
    """Share of samples at or above :data:`CLIP_LEVEL`."""
    speech_level_dbfs: float
    """90th percentile of 50 ms frame RMS."""
    noise_floor_dbfs: float
    """10th percentile of 50 ms frame RMS."""
    hum_db: float
    """How far the mains family (f, 2f, 3f) stands above nearby spectrum, in pauses."""
    hum_hz: int
    """50 or 60: whichever family is stronger."""
    low_ratio_db: float | None
    """Energy 20-200 Hz relative to 200-5000 Hz, speech frames. None without signal."""
    high_ratio_db: float | None
    """Energy 5-20 kHz relative to 200-5000 Hz, speech frames. None without signal."""
    echo_score: float
    """Largest normalised autocorrelation at lags of 50-500 ms (0 = none, 1 = full repeat)."""
    decay_ms: float | None
    """Median time for the level to fall 20 dB after speech stops. None when the
    noise floor is within 20 dB of the speech (can't be measured) or no signal."""

    @property
    def has_signal(self) -> bool:
        return self.speech_level_dbfs > SILENCE_DBFS


def analyze(samples: Samples, rate: int) -> Measurements:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1:
        raise ValueError("analyze() takes a mono clip (1-D array)")
    if len(x) < MIN_SECONDS * rate:
        raise ClipTooShortError(f"clip is {len(x) / rate:.2f} s; need at least {MIN_SECONDS} s")

    blocks = _blocks(x, rate, _FRAME_MS)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    speech = _amp_db(float(np.percentile(rms, 90)))
    floor = _amp_db(float(np.percentile(rms, 10)))
    hum_db, hum_hz = _hum(blocks[rms <= np.percentile(rms, 30)].ravel(), rate)
    has_signal = speech > SILENCE_DBFS

    low, high = _speech_tone(blocks, rms, rate) if has_signal else (None, None)

    decay: float | None = None
    if has_signal and speech - floor >= _DECAY_DROP_DB:
        decay = _decay(x, rate)

    return Measurements(
        duration_s=len(x) / rate,
        rate=rate,
        integrated_lufs=_lufs(x, rate),
        true_peak_dbtp=true_peak_dbtp(x),
        clipped_fraction=float(np.mean(np.abs(x) >= CLIP_LEVEL)),
        speech_level_dbfs=speech,
        noise_floor_dbfs=floor,
        hum_db=hum_db,
        hum_hz=hum_hz,
        low_ratio_db=low,
        high_ratio_db=high,
        echo_score=_echo(x, rate) if has_signal else 0.0,
        decay_ms=decay,
    )


def speech_tone(samples: Samples, rate: int) -> tuple[float | None, float | None]:
    """``(low_ratio_db, high_ratio_db)`` exactly as :func:`analyze` measures them,
    without the rest; ``(None, None)`` when there is no signal."""
    x = np.asarray(samples, dtype=np.float64)
    blocks = _blocks(x, rate, _FRAME_MS)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    if _amp_db(float(np.percentile(rms, 90))) <= SILENCE_DBFS:
        return None, None
    return _speech_tone(blocks, rms, rate)


def _speech_tone(blocks: Samples, rms: Samples, rate: int) -> tuple[float, float]:
    loud = blocks[rms >= np.percentile(rms, 90) / 10 ** (_SPEECH_BELOW_P90_DB / 20)]
    return _tone(loud.ravel(), rate)


def _amp_db(v: float) -> float:
    return max(FLOOR_DB, 20.0 * float(np.log10(max(v, 1e-12))))


def _power_ratio_db(a: float, b: float) -> float:
    return 10.0 * float(np.log10(max(a, 1e-30) / max(b, 1e-30)))


def _blocks(x: Samples, rate: int, ms: int) -> Samples:
    h = int(rate * ms / 1000)
    k = len(x) // h
    return x[: k * h].reshape(k, h)


def _lufs(x: Samples, rate: int) -> float | None:
    value = float(pyloudnorm.Meter(rate).integrated_loudness(x))
    return value if np.isfinite(value) else None


def true_peak_dbtp(samples: Samples) -> float:
    """True peak in dBTP: the peak of the 4x-oversampled signal (FFT
    interpolation). The one implementation: the preview renderer's -1 dBTP cap
    uses it too, so a capped preview grades at exactly the limit."""
    x = np.asarray(samples, dtype=np.float64)
    up = np.fft.irfft(np.fft.rfft(x), 4 * len(x)) * 4.0
    return _amp_db(
        max(float(np.max(np.abs(up), initial=0.0)), float(np.max(np.abs(x), initial=0.0)))
    )


def _band_power(x: Samples, rate: int, lo: float, hi: float) -> float:
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1.0 / rate)
    return float(spec[(f >= lo) & (f < hi)].sum())


def _tone(x: Samples, rate: int) -> tuple[float, float]:
    low = _band_power(x, rate, 20.0, 200.0)
    mid = _band_power(x, rate, 200.0, 5000.0)
    high = _band_power(x, rate, 5000.0, 20000.0)
    return _power_ratio_db(low, mid), _power_ratio_db(high, mid)


def _hum(quiet: Samples, rate: int) -> tuple[float, int]:
    seg = rate  # one-second blocks: 1 Hz bins
    if len(quiet) < seg:
        quiet = np.pad(quiet, (0, seg - len(quiet)))
    window = np.hanning(seg)
    power = np.zeros(seg // 2 + 1)
    for b in range(len(quiet) // seg):
        power += np.abs(np.fft.rfft(quiet[b * seg : (b + 1) * seg] * window)) ** 2
    f = np.fft.rfftfreq(seg, 1.0 / rate)
    best_db, best_hz = 0.0, _HUM_BASES[-1]
    for base in _HUM_BASES:
        proms = []
        for n in _HUM_HARMONICS:
            fc = base * n
            peak = float(power[(f >= fc - 1) & (f <= fc + 1)].max())
            near = ((f >= fc - 15) & (f <= fc - 5)) | ((f >= fc + 5) & (f <= fc + 15))
            proms.append(_power_ratio_db(peak, float(np.median(power[near]))))
        score = float(np.mean(proms))
        if score > best_db:
            best_db, best_hz = score, base
    return best_db, best_hz


def _echo(x: Samples, rate: int) -> float:
    n = len(x)
    spec = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(np.abs(spec) ** 2)[:n]
    if ac[0] <= 0:
        return 0.0
    lo, hi = int(_ECHO_LAG_S[0] * rate), min(n, int(_ECHO_LAG_S[1] * rate))
    return float(np.max(ac[lo:hi] / ac[0])) if hi > lo else 0.0


def _decay(x: Samples, rate: int) -> float | None:
    blocks = _blocks(x, rate, _DECAY_FRAME_MS)
    level = 20.0 * np.log10(np.maximum(np.sqrt(np.mean(blocks**2, axis=1)), 1e-12))
    active = level >= np.percentile(level, 90) - _SPEECH_BELOW_P90_DB
    cap = _DECAY_CAP_MS // _DECAY_FRAME_MS
    decays: list[float] = []
    for i in range(1, len(level)):
        if not (active[i - 1] and not active[i]):
            continue
        ref = float(np.median(level[max(0, i - 10) : i]))
        j = i
        while j < len(level) and level[j] > ref - _DECAY_DROP_DB and j - i < cap:
            j += 1
        if j < len(level):
            decays.append(float((j - i) * _DECAY_FRAME_MS))
    return float(np.median(decays)) if decays else None
