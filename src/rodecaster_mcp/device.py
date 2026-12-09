"""The MCP server's one long-lived device connection.

:class:`DeviceManager` owns a single :class:`~.session.DeviceSession` and the
:class:`~.safety.SafeWriter` built on it. MCP handlers get a tree to read and a
writer to write through; they never see the transport, and the session's
outbound path is only reachable through the writer (gate, allowlist, denylist,
dry-run, approval, verify).

**Lazy connect.** The device is opened on the first tool or resource call that
needs it, not when the server starts:

* Claude Code / Desktop start every configured MCP server with each session.
  Opening at startup would hold the console even in sessions that never use
  it. macOS does not make the handle exclusive (H15): the RØDECaster App can
  open it too, but the two can't share it and the app hangs. So the manager
  also refuses, and releases the console, while the app is running
  (:mod:`~.app_guard`, rule 7, #32).
* Starting without a device still works: tools and prompts are listed, and a
  call reports the reason clearly (not connected, busy, sync timeout).
* A failed open is not sticky. Quit the RØDE app, call again, and it connects.

**Release.** Once open, the session stays open until the server exits or
:meth:`release` is called (the ``release_device`` tool), which hands the
console back to the RØDE app. The next call reconnects lazily. An explicit
tool was chosen over an idle timeout: a timeout would silently end resource
subscriptions mid-show and reconnect (a full sync) at unpredictable times,
while the cost of an explicit release is only that the user has to ask.

**One transport for the manager's lifetime** (review L8). Reconnects reopen
the same transport object, so the HID transport's hung-reader orphan guard
(review N-3/P2-1) still applies after a reconnect.

**Locking** (review M1, M2, L1, L2). Lock order is always manager lock, then
session lock, and nothing holding the session lock takes the manager lock.

* Reads run inside :meth:`read`, which pumps and calls the reader *under the
  session lock*, so the poller cannot mutate the tree mid-read.
* Writes run inside :meth:`write_txn`: resolve the target from the tree and
  write it in one critical section (the session lock is an RLock that
  ``SafeWriter.write`` re-enters).
* A failure only drops the session that failed, never a newer healthy one.
* A dropped session is closed for good (``DeviceSession.close``): a call that
  still holds it is refused at its next pump or write, even though the shared
  transport may have been reopened for the successor (re-review R-H1).
* ``release`` holds the manager lock while the session closes, which waits for
  an in-flight write to finish; other calls queue behind it (re-review R-L1).
  That is deliberate: releasing outside the lock would let a successor reopen
  the shared transport under a write that is still verifying.

A background poller (:meth:`poll_changes`, driven by the server lifespan)
applies inbound notifications so the cache stays current and resource
subscribers hear about changes. The real transport's reader thread drains the
device independently of this (rule 3).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from rodecaster_mcp import app_guard
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.layout import Layout, discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.model.volatile import is_volatile
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import Tier
from rodecaster_mcp.safety.approval import OneShotGrants, grants_then
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.safety.writer import (
    ApprovalHook,
    SafeWriter,
    SentUnverifiedError,
    refuse_unverified,
)
from rodecaster_mcp.session import DeviceSession, SessionNotReadyError, SyncTimeoutError
from rodecaster_mcp.transport.base import Transport
from rodecaster_mcp.transport.errors import (
    DeviceBusyError,
    DeviceNotFoundError,
    TransportError,
)

log = logging.getLogger(__name__)

TransportFactory = Callable[[], Transport]

STATE_URI = "rodecaster://state"
PROTOCOL_URI = "rodecaster://protocol"
CHANNEL_URI_PREFIX = "rodecaster://channels/"
BEST_PRACTICES_URI_PREFIX = "rodecaster://best-practices/"


class DeviceUnavailableError(RuntimeError):
    """The console could not be reached; the message says why and what to do."""


def default_transport_factory() -> Transport:
    """The real USB HID transport. Imported lazily; tests always inject a mock."""
    from rodecaster_mcp.transport.hid_transport import HidTransport

    return HidTransport()


@dataclass
class _Snapshot:
    session: DeviceSession | None = None
    generation: int = -1
    content_generation: int = -1
    """The tree's content_generation when taken: volatile updates don't move it (L5)."""
    layout: Layout | None = None
    channels: dict[str, str] = field(default_factory=dict)
    stale: bool = False
    state: str = ""
    """Hash of the whole tree, the state resource's content (in memory only). Only set
    at connect and drop time, where it's compared across sessions (#52)."""


