"""Runtime layout discovery: counts and bases of the node families.

Every family is the *first* contiguous run of its type (PRIOR-ART-NOTES §5,
ported from Yeradon ``src/layout.rs`` / gcdkgrnvle ``layout.js``). The number
of buses per source is read from the device: MIXMINUSES has one entry per
output bus, **in total over all root runs** (issue #11). The count is always
reported (``Layout.reported_buses``), but addressing only trusts counts in
:data:`KNOWN_BUS_COUNTS`. Today that is 13: seen on the Duo 1.7.4 / 1.7.7
(fixtures, H3) and documented by prior art for the Pro II 1.7.3 (rodey's
PROTOCOL.md: first MIX at 76). The Pro II value is not yet checked on Yash's
console (P-H3). A prior-art document alone is not enough to add a *new*
count: it needs a hardware check. The sources dimension is then
``first MIX run length / buses``.

The MIX matrix is accepted only when

* the first MIX run starts after the first CHANNEL (true on 1.7.4 and 1.7.7),
* the MIXMINUSES total is a trusted bus count,
* the first MIX run's length divides evenly by that count.

Otherwise ``sources`` and ``mixes_per_source`` are 0 and ``first_mix`` is None:
nothing in the matrix is addressable, so a strip mute's cascade declares
nothing and a real write fails verification rather than touching wrong cells.

Firmware 1.7.4 (Yeradon fixture): first MIX run at 62, 247 cells = 19 sources;
MIXMINUSES is one run of 13.

Firmware 1.7.7 (Scott's Duo, H6): several families are **split into runs**.
The first MIX run is at 55 with 156 cells = 12 sources, and MIXMINUSES is 10
(45-54) + 3 (312-314). H3 confirmed the base: muting CHANNEL[26] (source 0)
cascaded ``mixMute`` to MIX[55..67]. The run totals on 1.7.7 equal the 1.7.4
first-run counts (MIX 247 = 19 x 13 before the RCSYNC block, CHANNEL 10,
EFFECTS_PARAMETERS 11, INPUTSOURCE 19, STREAMERXSTREAMMIX 19), so the later
runs are *probably* the rest of the same families, reordered by the firmware.
That is not verified (H8): only first-run cells are addressable, and the
other runs are recorded in ``channel_runs`` / ``mix_runs`` for documentation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from rodecaster_duo_mcp.model.tree import PathLookupError, StateTree

KNOWN_BUS_COUNTS: Final[frozenset[int]] = frozenset({13})
"""Buses per MIX source trusted for addressing: 13 (Duo 1.7.4 and 1.7.7 on hardware,
Pro II 1.7.3 per rodey). A new count needs a hardware check first, and labels in
``domain.channels.BUS_HINTS`` for every bus (a test enforces that)."""


@dataclass(frozen=True)
class Layout:
    faders: int
    channels: int
    first_channel: int | None
    sources: int
    first_mix: int | None
    mixes_per_source: int
    input_sources: int
    headphones: int
    effects: int
    pads: int
    sip_call_slots: int
    sip_registrations: int
    channel_runs: tuple[tuple[int, int], ...] = ()
    """Every root CHANNEL run as (start, length); only the first is addressable."""
    mix_runs: tuple[tuple[int, int], ...] = ()
    """Every root MIX run as (start, length); only the first is addressable (H8)."""
    reported_buses: int = 0
    """The device's own bus count (MIXMINUSES total), trusted or not. When it is
    not in KNOWN_BUS_COUNTS, ``mixes_per_source`` is 0 and this is the number to
    check before trusting a new count."""

    @property
    def mix_addressable(self) -> bool:
        return self.first_mix is not None and self.sources > 0

    def mix_cell(self, source: int, mix: int) -> tuple[int, ...]:
        """Path of the MIX cell for (source, bus) in the first MIX run."""
        if self.first_mix is None or not 0 <= source < self.sources:
            raise PathLookupError(f"no MIX source {source} (have {self.sources})")
        if not 0 <= mix < self.mixes_per_source:
            raise PathLookupError(f"no MIX bus {mix}")
        return (self.first_mix + self.mixes_per_source * source + mix,)


def _first(tree: StateTree, node_type: str, parent: tuple[int, ...] = ()) -> tuple[int, int] | None:
    runs = tree.runs(node_type, parent=parent)
    return runs[0] if runs else None


def _count(tree: StateTree, node_type: str, parent: tuple[int, ...] = ()) -> int:
    run = _first(tree, node_type, parent)
    return run[1] if run else 0


def _nested(tree: StateTree, container: str, node_type: str) -> int:
    run = _first(tree, container)
    return _count(tree, node_type, (run[0],)) if run else 0


def discover_layout(tree: StateTree) -> Layout:
    channel_runs = tuple(tree.runs("CHANNEL"))
    mix_runs = tuple(tree.runs("MIX"))
    channel = channel_runs[0] if channel_runs else None
    mix = mix_runs[0] if mix_runs else None
    buses = sum(n for _start, n in tree.runs("MIXMINUSES"))
    sources = 0
    if (
        mix is not None
        and channel is not None
        and mix[0] > channel[0]
        and buses in KNOWN_BUS_COUNTS
        and mix[1] % buses == 0
    ):
        sources = mix[1] // buses
    return Layout(
        faders=_nested(tree, "PHYSICALINTERFACE", "FADER"),
        channels=channel[1] if channel else 0,
        first_channel=channel[0] if channel else None,
        sources=sources,
        first_mix=mix[0] if mix and sources else None,
        mixes_per_source=buses if sources else 0,
        input_sources=_count(tree, "INPUTSOURCE"),
        headphones=_count(tree, "HEADPHONE"),
        effects=_count(tree, "EFFECTS_PARAMETERS"),
        pads=_nested(tree, "SOUNDPADS", "PAD"),
        sip_call_slots=_count(tree, "SIPCALLSLOTS"),
        sip_registrations=_nested(tree, "SIPCALLING", "SIPREGISTRATION"),
        channel_runs=channel_runs,
        mix_runs=mix_runs,
        reported_buses=buses,
    )
