"""SafeWriter: gate, dry-run, approval, send, verify. The only write path.

Flow of :meth:`SafeWriter.write`, all under the session lock (review M-6):

1. pump pending notifications so the gate sees the current tree;
2. :class:`~.gate.WriteGate` check (raises :class:`~.gate.WriteRefusedError`);
3. **no-op**: if the property already holds the value, report ``noop`` and
   send nothing (review L-5);
4. **dry-run** (``RCD_DRY_RUN``, default on): log the hex of every report,
   record it in :attr:`SafeWriter.dry_run_log`, and return. Nothing is sent;
5. real writes only on a model in :data:`REAL_WRITE_MODELS` (the Duo); warn on
   firmware not tested for that model (L-8);
6. ask the approval hook when the entry is not verified on **this** model and
   firmware (``AllowEntry.verified_for``, issue #10), or is a mute while mute
   polarity is unverified on this model and firmware (L-7; H3 covers Duo
   1.7.7 only). The default hook, :func:`refuse_unverified`, always says no
   (CLAUDE.md rule 8);
7. send (the session re-runs the gate first), then resync and diff
   (:func:`~.verify.verify_write`); raise :class:`WriteVerificationError`
   unless the target changed and nothing undeclared did.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rodecaster_mcp.config import dry_run_from_env
from rodecaster_mcp.domain.mute import mute_polarity_verified
from rodecaster_mcp.model.capabilities import (
    TESTED_FIRMWARE,
    DeviceIdentity,
    detect_model,
    firmware_tested,
    identity_label,
)
from rodecaster_mcp.model.diff import Difference, DiffKind, node_type_at
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety.gate import (
    REAL_WRITE_MODELS as REAL_WRITE_MODELS,
)
from rodecaster_mcp.safety.gate import (
    ApprovedWrite,
    WriteGate,
    WriteRefusedError,
    WriteRequest,
    clear_for_send,
)
from rodecaster_mcp.safety.recovery import RecoveryEvidence
from rodecaster_mcp.safety.verify import VOLATILE, VerificationResult, verify_write
from rodecaster_mcp.transport.errors import TransportError

if TYPE_CHECKING:  # session imports safety.gate; avoid a runtime cycle
    from rodecaster_mcp.model.tree import StateTree
    from rodecaster_mcp.session import DeviceSession

log = logging.getLogger("rodecaster_mcp.safety")

ApprovalHook = Callable[[ApprovedWrite, DeviceIdentity], bool]
"""Called for a real write that still needs approval, with the device it would go to.

