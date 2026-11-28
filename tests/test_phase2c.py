"""Phase 2c: PR #2 review P2-1 (orphan-close race) and P2-2 (one shared clock).

Fake hid module and mock transport only; no hardware.
"""

from __future__ import annotations

import threading
from types import TracebackType

import pytest

from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.session import DeviceSession
from rodecaster_duo_mcp.transport import HidTransport, MockTransport, SimulatedDevice
from tests.test_hid_reader import FakeDevice, FakeHid, wait_for
from tests.test_phase2b import Clock, HangingDevice

# --- P2-1: the orphan decision must not depend on thread.is_alive() -------------------


class BlockingDevice(FakeDevice):
    """read() blocks until the test releases it (no sleeps)."""

    def __init__(self) -> None:
        super().__init__()
        self.block = False
        self.blocked = threading.Event()
        self.release = threading.Event()

    def read(self, size: int, timeout_ms: int) -> list[int]:
        if self.block:
            self.block = False
            self.blocked.set()
            self.release.wait()
        return super().read(size, timeout_ms)


class LingeringLock:
    """After the reader thread's release, signal it and then park the thread until
    the test lets it go: the thread is alive after its last release, for as long as
    the test needs (the P2-1 window), with no timing margin involved (PR #5 review:
    the old 0.1 s / 0.15 s sleep version flaked on loaded macOS runners)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reader_released = threading.Event()
        self.linger = threading.Event()

    def __enter__(self) -> LingeringLock:
        self._lock.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._lock.release()
        if threading.current_thread().name == "rcd-hid-reader":
            self.reader_released.set()
            self.linger.wait()


def test_reader_finishing_just_before_close_check_still_closes_handle() -> None:
    dev = BlockingDevice()
    t = HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5, close_timeout_s=0.05)
    lock = LingeringLock()
    t._write_lock = lock  # type: ignore[assignment]
    t.open()
    dev.block = True
    assert dev.blocked.wait(5)
    t._stop.set()  # the reader will leave its loop once the read returns
    dev.release.set()
    assert lock.reader_released.wait(5)  # its finally ran: _reader_done is True...
    assert t.reader_alive  # ...but the thread is still alive
    t.close()  # join times out (thread parked); the decision is by the flag
    assert dev.closed and t._orphan is None
    lock.linger.set()
    assert wait_for(lambda: not t.reader_alive, timeout=5)
    dev.closed = False
    t.open()  # reopening works
    try:
        assert t.is_open
    finally:
        t.close()


def test_genuinely_hung_reader_still_orphans_then_closes() -> None:
    dev = HangingDevice()
    t = HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5, close_timeout_s=0.05)
    t.open()
    dev.hang_s = 0.3
    assert dev.hanging.wait(1)
    t.close()
    assert not dev.closed and t.failure is not None
    assert wait_for(lambda: dev.closed, timeout=2)
    assert t._orphan is None
    dev.closed = False
    t.open()
    try:
        assert t.is_open
    finally:
        t.close()


# --- P2-2: one clock for session and transport ---------------------------------------------


def _root() -> Node:
    return Node("R", {}, [Node("CHANNEL", {"hpfOn": jv.VBool(False)})])


def test_session_uses_the_transport_clock_by_default() -> None:
    clock = Clock()
    t = MockTransport(SimulatedDevice(_root()), clock=clock)
    s = DeviceSession(t, sync_timeout_s=1)
    assert s.clock is clock
    s.open()
    m = hf.fragment_as_device(
        ch.encode_change(ch.PropertyChanged((0,), "x", jv.VString("z" * 400)))
    )
    t.queue_report(m[0])
    s.pump()
    clock.now += 100.0  # the continuation never comes
    s.pump()
    assert s.require_tree().stale  # the drained-queue timeout fired on the shared clock


def test_session_refuses_a_different_clock() -> None:
    t = MockTransport(clock=Clock())
    with pytest.raises(ValueError, match="clock"):
        DeviceSession(t, clock=Clock())


def test_session_accepts_the_same_clock_explicitly() -> None:
    clock = Clock()
    assert DeviceSession(MockTransport(clock=clock), clock=clock).clock is clock


def test_hid_transport_stamps_with_its_clock() -> None:
    from tests.test_hid_reader import FakeDevice

    clock = Clock()
    clock.now = 42.0
    dev = FakeDevice([bytes([4, 1]) + bytes(254)])
    t = HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5, clock=clock)
    assert t.clock is clock
    t.open()
    try:
        got = t.read_stamped(1.0)
        assert got is not None and got[1] == 42.0
    finally:
        t.close()
