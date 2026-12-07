"""DeviceSession: handshake, full-sync wait, delta pumping and resync.

Order of operations on :meth:`DeviceSession.open` (PRIOR-ART-NOTES §2, §4):

1. ``transport.open()``. A real transport is already draining input when it
   returns (CLAUDE.md rule 3).
2. Report 3 session-open, then wait for the fullSync message. **Report 1 is
   never sent**: checklist H1 (Duo fw 1.7.7, 2026-11-25) showed session-open
   alone produces the full sync (0.43 s, 584 report-4s, no drops), and the
   outbound guard refuses every report-1 write anyway.

Integrity (review H-1): any dropped input report, reassembly desync or
timeout, undecodable message or transport failure marks the tree **stale**
(the gate then refuses writes) until a fresh full sync. A message that spans
such an event is discarded, never applied.

Closed is final (PR #5 re-review R-H1): after :meth:`DeviceSession.close`
the tree is marked stale and ``pump`` / ``resync`` / ``send_approved`` /
``require_tree`` raise :class:`~.transport.errors.TransportClosedError`, even
if the (shared) transport is reopened later for a successor session. The
session also records the transport's ``open_epoch`` and refuses I/O once it
moves, so a session can never read or write through a handle someone else
reopened. Without this, a call parked on a dropped session could write a
pre-release path into a re-laid-out console (rule 2 pollution).

Concurrency (review M-6): one re-entrant :attr:`lock` covers pump, resync
and send. :class:`~rodecaster_mcp.safety.SafeWriter` holds it from gate
check to verification, so the tree cannot change between check and send.

The only outbound frames this class sends are session-open and
propertyChanged frames for writes that pass the gate again at send time.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable, Mapping
from types import TracebackType

from rodecaster_mcp.config import dry_run_from_env, removed_flags_set
from rodecaster_mcp.domain import mute
from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol.errors import DecodeError, UnsafeFrameError
from rodecaster_mcp.safety.gate import REAL_WRITE_MODELS, SendClearance, WriteRefusedError
from rodecaster_mcp.transport.base import Transport
from rodecaster_mcp.transport.errors import TransportClosedError, TransportError

log = logging.getLogger(__name__)

DEFAULT_MAX_REPORTS_PER_PUMP = 10_000
"""Bound on one :meth:`DeviceSession.pump` call (review L-3); ~2.5 MB of reports."""


class SessionNotReadyError(RuntimeError):
    """No full sync has been received yet."""


class SyncTimeoutError(TransportError):
    """The device did not send a full sync in time."""


class DeviceSession:
    def __init__(
        self,
        transport: Transport,
        *,
        dry_run: bool | None = None,
        env: Mapping[str, str] | None = None,
        sync_timeout_s: float = 10.0,
        poll_s: float = 0.05,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if clock is not None and clock is not transport.clock:
            # Arrival stamps come from the transport's clock and the partial-message
            # timeout compares against ours: they must be the same clock (P2-2).
            raise ValueError(
                "DeviceSession and its transport must share one clock: pass the clock "
                "to the transport and omit it here"
            )
        clock = transport.clock
        self._transport = transport  # private: tools get a SafeWriter, never this (N-2)
        self.dry_run = dry_run_from_env(env) if dry_run is None else dry_run
        for name, why in removed_flags_set(env).items():
            log.warning("%s is set but ignored: %s", name, why)
        self._timeout = sync_timeout_s
        self._poll = poll_s
        self.clock = clock
        self._reassembler = hf.Reassembler(clock=clock)
        self.lock = threading.RLock()
        self.tree: StateTree | None = None
        self.acks: list[bytes] = []
        self.decode_errors = 0
        self.discarded_messages = 0
        self._seen_integrity = 0
        self._head_integrity = 0
        self._closed = False
        self._epoch: int | None = None
        """The transport's open_epoch this session opened against (R-H1)."""

    # --- lifecycle -------------------------------------------------------------

    def open(self) -> StateTree:
        with self.lock:
            log.warning(
                "Mute polarity: %s (%s)",
                mute.MUTE_POLARITY.value,
                f"hardware-verified on {mute.polarity_verified_summary()}; "
                "UNVERIFIED on other models and firmware",
            )
            if self._closed:
                raise TransportClosedError(
                    "this DeviceSession was closed; create a new one to reconnect"
                )
            if not self._transport.is_open:
                self._transport.open()
            self._epoch = self._transport.open_epoch
            self._seen_integrity = self._integrity_total()
            return self.resync()

    def close(self) -> None:
        """Close for good: stale tree, no further I/O, transport closed (R-H1)."""
        with self.lock:
            self._closed = True
            if self.tree is not None:
                self.tree.mark_stale("session closed")
            self._transport.close()

    @property
    def closed(self) -> bool:
        return self._closed

    def _check_alive(self) -> None:
        """Refuse any use of a closed session, or of a transport reopened since (R-H1)."""
        if self._closed:
            raise TransportClosedError("this device session was closed")
        if self._epoch is not None and self._transport.open_epoch != self._epoch:
            raise TransportClosedError(
                "the transport was reopened by another session; this one is no longer valid"
            )

    def __enter__(self) -> DeviceSession:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def require_tree(self) -> StateTree:
        self._check_alive()
        if self.tree is None:
            raise SessionNotReadyError("no full sync received yet")
        return self.tree

    # --- integrity -----------------------------------------------------------------

    def _integrity_total(self) -> int:
        return (
            self._transport.dropped_reports
            + self._reassembler.integrity_total
            + self.decode_errors
            + self.discarded_messages
            + (1 if self._transport.failure is not None else 0)
        )

    def _check_integrity(self) -> None:
        total = self._integrity_total()
        if total != self._seen_integrity:
            self._seen_integrity = total
            if self.tree is not None:
                self.tree.mark_stale("inbound integrity event (drop, desync, decode error)")
                log.warning("inbound integrity event: tree marked stale until a full sync")

    # --- inbound ----------------------------------------------------------------

    @property
    def partial_inbound(self) -> bool:
        """True while a multi-report inbound message is half received."""
        return self._reassembler.in_progress

    def _handle(self, report: bytes, at: float) -> tuple[int, bool]:
        """Process one report; return (frames applied, saw a full sync)."""
        self._check_integrity()
        continuing = self._reassembler.in_progress
        if not continuing:
            self._head_integrity = self._integrity_total()
        try:
            items = self._reassembler.push(report, at=at)
        except DecodeError as exc:
            self.decode_errors += 1
            log.warning("dropping bad input report: %s", exc)
            items = []
        if continuing and self._reassembler.timed_out_on_push:
            # push() dropped a timed-out partial and started a new message from
            # this report. That drop happened before the new message began, so it
            # must not count against it (#64): re-baseline here, after the drop.
            # Only for a timeout: a head-lookalike abandon (#66) can be a false
            # positive whose "message" is really the old message's tail, so that
            # case keeps discarding it.
            self._head_integrity = self._integrity_total()
        applied, synced = 0, False
        for item in items:
            if isinstance(item, hf.Ack):
                self.acks.append(item.data)
                continue
            if self._integrity_total() != self._head_integrity:
                self.discarded_messages += 1
                log.warning("discarding a message that spans an integrity event")
                continue
            try:
                frame = ch.decode_change(item.body)
            except DecodeError as exc:
                self.decode_errors += 1
                log.warning("dropping undecodable message (%d bytes): %s", len(item.body), exc)
                continue
            if isinstance(frame, ch.FullSync):
                if self.tree is None:
                    self.tree = StateTree(frame.root)
                else:
                    self.tree.apply(frame)
                self._seen_integrity = self._integrity_total()
                synced = True
            elif self.tree is not None:
                self.tree.apply(frame)
            applied += 1
        self._check_integrity()
        return applied, synced

    def pump(self, timeout: float = 0.0, *, max_reports: int = DEFAULT_MAX_REPORTS_PER_PUMP) -> int:
        """Process reports available now (waiting up to ``timeout`` for the first)."""
        with self.lock:
            self._check_alive()
            self._check_integrity()
            count = n = 0
            wait = timeout
            drained = False
            while n < max_reports:
                got = self._transport.read_stamped(wait)
                if got is None:
                    drained = True
                    break
                n += 1
                count += self._handle(*got)[0]
                wait = 0.0
            if drained:
                # Only judge a partial message as timed out once every report that
                # has already arrived has been processed (review N-4).
                self._reassembler.poll()
            self._check_integrity()
            return count

    def resync(self) -> StateTree:
        """Resend session-open and wait for the full sync it triggers."""
        with self.lock:
            self._check_alive()
            self._transport.write(hf.session_open_report())
            deadline = self.clock() + self._timeout
            while True:
                remaining = deadline - self.clock()
                if remaining <= 0:
                    raise SyncTimeoutError(
                        f"no full sync within {self._timeout:.1f}s of session-open. "
                        "A full sync normally arrives in under half a second (measured "
                        "on a Duo, fw 1.7.7); check the cable, that the RØDECaster App "
                        "is not running, and that the console has finished booting."
                    )
                got = self._transport.read_stamped(min(self._poll, remaining))
                if got is not None and self._handle(*got)[1]:
                    return self.require_tree()

    # --- outbound (safety layer only) -----------------------------------------------

    def send_approved(self, clearance: SendClearance) -> None:
        """Re-check a cleared write on the current tree, then send its frame.

        Only ``safety.SafeWriter`` calls this, holding :attr:`lock`, with a
        clearance it issued after its own dry-run, model and owner-approval
        checks (#51). This method still enforces, on its own:

        * the clearance is real and unused (an ApprovedWrite alone is refused);
        * this session is not dry-run (a second, independent switch);
        * the device model may receive real writes (``REAL_WRITE_MODELS``);
        * the gate re-check, with the **writer's** gate from the clearance,
          pinned to the approval's generation, so any change since the first
          check (even a property delta) refuses the send (review M-1, M-6).
        """
        if not isinstance(clearance, SendClearance):
            raise UnsafeFrameError(
                "only writes cleared by SafeWriter are sent (got "
                f"{type(clearance).__name__}; an ApprovedWrite alone is not enough)"
            )
        with self.lock:
            self._check_alive()
            if self.dry_run:
                raise WriteRefusedError(
                    "dry_run", "this device session is dry-run; nothing is sent (#51)"
                )
            tree = self.require_tree()
            ident = detect_model(tree.root)
            if ident.model not in REAL_WRITE_MODELS:
                raise WriteRefusedError(
                    "model", f"real writes are not allowed on {ident.model.value} (#51)"
                )
            clearance.spend()
            approved = clearance.approved
            request = dataclasses.replace(approved.request, generation=approved.generation)
            fresh = clearance.gate.check(
                tree, request, partial_inbound=self.partial_inbound, recovery=approved.recovery
            )
            if fresh.entry != approved.entry:
                raise UnsafeFrameError("approval no longer matches the allowlist entry")
            r = fresh.request
            frame = ch.PropertyChanged(r.path, r.name, r.value)
            body = ch.encode_change(frame)
            if fresh.recovery is not None:
                self._transport.allow_recovery_once(body)
            try:
                for report in hf.fragment(body):
                    self._transport.write(report)
            finally:
                if fresh.recovery is not None:
                    self._transport.clear_recovery_pass()  # never outlives this send
