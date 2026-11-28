"""Positional diff of two state trees, used for write verification.

The device does not echo our own writes, so a write is verified by resending
session-open, draining the new full sync and diffing it against the tree from
before the write (PRIOR-ART-NOTES §4). Children are compared by index, which is
how the protocol addresses them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from rodecaster_duo_mcp.model.redaction import REDACTED, is_secret, is_secret_on_any_node
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node

Path = tuple[int, ...]


class DiffKind(Enum):
    PROPERTY_CHANGED = "property_changed"
    PROPERTY_ADDED = "property_added"
    PROPERTY_REMOVED = "property_removed"
    NODE_TYPE_CHANGED = "node_type_changed"
    CHILD_ADDED = "child_added"
    CHILD_REMOVED = "child_removed"
    EXPECTED_CHANGE_MISSING = "expected_change_missing"
    """Only from write verification: a declared side effect did not happen
    (``before`` is the value found, ``after`` the value declared; #49)."""


@dataclass(frozen=True)
class Difference:
    kind: DiffKind
    path: Path
    name: str | None = None
    before: jv.Var | None = None
    after: jv.Var | None = None

    def describe(self, node_type: str | None = None) -> str:
        """Human-readable form with secret values redacted (PR #5 review P5-H1).

        ``node_type`` is the type of the node at :attr:`path`; without it the
        check is conservative (any secret-looking name is redacted). The raw
        values stay on the object for code; they never go into text.
        """
        before: object = self.before
        after: object = self.after
        if self.name is not None and (
            is_secret_on_any_node(self.name)
            if node_type is None
            else is_secret(node_type, self.name)
        ):
            before = REDACTED if self.before is not None else None
            after = REDACTED if self.after is not None else None
        return f"{self.kind.value} at {self.path} {self.name or ''}: {before} -> {after}"

    def __str__(self) -> str:
        return self.describe()


def node_type_at(root: Node, path: Path) -> str | None:
    """Type of the node at ``path`` under ``root``, or None if it is not there."""
    node = root
    for idx in path:
        if not 0 <= idx < len(node.children):
            return None
        node = node.children[idx]
    return node.type


def diff_trees(a: Node, b: Node) -> list[Difference]:
    """All differences from ``a`` to ``b``, in depth-first path order."""
    out: list[Difference] = []
    stack: list[tuple[Path, Node, Node]] = [((), a, b)]
    while stack:
        path, x, y = stack.pop()
        if x.type != y.type:
            out.append(Difference(DiffKind.NODE_TYPE_CHANGED, path, None))
        for name, before in x.properties.items():
            after = y.properties.get(name)
            if after is None:
                out.append(Difference(DiffKind.PROPERTY_REMOVED, path, name, before, None))
            elif after != before:
                out.append(Difference(DiffKind.PROPERTY_CHANGED, path, name, before, after))
        for name, after in y.properties.items():
            if name not in x.properties:
                out.append(Difference(DiffKind.PROPERTY_ADDED, path, name, None, after))
        common = min(len(x.children), len(y.children))
        for i in range(len(y.children) - 1, common - 1, -1):
            out.append(Difference(DiffKind.CHILD_ADDED, (*path, i)))
        for i in range(len(x.children) - 1, common - 1, -1):
            out.append(Difference(DiffKind.CHILD_REMOVED, (*path, i)))
        for i in range(common - 1, -1, -1):
            stack.append(((*path, i), x.children[i], y.children[i]))
    out.sort(key=lambda d: d.path)
    return out
