"""Render a preview of a setting option from the processed clip (voice check, #95).

Phase 3 previews only add or cut (spec, phase 3 addendum): gain, a 12 dB/oct
high-pass, and low/high shelves, as RBJ-cookbook biquads. Compression, gate,
de-esser and APHEX can't be undone from a processed clip, so they are never
modelled. A stacked high-pass on a clip the console already high-passed is an
approximation (steeper below the old corner); good enough to hear the change.

The -1 dBTP limit always holds: a clip that would end up louder (a boost, a
boosting shelf, or an input already over the limit) is trimmed and reports
``capped``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray
from scipy import signal

Samples = NDArray[np.float64]

PEAK_LIMIT_DBTP: Final = -1.0
_Q_BUTTERWORTH: Final = 1.0 / math.sqrt(2.0)


@dataclass(frozen=True)
class Gain:
    db: float


@dataclass(frozen=True)
class HighPass:
    hz: float


@dataclass(frozen=True)
class LowShelf:
    hz: float
    db: float


@dataclass(frozen=True)
class HighShelf:
    hz: float
    db: float


Step = Gain | HighPass | LowShelf | HighShelf


@dataclass(frozen=True)
class Rendered:
    samples: Samples
    gain_db: float
    """The gain actually applied; negative when a hot or boosted clip was trimmed."""
    capped: bool


def true_peak_dbtp(samples: Samples) -> float:
    """True peak in dBTP; upsamples 4x (designed for 48 kHz clips)."""
    x = np.asarray(samples, dtype=np.float64)
    up = signal.resample_poly(x, 4, 1)
    peak = max(float(np.max(np.abs(up), initial=0.0)), float(np.max(np.abs(x), initial=0.0)))
    return 20.0 * math.log10(max(peak, 1e-12))


def render(samples: Samples, rate: int, steps: Sequence[Step]) -> Rendered:
    y = np.array(samples, dtype=np.float64)  # a copy: the input is never changed
    gain = sum(s.db for s in steps if isinstance(s, Gain))
    sos = [_biquad(s, rate) for s in steps if not isinstance(s, Gain)]
    if sos:
        y = signal.sosfilt(np.array(sos), y)
    room = PEAK_LIMIT_DBTP - true_peak_dbtp(y)
    capped = gain > room
    if capped:
        gain = room  # may be negative: a hot or boosted clip is trimmed
    if gain:
        y = y * 10 ** (gain / 20)
    return Rendered(y, float(gain), capped)


def _biquad(step: HighPass | LowShelf | HighShelf, rate: int) -> list[float]:
    w0 = 2.0 * math.pi * step.hz / rate
    cos, sin = math.cos(w0), math.sin(w0)
    if isinstance(step, HighPass):
        alpha = sin / (2.0 * _Q_BUTTERWORTH)
        b = [(1 + cos) / 2, -(1 + cos), (1 + cos) / 2]
        a = [1 + alpha, -2 * cos, 1 - alpha]
    else:
        amp = 10 ** (step.db / 40)
        alpha = sin / 2 * math.sqrt(2.0)  # shelf slope S = 1
        k = 2 * math.sqrt(amp) * alpha
        if isinstance(step, LowShelf):
            b = [
                amp * ((amp + 1) - (amp - 1) * cos + k),
                2 * amp * ((amp - 1) - (amp + 1) * cos),
                amp * ((amp + 1) - (amp - 1) * cos - k),
            ]
            a = [
                (amp + 1) + (amp - 1) * cos + k,
                -2 * ((amp - 1) + (amp + 1) * cos),
                (amp + 1) + (amp - 1) * cos - k,
            ]
        else:
            b = [
                amp * ((amp + 1) + (amp - 1) * cos + k),
                -2 * amp * ((amp - 1) + (amp + 1) * cos),
                amp * ((amp + 1) + (amp - 1) * cos - k),
            ]
            a = [
                (amp + 1) - (amp - 1) * cos + k,
                2 * ((amp - 1) - (amp + 1) * cos),
                (amp + 1) - (amp - 1) * cos - k,
            ]
    return [*(v / a[0] for v in b), 1.0, a[1] / a[0], a[2] / a[0]]
