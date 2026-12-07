"""Diff a snapshot against the live state tree (#102).

Nodes are matched by path (how the protocol addresses them). For a node in
both, every kept property is compared (secrets and volatile properties are
skipped, as in capture). Nodes only in one side are listed as added or removed;
their properties are not repeated as changes. Matching by position means an
insert in the middle of a run shifts every later sibling, so a diff with added
or removed nodes says so (``structure_changed``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import units
from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.snapshot.capture import JsonValue, NodeRecord, Path, Snapshot, record, walk

ChangeKind = Literal["changed", "added", "removed"]


@dataclass(frozen=True)
class PropertyChange:
    path: Path
    node_type: str
    name: str
    kind: ChangeKind
    before: JsonValue
    after: JsonValue
    where: str
    """``Channel N`` for channel strips, else ``TYPE[path]``."""

    @property
    def summary(self) -> str:
        before = _show(self.node_type, self.name, self.before) if self.kind != "added" else "-"
        after = _show(self.node_type, self.name, self.after) if self.kind != "removed" else "-"
        return f"{self.where} {self.name}: {before} -> {after}"


@dataclass(frozen=True)
class NodeChange:
    path: Path
    node_type: str


@dataclass(frozen=True)
class SnapshotDiff:
    snapshot: Snapshot
    live_model: str
    live_firmware: str | None
    changes: list[PropertyChange] = field(default_factory=list)
    added_nodes: list[NodeChange] = field(default_factory=list)
    removed_nodes: list[NodeChange] = field(default_factory=list)

    @property
    def structure_changed(self) -> bool:
        """Nodes were added or removed. Nodes are matched by position, so property
        changes after an insert or removal under the same parent may really be the
        same settings shifted by one, not edits."""
        return bool(self.added_nodes or self.removed_nodes)

    @property
    def same_device(self) -> bool:
        return (self.snapshot.model, self.snapshot.firmware) == (
            self.live_model,
            self.live_firmware,
        )


def _show(node_type: str, name: str, value: JsonValue) -> str:
    return units.describe(node_type, name, value) or repr(value)


def _where(tree: StateTree, path: Path, node_type: str) -> str:
    for c in chans.channels(tree):
        if c.path == path:
            return c.name
    return f"{node_type}{list(path)}"


def _prop_changes(
    tree: StateTree, path: Path, old: NodeRecord, new: NodeRecord
) -> list[PropertyChange]:
    where = _where(tree, path, new.node_type)
    out: list[PropertyChange] = []
    for name, before in old.properties.items():
        if name not in new.properties:
            out.append(PropertyChange(path, new.node_type, name, "removed", before, None, where))
        elif new.properties[name] != before:
            after = new.properties[name]
            out.append(PropertyChange(path, new.node_type, name, "changed", before, after, where))
    for name, after in new.properties.items():
        if name not in old.properties:
            out.append(PropertyChange(path, new.node_type, name, "added", None, after, where))
    return out


def compare(snapshot: Snapshot, tree: StateTree) -> SnapshotDiff:
    live = {p: record(n) for p, n in walk(tree.root).items()}
    ident = detect_model(tree.root)
    diff = SnapshotDiff(snapshot, ident.model.value, ident.firmware)
    for path in sorted(snapshot.nodes.keys() | live.keys()):
        old, new = snapshot.nodes.get(path), live.get(path)
        if old is None and new is not None:
            diff.added_nodes.append(NodeChange(path, new.node_type))
        elif new is None and old is not None:
            diff.removed_nodes.append(NodeChange(path, old.node_type))
        elif old is not None and new is not None:
            if old.node_type != new.node_type:
                diff.removed_nodes.append(NodeChange(path, old.node_type))
                diff.added_nodes.append(NodeChange(path, new.node_type))
            else:
                diff.changes.extend(_prop_changes(tree, path, old, new))
    diff.added_nodes[:] = _topmost(diff.added_nodes)
    diff.removed_nodes[:] = _topmost(diff.removed_nodes)
    return diff


def _topmost(nodes: list[NodeChange]) -> list[NodeChange]:
    """Drop nodes whose ancestor is already listed: a whole added subtree is one entry."""
    paths = {n.path for n in nodes}
    return [n for n in nodes if not any(n.path[:i] in paths for i in range(len(n.path)))]