class DeviceManager:
    def __init__(
        self,
        *,
        dry_run: bool,
        write_tier: int = 1,
        transport_factory: TransportFactory | None = None,
        approval: ApprovalHook = refuse_unverified,
        sync_timeout_s: float = 10.0,
        simulated: bool = False,
    ) -> None:
        self.dry_run = dry_run
        self.simulated = simulated
        """A virtual console (``RCD_SIMULATOR``, #117); reported on status and writes."""
        self.write_tier = Tier(write_tier)
        self.before_write: Callable[[StateTree, str], None] | None = None
        """Called with the tree and tool name just before a real write (auto snapshot, #102)."""
        self._factory = transport_factory or default_transport_factory
        self._approval = approval
        self.grants = OneShotGrants()
        """One-shot owner approvals (``RCD_APPROVAL=elicit``), spent before ``approval``."""
        self._sync_timeout = sync_timeout_s
        self._lock = threading.RLock()
        self._transport: Transport | None = None
        self._session: DeviceSession | None = None
        self._writer: SafeWriter | None = None
        self.last_error: str | None = None
        self.reconnects = 0
        """Automatic reconnects after a session died, however it was noticed (#34, #53)."""
        self.last_reconnect_reason: str | None = None
        """Why the most recent automatic reconnect happened (kept after it succeeds)."""
        self._snap = _Snapshot()
        self._apps_checked_until = 0.0
        self._failed: DeviceSession | None = None
        """The session most recently dropped by a failure (not by release); #53."""
        self._failed_reason: str | None = None
        """Why it failed, until the next connect counts the reconnect (#53)."""
        self._pending: list[str] = []
        """URIs to publish on the next poll: release, drops and reconnect diffs (#52)."""

    # --- rule 7: the RØDECaster App ---------------------------------------------

    def _guard_apps(self, *, fresh: bool) -> None:
        """Raise (and release the console) if the RØDECaster App is running (#32).

        ``fresh``: always check (opens, writes, resyncs). Otherwise a recent
        "not running" answer is reused for :data:`~.app_guard.CHECK_INTERVAL_S`.
        """
        if self.simulated:
            # Rule 7 protects a real console the app can't share; a simulated one
            # has nothing to share (#117).
            return
        now = time.monotonic()
        if not fresh and now < self._apps_checked_until:
            return
        running = app_guard.running_conflicting_apps()
        if not running:
            self._apps_checked_until = now + app_guard.CHECK_INTERVAL_S
            return
        self._apps_checked_until = 0.0
        with self._lock:
            if self._session is not None:
                log.warning("releasing the console: %s is running (rule 7)", ", ".join(running))
                self._drop()
            self.last_error = f"{', '.join(running)} is running"
        raise DeviceUnavailableError(app_guard.APP_RUNNING_MESSAGE)

    # --- lifecycle -------------------------------------------------------------

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._session is not None and self._session.tree is not None

    def _ensure(self) -> tuple[DeviceSession, SafeWriter]:
        """The open session and its writer, connecting on first use (one lock hold)."""
        with self._lock:
            if self._session is not None and self._writer is not None:
                return self._session, self._writer
            self._guard_apps(fresh=True)
            if self._transport is None:
                self._transport = self._factory()
            if self._failed_reason is not None:
                # Counted where the reconnect starts, so it shows however the failure
                # was noticed: by this call, another call, or the poller (#53).
                self.reconnects += 1
                self.last_reconnect_reason = self._failed_reason
                self._failed_reason = None
            session = DeviceSession(
                self._transport, dry_run=self.dry_run, sync_timeout_s=self._sync_timeout
            )
            try:
                session.open()
            except BaseException as exc:
                # Never leave a half-open, exclusive handle behind (review M3.2).
                try:
                    session.close()
                except Exception:  # pragma: no cover - best effort cleanup
                    log.exception("closing a session that failed to open")
                if isinstance(exc, TransportError | OSError | ImportError):
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    raise DeviceUnavailableError(_unavailable(exc)) from exc
                raise
            writer = SafeWriter(
                session,
                gate=WriteGate(max_tier=self.write_tier),
                dry_run=self.dry_run,
                approval=grants_then(self.grants, self._approval),
            )
            tree = session.require_tree()
            # Diff against what subscribers last saw, so changes made while the
            # console was released or the session was dead are published (#52).
            self._snap = self._diff_into_pending(session, tree)
            self._session, self._writer = session, writer
            self.last_error = None
            log.info(
                "connected to the %s; dry_run=%s",
                "simulated console" if self.simulated else "console",
                self.dry_run,
            )
            return session, writer

    def read[T](self, fn: Callable[[StateTree], T]) -> T:
        """Pump, then run ``fn`` on a consistent tree under the session lock (M1).

        **Reconnects once** (issue #34). If the session dies under a read, for
        example hidapi read errors stopped the reader, the dead session is
        dropped and the read is retried on a fresh one. A read changes no
        console state, so retrying is safe. Not retried: a session dropped by
        :meth:`release` (the user handed the console back) and a failure on
        the fresh session. A session the poller already dropped after a failure
        counts as dead too (#53). Writes retry only the pre-send pump (see
        :meth:`write_txn`), because a failure mid-write leaves it unknown
        whether the frame went out.
        """
        for attempt in range(2):
            self._guard_apps(fresh=False)
            session, _writer = self._ensure()
            try:
                with session.lock:
                    session.pump()
                    return fn(session.require_tree())
            except (TransportError, SessionNotReadyError) as exc:
                if attempt == 0 and self._fail(exc, session):
                    log.warning("reconnecting once after a failed read: %s", exc)
                    continue
                raise DeviceUnavailableError(_unavailable(exc)) from exc
        raise AssertionError("unreachable")  # pragma: no cover

    def peek[T](self, fn: Callable[[StateTree], T]) -> T | None:
        """Run ``fn`` on the current tree if a session is open, else return None.

        Never connects and never pumps (the poller does that), so the live panel
        can watch without opening the console or adding device traffic (#117).
        """
        with self._lock:
            session = self._session
        if session is None or session.closed:
            return None
        with session.lock:
            tree = session.tree
            if session.closed or tree is None:
                return None
            return fn(tree)

    def tree(self) -> StateTree:
        """The current tree, after applying pending notifications.

        Only for callers that do not iterate it concurrently with the poller
        (tests, single-threaded use). Handlers use :meth:`read`.
        """
        return self.read(lambda tree: tree)

    @contextmanager
    def write_txn(self) -> Iterator[tuple[StateTree, SafeWriter]]:
        """Resolve-and-write in one critical section (review M2).

        Yields the pumped tree and the SafeWriter of *that* session while the
        session lock is held, so a resync or poll cannot shift paths between
        the lookup and the write.

        A dead session found by the pre-write pump is retried once on a fresh
        session, because nothing has been sent at that point (#53). Once the
        body runs, a failure is never retried: whether the frame went out is
        then unknown, or known to be sent (#47).
        """
        self._guard_apps(fresh=True)
        for attempt in range(2):
            session, writer = self._ensure()
            session.lock.acquire()
            try:
                session.pump()
                tree = session.require_tree()
            except (TransportError, SessionNotReadyError) as exc:
                # Nothing has been sent yet, so one retry on a fresh session is
                # safe (#53). Release the session lock before _fail takes the
                # manager lock (lock order: manager, then session).
                session.lock.release()
                if attempt == 0 and self._fail(exc, session):
                    log.warning("reconnecting once before a write: %s", exc)
                    continue
                raise DeviceUnavailableError(_unavailable(exc)) from exc
            except BaseException:
                session.lock.release()
                raise
            break
        try:
            try:
                yield tree, writer
            finally:
                session.lock.release()
        except SentUnverifiedError as exc:
            # The frame went out; drop the dead session but keep the "sent" error (#47).
            self._fail(exc.cause, session)
            raise
        except (TransportError, SessionNotReadyError) as exc:
            self._fail(exc, session)
            raise DeviceUnavailableError(_unavailable(exc)) from exc

    def resync(self) -> StateTree:
        """Request a fresh full sync (session-open only). Clears a stale tree.

        Reconnects once on a dead session, like :meth:`read`: a resync only
        sends session-open, which changes no console state (issue #34).
        """
        for attempt in range(2):
            self._guard_apps(fresh=True)
            session, _writer = self._ensure()
            try:
                return session.resync()
            except TransportError as exc:
                dropped = self._fail(exc, session)
                # A sync timeout usually means something else holds the console
                # (the RØDECaster App): reconnecting would send session-open again
                # and take it back. Stop instead (#50).
                if attempt == 0 and dropped and not isinstance(exc, SyncTimeoutError):
                    log.warning("reconnecting once after a failed resync: %s", exc)
                    continue
                raise DeviceUnavailableError(_unavailable(exc)) from exc
        raise AssertionError("unreachable")  # pragma: no cover

    def release(self) -> bool:
        """Close the session and release the console. True if one was open."""
        with self._lock:
            was_open = self._session is not None
            self._drop()
            return was_open

    def close(self) -> None:
        self.release()

    def _drop(self) -> None:
        if self._session is not None:
            self._publish([STATE_URI])  # connected / released changed (#52)
            # Keep the fingerprints, with the final tree's content, taken before
            # close() (which marks the tree stale): the next connect diffs
            # against them (#52). Lock order: manager, then session.
            with self._session.lock:
                last = self._session.tree
                if last is not None and self._snap.session is self._session:
                    self._snap = _snapshot(None, last, with_state=True)
                else:
                    self._snap = dataclasses.replace(self._snap, session=None)
            try:
                self._session.close()
            except Exception:  # pragma: no cover - best effort cleanup
                log.exception("error closing the device session")
        self._session = None
        self._writer = None
        self._failed = None
        self._failed_reason = None

    def _fail(self, exc: BaseException, session: DeviceSession) -> bool:
        """Drop ``session`` after a failure, but only if it is still the current one (L1).

        True if the session died of a failure: this call dropped it, or another
        caller (usually the poller) already did (#53). The caller may then
        reconnect once. False if :meth:`release` dropped it, or the app guard
        handed the console back, in which case nothing should reconnect.
        """
        with self._lock:
            if self._session is not session:
                return session is self._failed
            reason = f"{type(exc).__name__}: {exc}"
            self.last_error = reason
            log.warning("device session failed; it will reconnect on the next call: %s", exc)
            self._drop()
            self._failed, self._failed_reason = session, reason
            return True

    # --- change polling (resource subscriptions) ------------------------------

    def poll_changes(self) -> list[str]:
        """Apply pending notifications; return the resource URIs whose content changed.

        Never connects: subscriptions start reporting once something has opened
        the device. Safe to call from a worker thread. The manager lock is not
        held while pumping, so a long write never blocks other callers here.
        Also returns what changed outside the poller since the last call: a
        release or drop, and differences found on a reconnect (#52).
        """
        uris = self._poll_session()
        with self._lock:
            pending, self._pending = self._pending, []
        return list(dict.fromkeys([*pending, *uris]))

    def _publish(self, uris: list[str]) -> None:
        with self._lock:
            self._pending.extend(u for u in uris if u not in self._pending)

    def _poll_session(self) -> list[str]:
        with self._lock:
            session = self._session
        if session is None or session.closed:
            return []
        try:
            # Hand the console back if the app was opened while we hold it (#32).
            self._guard_apps(fresh=False)
        except DeviceUnavailableError:
            return [STATE_URI]
        try:
            with session.lock:
                if session.closed:  # released while we waited: never pump a dropped session
                    return []
                session.pump()
                tree = session.tree
                if tree is None:
                    return []
                return self._changed_uris(session, tree)
        except TransportError as exc:
            if session.closed:
                return []
            self._fail(exc, session)
            return [STATE_URI]

    def _changed_uris(self, session: DeviceSession, tree: StateTree) -> list[str]:
        snap = self._snap
        if snap.session is not session or tree.generation == snap.generation:
            return []
        if tree.content_generation == snap.content_generation:
            # Only volatile properties moved (meters, padProgress at ~20 Hz while a pad
            # plays): nothing a subscriber should re-read for (review L5).
            snap.generation = tree.generation
            return []
        new = _snapshot(session, tree)
        self._snap = new
        uris = _diff(snap, new)
        return uris if uris[:1] == [STATE_URI] else [STATE_URI, *uris]  # generation moved

    def _diff_into_pending(self, session: DeviceSession, tree: StateTree) -> _Snapshot:
        """Snapshot a freshly connected tree; queue what differs from the last one."""
        new = _snapshot(session, tree, with_state=True)
        if self._snap.layout is not None:  # never connected before: nothing to compare
            self._publish(_diff(self._snap, new))
        return new


