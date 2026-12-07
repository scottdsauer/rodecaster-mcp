"""The write gate: the single check every outbound property write passes.

A write is permitted only if ALL of these hold (checked in this order):

0. no partial inbound message is being reassembled (review H-1 follow-up);
1. the tree is not stale (no structural change, drop, desync or decode error
   since the last full sync);
2. the request's generation, if given, matches the tree's (every delta bumps it);
3. the path is not the root, and resolves to a node in the current tree;
4. ``(node type, property)`` is not denylisted, and no **ancestor** node type
   is denylisted as a whole (CLAUDE.md rule 5; review M-2);
5. it is not a fader write (rule 6), even if the denylist were edited;
6. the property already exists on that node (writes never create properties:
   that is how earlier tools permanently polluted consoles; rule 2);
7. it is on the allowlist, under the expected parent node types, at or below
   the gate's tier;
8. the value's var type matches both the entry and the current value;
9. the entry's validator accepts the value in context.

:meth:`WriteGate.check_recovery` is the one exception (``restore_snapshot``
only; see :mod:`.recovery`): steps 0-6 are the same, and an allowlisted
property still goes through 7-9 (minus the tier step); a property that is **not**
allowlisted may pass instead on snapshot evidence of the same model,
firmware, path, type and value, on a settings node. It is issued with a
synthetic entry that is never verified (so the owner approves every one).

:class:`ApprovedWrite` can only be created inside :meth:`WriteGate.check`
(review M-1); constructing one directly, or via ``dataclasses.replace``,
raises ``TypeError``. A custom ``allowlist`` may only be a subset of the
built-in ``ALLOWLIST`` (review N-1).

Sending needs more than an approval (#51): :class:`SendClearance`, issued by
:func:`clear_for_send`, which only ``SafeWriter`` calls, after its dry-run,
model and owner-approval checks (a test pins that). A clearance carries the
writer's gate, so the send re-checks at the writer's tier, and it is
single-use. :data:`REAL_WRITE_MODELS` lives here so the session can enforce
it too.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Final

from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.model.tree import StateTree, Step
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import UnsafeFrameError
from rodecaster_mcp.safety import allowlist as _allowlist
from rodecaster_mcp.safety.allowlist import (
    AllowEntry,
    Tier,
    WriteContext,
    find_entry,
    first_run,
    index_entries,
)
from rodecaster_mcp.safety.denylist import deny_node_reason, deny_reason
from rodecaster_mcp.safety.recovery import RECOVERY_TYPES, RecoveryEvidence, recovery_refusal

Path = tuple[int, ...]

_ISSUING = threading.local()
"""Set only while WriteGate.check is constructing an ApprovedWrite."""

_CLEARING = threading.local()
"""Set only while clear_for_send is constructing a SendClearance."""

REAL_WRITE_MODELS: Final[frozenset[DeviceModel]] = frozenset({DeviceModel.DUO})
"""Models that may receive real (non-dry-run) writes at all. The Pro II joins
only after its discovery (PLAN.md Phase 1b: P-H1, fixture, P-H3) and a PR
both owners approve. Until then a Pro II write is refused even if approved.
Enforced by SafeWriter and again by DeviceSession.send_approved (#51)."""


class WriteRefusedError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"write refused [{code}]: {message}")
        self.code = code


@dataclass(frozen=True)
class WriteRequest:
    path: Path
    name: str
    value: jv.Var
    generation: int | None = None


@dataclass(frozen=True)
class ApprovedWrite:
    """A request that passed the gate against one specific tree generation."""

    request: WriteRequest
    entry: AllowEntry
    node_type: str
    previous: jv.Var
    generation: int
    recovery: RecoveryEvidence | None = None
    """Set for every recovery write (owner approval every time)."""

    @property
    def allowlisted(self) -> bool:
        """The entry is a built-in allowlist entry (not a synthetic recovery one)."""
        return any(self.entry == e for e in _allowlist.ALLOWLIST)

    def __post_init__(self) -> None:
        if not getattr(_ISSUING, "active", False):
            raise TypeError("ApprovedWrite is issued only by the write gate (WriteGate.check)")

    def __str__(self) -> str:
        r = self.request
        return (
            f"{self.node_type}{list(r.path)}.{r.name}: {self.previous} -> {r.value} "
            f"(tier {int(self.entry.tier)}, verified_on={self.entry.verified_labels() or 'none'})"
        )


def _issue(
    request: WriteRequest,
    entry: AllowEntry,
    node_type: str,
    previous: jv.Var,
    generation: int,
    recovery: RecoveryEvidence | None = None,
) -> ApprovedWrite:
    _ISSUING.active = True
    try:
        return ApprovedWrite(request, entry, node_type, previous, generation, recovery)
    finally:
        _ISSUING.active = False


