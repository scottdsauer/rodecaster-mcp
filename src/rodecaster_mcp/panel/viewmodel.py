"""The panel's view of the console: explicitly mapped fields only (#117).

Privacy by construction (spec safety E): the panel receives channel names,
mute state through the domain layer, processing on/off, and the HPF corner in
Hz where that map is hardware-verified. Nothing else exists in a view, so a
real console's Wi-Fi password, serials or unmapped properties have no path to
the screen. Raw objIDs and wire values never appear either.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import units
from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv

_HZ_VERIFIED = {(DeviceModel.DUO, "1.7.7")}
"""Where ``hpfFrequency`` <-> Hz is hardware-verified (``domain.units``, H21)."""

_DESK = {(DeviceModel.DUO, "1.7.7")}
"""Where the physical faders are mapped (H7, H12): 4 faders on the first 4 strips,
``FADER.faderLevel`` a 7-bit position."""
PHYSICAL_FADERS = 4
FADER_MAX = 127

DUO_SOURCE_LABELS = {0: "Mic 1", 19: "Wireless", 7: "USB 1", 8: "USB Chat", 11: "SMART Pads"}
"""Source names confirmed on a Duo by colour (H7, DUO-PROTOCOL §8.1)."""


@dataclass(frozen=True)
class ChannelView:
    name: str
    number: int
    master: bool
    muted: bool | None
    source_hint: str | None
    processing: dict[str, bool | None]
    hpf_hz: float | None
    source_verified: bool = chans.SOURCE_MAPPING_VERIFIED
    fader: int | None = None
    """Physical fader number driving this strip, or None."""
    level: float | None = None
    """Fader position 0-1 (``faderLevel / 127``), where mapped."""
    label: str | None = None
    """Hardware-verified source name (Duo 1.7.7, H7), or None."""

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "number": self.number,
            "master": self.master,
            "muted": self.muted,
            "source_hint": self.source_hint,
            "source_verified": self.source_verified,
            "processing": dict(self.processing),
            "hpf_hz": None if self.hpf_hz is None else round(self.hpf_hz, 1),
            "fader": self.fader,
            "level": None if self.level is None else round(self.level, 3),
            "label": self.label,
        }


@dataclass(frozen=True)
class ConsoleView:
    model: str
    firmware: str | None
    simulated: bool
    channels: tuple[ChannelView, ...] = field(default_factory=tuple)
    desk: str | None = None
    """``"interactive"`` (simulator), ``"mirror"`` (a real, mapped console) or None."""

    def to_json(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "firmware": self.firmware,
            "simulated": self.simulated,
            "desk": self.desk,
            "channels": [c.to_json() for c in self.channels],
        }


@dataclass(frozen=True)
class ViewChange:
    channel: str
    field: str
    before: Any
    after: Any


def _hz(tree: StateTree, path: tuple[int, ...], verified: bool) -> float | None:
    if not verified:
        return None
    value = tree.get(path, "hpfFrequency")
    return units.hpf_hz(value.value) if isinstance(value, jv.VDouble) else None


def _fader_levels(tree: StateTree) -> list[float | None]:
    out: list[float | None] = []
    for child in tree.root.children:
        if child.type == "PHYSICALINTERFACE":
            for node in child.children:
                if node.type == "FADER":
                    v = node.properties.get("faderLevel")
                    out.append(
                        min(max(v.value / FADER_MAX, 0.0), 1.0) if isinstance(v, jv.VInt) else None
                    )
    return out[:PHYSICAL_FADERS]


def build_view(tree: StateTree, *, simulated: bool) -> ConsoleView:
    ident = detect_model(tree.root)
    verified = (ident.model, ident.firmware) in _HZ_VERIFIED
    mapped = (ident.model, ident.firmware) in _DESK
    levels = _fader_levels(tree) if mapped else []
    views = []
    for c in chans.channels(tree):
        code = chans.input_source(tree, c.path)
        has_fader = mapped and c.index < len(levels)
        views.append(
            ChannelView(
                name=c.name,
                number=c.number,
                master=c.master,
                muted=chans.is_muted(tree, c.path),
                # A simulated Pro II's source codes are a numbering convention, so a
                # prior-art label would mislead: show none there.
                source_hint=None if simulated and not mapped else chans.source_hint(code),
                processing=chans.processing_state(tree, c.path),
                hpf_hz=_hz(tree, c.path, verified),
                fader=c.number if has_fader else None,
                level=levels[c.index] if has_fader else None,
                label=DUO_SOURCE_LABELS.get(code) if mapped and code is not None else None,
            )
        )
    desk = ("interactive" if simulated else "mirror") if mapped else None
    return ConsoleView(ident.model.value, ident.firmware, simulated, tuple(views), desk)


def diff_views(before: ConsoleView, after: ConsoleView) -> list[ViewChange]:
    """Field-level changes, by channel name; channels that appear or vanish are skipped
    (a structure change comes with a fresh ``state`` event instead)."""
    old = {c.name: c for c in before.channels}
    out: list[ViewChange] = []
    for c in after.channels:
        prev = old.get(c.name)
        if prev is None:
            continue
        if prev.muted != c.muted:
            out.append(ViewChange(c.name, "muted", prev.muted, c.muted))
        prev_hz = None if prev.hpf_hz is None else round(prev.hpf_hz, 1)
        hz = None if c.hpf_hz is None else round(c.hpf_hz, 1)
        if prev_hz != hz:
            out.append(ViewChange(c.name, "hpf_hz", prev_hz, hz))
        prev_level = None if prev.level is None else round(prev.level, 3)
        level = None if c.level is None else round(c.level, 3)
        if prev_level != level:
            out.append(ViewChange(c.name, "level", prev_level, level))
        for key, value in c.processing.items():
            if prev.processing.get(key) != value:
                out.append(ViewChange(c.name, f"processing.{key}", prev.processing.get(key), value))
    return out
