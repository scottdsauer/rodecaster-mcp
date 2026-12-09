"""The simulated console's starting tree and firmware behavior (#117).

The tree comes from the public, sanitized structure fixtures shipped in
``data/`` (every value zeroed except model and firmware). Two things the
sanitizer flattened are put back as a real console has them: the first MIX
run's cells are linked (``mixLink``), and a strip mute cascades to its linked
``mixMute`` cells (CLAUDE.md rule 4). The sanitizer also set every strip's
``channelInputSource`` to 0: the Duo gets the real assignment from desk check
H7; the Pro II gets one source per strip (a convention) so mutes cascade to
that strip's cells only.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Final

from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node

DATA_DIR: Final = Path(__file__).parent / "data"


DUO_SOURCES: Final = (0, 19, 7, 8, -1, -1, -1, 11, -1)
"""Strip -> source on a real Duo (H7, DUO-PROTOCOL §8.1): Mic 1, Wireless on
fader 2, USB 1, USB Chat on the four physical faders; SMART pads (11) on strip 8
(CHANNEL[33]); the rest unassigned. Source 19's mix row is in a later MIX run
(H8 open), so its mute has no cascade here yet."""

FADER_MAX: Final = 127
"""Faders are 7-bit positions (H12, DUO-PROTOCOL §8.4)."""


class SimModel(StrEnum):
    DUO = "duo"
    PRO2 = "pro2"


_FRAMES: Final = {SimModel.DUO: "duo-fw1.7.7.frame", SimModel.PRO2: "pro2-fw1.8.0.frame"}


@cache
def _body(model: SimModel) -> bytes:
    raw = (DATA_DIR / _FRAMES[model]).read_bytes()
    if int.from_bytes(raw[:4], "little") != len(raw) - 4:
        raise ValueError(f"{_FRAMES[model]}: bad length prefix")
    return raw[4:]


def base_root(model: SimModel) -> Node:
    """A fresh copy of the model's structure tree: first MIX run linked, sources assigned."""
    frame = ch.decode_change(_body(model))
    if not isinstance(frame, ch.FullSync):  # pragma: no cover - shipped data
        raise ValueError(f"{_FRAMES[model]}: not a full sync")
    root = frame.root
    lay = discover_layout(StateTree(root))
    if lay.mix_runs:
        start, length = lay.mix_runs[0]
        for i in range(start, start + length):
            root.children[i].properties["mixLink"] = jv.VBool(True)
    strips = [i for start, count in lay.channel_runs for i in range(start, start + count)]
    codes = DUO_SOURCES if model is SimModel.DUO else None
    for n, i in enumerate(strips):
        if codes is not None:  # the real Duo's assignment (H7)
            code = codes[n] if n < len(codes) else -1
        else:  # a convention: one source per strip, so cascades stay apart
            code = n if n < lay.sources else -1
        root.children[i].properties["channelInputSource"] = jv.VInt(code)
    for fader in physical_nodes(root, "FADER"):
        fader.properties["faderMax"] = jv.VInt(FADER_MAX)
    return root


def physical_nodes(root: Node, node_type: str) -> list[Node]:
    """PHYSICALINTERFACE children of one type, in order (DUO-PROTOCOL §8.5)."""
    out: list[Node] = []
    for child in root.children:
        if child.type == "PHYSICALINTERFACE":
            out += [c for c in child.children if c.type == node_type]
    return out


def mute_cascade(frame: ch.PropertyChanged, root: Node) -> None:
    """What the firmware does after a strip mute: the linked mixMute cells follow."""
    if frame.name != "channelOutputMute" or len(frame.path) != 1:
        return
    src = root.children[frame.path[0]].properties.get("channelInputSource")
    if not isinstance(src, jv.VInt):
        return
    lay = discover_layout(StateTree(root))
    if not lay.mix_addressable or not 0 <= src.value < lay.sources:
        return
    for bus in range(lay.mixes_per_source):
        cell = root.children[lay.mix_cell(src.value, bus)[0]]
        if cell.properties.get("mixLink") == jv.VBool(True):
            cell.properties["mixMute"] = frame.value
