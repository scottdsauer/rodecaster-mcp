"""The tiered write allowlist (PRIOR-ART-NOTES §7.2).

Tiers map the notes' A/B/C onto 1/2/3:

* **Tier 1** (notes tier A, Phase 3 smoke test): the reversible, low-risk
  booleans ``CHANNEL.channelOutputMute`` and ``CHANNEL.hpfOn``.
* **Tier 2** (notes tier B): other strip booleans, bank, monitor mute. (The
  recorder request and pad press were removed in review M-3/M-4; Phase 4.)
* **Tier 3** (notes tier C, later): continuous levels and processing amounts,
  mix-cell mutes, ducker, voice FX on/off.

The gate only permits entries at or below its configured tier (default 1).
Hardware verification is recorded per ``(model, firmware)`` in ``verified_on``
(issue #10, CLAUDE.md rule 8). Only the Tier 1 pair, ``CHANNEL.channelOutputMute``
and ``CHANNEL.hpfOn``, is verified, and only on Duo 1.7.7 (2026-11-28, #14);
every other real write still needs approval.
Add a key only after that console's owner approves the first real write at
the desk (Duo: Scott, Pro II: Yash). A key for one model or firmware never
counts for another.

Validators get the current tree and return an error string, or None if the
value is fine. They never see a denylisted property (the gate checks first).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from typing import Final

from rodecaster_mcp.model.capabilities import (
    DeviceIdentity,
    DeviceKey,
    DeviceModel,
    device_key,
    device_label,
)
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree, Step
from rodecaster_mcp.protocol import juce_var as jv

Path = tuple[int, ...]


class Tier(IntEnum):
    T1 = 1
    T2 = 2
    T3 = 3


@dataclass(frozen=True)
class WriteContext:
    tree: StateTree
    path: Path
    steps: list[Step]
    value: jv.Var


Validator = Callable[[WriteContext], str | None]

ExpectedChange = tuple[Path, str, jv.Var]
"""(path, property, value) a write is expected to change as a side effect."""

Cascade = Callable[[StateTree, Path, jv.Var], tuple[ExpectedChange, ...]]


@dataclass(frozen=True)
class VerifyPolicy:
    """How a real write of this entry is verified after the resync (review M-4).

    The default (no side effects) is strict: the target changed to the
    requested value and nothing else changed. An entry may declare side
    effects two ways; declared changes are reported separately and do not fail
    verification, anything else still does:

    * ``side_effects``: ``(node type, property)`` fnmatch patterns, for effects
      whose location is not known in advance (e.g. ``RECORDER.recordState``
      after ``requestRecordState``);
    * ``cascade``: a function of the pre-write tree, the target path and the
      written value that returns the **exact** ``(path, property, value)``
      changes to expect. A matching path that changes to any other value is
      still unexpected.
    """

    side_effects: tuple[tuple[str, str], ...] = ()
    cascade: Cascade | None = None

    def expected(self, tree: StateTree, path: Path, value: jv.Var) -> tuple[ExpectedChange, ...]:
        """The exact changes ``cascade`` declares for this write (empty if none)."""
        return () if self.cascade is None else self.cascade(tree, path, value)


@dataclass(frozen=True)
class AllowEntry:
    node_type: str
    property: str
    tier: Tier
    value_type: str
    """``juce_var.type_name`` the value must have (and the current value has)."""
    validate: Validator | None = None
    verified_on: frozenset[DeviceKey] = frozenset()
    """The ``(model, firmware)`` keys on which this property's first real write
    was approved and verified (CLAUDE.md rule 8)."""
    note: str = ""
    verification: VerifyPolicy = VerifyPolicy()
    polarity_sensitive: bool = False
    """A mute bool: real writes need approval while mute polarity is unverified (L-7).
    Polarity is hardware-verified since H3 (fw 1.7.7), so this is a dormant guard."""
    parents: tuple[str, ...] = ()
    """Node types of the ancestors between the root and this node (review M-2).
    ``()`` means a direct child of the root."""

    def verified_for(self, ident: DeviceIdentity) -> bool:
        """Whether this property is hardware-verified on exactly this model and firmware."""
        key = device_key(ident)
        return key is not None and key in self.verified_on

    def verified_labels(self) -> list[str]:
        """Human-readable ``verified_on``, sorted (e.g. ``["RØDECaster Duo 1.7.7"]``)."""
        return sorted(device_label(k) for k in self.verified_on)


# --- validators ------------------------------------------------------------------


def first_run(ctx: WriteContext) -> str | None:
    """Only nodes in the first contiguous run of their type are addressable (also
    applied to recovery writes, ``safety.recovery``)."""
    if any(step.run != 0 for step in ctx.steps):
        return "only nodes in the first contiguous run of their type are addressable"
    return None


_first_run = first_run


def _strip(ctx: WriteContext) -> str | None:
    return _first_run(ctx)


def _strip_mute(ctx: WriteContext) -> str | None:
    if err := _first_run(ctx):
        return err
    (_start, count) = ctx.tree.runs("CHANNEL")[0]
    if ctx.steps[-1].index >= count - 1:
        return "the last CHANNEL is the master strip; strip mutes cover strips 0..n-2 only"
    source = ctx.tree.get(ctx.path, "channelInputSource")
    if not isinstance(source, jv.VInt) or source.value < 0:
        return "strip has no input source assigned (channelInputSource < 0)"
    # The cascade (``_strip_mute_cascade``) can only be declared for a source row
    # in the first MIX run. A mute of any other source (Duo 1.7.7: source 19,
    # Wireless, whose row is in MIX run 380) would be sent and then always fail
    # verification, so refuse it before sending (#45; mapping the later runs is H8).
    layout = discover_layout(ctx.tree)
    if not 0 <= source.value < layout.sources:
        return (
            f"source {source.value}'s mix row is not mapped yet (only sources "
            f"0..{layout.sources - 1} are), so this mute's side effects can't be "
            "verified; refused before sending (#45, H8)"
        )
    return None


def _strip_mute_cascade(tree: StateTree, path: Path, value: jv.Var) -> tuple[ExpectedChange, ...]:
    """H3 (Duo fw 1.7.7): a strip mute sets ``mixMute`` to the same value on every
    MIX cell of the strip's source row, ``[first_mix + buses*source + bus]`` (13
    cells on the Duo). The bus count and base come from the device's layout
    (issue #11), so a Pro II row is addressed from its own base.

    Pressing Mic 1 mute changed CHANNEL[26] (source 0) and then MIX[55..67]
    within ~20 ms. The row is chosen by ``channelInputSource`` because the
    matrix is source-major (PRIOR-ART-NOTES §5); H3 used source 0 on strip 0,
    so it could not tell the two apart (confirm with H7). A source whose row
    is not in the first MIX run declares nothing, so a cascade there fails
    verification until H8 maps the later runs.
    """
    layout = discover_layout(tree)
    source = tree.get(path, "channelInputSource")
    if not isinstance(source, jv.VInt) or not 0 <= source.value < layout.sources:
        return ()
    # Rule 4 / #33: only the cells with mixLink true follow a strip mute (desk
    # session 2026-11-27: 13 cells for Mic 1 and USB 1, 12 for the wireless
    # source, whose bus-4 cell is unlinked).
    cells = (layout.mix_cell(source.value, bus) for bus in range(layout.mixes_per_source))
    return tuple(
        (cell, "mixMute", value) for cell in cells if tree.get(cell, "mixLink") == jv.VBool(True)
    )


def _int_in(allowed: frozenset[int]) -> Validator:
    def check(ctx: WriteContext) -> str | None:
        if not isinstance(ctx.value, jv.VInt) or ctx.value.value not in allowed:
            return f"value must be one of {sorted(allowed)}"
        return _first_run(ctx)

    return check


def _double_in(lo: float, hi: float) -> Validator:
    def check(ctx: WriteContext) -> str | None:
        if not isinstance(ctx.value, jv.VDouble):
            return "value must be a double"
        v = ctx.value.value
        if not math.isfinite(v) or not lo <= v <= hi:
            return f"value must be within [{lo}, {hi}]"
        return _first_run(ctx)

    return check


def _mix_mute(ctx: WriteContext) -> str | None:
    if err := _first_run(ctx):
        return err
    layout = discover_layout(ctx.tree)
    if layout.first_mix is None:
        return "MIX layout not recognised (bus count untrusted or run not a whole number of rows)"
    cell = ctx.path[0] - layout.first_mix
    if not 0 <= cell < layout.sources * layout.mixes_per_source:
        return "MIX cell outside the first run's source range"
    if ctx.tree.get(ctx.path, "mixDisabled") == jv.VBool(True):
        return "this mix send is disabled"
    return None


# --- the list ---------------------------------------------------------------------

_unit = _double_in(0.0, 1.0)

_TIER2_STRIP_BOOLS = (
    "channelCueEnable",
    "noiseGateOn",
    "compressorOn",
    "deesserOn",
    "aphexOn",
    "eqOn",
    "channelBypassProcessing",
)

_TIER3_STRIP_UNITS = (
    "hpfFrequency",
    "noiseGateThreshold",
    "noiseGateRange",
    "noiseGateAttack",
    "noiseGateHold",
    "noiseGateRelease",
    "noiseGateHysteresis",
    "compressorThreshold",
    "compressorRatio",
    "compressorAttack",
    "compressorRelease",
    "compressorGain",
    "deesserThreshold",
    "deesserRatio",
    "deesserAttack",
    "deesserRelease",
    "deesserGain",
    "deesserFrequency",
    "aphexAEMix",
    "aphexAETune",
    "aphexBBDrive",
    "aphexBBTune",
    "eqLowGain",
    "eqMidGain",
    "eqHighGain",
)

_TIER3_FX_BOOLS = (
    "reverbOn",
    "echoOn",
    "pitchShiftOn",
    "distortionOn",
    "robotOn",
    "voiceDisguiseOn",
)

ALLOWLIST: Final[tuple[AllowEntry, ...]] = (
    # Tier 1: Phase 3 smoke test. Reversible booleans on a channel strip.
    AllowEntry(
        "CHANNEL",
        "channelOutputMute",
        Tier.T1,
        "bool",
        _strip_mute,
        note=(
            "Polarity hardware-verified (H3, fw 1.7.7): true = muted. First real writes "
            "(mute and unmute Mic 1) approved by Scott and verified on Duo 1.7.7, "
            "2026-11-28 (#14). Go through domain.mute, never raw."
        ),
        verification=VerifyPolicy(cascade=_strip_mute_cascade),
        polarity_sensitive=True,
        # Scott approved both directions at the desk, 2026-11-28; each sent and
        # verified by resync + diff with the 13-cell cascade (#14).
        verified_on=frozenset({(DeviceModel.DUO, "1.7.7")}),
    ),
    AllowEntry(
        "CHANNEL",
        "hpfOn",
        Tier.T1,
        "bool",
        _strip,
        # Scott approved off and on at the desk, 2026-11-28; each sent and verified
        # by resync + diff, no side effects (#14).
        verified_on=frozenset({(DeviceModel.DUO, "1.7.7")}),
    ),
    # Tier 2.
    *(AllowEntry("CHANNEL", p, Tier.T2, "bool", _strip) for p in _TIER2_STRIP_BOOLS),
    AllowEntry("GUI", "selectedBank", Tier.T2, "int", _int_in(frozenset(range(8)))),
    # RECORDER.requestRecordState and PADBUTTON.padButtonPressed were removed
    # (review M-3/M-4): a trigger with side effects and a momentary press need
    # domain-level sequencing and a VerifyPolicy. They return in Phase 4.
    AllowEntry("OUTPUT", "outputMonMute", Tier.T2, "bool", _first_run, polarity_sensitive=True),
    # Tier 3.
    AllowEntry("OUTPUT", "outputMonLevel", Tier.T3, "double", _unit, note="Rate-limit in domain."),
    AllowEntry("MIX", "mixMute", Tier.T3, "bool", _mix_mute, polarity_sensitive=True),
    *(AllowEntry("CHANNEL", p, Tier.T3, "double", _unit) for p in _TIER3_STRIP_UNITS),
    AllowEntry("DUCKER", "duckerDepth", Tier.T3, "double", _double_in(-60.0, 0.0), note="dB."),
    *(AllowEntry("EFFECTS_PARAMETERS", p, Tier.T3, "bool", _first_run) for p in _TIER3_FX_BOOLS),
)


def index_entries(entries: tuple[AllowEntry, ...]) -> dict[tuple[str, str], AllowEntry]:
    index: dict[tuple[str, str], AllowEntry] = {}
    for e in entries:
        key = (e.node_type, e.property)
        if key in index:
            raise ValueError(f"duplicate allowlist entry {key}")
        index[key] = e
    return index


_INDEX: Final[dict[tuple[str, str], AllowEntry]] = index_entries(ALLOWLIST)


def find_entry(node_type: str, name: str) -> AllowEntry | None:
    return _INDEX.get((node_type, name))
