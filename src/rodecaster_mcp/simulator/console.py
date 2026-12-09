"""The simulated console's starting tree and firmware behavior (#117).

The tree comes from the public, sanitized structure fixtures shipped in
``data/`` (every value zeroed except model and firmware). Two things the
sanitizer flattened are put back as a real console has them: the first MIX
run's cells are linked (``mixLink``), and a strip mute cascades to its linked
``mixMute`` cells (CLAUDE.md rule 4). The sanitizer also set every strip's
``channelInputSource`` to 0; each strip gets its own source (its index) so a
mute cascades to that strip's cells only. Which code a real strip carries is
unverified (H7), so this is a simulator convention, not a protocol claim.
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
    """A fresh copy of the model's structure tree: first MIX run linked, one source per strip."""
    frame = ch.decode_change(_body(model))
    if not isinstance(frame, ch.FullSync):  # pragma: no cover - shipped data
        raise ValueError(f"{_FRAMES[model]}: not a full sync")
    root = frame.root
    lay = discover_layout(StateTree(root))
    if lay.mix_runs:
        start, length = lay.mix_runs[0]
        for i in range(start, start + length):
            root.children[i].properties["mixLink"] = jv.VBool(True)
    code = 0
    for start, count in lay.channel_runs:  # every run, so no strip keeps Channel 1's 0
        for i in range(start, start + count):
            if code < lay.sources:
                root.children[i].properties["channelInputSource"] = jv.VInt(code)
                code += 1
    return root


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