class SendClearance:
    """Permission to send one approved write, issued only by :func:`clear_for_send`.

    Single-use: :meth:`spend` succeeds once. Not a dataclass, so
    ``dataclasses.replace`` cannot copy it (#51).
    """

    __slots__ = ("_spent", "approved", "gate")

    def __init__(self, approved: ApprovedWrite, gate: WriteGate) -> None:
        if not getattr(_CLEARING, "active", False):
            raise TypeError("SendClearance is issued only by SafeWriter (clear_for_send)")
        self.approved = approved
        self.gate = gate
        self._spent = False

    def spend(self) -> None:
        if self._spent:
            raise UnsafeFrameError("this send clearance was already used")
        self._spent = True

    def __copy__(self) -> SendClearance:
        raise TypeError("a SendClearance cannot be copied")

    def __deepcopy__(self, memo: object) -> SendClearance:
        raise TypeError("a SendClearance cannot be copied")

    def __reduce__(self) -> str | tuple[object, ...]:
        raise TypeError("a SendClearance cannot be pickled or copied")


def clear_for_send(approved: ApprovedWrite, gate: WriteGate) -> SendClearance:
    """Clear one approved write for sending. **Only SafeWriter calls this**, after
    its dry-run, model and owner-approval checks (a test pins the caller)."""
    if not isinstance(approved, ApprovedWrite):
        raise UnsafeFrameError("only gate-approved propertyChanged writes are sent")
    _CLEARING.active = True
    try:
        return SendClearance(approved, gate)
    finally:
        _CLEARING.active = False


def _is_fader(node_type: str, name: str) -> bool:
    return node_type.upper() == "FADER" or name.lower().startswith("fader")


