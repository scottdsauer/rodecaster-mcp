"""Plan a restore (#102): which snapshot values can be written back, and how.

Every change in ``compare(snapshot, tree)`` lands in exactly one bucket:

* ``writes``: a changed property the write gate accepts now (allowlisted, at
  the enabled tier, right type, validator ok). Restore writes these through
  SafeWriter, so dry-run and owner approval still apply;
* ``follows``: a ``mixMute`` cell that a strip mute moves by itself (the
  linked cells, CLAUDE.md rule 4); never written separately. That holds for a
  strip mute restore writes and for one the user must change by hand: the
  by-hand item says how many sends follow it, instead of listing each as a
  chore. An unmapped cell (H8) follows a by-hand strip mute only when the diff
  ties it to that strip (``PropertyChange.with_strip``);
* ``screen``: console screen state that moves when someone uses the
  touchscreen (``SCREEN_STATE``), not an audio setting; never written, and
  not listed as a chore;
* ``by_hand``: anything else, with the gate's reason.

With ``recovery=True`` (the recovery exception, ``safety.recovery``), a
change the normal gate refuses is tried again through
``WriteGate.check_recovery`` with the snapshot's own value as evidence; if it
passes, it becomes a write with ``recovery`` set (owner approval every time).

A snapshot from another model or firmware, or a diff with added or removed
nodes (positions may have shifted), is refused as a whole. Planning never
writes: ``WriteGate.check`` only inspects the tree.
"""

from __future__ import annotations

import functools
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field

from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import find_entry
from rodecaster_mcp.safety.gate import WriteGate, WriteRefusedError, WriteRequest
from rodecaster_mcp.safety.recovery import RecoveryEvidence
from rodecaster_mcp.snapshot.capture import JsonValue, Path, Snapshot
from rodecaster_mcp.snapshot.compare import PropertyChange, compare

SCREEN_STATE: frozenset[tuple[str, str]] = frozenset(
    {
        ("SYSTEM", "systemChannelSelected"),
        ("SYSTEM", "assignableMeterSource"),
    }
)
"""Touchscreen state, not settings. Desk session 2026-12-07 (Duo 1.7.7):
opening Channel 1 on the screen to switch its HPF off moved both (selected
strip -1 -> 0, meter source 2 -> 0). ``systemChannelSelected`` is also
denylisted for writes (0xFF restarted a console)."""


@dataclass(frozen=True)
class RestoreWrite:
    change: PropertyChange
    tier: int
    hardware_verified: bool
    recovery: RecoveryEvidence | None = None
    """Set when only the recovery exception permits this write."""
    allowlisted: bool = True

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
    screen: list[PropertyChange] = field(default_factory=list)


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
    body = json.dumps(
        [
            snapshot.id,
            [[list(w.path), w.name, w.target, w.recovery is not None] for w in writes],
        ]
    )
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def evidence(snapshot: Snapshot, change: PropertyChange, value: jv.Var) -> RecoveryEvidence:
    """What the snapshot recorded for ``change``: the recovery gate's evidence."""
    target = jv.to_python(value)
    assert isinstance(target, bool | int | float)  # to_var only builds these
    return RecoveryEvidence(
        snapshot.id,
        snapshot.model,
        snapshot.firmware,
        change.path,
        change.node_type,
        change.name,
        jv.type_name(value),
        target,
    )