def _diff(old: _Snapshot, new: _Snapshot) -> list[str]:
    """The resource URIs whose content differs between two snapshots."""
    uris: list[str] = []
    if new.layout != old.layout or new.stale != old.stale:  # _protocol shows `stale`
        uris.append(PROTOCOL_URI)
    for cid in dict.fromkeys([*old.channels, *new.channels]):
        if old.channels.get(cid) != new.channels.get(cid):
            uris.append(CHANNEL_URI_PREFIX + cid)
    if uris or (old.state and new.state and new.state != old.state):
        uris.insert(0, STATE_URI)
    return uris


def _snapshot(
    session: DeviceSession | None, tree: StateTree, *, with_state: bool = False
) -> _Snapshot:
    layout, channels = _fingerprint(tree)
    if not with_state:
        return _Snapshot(
            session, tree.generation, tree.content_generation, layout, channels, tree.stale
        )
    # Unredacted is fine: only the hash is kept, in memory, and never published.
    # Redacting costs ~100 ms per tree (is_secret on every property).
    exported = tree.to_json(redact=False)
    exported.pop("generation")  # differs per session; only content counts
    doc = json.dumps(exported, sort_keys=True, default=str)
    state = hashlib.sha256(doc.encode()).hexdigest()
    return _Snapshot(
        session, tree.generation, tree.content_generation, layout, channels, tree.stale, state
    )


def _fingerprint(tree: StateTree) -> tuple[Layout, dict[str, str]]:
    layout = discover_layout(tree)
    return layout, {c.id: _channel_fingerprint(tree, c.path) for c in chans.channels(tree)}


def _channel_fingerprint(tree: StateTree, path: tuple[int, ...]) -> str:
    node = tree.node_at(path)
    if node is None:
        return ""
    props = {
        k: jv.to_python(v) for k, v in node.properties.items() if not is_volatile(node.type, k)
    }
    return json.dumps([tree.stale, props], sort_keys=True, default=str)


def _unavailable(exc: BaseException) -> str:
    """A message that matches the actual cause (review L8)."""
    head = "The RØDECaster console is not available"
    if isinstance(exc, ImportError):
        return f"{head}: the hidapi Python binding could not be loaded ({exc}). Run `uv sync`."
    if isinstance(exc, DeviceBusyError):
        return (
            f"{head}: {exc} If another Claude session is using this server, call "
            "release_device there."
        )
    if isinstance(exc, DeviceNotFoundError):
        return f"{head}: {exc}"
    if isinstance(exc, SyncTimeoutError):
        return f"{head}: {exc}"
    return f"{head}: {exc} Call the tool again to reconnect."
