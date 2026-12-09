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

from rodecaster_mcp.domain.physical import FADER_MAX, node_at, physical_paths
from rodecaster_mcp.model.layout import Layout, discover_layout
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
    for path in physical_paths(root, "FADER"):
        node_at(root, path).properties["faderMax"] = jv.VInt(FADER_MAX)
    return root


def linked_row(
    root: Node, strip: tuple[int, ...], lay: Layout | None = None
) -> list[tuple[int, ...]]:
    """The ``mixLink: true`` cells of the strip's source row: what a strip mute or
    fader move reaches (CLAUDE.md rule 4). First MIX run only (H8 open), so a
    later source (Wireless, 19) has none yet. The one copy of this rule in the
    simulator: the firmware cascade and the desk both use it."""
    lay = lay or discover_layout(StateTree(root))
    src = node_at(root, strip).properties.get("channelInputSource")
    if not isinstance(src, jv.VInt) or not lay.mix_addressable:
        return []
    if not 0 <= src.value < lay.sources:
        return []
    cells = [lay.mix_cell(src.value, bus) for bus in range(lay.mixes_per_source)]
    return [c for c in cells if node_at(root, c).properties.get("mixLink") == jv.VBool(True)]


def mute_cascade(frame: ch.PropertyChanged, root: Node) -> None:
    """What the firmware does after a strip mute: the linked mixMute cells follow."""
    if frame.name != "channelOutputMute" or len(frame.path) != 1:
        return
    for cell in linked_row(root, frame.path):
        node_at(root, cell).properties["mixMute"] = frame.value