def make_plan(
    snapshot: Snapshot,
    tree: StateTree,
    gate: WriteGate,
    *,
    recovery: bool = False,
    live_simulated: bool = False,
) -> RestorePlan:
    diff = compare(snapshot, tree)
    refused = None
    if snapshot.simulated != live_simulated:
        # Safety D (#117): the simulator reports the same model and firmware as the
        # real console, so the same-device check below can't tell them apart.
        def side(sim: bool) -> str:
            return "a simulated console" if sim else "a real console"

        refused = (
            f"the snapshot is from {side(snapshot.simulated)}, but this is "
            f"{side(live_simulated)}; simulated and real snapshots are never restored "
            "onto each other"
        )
    elif not diff.same_device:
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
    screen: list[PropertyChange] = []
    for c in diff.changes:
        if (c.node_type, c.name) in SCREEN_STATE:
            screen.append(c)
            continue
        if c.kind != "changed":
            by_hand.append(ByHand(c, f"the property was {c.kind} since the snapshot"))
            continue
        value = to_var(tree.get(c.path, c.name), c.before)
        if value is None:
            by_hand.append(
                ByHand(c, "only on/off, whole-number and number settings can be written")
            )
            continue
        req = WriteRequest(c.path, c.name, value)
        try:
            approved = gate.check(tree, req)
        except WriteRefusedError as exc:
            if not recovery:
                by_hand.append(ByHand(c, str(exc)))
                continue
            ev = evidence(snapshot, c, value)
            try:
                approved = gate.check(tree, req, recovery=ev)
            except WriteRefusedError as rec_exc:
                by_hand.append(ByHand(c, f"{exc}; recovery: {rec_exc}"))
                continue
            # Recovery writes always ask the owner: never shown as verified.
            writes.append(
                RestoreWrite(
                    c, int(approved.entry.tier), False, ev, allowlisted=approved.allowlisted
                )
            )
            continue
        writes.append(RestoreWrite(c, int(approved.entry.tier), approved.entry.verified_for(ident)))

    def cascade(c: PropertyChange) -> set[tuple[Path, str, JsonValue]]:
        entry = find_entry(c.node_type, c.name)
        value = to_var(tree.get(c.path, c.name), c.before)
        if entry is None or value is None:
            return set()
        return {
            (path, name, jv.to_python(var))
            for path, name, var in entry.verification.expected(tree, c.path, value)
        }

    expected: set[tuple[Path, str, JsonValue]] = set()
    for w in writes:
        expected |= cascade(w.change)

    def follows(c: PropertyChange) -> bool:
        # Cascades only carry scalars; binary and string-list values are stored
        # as dicts/lists (unhashable), and never follow a write.
        if isinstance(c.before, dict | list):
            return False
        return (c.path, c.name, c.before) in expected

    follow = [w.change for w in writes if follows(w.change)]
    follow += [h.change for h in by_hand if follows(h.change)]
    writes = sorted((w for w in writes if not follows(w.change)), key=_order)
    by_hand = [h for h in by_hand if not follows(h.change)]
    by_hand, writes = _fold_by_hand_strip_mutes(by_hand, writes, follow, cascade)
    follow.sort(key=lambda c: (c.path, c.name))
    return RestorePlan(snapshot, _plan_id(snapshot, writes), writes, follow, by_hand, None, screen)


def _carried(linked: set[tuple[Path, str, JsonValue]], strip: Path, c: PropertyChange) -> bool:
    """Whether ``c`` is a mix-send mute that the strip mute at ``strip`` moves."""
    return (
        (c.node_type, c.name) == ("MIX", "mixMute")
        and c.kind == "changed"
        and ((c.path, c.name, c.before) in linked or c.with_strip == strip)
    )


def _fold_by_hand_strip_mutes(
    by_hand: list[ByHand],
    writes: list[RestoreWrite],
    follow: list[PropertyChange],
    cascade: Callable[[PropertyChange], set[tuple[Path, str, JsonValue]]],
) -> tuple[list[ByHand], list[RestoreWrite]]:
    """Move the sends a by-hand strip mute carries into ``follow`` (in place),
    from by-hand items and from writes alike, and say so on the strip mute's
    item. Returns the remaining by-hand items and writes."""
    strips = [
        h
        for h in by_hand
        if (h.change.node_type, h.change.name) == ("CHANNEL", "channelOutputMute")
        and h.change.kind == "changed"
    ]
    out = [h for h in by_hand if h not in strips]
    for strip in strips:
        linked = cascade(strip.change)
        carried = functools.partial(_carried, linked, strip.change.path)
        moved = [h.change for h in out if carried(h.change)]
        moved += [w.change for w in writes if carried(w.change)]
        out = [h for h in out if not carried(h.change)]
        writes = [w for w in writes if not carried(w.change)]
        follow.extend(moved)
        reason = strip.reason
        if moved:
            reason += f"; {len(moved)} linked mix sends follow it when you change it on the console"
        out.insert(0, ByHand(strip.change, reason))
    return out, writes
