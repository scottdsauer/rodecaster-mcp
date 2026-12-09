"""The simulator's physical controls (#117 phase 2b, the virtual desk).

What a person's hand does on a Duo, from desk sessions H3/H7/H12
(``docs/DUO-PROTOCOL.md`` §8):

- **mute button** (fader N): ``SOLOMUTEBUTTON[0, 42+N].mutePressed`` goes true,
  the firmware flips the strip's ``channelOutputMute`` and the linked
  ``mixMute`` cells of its source's row follow, then the button is released.
- **fader** N: ``FADER[0, 3+N].faderLevel`` (0-127) and ``mixLevelWithAnchor``
  (``"level|anchor"``, level = position/127) on the source's linked row cells.
- **touchscreen** processing toggle: the strip's ``hpfOn``/``eqOn``/... flag.

Every action changes the simulated device and is reported to the server as
notifications (:meth:`SimulatedDevice.human`), so the server sees it the way it
sees a real hand: never through Claude's tools or the SafeWriter. This module
only ever touches a :class:`SimulatedDevice`; nothing here can reach hardware.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import mute
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.simulator.console import FADER_MAX
from rodecaster_mcp.simulator.device import SimulatedDevice
from rodecaster_mcp.simulator.show import PHYSICAL_FADERS

Change = tuple[tuple[int, ...], str, jv.Var]


class DeskError(ValueError):
    """A desk action the console has no control for."""


@dataclass
class Desk:
    device: SimulatedDevice
    faders: int = PHYSICAL_FADERS

    def _tree(self) -> StateTree:
        return StateTree(self.device.root)

    def _strip(self, fader: int) -> tuple[int, ...]:
        if not 1 <= fader <= self.faders:
            raise DeskError(f"no fader {fader}: the console has faders 1-{self.faders}")
        strips = chans.channels(self._tree())
        return strips[fader - 1].path

    def _physical(self, node_type: str, n: int) -> tuple[int, ...]:
        root = self.device.root
        for i, child in enumerate(root.children):
            if child.type == "PHYSICALINTERFACE":
                idx = [j for j, c in enumerate(child.children) if c.type == node_type]
                if n < len(idx):
                    return (i, idx[n])
        raise DeskError(f"no {node_type} {n + 1} on this console")

    def _row(self, strip: tuple[int, ...]) -> list[tuple[int, ...]]:
        """The linked mix cells of the strip's source (first MIX run only, H8)."""
        tree = self._tree()
        lay = discover_layout(tree)
        src = tree.get(strip, "channelInputSource")
        if not isinstance(src, jv.VInt) or not lay.mix_addressable:
            return []
        if not 0 <= src.value < lay.sources:
            return []
        cells = [lay.mix_cell(src.value, bus) for bus in range(lay.mixes_per_source)]
        return [c for c in cells if tree.get(c, "mixLink") == jv.VBool(True)]

    def press_mute(self, fader: int) -> bool:
        """Press fader N's mute button. Returns the strip's new muted state."""
        with self.device.lock:
            strip = self._strip(fader)
            button = self._physical("SOLOMUTEBUTTON", fader - 1)
            now = self._tree().get(strip, "channelOutputMute")
            muted = not (isinstance(now, jv.VBool) and mute.wire_is_muted(now))
            wire = mute.mute_to_wire(muted)
            changes: list[Change] = [(button, "mutePressed", jv.VBool(True))]
            changes.append((strip, "channelOutputMute", wire))
            changes += [(cell, "mixMute", wire) for cell in self._row(strip)]
            changes.append((button, "mutePressed", jv.VBool(False)))
            self.device.human(changes)
            return muted

    def move_fader(self, fader: int, level: float) -> int:
        """Move fader N to ``level`` (0-1). Returns the 7-bit position."""
        if not 0.0 <= level <= 1.0:
            raise DeskError(f"fader level {level} is outside 0-1")
        with self.device.lock:
            strip = self._strip(fader)
            node = self._physical("FADER", fader - 1)
            pos = round(level * FADER_MAX)
            value = f"{pos / FADER_MAX:.6f}"
            changes: list[Change] = [(node, "faderLevel", jv.VInt(pos))]
            changes += [
                (cell, "mixLevelWithAnchor", jv.VString(f"{value}|{value}"))
                for cell in self._row(strip)
            ]
            self.device.human(changes)
            return pos

    def toggle_processing(self, channel: str, processor: str, enabled: bool) -> None:
        """Tap a processing block on the touchscreen."""
        prop = chans.PROCESSORS.get(processor)
        if prop is None:
            raise DeskError(f"unknown processor {processor!r}; one of {sorted(chans.PROCESSORS)}")
        with self.device.lock:
            try:
                strip = chans.resolve_channel(self._tree(), channel)
            except chans.UnknownChannelError as exc:
                raise DeskError(str(exc)) from exc
            self.device.human([(strip.path, prop, jv.VBool(enabled))])

    def act(self, action: dict[str, Any]) -> dict[str, Any]:
        """One ``POST /desk`` body: ``{"action": "mute"|"fader"|"processing", ...}``."""
        kind = action.get("action")
        if kind == "mute":
            return {"muted": self.press_mute(_int(action, "fader"))}
        if kind == "fader":
            level = action.get("level")
            if isinstance(level, bool) or not isinstance(level, int | float):
                raise DeskError("level must be a number from 0 to 1")
            return {"position": self.move_fader(_int(action, "fader"), float(level))}
        if kind == "processing":
            channel, processor, enabled = (
                action.get("channel"),
                action.get("processor"),
                action.get("enabled"),
            )
            if not isinstance(channel, str) or not isinstance(processor, str):
                raise DeskError("channel and processor must be strings")
            if not isinstance(enabled, bool):
                raise DeskError("enabled must be true or false")
            self.toggle_processing(channel, processor, enabled)
            return {"enabled": enabled}
        raise DeskError("action must be 'mute', 'fader' or 'processing'")


def _int(action: dict[str, Any], key: str) -> int:
    value = action.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise DeskError(f"{key} must be an integer")
    return value