Verification is per ``(model, firmware)`` (CLAUDE.md rule 8), so a hook must
decide for that device: approving ``channelOutputMute`` on a Duo 1.7.7 says
nothing about a Duo 1.7.8 or a Pro II (PR #19 review)."""


def refuse_unverified(approved: ApprovedWrite, ident: DeviceIdentity) -> bool:
    """Default approval hook: never approve a real write of an unverified property."""
    return False


class ApprovalRequiredError(PermissionError):
    """A real write of a not-yet-hardware-verified property was not approved.

    Carries what an approval prompt needs to show the owner: the gated write,
    the device it would go to, why it needs approval, and the exact reports
    (see :mod:`.approval`).
    """

    def __init__(
        self,
        approved: ApprovedWrite,
        ident: DeviceIdentity,
        reasons: list[str],
        reports: list[bytes],
    ) -> None:
        super().__init__(f"{approved}: " + "; ".join(reasons))
        self.approved = approved
        self.ident = ident
        self.reasons = list(reasons)
        self.reports = list(reports)


class SentUnverifiedError(RuntimeError):
    """The frame WAS sent, but the verification resync failed (#47).

    The console has probably changed. Not a :class:`TransportError`, so callers
    can't mistake it for "nothing happened"; ``cause`` carries the transport
    error so the session can still be dropped.
    """

    def __init__(self, approved: ApprovedWrite, cause: TransportError) -> None:
        super().__init__(
            f"{approved.node_type}{list(approved.request.path)}.{approved.request.name} "
            f"was sent, but the verification resync failed: {cause}"
        )
        self.approved = approved
        self.cause = cause


def _describe(d: Difference, after: Node | None, before: Node | None) -> str:
    """Describe a diff, redacting by node type only when both trees agree on it.

    Children can shift during the verification window (a Wi-Fi scan result
    added under NETWORK moves PROXY from (14, 15) to (14, 16)), so the type at a
    path in one tree may not be the node the value came from. If either tree is
    missing, or the two types differ, fall back to the conservative check: any
    property name that is secret on any node is redacted (#63).
    """
    if after is None or before is None:
        return d.describe(None)
    t_after, t_before = node_type_at(after, d.path), node_type_at(before, d.path)
    return d.describe(t_after if t_after == t_before else None)


class WriteVerificationError(RuntimeError):
    def __init__(
        self,
        result: VerificationResult,
        approved: ApprovedWrite,
        root: Node | None = None,
        before: Node | None = None,
    ) -> None:
        # Secret values (an SSID or IP that changed during the verification
        # window) are redacted in the text; the raw diffs stay on .result
        # (PR #5 review P5-H1). ``root`` (after) and ``before`` give node types
        # for scoped patterns.
        details = "; ".join(_describe(d, root, before) for d in result.unexpected)
        details = details or "target unchanged"
        super().__init__(f"write NOT verified for {approved}: {details}")
        self.result = result
        self.approved = approved


@dataclass(frozen=True)
class DryRunRecord:
    approved: ApprovedWrite
    reports: list[bytes]


@dataclass(frozen=True)
class WriteResult:
    approved: ApprovedWrite
    reports: list[bytes]
    sent: bool
    dry_run: bool
    verification: VerificationResult | None = None
    noop: bool = False
    """The property already held the value: nothing was encoded or sent (L-5)."""


PARTIAL_INBOUND_PUMPS: Final[int] = 10

CASCADE_SETTLE_S: Final[float] = 0.25
"""How long to wait for a strip mute's late mixMute cascade before checking again
(#107). Desk 2026-12-07, Duo fw 1.7.7, 4/4 trials: the 13 notifications arrived
3-13 ms after the verification resync's full sync, which did not include them.
0.25 s is about 20 times the slowest."""

CASCADE_SETTLE_POLL_S: Final[float] = 0.02
"""How many short pumps a write waits for a partial inbound message to finish
before the gate refuses it with ``partial_inbound`` (review H-1 follow-up)."""


class SafeWriter:
    def __init__(
        self,
        session: DeviceSession,
        *,
        gate: WriteGate | None = None,
        dry_run: bool | None = None,
        env: Mapping[str, str] | None = None,
        approval: ApprovalHook = refuse_unverified,
        volatile: tuple[tuple[str, str], ...] = VOLATILE,
    ) -> None:
        self.session = session
        self.gate = gate or WriteGate()
        self.dry_run = dry_run_from_env(env) if dry_run is None else dry_run
        self.approval = approval
        self.volatile = volatile
        self.cascade_settle_s = CASCADE_SETTLE_S
        self.dry_run_log: list[DryRunRecord] = []

    def write(
        self,
        path: tuple[int, ...],
        name: str,
        value: jv.Var,
        *,
        generation: int | None = None,
        recovery: RecoveryEvidence | None = None,
    ) -> WriteResult:
        """Write one property. ``recovery`` (restore_snapshot only) lets a property
        that is not allowlisted pass on snapshot evidence (:mod:`.recovery`)."""
        # One lock from pump to verification: nothing can change the tree
        # between the gate check and the send (review M-6).
        with self.session.lock:
            return self._write_locked(path, name, value, generation, recovery)

    def _settle_and_resync(self, before: Node, approved: ApprovedWrite) -> StateTree:
        """Pump until the declared cascade has arrived (at most
        :attr:`cascade_settle_s`), then resync: the re-check uses a fresh full sync."""
        deadline = self.session.clock() + self.cascade_settle_s
        while self.session.clock() < deadline:
            self.session.pump(timeout=CASCADE_SETTLE_POLL_S)
            now = self.session.require_tree().root
            if verify_write(before, now, approved, self.volatile).ok:
                break
        log.info(
            "cascade settled or %.2fs passed; resyncing to re-check %s",
            self.cascade_settle_s,
            approved,
        )
        try:
            return self.session.resync()
        except TransportError as exc:
            raise SentUnverifiedError(approved, exc) from exc

    def _write_locked(
        self,
        path: tuple[int, ...],
        name: str,
        value: jv.Var,
        generation: int | None,
        recovery: RecoveryEvidence | None = None,
    ) -> WriteResult:
        self.session.pump()
        for _ in range(PARTIAL_INBOUND_PUMPS):
            if not self.session.partial_inbound:
                break
            self.session.pump(timeout=0.05)  # let a healthy multi-report message finish
        tree = self.session.require_tree()
        approved = self.gate.check(
            tree,
            WriteRequest(path, name, value, generation),
            partial_inbound=self.session.partial_inbound,
            recovery=recovery,
        )

        if approved.previous == value:
            log.info("NO-OP %s: already holds that value; nothing sent", approved)
            return WriteResult(approved, [], sent=False, dry_run=self.dry_run, noop=True)

        frame = ch.PropertyChanged(path, name, value)
        reports = hf.fragment(ch.encode_change(frame))

        if self.dry_run:
            for i, report in enumerate(reports):
                log.info(
                    "DRY-RUN %s report %d/%d: %s", approved, i + 1, len(reports), report.hex(" ")
                )
            self.dry_run_log.append(DryRunRecord(approved, reports))
            return WriteResult(approved, reports, sent=False, dry_run=True)

        ident = detect_model(tree.root)
        if ident.model not in REAL_WRITE_MODELS:
            allowed = ", ".join(sorted(m.value for m in REAL_WRITE_MODELS))
            raise WriteRefusedError(
                "model",
                f"real writes are only allowed on: {allowed}; not "
                f"{ident.model.value} (boardType={ident.board_type}, "
                f"systemName={ident.system_name!r})",
            )
        label = identity_label(ident)
        if not firmware_tested(ident):
            tested = TESTED_FIRMWARE.get(ident.model, frozenset())
            log.warning(
                "firmware %s is not a tested version for the %s (%s); object layout may differ",
                ident.firmware,
                ident.model.value,
                ", ".join(sorted(tested)) or "none",
            )

        reasons = []
        if not approved.entry.verified_for(ident):
            reasons.append(
                f"not hardware-verified on {label}; the first real write of this "
                "property on this model and firmware needs explicit approval at the "
                "desk from the console's owner (CLAUDE.md rule 8)"
            )
        if approved.recovery is not None:
            what = (
                "above the enabled write tier"
                if approved.allowlisted
                else "that is NOT on the allowlist"
            )
            reasons.append(
                f"recovery write of a property {what}, back to the value in snapshot "
                f"{approved.recovery.snapshot_id}; recovery writes ask every time"
            )
        if approved.entry.polarity_sensitive and not mute_polarity_verified(ident):
            reasons.append(f"mute polarity is UNVERIFIED on {label} (CLAUDE.md rule 4)")
        if reasons and not self.approval(approved, ident):
            raise ApprovalRequiredError(approved, ident, reasons, reports)

        before = tree.root.copy()
        log.warning("WRITE %s", approved)
        self.session.send_approved(clear_for_send(approved, self.gate))
        try:
            after = self.session.resync()
        except TransportError as exc:
            raise SentUnverifiedError(approved, exc) from exc
        result = verify_write(before, after.root, approved, self.volatile)
        if not result.ok and _only_cascade_missing(result):
            # #107: the console sends the cascade just after the resync's full
            # sync. Wait for it (bounded), then resync and verify once more.
            after = self._settle_and_resync(before, approved)
            result = verify_write(before, after.root, approved, self.volatile)
        if not result.ok:
            raise WriteVerificationError(result, approved, after.root, before)
        return WriteResult(approved, reports, sent=True, dry_run=False, verification=result)


def _only_cascade_missing(result: VerificationResult) -> bool:
    """The target took its value and the only failures are declared cascade cells
    not holding theirs yet (#107). Anything else fails without waiting."""
    return (
        result.target_changed
        and result.value_matches
        and bool(result.unexpected)
        and all(d.kind is DiffKind.EXPECTED_CHANGE_MISSING for d in result.unexpected)
    )
