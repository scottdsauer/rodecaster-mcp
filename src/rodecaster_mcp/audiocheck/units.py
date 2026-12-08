"""Stored 0-1 values <-> screen units for processing amounts (voice check, #95).

From the H21 desk session (``docs/DUO-PROTOCOL.md`` §9.3). Most ranges are JUCE
``NormalisableRange`` with skew 0.5: ``stored = ((value - lo) / (hi - lo)) ** skew``.
Only properties whose map fits the desk points are here; anything else is
unmapped, and the voice check turns a change to it into a by-hand instruction.
Pure data; no numpy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from rodecaster_mcp.model.capabilities import DeviceModel

MapStatus = Literal["verified", "fit"]
"""verified: a prediction was checked on the console; fit: exact fit to one desk point."""


@dataclass(frozen=True)
class UnitMap:
    name: str
    unit: str
    lo: float
    hi: float
    skew: float
    status: MapStatus
    screen: str
    """Where it is on the console's advanced processing screen (section > control)."""

    def to_screen(self, stored: float) -> float:
        s = min(max(stored, 0.0), 1.0)
        return float(self.lo + (self.hi - self.lo) * s ** (1.0 / self.skew))

    def to_stored(self, screen: float) -> float:
        v = min(max(screen, self.lo), self.hi)
        return float(((v - self.lo) / (self.hi - self.lo)) ** self.skew)


_DUO_177: Final = {
    m.name: m
    for m in (
        UnitMap("hpfFrequency", "Hz", 20.0, 200.0, 0.5, "verified", "HIGH-PASS FILTER > Frequency"),
        UnitMap("compressorGain", "dB", 0.0, 9.0, 1.0, "fit", "COMPELLOR > Gain"),
    )
}
_MAPS: Final[dict[tuple[DeviceModel, str], dict[str, UnitMap]]] = {
    (DeviceModel.DUO, "1.7.7"): _DUO_177,
}


def unit_map(model: DeviceModel, firmware: str | None, prop: str) -> UnitMap | None:
    if firmware is None:
        return None
    return _MAPS.get((model, firmware), {}).get(prop)
