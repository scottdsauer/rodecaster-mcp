"""Which USB multitrack input carries which strip (voice check, #95).

Pure data; no numpy. Desk-mapped on the Duo, fw 1.7.7 (H21,
``docs/DUO-PROTOCOL.md`` §9.1): inputs 1-2 are the stereo mix, then one pair
per strip in strip order. Channel 1 (voice) and Channel 3 (SMART pads) were
confirmed by ear and meter; Channel 6 (a mic, inputs 13-14) by SirColeslaw on
Windows (#131). The other strips follow the same layout but are not confirmed
yet. The Pro II is not mapped (needs a P-H check).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from rodecaster_mcp.model.capabilities import DeviceModel

DUO_STRIPS: Final = 9
DUO_CONFIRMED: Final = frozenset({1, 3, 6})
"""Strips whose track was confirmed: 1 and 3 at the desk (H21), 6 on Windows (#131)."""


class TrackNotMappedError(ValueError):
    """No known USB track for this strip on this model."""


@dataclass(frozen=True)
class Track:
    column: int
    """0-based input column in the recording."""
    confirmed: bool

    @property
    def label(self) -> str:
        return f"USB input {self.column + 1}"


def strip_track(model: DeviceModel, channel: int) -> Track:
    """The track carrying strip ``channel`` (1-based). Mono strips are copied to
    both inputs of the pair; the first one is used."""
    if model is not DeviceModel.DUO:
        raise TrackNotMappedError(
            f"the USB track layout is not mapped on the {model.value} yet (a desk "
            "check is needed), so the voice check can't record a single channel there"
        )
    if not 1 <= channel <= DUO_STRIPS:
        raise TrackNotMappedError(f"the Duo has strips 1-{DUO_STRIPS}, not {channel}")
    return Track(column=2 * channel, confirmed=channel in DUO_CONFIRMED)
