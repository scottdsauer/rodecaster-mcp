"""In-memory transport and a simulated device, for tests and offline use.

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
from collections.abc import Callable, Iterable

from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol.constants import REPORT_PROPERTY_OUT, SESSION_OPEN_BODY
from rodecaster_duo_mcp.protocol.errors import DecodeError
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.transport.base import Transport
from rodecaster_duo_mcp.transport.errors import TransportClosedError

SideEffect = Callable[[ch.PropertyChanged, Node], None]


class SimulatedDevice:
    """A fake console that holds a tree and answers like the firmware is reported to."""

    def __init__(self, root: Node, *, side_effect: SideEffect | None = None) -> None:
        self.root = root
        self.side_effect = side_effect
        self.ignore_writes = False
        self.received: list[ch.ChangeFrame] = []
        self.session_opens = 0
        self._reassembler = hf.Reassembler(accept_ids=frozenset({REPORT_PROPERTY_OUT}))

    @classmethod
    def from_full_sync_body(cls, body: bytes) -> SimulatedDevice:
        frame = ch.decode_change(body)
        if not isinstance(frame, ch.FullSync):
            raise DecodeError("not a full sync")
        return cls(frame.root)

    def handle_report(self, report: bytes) -> list[bytes]:
        replies: list[bytes] = []
        for item in self._reassembler.push(report):
            if isinstance(item, hf.Message):
                replies += self.handle_message(item.body)
        return replies

    def handle_message(self, body: bytes) -> list[bytes]:
        if body == SESSION_OPEN_BODY:
            self.session_opens += 1
            return hf.fragment_as_device(ch.encode_change(ch.FullSync(self.root)))
        try:
            frame = ch.decode_change(body)
        except DecodeError:
            return []
        self.received.append(frame)
        if isinstance(frame, ch.PropertyChanged) and not self.ignore_writes:
            node = self._node(frame.path)
            if node is not None:
                node.properties[frame.name] = frame.value
                if self.side_effect is not None:
                    self.side_effect(frame, self.root)
        return []

    def _node(self, path: tuple[int, ...]) -> Node | None:
        node = self.root
        for idx in path:
            if not 0 <= idx < len(node.children):
                return None
            node = node.children[idx]
        return node


class MockTransport(Transport):
    def __init__(
        self,
        device: SimulatedDevice | None = None,
        *,
        inbound: Iterable[bytes] = (),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(clock=clock)
        self.device = device
        self.writes: list[bytes] = []
        self._inbound: deque[tuple[bytes, float]] = deque((r, clock()) for r in inbound)
        self._open = False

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
