"""Diff a snapshot against the live state tree (#102).

Nodes are matched by path (how the protocol addresses them). For a node in
both, every kept property is compared (secrets and volatile properties are
skipped, as in capture). Nodes only in one side are listed as added or removed;
their properties are not repeated as changes. Matching by position means an
insert in the middle of a run shifts every later sibling, so a diff with added
or removed nodes says so (``structure_changed``).

Labels: a channel strip is ``Channel N``. A MIX cell in the first (mapped) run
is named by its source row and bus, e.g. ``Channel 1 send to bus 7 (USB 1?)``;
bus names are unverified prior-art hints (H8), hence the ``?``. A cell in a
later, unmapped run is ``Mix send [path]``, and when exactly one strip mute
changed the same way in the diff, it says so (``with Channel 2 mute``): a strip
mute moves its linked mix-send mutes with it (CLAUDE.md rule 4). Mute values
are shown as muted / unmuted through ``domain.mute`` on a device whose polarity
is verified, never as a bool.

Float jitter (#139): setting the same screen value again can store a slightly
different double (SirColeslaw saw 0.4500000775 and 0.4500001967 for the same
4.0 dB). Two floats within ``JITTER`` are not a change; they go in ``jitter``
so the count can be reported. Write verification (``model.diff``) stays exact.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import mute, units
from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.layout import Layout, discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.snapshot.capture import JsonValue, NodeRecord, Path, Snapshot, record, walk

ChangeKind = Literal["changed", "added", "removed"]

JITTER: Final = 1e-6
"""Seen: about 2.4e-7 (#139). One screen step is far larger (0.1 dB of compressor
gain is about 0.011 stored; 0.1 Hz at the top of the HPF range about 2.8e-4)."""


def same_value(a: JsonValue, b: JsonValue) -> bool:
    """Equal, or two floats within ``JITTER`` (ints and bools stay exact)."""
    if type(a) is float and type(b) is float:
        return math.isclose(a, b, rel_tol=0.0, abs_tol=JITTER)
    return bool(a == b and type(a) is type(b))


@dataclass(frozen=True)
class PropertyChange:
    path: Path
    node_type: str
    name: str
    kind: ChangeKind
    before: JsonValue
    after: JsonValue
    where: str
    """``Channel N``, a mix-send name (see the module doc), else ``TYPE[path]``."""
    mutes_readable: bool = False
    """Mute values may be shown as muted / unmuted (polarity verified on the live device)."""
    with_strip: Path | None = None
    """An unmapped mix-send mute that moved with this strip's mute (the diff's only one)."""

    @property
    def summary(self) -> str:
        before = self._show(self.before) if self.kind != "added" else "-"
        after = self._show(self.after) if self.kind != "removed" else "-"
        return f"{self.where} {self.name}: {before} -> {after}"

    @property
    def restore_summary(self) -> str:
        """What a restore would do: live value -> snapshot value."""
        return f"{self.where} {self.name}: {self._show(self.after)} -> {self._show(self.before)}"

    def _show(self, value: JsonValue) -> str:
        if (self.node_type, self.name) in mute.MUTE_PROPERTIES and isinstance(value, bool):
            if self.mutes_readable:
                return "muted" if mute.wire_is_muted(jv.VBool(value)) else "unmuted"
            return f"{value!r} (mute polarity unverified on this firmware)"
        return units.describe(self.node_type, self.name, value) or repr(value)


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
    jitter: list[PropertyChange] = field(default_factory=list)
    """Float differences within ``JITTER``: not changes, kept to be counted."""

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


def _bus(bus: int) -> str:
    hint = chans.bus_hint(bus)
    return f"bus {bus} ({hint}?)" if hint else f"bus {bus}"


def _mix_where(tree: StateTree, layout: Layout, path: Path) -> str:
    cells = layout.sources * layout.mixes_per_source
    if layout.first_mix is not None and len(path) == 1 and 0 <= path[0] - layout.first_mix < cells:
        source, bus = divmod(path[0] - layout.first_mix, layout.mixes_per_source)
        strips = [
            c
            for c in chans.channels(tree)
            if not c.master and chans.input_source(tree, c.path) == source
        ]
        owner = strips[0].name if len(strips) == 1 else f"Source {source}"
        return f"{owner} send to {_bus(bus)}"
    return f"Mix send {list(path)}"


def _where(tree: StateTree, layout: Layout, path: Path, node_type: str) -> str:
    for c in chans.channels(tree):
        if c.path == path:
            return c.name
    if node_type == "MIX":
        return _mix_where(tree, layout, path)
    return f"{node_type}{list(path)}"


def _attribute_unmapped_sends(changes: list[PropertyChange]) -> list[PropertyChange]:
    """Tag unmapped mix-send mutes that moved with the diff's only strip mute."""
    strip_mutes = [
        c
        for c in changes
        if (c.node_type, c.name) == ("CHANNEL", "channelOutputMute") and c.kind == "changed"
    ]
    if len(strip_mutes) != 1:
        return changes
    strip = strip_mutes[0]
    return [
        replace(c, where=f"{c.where} (with {strip.where} mute)", with_strip=strip.path)
        if (c.node_type, c.name) == ("MIX", "mixMute")
        and c.kind == "changed"
        and c.where.startswith("Mix send ")
        and (c.before, c.after) == (strip.before, strip.after)
        else c
        for c in changes
    ]


def _prop_changes(
    tree: StateTree,
    layout: Layout,
    path: Path,
    old: NodeRecord,
    new: NodeRecord,
    mutes_readable: bool,
    jitter: list[PropertyChange],
) -> list[PropertyChange]:
    where = _where(tree, layout, path, new.node_type)
    out: list[PropertyChange] = []
    for name, before in old.properties.items():
        if name not in new.properties:
            out.append(
                PropertyChange(
                    path, new.node_type, name, "removed", before, None, where, mutes_readable
                )
            )
        elif new.properties[name] != before:
            after = new.properties[name]
            change = PropertyChange(
                path, new.node_type, name, "changed", before, after, where, mutes_readable
            )
            (jitter if same_value(before, after) else out).append(change)
    for name, after in new.properties.items():
        if name not in old.properties:
            out.append(
                PropertyChange(
                    path, new.node_type, name, "added", None, after, where, mutes_readable
                )
            )
    return out


def compare(snapshot: Snapshot, tree: StateTree) -> SnapshotDiff:
    live = {p: record(n) for p, n in walk(tree.root).items()}
    ident = detect_model(tree.root)
    diff = SnapshotDiff(snapshot, ident.model.value, ident.firmware)
    layout = discover_layout(tree)
    readable = mute.mute_polarity_verified(ident)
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
                diff.changes.extend(
                    _prop_changes(tree, layout, path, old, new, readable, diff.jitter)
                )
    diff.changes[:] = _attribute_unmapped_sends(diff.changes)
    diff.added_nodes[:] = _topmost(diff.added_nodes)
    diff.removed_nodes[:] = _topmost(diff.removed_nodes)
    return diff


def _topmost(nodes: list[NodeChange]) -> list[NodeChange]:
    """Drop nodes whose ancestor is already listed: a whole added subtree is one entry."""
    paths = {n.path for n in nodes}
    return [n for n in nodes if not any(n.path[:i] in paths for i in range(len(n.path)))]
