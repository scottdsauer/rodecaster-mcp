"""Capture a snapshot of the state tree (#102).

A snapshot keeps every node's type and every property value (including
user-chosen names such as the show and pad names), except:

* **secrets and identity** (``model.redaction``): not stored at all, not even
  as a placeholder, so a snapshot file can never leak the Wi-Fi password;
* **volatile** properties (``model.volatile``): meters, pad progress and the
  like change on their own and would only be noise in a diff.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from rodecaster_mcp import __version__
from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.redaction import is_secret
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.model.volatile import is_volatile
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node

Path = tuple[int, ...]
JsonValue = Any

FORMAT_VERSION: Final = 1
MAX_LABEL: Final = 60
AUTO_PREFIX: Final = "auto: "
"""Label prefix of automatic snapshots; only these are ever pruned."""


@dataclass(frozen=True)
class NodeRecord:
    node_type: str
    properties: dict[str, JsonValue]


@dataclass(frozen=True)
class Snapshot:
    id: str
    label: str | None
    taken_at: datetime
    model: str
    firmware: str | None
    server_version: str
    nodes: dict[Path, NodeRecord]
    simulated: bool = False
    """Taken from a virtual console (``RCD_SIMULATOR``, #117). Older files have no
    tag and count as real."""

    @property
    def property_count(self) -> int:
        return sum(len(n.properties) for n in self.nodes.values())

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FORMAT_VERSION,
            "id": self.id,
            "label": self.label,
            "taken_at": self.taken_at.isoformat(),
            "model": self.model,
            "firmware": self.firmware,
            "server_version": self.server_version,
            "simulated": self.simulated,
            "nodes": [
                {"path": list(p), "type": n.node_type, "properties": n.properties}
                for p, n in sorted(self.nodes.items())
            ],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Snapshot:
        if data.get("format") != FORMAT_VERSION:
            raise ValueError(f"unsupported snapshot format: {data.get('format')!r}")
        return cls(
            id=str(data["id"]),
            label=data["label"],
            taken_at=datetime.fromisoformat(data["taken_at"]),
            model=str(data["model"]),
            firmware=data["firmware"],
            server_version=str(data["server_version"]),
            nodes={
                tuple(n["path"]): NodeRecord(str(n["type"]), dict(n["properties"]))
                for n in data["nodes"]
            },
            simulated=data.get("simulated") is True,
        )


def kept(node_type: str, name: str) -> bool:
    """Whether a property belongs in a snapshot (and in a snapshot diff)."""
    return not is_secret(node_type, name) and not is_volatile(node_type, name)


def record(node: Node) -> NodeRecord:
    return NodeRecord(
        node.type,
        {n: jv.to_python(v) for n, v in node.properties.items() if kept(node.type, n)},
    )


def walk(root: Node) -> dict[Path, Node]:
    """Every node by path, root included."""
    out: dict[Path, Node] = {}
    stack: list[tuple[Path, Node]] = [((), root)]
    while stack:
        path, node = stack.pop()
        out[path] = node
        stack.extend(((*path, i), c) for i, c in enumerate(node.children))
    return out


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def snapshot_id(taken_at: datetime, label: str | None) -> str:
    base = taken_at.strftime("%Y%m%d-%H%M%S")
    slug = _slug(label) if label else ""
    return f"{base}-{slug}" if slug else base


def check_label(label: str | None, *, user: bool = False) -> None:
    """Raise ValueError for a label that's too long or contains control characters.

    ``user``: a label the user chose, which must not start with ``auto: `` (any
    case), so pruning automatic snapshots can never delete a user's snapshot.
    """
    if label is None:
        return
    if user and label.lower().startswith(AUTO_PREFIX):
        raise ValueError(f"labels starting with {AUTO_PREFIX!r} are kept for automatic snapshots")
    if len(label) > MAX_LABEL:
        raise ValueError(f"snapshot label is {len(label)} characters; the limit is {MAX_LABEL}")
    if any(not ch.isprintable() for ch in label):
        raise ValueError("snapshot label contains control characters")


def capture(
    tree: StateTree, *, label: str | None = None, now: datetime, simulated: bool = False
) -> Snapshot:
    check_label(label)
    ident = detect_model(tree.root)
    return Snapshot(
        id=snapshot_id(now, label),
        label=label,
        taken_at=now,
        model=ident.model.value,
        firmware=ident.firmware,
        server_version=__version__,
        nodes={p: record(n) for p, n in walk(tree.root).items()},
        simulated=simulated,
    )