class WriteGate:
    def __init__(
        self, *, max_tier: Tier = Tier.T1, allowlist: tuple[AllowEntry, ...] | None = None
    ) -> None:
        builtin = _allowlist.ALLOWLIST
        entries = builtin if allowlist is None else allowlist
        for entry in entries:
            # A custom list may only NARROW the built-in allowlist (review N-1):
            # every entry must be one of the built-in entries, field for field.
            if not any(entry is b or entry == b for b in builtin):
                raise ValueError(
                    f"{entry.node_type}.{entry.property} is not an entry of the built-in "
                    "allowlist; a custom allowlist may only be a subset of ALLOWLIST"
                )
        self.max_tier = max_tier
        self._index = index_entries(tuple(entries))

    def check(
        self,
        tree: StateTree,
        req: WriteRequest,
        *,
        partial_inbound: bool = False,
        recovery: RecoveryEvidence | None = None,
    ) -> ApprovedWrite:
        """The one entry point. ``recovery`` (restore_snapshot only) applies the
        recovery exception (:mod:`.recovery`) instead of steps 7-9 as written."""
        node_type, steps, ancestors, current = self._base(tree, req, partial_inbound)
        if recovery is None:
            return self._allowlisted(tree, req, node_type, steps, ancestors, current)
        return self._recovery(tree, req, recovery, node_type, steps, ancestors, current)

    def check_recovery(
        self,
        tree: StateTree,
        req: WriteRequest,
        evidence: RecoveryEvidence,
        *,
        partial_inbound: bool = False,
    ) -> ApprovedWrite:
        """Shorthand for ``check(tree, req, recovery=evidence)``."""
        return self.check(tree, req, partial_inbound=partial_inbound, recovery=evidence)

    def _recovery(
        self,
        tree: StateTree,
        req: WriteRequest,
        evidence: RecoveryEvidence,
        node_type: str,
        steps: list[Step],
        ancestors: tuple[str, ...],
        current: jv.Var,
    ) -> ApprovedWrite:
        """The evidence first, for every recovery write; then either the
        allowlist entry without its tier step, or a synthetic entry."""

        def refuse(code: str, message: str) -> WriteRefusedError:
            return WriteRefusedError(code, message)

        ident = detect_model(tree.root)
        if ident.firmware is None or evidence.firmware is None:
            raise refuse("recovery_device", "the firmware version is unknown")
        if (evidence.model, evidence.firmware) != (ident.model.value, ident.firmware):
            raise refuse(
                "recovery_device",
                f"snapshot is from {evidence.model} {evidence.firmware}; the console is "
                f"{ident.model.value} {ident.firmware}",
            )
        if (evidence.path, evidence.node_type, evidence.name) != (req.path, node_type, req.name):
            raise refuse("recovery_evidence", "the snapshot evidence is for a different property")
        want = jv.type_name(req.value)
        if want not in RECOVERY_TYPES:
            raise refuse("type_mismatch", f"recovery writes only bool/int/double, not {want}")
        if want != jv.type_name(current) or want != evidence.value_type:
            raise refuse(
                "type_mismatch",
                f"value is {want}; {req.name} is {jv.type_name(current)} "
                f"(snapshot: {evidence.value_type})",
            )
        if jv.to_python(req.value) != evidence.value:
            raise refuse("recovery_evidence", "only the snapshot's own value may be written")
        if (node_type, req.name) in self._index:
            return self._allowlisted(
                tree, req, node_type, steps, ancestors, current, recovery=evidence
            )
        if find_entry(node_type, req.name) is not None:
            # On the built-in allowlist but narrowed out of this gate: never recovered.
            raise refuse("not_allowlisted", f"{node_type}.{req.name} is not allowlisted here")
        if (reason := recovery_refusal(node_type, req.name)) is not None:
            raise refuse("not_recoverable", reason)
        if (err := first_run(WriteContext(tree, req.path, steps, req.value))) is not None:
            raise refuse("invalid_value", err)
        entry = AllowEntry(
            node_type,
            req.name,
            Tier.T3,
            want,
            validate=first_run,
            note=f"recovery from snapshot {evidence.snapshot_id}; not allowlisted",
            parents=ancestors,
        )
        return _issue(req, entry, node_type, current, tree.generation, evidence)

    def _base(
        self, tree: StateTree, req: WriteRequest, partial_inbound: bool
    ) -> tuple[str, list[Step], tuple[str, ...], jv.Var]:
        """Steps 0-6, shared by :meth:`check` and :meth:`check_recovery`."""

        def refuse(code: str, message: str) -> WriteRefusedError:
            return WriteRefusedError(code, message)

        if partial_inbound:
            # A half-received message may be hiding a lost continuation whose
            # next message (perhaps structural) we have not recognised yet.
            raise refuse("partial_inbound", "a partial inbound message is in progress")
        if tree.stale:
            raise refuse("stale_tree", f"tree is stale ({tree.stale_reason}); resync first")
        if req.generation is not None and req.generation != tree.generation:
            raise refuse(
                "stale_generation",
                f"checked at generation {req.generation}, tree is {tree.generation}",
            )
        if not req.path:
            raise refuse("root", "the root node is never written")
        node = tree.node_at(req.path)
        if node is None:
            raise refuse("unknown_path", f"no node at {req.path} in the current tree")
        steps = tree.describe(req.path)
        ancestors = tuple(s.type for s in steps[:-1])
        if (reason := deny_reason(node.type, req.name)) is not None:
            raise refuse("denylisted", f"{node.type}.{req.name}: {reason}")
        for ancestor in ancestors:
            if (reason := deny_node_reason(ancestor)) is not None:
                raise refuse("denylisted", f"inside {ancestor}: {reason}")
        if _is_fader(node.type, req.name):
            raise refuse("fader", "fader positions are never written (not motorised)")
        current = node.properties.get(req.name)
        if current is None:
            raise refuse("not_on_node", f"{node.type}{list(req.path)} has no {req.name!r}")
        return node.type, steps, ancestors, current

    def _allowlisted(
        self,
        tree: StateTree,
        req: WriteRequest,
        node_type: str,
        steps: list[Step],
        ancestors: tuple[str, ...],
        current: jv.Var,
        *,
        recovery: RecoveryEvidence | None = None,
    ) -> ApprovedWrite:
        """Steps 7-9: the allowlist entry, its type and its validator.

        With ``recovery`` (already checked against the request) the tier step is
        skipped and the approval carries the evidence, so the writer asks the
        owner every time and the send re-checks it the same way."""

        def refuse(code: str, message: str) -> WriteRefusedError:
            return WriteRefusedError(code, message)

        entry = self._index.get((node_type, req.name))
        if entry is None:
            raise refuse("not_allowlisted", f"{node_type}.{req.name} is not allowlisted")
        if ancestors != entry.parents:
            raise refuse(
                "wrong_parent", f"{node_type} under {ancestors}; allowlisted under {entry.parents}"
            )
        if entry.tier > self.max_tier and recovery is None:
            raise refuse("tier", f"{node_type}.{req.name} is tier {int(entry.tier)}")
        want = jv.type_name(req.value)
        if want != entry.value_type or want != jv.type_name(current):
            raise refuse(
                "type_mismatch",
                f"value is {want}; {req.name} is {jv.type_name(current)} "
                f"(allowlist: {entry.value_type})",
            )
        if entry.validate is not None:
            ctx = WriteContext(tree, req.path, steps, req.value)
            if (err := entry.validate(ctx)) is not None:
                raise refuse("invalid_value", err)
        return _issue(req, entry, node_type, current, tree.generation, recovery)
