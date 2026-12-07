"""Stored 0-1 values <-> real units, for values measured at the desk (H21).

The console stores most processing amounts as JUCE ``NormalisableRange``
proportions with skew 0.5: ``stored = sqrt((value - min) / (max - min))``
(DUO-PROTOCOL §9.3). Only mappings **verified on hardware** live here, so a
friendly value shown to the user is never a guess. Today that is the HPF
frequency (Duo 1.7.7: 70 Hz <-> 0.527046, and a predicted 100 Hz <-> 0.6667
read back as 0.66705). Fitted-from-one-point ranges stay in the protocol doc
until a second point confirms them.
"""

from __future__ import annotations

import math
from typing import Final

HPF_MIN_HZ: Final = 20.0
HPF_MAX_HZ: Final = 200.0


def _skewed(stored: float, lo: float, hi: float) -> float:
    return lo + (hi - lo) * stored * stored


def _unskewed(value: float, lo: float, hi: float) -> float:
    return math.sqrt((value - lo) / (hi - lo))


def hpf_hz(stored: float) -> float:
    """``CHANNEL.hpfFrequency`` stored value -> Hz."""
    return _skewed(stored, HPF_MIN_HZ, HPF_MAX_HZ)


def hpf_stored(hz: float) -> float:
    """Hz -> ``CHANNEL.hpfFrequency`` stored value."""
    return _unskewed(hz, HPF_MIN_HZ, HPF_MAX_HZ)


def describe(node_type: str, name: str, value: object) -> str | None:
    """A friendly form of one stored value, or None when no verified unit is known."""
    if not isinstance(value, float):
        return None
    if node_type == "CHANNEL" and name == "hpfFrequency":
        return f"{hpf_hz(value):.1f} Hz"
    return None
