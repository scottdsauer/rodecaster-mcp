"""Channel strips, routing cells and processing toggles, discovered from the live tree.

Everything here is derived from the state tree and :func:`~..model.layout.discover_layout`
at call time: no objID or path is hard-coded (CLAUDE.md rule 2).

**Friendly names are index-based.** A strip is named ``"Channel N"`` (id
``channel-N``) after its 1-based position in the first CHANNEL run. That is a
fact about the tree. What the strip *carries* (Mic 1, USB, Bluetooth...) is
not verified on the Duo yet:

* ``channelInputSource`` codes come from prior art and disagree for codes 2-6
  on a Duo (PRIOR-ART-NOTES §5; checklist **H7**);
* the mix-bus meanings (headphone 1, USB 1...) come from gcdkgrnvle's
  ``names.js`` and are not hardware-checked either (**H8**).

So those labels are only ever returned as *hints* next to
``mapping_verified: false``, and :func:`resolve_channel` refuses to look a
strip up by them until :data:`SOURCE_MAPPING_VERIFIED` is flipped (after H7).
That keeps a wrong label from muting the wrong person.

Mute state always goes through :mod:`.mute`; nothing here touches the wire bool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from rodecaster_duo_mcp.domain import mute
from rodecaster_duo_mcp.model.layout import Layout, discover_layout
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import juce_var as jv

Path = tuple[int, ...]

SOURCE_MAPPING_VERIFIED: Final[bool] = False
"""Whether ``channelInputSource`` code -> label is hardware-verified (checklist H7)."""

BUS_MAPPING_VERIFIED: Final[bool] = False
"""Whether MIX bus index -> output label is hardware-verified (checklist H8)."""

SOURCE_HINTS: Final[dict[int, str]] = {
    0: "Mic 1",
    1: "Mic 2",
    7: "USB 1",
    8: "USB chat",
    9: "USB 2",
    10: "Bluetooth",
    11: "SMART pads",
}
"""Prior-art source labels (gcdkgrnvle names.js, Yeradon core.rs). Codes 2-6 are
disputed for the Duo (wireless? headset?) and deliberately left out. UNVERIFIED."""

BUS_HINTS: Final[tuple[str, ...]] = (
    "Headphone 1",
    "Headphone 2",
    "Headphone 3",
    "Headphone 4",
    "Speaker",
    "Recording",
    "Bluetooth",
    "USB 1",
    "USB chat",
    "USB 2",
    "Call Me 1",
    "Call Me 2",
    "Call Me 3",
)
"""Prior-art bus labels for buses 0-12 (gcdkgrnvle names.js:115-165). UNVERIFIED."""

PROCESSORS: Final[dict[str, str]] = {
    "hpf": "hpfOn",
    "noise_gate": "noiseGateOn",
    "compressor": "compressorOn",
    "deesser": "deesserOn",
    "aphex": "aphexOn",
    "eq": "eqOn",
    "bypass_processing": "channelBypassProcessing",
}
"""Processing on/off toggles on a CHANNEL strip -> property. Each one is an
allowlist entry (hpfOn tier 1, the rest tier 2)."""


class UnknownChannelError(LookupError):
    """No strip matches the requested name."""


@dataclass(frozen=True)
class Channel:
    index: int
    """0-based position in the first CHANNEL run."""
    path: Path
    master: bool
    """The last strip of the first run is treated as the master strip (gate rule)."""

    @property
    def number(self) -> int:
        return self.index + 1

    @property
    def name(self) -> str:
        return f"Channel {self.number}"

    @property
    def id(self) -> str:
        return f"channel-{self.number}"


def channels(tree: StateTree) -> list[Channel]:
    """Every strip in the first CHANNEL run, in order."""
    runs = tree.runs("CHANNEL")
    if not runs:
        return []
    start, count = runs[0]
    return [Channel(i, (start + i,), master=i == count - 1) for i in range(count)]


# A separator is only allowed after a prefix: "channel-1" and "ch 1" are fine, but
# "-1" must not resolve to Channel 1 (#48).
_NAME = re.compile(r"^(?:(?:channel|strip|ch)[\s_-]*)?(\d+)$")


def resolve_channel(tree: StateTree, name: str | int) -> Channel:
    """Find a strip by ``"Channel N"`` / ``"channel-N"`` / ``"N"`` (1-based) or int N.

    Source labels such as "Mic 1" are refused while :data:`SOURCE_MAPPING_VERIFIED`
    is false, with a message pointing at ``list_channels``.
    """
    strips = channels(tree)
    valid = ", ".join(c.name for c in strips) or "none (no CHANNEL run in the tree)"
    if isinstance(name, int):
        number: int | None = name
    else:
        m = _NAME.match(name.strip().lower())
        number = int(m.group(1)) if m else None
    if number is None:
        if isinstance(name, str) and _is_source_label(name):
            raise UnknownChannelError(
                f"{name!r} is a source label, and the strip <-> source mapping is not "
                "hardware-verified yet (checklist H7), so channels are not looked "
                "up by it. Call list_channels, check its source_hint (unverified), and use "
                f"the channel name. Valid names: {valid}"
            )
        raise UnknownChannelError(f"unknown channel {name!r}. Valid names: {valid}")
    if not 1 <= number <= len(strips):
        raise UnknownChannelError(f"no channel {number}. Valid names: {valid}")
    return strips[number - 1]


def _is_source_label(name: str) -> bool:
    lowered = name.strip().lower()
    return any(lowered == label.lower() for label in SOURCE_HINTS.values())


def _bool(tree: StateTree, path: Path, name: str) -> bool | None:
    value = tree.get(path, name)
    return value.value if isinstance(value, jv.VBool) else None


def is_muted(tree: StateTree, path: Path, name: str = "channelOutputMute") -> bool | None:
    """Muted state through the domain polarity helper; None if absent or not a bool."""
    value = tree.get(path, name)
    if not isinstance(value, jv.VBool):
        return None
    return mute.wire_is_muted(value)


def input_source(tree: StateTree, path: Path) -> int | None:
    value = tree.get(path, "channelInputSource")
    return value.value if isinstance(value, jv.VInt) else None


def source_hint(code: int | None) -> str | None:
    if code is None:
        return None
    if code < 0:
        return "unassigned"
    return SOURCE_HINTS.get(code)


def bus_hint(bus: int) -> str | None:
    return BUS_HINTS[bus] if 0 <= bus < len(BUS_HINTS) else None


def processing_state(tree: StateTree, path: Path) -> dict[str, bool | None]:
    return {proc: _bool(tree, path, prop) for proc, prop in PROCESSORS.items()}


def cue_enabled(tree: StateTree, path: Path) -> bool | None:
    return _bool(tree, path, "channelCueEnable")


@dataclass(frozen=True)
class MixCell:
    source: int
    bus: int
    path: Path


def mix_cells(tree: StateTree, layout: Layout | None = None) -> list[MixCell]:
    """Every addressable MIX cell (first run only, H8) as (source, bus, path)."""
    layout = discover_layout(tree) if layout is None else layout
    if layout.first_mix is None:
        return []
    return [
        MixCell(src, bus, layout.mix_cell(src, bus))
        for src in range(layout.sources)
        for bus in range(layout.mixes_per_source)
    ]
