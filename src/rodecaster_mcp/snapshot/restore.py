"""Plan a restore (#102): which snapshot values can be written back, and how.

Every change in ``compare(snapshot, tree)`` lands in exactly one bucket:

* ``writes``: a changed property the write gate accepts now (allowlisted, at
  the enabled tier, right type, validator ok). Restore writes these through
  SafeWriter, so dry-run and owner approval still apply;
* ``follows``: a ``mixMute`` cell that a planned strip mute moves by itself
  (the linked cells, CLAUDE.md rule 4); not written separately;
* ``by_hand``: anything else, with the gate's reason.

A snapshot from another model or firmware, or a diff with added or removed
nodes (positions may have shifted), is refused as a whole. Planning never
writes: ``WriteGate.check`` only inspects the tree.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import find_entry
from rodecaster_mcp.safety.gate import WriteGate, WriteRefusedError, WriteRequest
from rodecaster_mcp.snapshot.capture import JsonValue, Path, Snapshot
from rodecaster_mcp.snapshot.compare import PropertyChange, compare


@dataclass(frozen=True)
class RestoreWrite:
    change: PropertyChange
    tier: int
    hardware_verified: bool

    @property
    def path(self) -> Path:
        return self.change.path

    @property
    def name(self) -> str:
        return self.change.name

    @property
    def target(self) -> JsonValue:
        """The snapshot value restore writes."""
        return self.change.before

    @property
    def current(self) -> JsonValue:
        """The live value when the plan was made."""
        return self.change.after


@dataclass(frozen=True)
class ByHand:
    change: PropertyChange
    reason: str


@dataclass(frozen=True)
class RestorePlan:
    snapshot: Snapshot
    plan_id: str
    writes: list[RestoreWrite]
    follows: list[PropertyChange]
    by_hand: list[ByHand]
    refused: str | None = None


def to_var(live: jv.Var | None, value: JsonValue) -> jv.Var | None:
    """The snapshot value as a var of the live property's type, or None."""
    if isinstance(live, jv.VBool) and isinstance(value, bool):
        return jv.VBool(value)
    if isinstance(live, jv.VInt) and isinstance(value, int) and not isinstance(value, bool):
        return jv.VInt(value)
    if (
        isinstance(live, jv.VDouble)
        and isinstance(value, int | float)
        and not isinstance(value, bool)
    ):
        return jv.VDouble.of(float(value))
    return None


def _order(w: RestoreWrite) -> tuple[int, Path, str]:
    if (w.change.node_type, w.name) == ("CHANNEL", "channelOutputMute"):
        rank = 0
    elif isinstance(w.target, bool):
        rank = 1
    else:
        rank = 2
    return rank, w.path, w.name


def _plan_id(snapshot: Snapshot, writes: list[RestoreWrite]) -> str:
    body = json.dumps([snapshot.id, [[list(w.path), w.name, w.target] for w in writes]])
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def make_plan(snapshot: Snapshot, tree: StateTree, gate: WriteGate) -> RestorePlan:
    diff = compare(snapshot, tree)
    refused = None
    if not diff.same_device:
        refused = (
            f"the snapshot is from {snapshot.model} {snapshot.firmware}, but the console "
            f"is {diff.live_model} {diff.live_firmware}; settings can move between firmware"
        )
    elif diff.structure_changed:
        refused = (
            "pads, recordings or other items were added or removed since the snapshot, so "
            "settings may have moved position; restoring by position could change the "
            "wrong one"
        )
    if refused is not None:
        return RestorePlan(snapshot, "", [], [], [], refused)

    ident = detect_model(tree.root)
    writes: list[RestoreWrite] = []
    by_hand: list[ByHand] = []
    for c in diff.changes:
        if c.kind != "changed":
            by_hand.append(ByHand(c, f"the property was {c.kind} since the snapshot"))
            continue
        value = to_var(tree.get(c.path, c.name), c.before)
        if value is None:
            by_hand.append(
                ByHand(c, "only on/off, whole-number and number settings can be written")
            )
            continue
        try:
            approved = gate.check(tree, WriteRequest(c.path, c.name, value))
        except WriteRefusedError as exc:
            by_hand.append(ByHand(c, str(exc)))
            continue
        writes.append(RestoreWrite(c, int(approved.entry.tier), approved.entry.verified_for(ident)))

    expected: set[tuple[Path, str, JsonValue]] = set()
    for w in writes:
        entry = find_entry(w.change.node_type, w.name)
        value = to_var(tree.get(w.path, w.name), w.target)
        if entry is None or value is None:  # pragma: no cover - the gate accepted it
            continue
        for path, name, var in entry.verification.expected(tree, w.path, value):
            expected.add((path, name, jv.to_python(var)))

    def follows(c: PropertyChange) -> bool:
        return (c.path, c.name, c.before) in expected

    follow = [w.change for w in writes if follows(w.change)]
    follow += [h.change for h in by_hand if follows(h.change)]
    writes = sorted((w for w in writes if not follows(w.change)), key=_order)
    by_hand = [h for h in by_hand if not follows(h.change)]
    follow.sort(key=lambda c: (c.path, c.name))
    return RestorePlan(snapshot, _plan_id(snapshot, writes), writes, follow, by_hand)
