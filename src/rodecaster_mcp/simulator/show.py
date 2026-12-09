"""Demo shows: a hand-written starting state for the simulated console (#117).

A show names settings the way a person would ("Channel 1", "HPF at 80 Hz") and
is laid over the zeroed structure tree. Every value in a show was typed by a
person, so a show can't carry anything private from a real console. Mute
polarity goes through :mod:`..domain.mute` and Hz through the hardware-verified
map in :mod:`..domain.units`; nothing here knows a wire value.

Errors name the offending setting (``channel[0].processing.reverb``).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Final

from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import mute, units
from rodecaster_mcp.domain.physical import (
    FADER_MAX,
    MAPPED,
    PHYSICAL_FADERS,
    node_at,
    physical_paths,
)
from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.simulator.console import SimModel, linked_row, mute_cascade

_MODELS: Final = {SimModel.DUO: DeviceModel.DUO, SimModel.PRO2: DeviceModel.PRO2}
_BUILTIN: Final = {SimModel.DUO: "duo-meeting.toml"}
_SHOW_KEYS: Final = {"name", "model", "firmware", "description"}
_CHANNEL_KEYS: Final = {"channel", "muted", "hpf_hz", "processing", "fader_level"}
_HPF_VERIFIED: Final = {(SimModel.DUO, "1.7.7")}
"""Where the Hz <-> stored map is hardware-verified (``domain.units``, H21). A show
for any other model or firmware may not use ``hpf_hz``."""


class ShowError(ValueError):
    """A show file is invalid; the message names the setting."""


@dataclass(frozen=True)
class ChannelSettings:
    channel: str
    muted: bool | None = None
    hpf_hz: float | None = None
    processing: dict[str, bool] = field(default_factory=dict)
    fader_level: float | None = None
    """0-1, for a strip with a physical fader (the first four on the Duo)."""


@dataclass(frozen=True)
class Show:
    name: str
    model: SimModel
    firmware: str
    description: str = ""
    channels: tuple[ChannelSettings, ...] = ()


def _str(table: dict[str, Any], key: str, where: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value:
        raise ShowError(f"{where}.{key}: a non-empty string is required")
    return value


def _unknown(table: dict[str, Any], allowed: set[str], where: str) -> None:
    for key in table:
        if key not in allowed:
            prefix = f"{where}." if where else ""
            raise ShowError(f"{prefix}{key}: unknown setting (allowed: {sorted(allowed)})")


def _channel(raw: Any, i: int) -> ChannelSettings:
    where = f"channel[{i}]"
    if not isinstance(raw, dict):
        raise ShowError(f"{where}: must be a table")
    _unknown(raw, _CHANNEL_KEYS, where)
    muted = raw.get("muted")
    if muted is not None and not isinstance(muted, bool):
        raise ShowError(f"{where}.muted: must be true or false")
    hpf = raw.get("hpf_hz")
    if hpf is not None:
        if isinstance(hpf, bool) or not isinstance(hpf, int | float):
            raise ShowError(f"{where}.hpf_hz: must be a number")
        if not units.HPF_MIN_HZ <= hpf <= units.HPF_MAX_HZ:
            raise ShowError(
                f"{where}.hpf_hz: {hpf} is outside {units.HPF_MIN_HZ:g}-{units.HPF_MAX_HZ:g} Hz"
            )
    level = raw.get("fader_level")
    if level is not None and (
        isinstance(level, bool) or not isinstance(level, int | float) or not 0 <= level <= 1
    ):
        raise ShowError(f"{where}.fader_level: must be a number from 0 to 1")
    processing = raw.get("processing", {})
    if not isinstance(processing, dict):
        raise ShowError(f"{where}.processing: must be a table")
    _unknown(processing, set(chans.PROCESSORS), f"{where}.processing")
    for key, value in processing.items():
        if not isinstance(value, bool):
            raise ShowError(f"{where}.processing.{key}: must be true or false")
    return ChannelSettings(
        channel=_str(raw, "channel", where),
        muted=muted,
        hpf_hz=None if hpf is None else float(hpf),
        processing=dict(processing),
        fader_level=None if level is None else float(level),
    )


def load_show(text: str) -> Show:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ShowError(f"toml: {exc}") from exc
    _unknown(data, {"show", "channel"}, "")
    head = data.get("show")
    if not isinstance(head, dict):
        raise ShowError("show: a [show] table with name, model and firmware is required")
    _unknown(head, _SHOW_KEYS, "show")
    model_name = _str(head, "model", "show")
    try:
        model = SimModel(model_name)
    except ValueError:
        valid = [m.value for m in SimModel]
        raise ShowError(f"show.model: {model_name!r} is not one of {valid}") from None
    raw_channels = data.get("channel", [])
    if not isinstance(raw_channels, list):
        raise ShowError("channel: use [[channel]] tables")
    return Show(
        name=_str(head, "name", "show"),
        model=model,
        firmware=_str(head, "firmware", "show"),
        description=_description(head),
        channels=tuple(_channel(c, i) for i, c in enumerate(raw_channels)),
    )


def _description(head: dict[str, Any]) -> str:
    value = head.get("description", "")
    if not isinstance(value, str):
        raise ShowError("show.description: must be a string")
    return value


def builtin_show(model: SimModel) -> Show | None:
    """The show the simulator starts from, or None (the fixture's neutral values)."""
    name = _BUILTIN.get(model)
    if name is None:
        return None
    text = resources.files("rodecaster_mcp.simulator").joinpath("shows", name).read_text("utf-8")
    return load_show(text)


def apply_show(root: Node, show: Show) -> None:
    """Lay ``show`` over ``root`` in place. Raises :class:`ShowError` on any mismatch."""
    tree = StateTree(root)
    ident = detect_model(root)
    if ident.model is not _MODELS[show.model]:
        raise ShowError(f"show.model: the show is for {show.model}, the console is {ident.model}")
    if ident.firmware != show.firmware:
        raise ShowError(
            f"show.firmware: the show is for {show.firmware}, the console is {ident.firmware}"
        )
    seen: dict[str, int] = {}
    for i, settings in enumerate(show.channels):
        try:
            strip = chans.resolve_channel(tree, settings.channel)
        except chans.UnknownChannelError as exc:
            raise ShowError(f"channel[{i}].channel: {exc}") from exc
        if strip.name in seen:
            raise ShowError(
                f"channel[{i}].channel: {strip.name} is already set by channel[{seen[strip.name]}]"
            )
        seen[strip.name] = i
        if settings.hpf_hz is not None and (show.model, show.firmware) not in _HPF_VERIFIED:
            raise ShowError(
                f"channel[{i}].hpf_hz: the Hz map is not hardware-verified on "
                f"{show.model} {show.firmware}; use processing.hpf on/off only"
            )
        node = root.children[strip.path[0]]
        for key, on in settings.processing.items():
            node.properties[chans.PROCESSORS[key]] = jv.VBool(on)
        if settings.hpf_hz is not None:
            node.properties["hpfFrequency"] = jv.VDouble.of(units.hpf_stored(settings.hpf_hz))
        if settings.fader_level is not None:
            if (ident.model, ident.firmware) not in MAPPED:
                raise ShowError(
                    f"channel[{i}].fader_level: the faders are not mapped on "
                    f"{show.model} {show.firmware}"
                )
            faders = physical_paths(root, "FADER")
            if strip.index >= min(len(faders), PHYSICAL_FADERS):
                raise ShowError(f"channel[{i}].fader_level: {strip.name} has no physical fader")
            pos = round(settings.fader_level * FADER_MAX)
            node_at(root, faders[strip.index]).properties["faderLevel"] = jv.VInt(pos)
            # The same state a fader move reaches: the source row's linked cells follow.
            value = f"{pos / FADER_MAX:.6f}"
            for cell in linked_row(root, strip.path):
                node_at(root, cell).properties["mixLevelWithAnchor"] = jv.VString(
                    f"{value}|{value}"
                )
        if settings.muted is not None:
            wire = mute.mute_to_wire(settings.muted)
            node.properties["channelOutputMute"] = wire
            mute_cascade(ch.PropertyChanged(strip.path, "channelOutputMute", wire), root)
