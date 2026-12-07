"""The transport interface every device connection implements.

A transport moves raw HID reports (report ID first) and nothing else. It does
not parse inbound data. :meth:`Transport.write` is concrete and, on every
report, runs

1. the report guard (``check_outbound_report``: report 1 never, report 3
   always 256 bytes), then
2. the message guard (:mod:`.outbound`): report-3s are held until the whole
   message is present and sent only if it is session-open or one canonical,
   non-denylisted propertyChanged frame.

So no transport can put any report-1 frame, or a structural change frame, on
the wire.

Integrity signals for the session (review H-1/H-2):

* :attr:`Transport.dropped_reports`: input reports this transport discarded;
* :attr:`Transport.failure`: set when the transport died (e.g. its reader
  thread, or a multi-report send that failed partway; review N-5).

Reports are timestamped on arrival (:meth:`Transport.read_stamped`) so the
reassembler's partial-message timeout measures the device, not how late the
session pumped (review N-4).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from types import TracebackType

from rodecaster_mcp.protocol.hid_framing import check_outbound_report
from rodecaster_mcp.transport.errors import TransportClosedError
from rodecaster_mcp.transport.outbound import OutboundStager


class Transport(ABC):
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        """The one clock used to stamp arrivals; the session shares it (review P2-2)."""
        self._outbound = OutboundStager()
        self._send_failure: BaseException | None = None
        self.dropped_reports = 0
        self.open_epoch = 0
        """Incremented by every successful open of a closed transport. A session
        records it and refuses I/O once it moves (PR #5 re-review R-H1)."""

    @property
    def failure(self) -> BaseException | None:
        """Why the transport failed, if it has. A failed transport is never open."""
        return self._send_failure

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @abstractmethod
    def open(self) -> None:
        """Open the device. Implementations must be draining input before returning."""

    @abstractmethod
    def close(self) -> None:
        """Close the device. Idempotent."""

    @abstractmethod
    def _write_report(self, report: bytes) -> None:
        """Send one already-checked report."""

    @abstractmethod
    def read_stamped(self, timeout: float) -> tuple[bytes, float] | None:
        """Next raw input report and its arrival time (``time.monotonic``-style
        clock shared with the session), or None after ``timeout`` seconds."""

    def read(self, timeout: float) -> bytes | None:
        """Next raw input report, or None if none arrives within ``timeout`` seconds."""
        got = self.read_stamped(timeout)
        return None if got is None else got[0]

    def allow_recovery_once(self, body: bytes) -> None:
        """Arm the message guard to pass this one recovery write body (only
        ``DeviceSession.send_approved`` calls this, for a recovery clearance)."""
        self._outbound.allow_recovery_once(body)

    def clear_recovery_pass(self) -> None:
        """Drop an armed recovery pass (the session calls this after every recovery send)."""
        self._outbound.clear_recovery_pass()

    def write(self, report: bytes) -> None:
        """Check ``report`` (report and message guards), then send it."""
        if not self.is_open:
            raise TransportClosedError("transport is not open")
        check_outbound_report(report)
        try:
            ready = self._outbound.stage(report)
        except Exception:
            self._outbound.reset()
            raise
        for i, r in enumerate(ready):
            try:
                self._write_report(r)
            except BaseException as exc:
                if i > 0:
                    # Part of a multi-report message is on the device; the next
                    # host report would be glued onto it (review N-5). Fail hard.
                    self._send_failure = exc
                raise

    def __enter__(self) -> Transport:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
