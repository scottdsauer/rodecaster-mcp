"""The live state tree: built from a full sync, kept current by deltas.

Addresses are child-index **paths** from the root (what older tools call an
"objID" is ``path[0]``). Every change (full sync, delta, structural change,
staleness) bumps the *generation*, so a gate approval is only good for the
exact tree state it was checked against (review M-6).

A structural change (child added/removed/moved) is applied as well as we can,
but it also marks the tree :attr:`~StateTree.stale`: every index after the
change point may have shifted, so the safety layer refuses writes until a
fresh full sync arrives (resend session-open). This matches Yeradon and
gcdkgrnvle, which drop their layout and resync on structural frames.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from rodecaster_mcp.model.redaction import REDACTED, is_secret
from rodecaster_mcp.model.volatile import is_volatile
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import DecodeError
from rodecaster_mcp.protocol.valuetree import Node

Path = tuple[int, ...]


class PathLookupError(LookupError):
    """A node type/index or path does not exist in the current tree."""


class ApplyResult(Enum):
    APPLIED = "applied"
    """A property delta was applied."""
    REPLACED = "replaced"
    """A full sync replaced the tree."""
    STRUCTURAL = "structural"
    """A structural change was applied; the tree is now stale."""
    STALE = "stale"
    """The delta did not fit the tree (unknown path/index); the tree is now stale."""


@dataclass(frozen=True)
class Step:
    """One path component, described as (node type, which run, index in run)."""

    type: str
    run: int
    index: int


def _runs(children: list[Node], node_type: str) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start = None
    for i, child in enumerate([*children, None]):
        if child is not None and child.type == node_type:
            if start is None:
                start = i
        elif start is not None:
            runs.append((start, i - start))
            start = None
    return runs


class StateTree:
    """A mutable device state tree plus a generation counter and stale flag."""

    def __init__(self, root: Node, generation: int = 1) -> None:
        self.root = root
        self.generation = generation
        self.content_generation = generation
        """Like ``generation``, but not bumped by volatile property updates (meters,
        ``padProgress``...). Subscriptions use it to stay quiet while those stream
        (review L5); write approvals keep using ``generation``."""
        self.stale = False
        self.stale_reason: str | None = None

    @classmethod
    def from_full_sync_body(cls, body: bytes) -> StateTree:
        frame = ch.decode_change(body)
        if not isinstance(frame, ch.FullSync):
            raise DecodeError(f"expected a full sync, got {type(frame).__name__}")
        return cls(frame.root)

    def copy(self) -> StateTree:
        t = StateTree(self.root.copy(), self.generation)
        t.content_generation = self.content_generation
        t.stale = self.stale
        return t

    # --- lookup --------------------------------------------------------------

    def node_at(self, path: Path) -> Node | None:
        node = self.root
        for idx in path:
            if not 0 <= idx < len(node.children):
                return None
            node = node.children[idx]
        return node

    def get(self, path: Path, name: str) -> jv.Var | None:
        node = self.node_at(path)
        return None if node is None else node.get(name)

    def _require(self, path: Path) -> Node:
        node = self.node_at(path)
        if node is None:
            raise PathLookupError(f"no node at path {path}")
        return node

    def runs(self, node_type: str, *, parent: Path = ()) -> list[tuple[int, int]]:
        """Contiguous runs of ``node_type`` children under ``parent`` as (start, count)."""
        return _runs(self._require(parent).children, node_type)

    def locate(self, node_type: str, index: int, *, parent: Path = (), run: int = 0) -> Path:
        """Path of the ``index``-th node of ``node_type`` in run ``run`` under ``parent``.

        Run 0 is the first contiguous run, which is what prior art treats as
        the addressable set (e.g. CHANNEL x10 at 28..37 on Duo 1.7.4). Later
        runs (the second MIX run at 380, say) are reachable only by asking for
        them explicitly.
        """
        runs = self.runs(node_type, parent=parent)
        if not 0 <= run < len(runs):
            raise PathLookupError(f"no run {run} of {node_type!r} under {parent}")
        start, count = runs[run]
        if not 0 <= index < count:
            raise PathLookupError(f"{node_type!r} index {index} outside run of {count}")
        return (*parent, start + index)

    def locate_steps(self, *steps: tuple[str, int], runs: list[int] | None = None) -> Path:
        """Resolve nested (type, index) steps, e.g. (PHYSICALINTERFACE, 0), (FADER, 3)."""
        path: Path = ()
        for i, (node_type, index) in enumerate(steps):
            path = self.locate(node_type, index, parent=path, run=0 if runs is None else runs[i])
        return path

    def describe(self, path: Path) -> list[Step]:
        """Inverse of :meth:`locate_steps`: (type, run, index-in-run) for each component."""
        steps: list[Step] = []
        node = self.root
        for depth, idx in enumerate(path):
            if not 0 <= idx < len(node.children):
                raise PathLookupError(f"no node at path {path[: depth + 1]}")
            child_type = node.children[idx].type
            for run_no, (start, count) in enumerate(_runs(node.children, child_type)):
                if start <= idx < start + count:
                    steps.append(Step(child_type, run_no, idx - start))
                    break
            node = node.children[idx]
        return steps

    # --- deltas ----------------------------------------------------------------

    def mark_stale(self, reason: str) -> None:
        """Distrust every path until the next full sync (the gate then refuses writes)."""
        if not self.stale:
            self.stale_reason = reason
        self.stale = True
        self.generation += 1
        self.content_generation += 1

    def _mark_stale(self) -> ApplyResult:
        self.mark_stale("delta did not fit the tree")
        return ApplyResult.STALE

    def apply(self, frame: ch.ChangeFrame) -> ApplyResult:
        """Apply one decoded change frame from the device."""
        match frame:
            case ch.FullSync(root):
                self.root = root
                self.generation += 1
                self.content_generation += 1
                self.stale = False
                self.stale_reason = None
                return ApplyResult.REPLACED
            case ch.PropertyChanged(path, name, value):
                node = self.node_at(path)
                if node is None:
                    return self._mark_stale()
                node.properties[name] = value  # JUCE appends a new name at the end
                self.generation += 1  # every change invalidates outstanding approvals
                if not is_volatile(node.type, name):
                    self.content_generation += 1
                return ApplyResult.APPLIED
            case ch.PropertyRemoved(path, name):
                node = self.node_at(path)
                if node is None or name not in node.properties:
                    return self._mark_stale()
                del node.properties[name]
                self.generation += 1
                self.content_generation += 1
                return ApplyResult.APPLIED
            case _:
                return self._apply_structural(frame)

    def _apply_structural(self, frame: ch.ChangeFrame) -> ApplyResult:
        parent = self.node_at(frame.path) if not isinstance(frame, ch.FullSync) else None
        kids = parent.children if parent is not None else None
        ok = False
        if kids is not None:
            match frame:
                case ch.ChildAdded(_, index, subtree) if 0 <= index <= len(kids):
                    kids.insert(index, subtree)
                    ok = True
                case ch.ChildRemoved(_, index) if 0 <= index < len(kids):
                    del kids[index]
                    ok = True
                case ch.ChildMoved(_, old, new) if 0 <= old < len(kids) and 0 <= new < len(kids):
                    kids.insert(new, kids.pop(old))
                    ok = True
        if not ok:
            return self._mark_stale()
        self.mark_stale(f"structural change {type(frame).__name__}")
        return ApplyResult.STRUCTURAL

    # --- export ------------------------------------------------------------------

    def to_json(self, *, redact: bool = True) -> dict[str, Any]:
        """JSON-compatible export. Secrets are replaced unless ``redact=False``."""
        return {
            "generation": self.generation,
            "stale": self.stale,
            "root": _node_json(self.root, (), redact),
        }


def _node_json(node: Node, path: Path, redact: bool) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for name, value in node.properties.items():
        props[name] = REDACTED if redact and is_secret(node.type, name) else jv.to_python(value)
    return {
        "type": node.type,
        "path": list(path),
        "properties": props,
        "children": [_node_json(c, (*path, i), redact) for i, c in enumerate(node.children)],
    }
