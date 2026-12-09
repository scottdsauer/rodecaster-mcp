"""In-memory transport, for tests and the simulator (:mod:`rodecaster_mcp.simulator`).

:class:`MockTransport` records every (guard-checked) write and serves queued
input reports. With a :class:`SimulatedDevice` attached it also behaves like a
console: session-open triggers a full sync of the simulated tree, and property
writes change the tree **without echoing** (the real device does not echo
writes to the writing handle).
Like the real device, a write to a missing property creates it.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable, MutableSequence

from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.simulator.device import SideEffect, SimulatedDevice
from rodecaster_mcp.transport.base import Transport
from rodecaster_mcp.transport.errors import TransportClosedError

__all__ = ["MockTransport", "SideEffect", "SimulatedDevice"]


class MockTransport(Transport):
    def __init__(
        self,
        device: SimulatedDevice | None = None,
        *,
        inbound: Iterable[bytes] = (),
        clock: Callable[[], float] = time.monotonic,
        keep: int | None = None,
    ) -> None:
        super().__init__(clock=clock)
        self.device = device
        self.writes: MutableSequence[bytes] = [] if keep is None else deque(maxlen=keep)
        """Every outbound report. ``keep`` bounds it for a long-running simulator."""
        self._inbound: deque[tuple[bytes, float]] = deque((r, clock()) for r in inbound)
        self._open = False
        if device is not None:  # last: the panel thread may look at it right away
            device.attach(self)

    @property
    def is_open(self) -> bool:
        return self._open and self.failure is None

    def open(self) -> None:
        if not self._open:
            self.open_epoch += 1
        self._open = True

    def close(self) -> None:
        self._open = False

    def queue_report(self, report: bytes) -> None:
        """Queue one input report; it 'arrives' now (stamped with the clock)."""
        self._inbound.append((report, self.clock()))

    def queue_message(self, body: bytes) -> None:
        for report in hf.fragment_as_device(body):
            self.queue_report(report)

    def _write_report(self, report: bytes) -> None:
        self.writes.append(report)
        if self.device is not None:
            for reply in self.device.handle_report(report):
                self.queue_report(reply)

    def read_stamped(self, timeout: float) -> tuple[bytes, float] | None:
        if not self._open:
            raise TransportClosedError("transport is not open")
        return self._inbound.popleft() if self._inbound else None
