"""The console's physical controls: faders and buttons (DUO-PROTOCOL §8, H7/H12).

One place for the hardware facts the simulator, its desk and the panel share,
so they can't drift apart:

- the physical faders drive the first ``PHYSICAL_FADERS`` strips (Duo: 4, H7);
- ``FADER.faderLevel`` is a 7-bit position (H12); a node's own ``faderMax``
  wins when it is set;
- PHYSICALINTERFACE children of one type, in order (fader N's mute button is
  the N-th SOLOMUTEBUTTON).

Only Duo 1.7.7 is mapped (:data:`MAPPED`).
"""

from __future__ import annotations

from typing import Final

from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node

Path = tuple[int, ...]

MAPPED: Final = frozenset({(DeviceModel.DUO, "1.7.7")})
"""Models and firmware whose physical faders are mapped (H7, H12)."""

PHYSICAL_FADERS: Final = 4
FADER_MAX: Final = 127


def physical_paths(root: Node, node_type: str) -> list[Path]:
    """Paths of PHYSICALINTERFACE children of one type, in order."""
    out: list[Path] = []
    for i, child in enumerate(root.children):
        if child.type == "PHYSICALINTERFACE":
            out += [(i, j) for j, c in enumerate(child.children) if c.type == node_type]
    return out


def node_at(root: Node, path: Path) -> Node:
    node = root
    for idx in path:
        node = node.children[idx]
    return node


def fader_level(node: Node) -> float | None:
    """A FADER node's position as 0-1, or None if it has no level."""
    level = node.properties.get("faderLevel")
    if not isinstance(level, jv.VInt):
        return None
    top = node.properties.get("faderMax")
    span = top.value if isinstance(top, jv.VInt) and top.value > 0 else FADER_MAX
    return min(max(level.value / span, 0.0), 1.0)
