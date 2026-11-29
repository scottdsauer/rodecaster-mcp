"""Review H-2 / M-7 / L-2: HidTransport reader thread, drain, death and close order.

These run HidTransport's real reader thread against a FAKE ``hid`` module.
No hardware is involved and the real binding is never imported.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import pytest

from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.transport import HidTransport, TransportClosedError, TransportError

INFO = {
    "path": b"/dev/fake",
    "vendor_id": 0x19F7,
    "product_id": 0x0093,
    "usage_page": 0xFF00,
    "usage": 1,
    "interface_number": 9,
    "product_string": "RODECaster Duo",
}


class FakeDevice:
    def __init__(self, reports: list[bytes] | None = None) -> None:
        self.reports: deque[bytes] = deque(reports or [])
        self.events: list[str] = []
        self.lock = threading.Lock()
        self.failures: deque[BaseException] = deque()
        self.closed = False
        self.reads = 0
        self.written: list[bytes] = []

    def _event(self, e: str) -> None:
        with self.lock:
            self.events.append(e)

    def open_path(self, path: bytes) -> None:
        self._event("open")

    def read(self, size: int, timeout_ms: int) -> list[int]:
        if self.closed:
            raise ValueError("read on closed device")  # what a use-after-close would do
        self.reads += 1
        self._event("read")
        if self.failures:
            raise self.failures.popleft()
        if self.reports:
            return list(self.reports.popleft())
        time.sleep(timeout_ms / 1000)
        return []

    def write(self, data: bytes) -> int:
        self._event("write")
        self.written.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self._event("close")
        self.closed = True


class FakeHid:
    def __init__(self, dev: FakeDevice) -> None:
        self.dev = dev

    def enumerate(self, vid: int = 0, pid: int = 0) -> list[dict[str, Any]]:
        return [INFO]

    def device(self) -> FakeDevice:
        return self.dev


def wait_for(cond: Callable[[], bool], timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def _transport(dev: FakeDevice, **kw: Any) -> HidTransport:
    return HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5, **kw)


def test_reader_runs_before_open_returns_and_drains_without_consumer() -> None:
    reports = [bytes([4, i]) + bytes(254) for i in range(20)]
    dev = FakeDevice(reports)
    t = _transport(dev)
    t.open()
    try:
        assert t.reader_alive
        # Nobody calls read(): the reader must still pull everything off the device.
        assert wait_for(lambda: not dev.reports)
        assert dev.events[0] == "open"
        got = [t.read(0.1) for _ in range(20)]
        assert got == reports
    finally:
        t.close()


def test_drop_oldest_is_counted() -> None:
    reports = [bytes([4, i]) + bytes(254) for i in range(20)]
    dev = FakeDevice(reports)
    t = _transport(dev, queue_limit=5)
    t.open()
    try:
        assert wait_for(lambda: not dev.reports)
        assert t.dropped_reports == 15
        assert [t.read(0.1) for _ in range(5)] == reports[15:]  # oldest went first
    finally:
        t.close()


@pytest.mark.parametrize("exc", [RuntimeError("binding bug"), TypeError("x"), MemoryError()])
def test_reader_death_closes_and_refuses_writes(exc: BaseException) -> None:
    dev = FakeDevice()
    dev.failures.append(exc)
    t = _transport(dev)
    t.open()
    assert wait_for(lambda: t.failure is not None)
    assert not t.reader_alive
    assert not t.is_open  # a dead reader never coexists with a writable handle
    assert dev.closed  # the handle was released, so the device is not left undrained
    with pytest.raises(TransportClosedError):
        t.write(hf.session_open_report())
    with pytest.raises(TransportError, match="reader"):
        t.read(0)
    assert dev.written == []
    t.close()  # still safe


def test_transient_os_errors_are_retried() -> None:
    dev = FakeDevice([bytes([4, 1]) + bytes(254)])
    dev.failures.extend([OSError("blip"), OSError("blip")])
    t = _transport(dev, retry_backoff_s=0.001)
    t.open()
    try:
        assert t.read(1.0) == bytes([4, 1]) + bytes(254)
        assert t.failure is None and t.is_open
    finally:
        t.close()


def test_persistent_os_errors_are_fatal() -> None:
    dev = FakeDevice()
    dev.failures.extend([OSError("gone")] * 10)
    t = _transport(dev, retry_backoff_s=0.001)
    t.open()
    assert wait_for(lambda: t.failure is not None)
    assert not t.is_open
    assert dev.closed


def test_close_stops_reader_before_closing_handle() -> None:
    dev = FakeDevice()
    t = _transport(dev)
    t.open()
    assert wait_for(lambda: dev.reads > 3)
    t.close()
    assert not t.reader_alive
    assert dev.events[-1] == "close"
    assert "read" not in dev.events[dev.events.index("close") :]
    assert not t.is_open


def test_close_waits_for_an_in_flight_write() -> None:
    dev = FakeDevice()
    t = _transport(dev)
    t.open()
    entered, release = threading.Event(), threading.Event()
    real_write = dev.write

    def slow_write(data: bytes) -> int:
        entered.set()
        release.wait(2)
        return real_write(data)

    dev.write = slow_write  # type: ignore[method-assign]
    writer = threading.Thread(target=t.write, args=(hf.session_open_report(),))
    writer.start()
    assert entered.wait(2)
    closer = threading.Thread(target=t.close)
    closer.start()
    time.sleep(0.05)
    assert "close" not in dev.events  # close is blocked on the write lock
    release.set()
    writer.join(2)
    closer.join(2)
    assert dev.events.index("write") < dev.events.index("close")


def test_write_is_guard_checked_again_inside_hid_transport() -> None:
    dev = FakeDevice()
    t = _transport(dev)
    t.open()
    try:
        with pytest.raises(Exception, match="report 1"):
            t._write_report(bytes([0x01, 0x55]) + bytes(62))
        assert dev.written == []
    finally:
        t.close()


def test_reopen_after_failure() -> None:
    dev = FakeDevice()
    dev.failures.append(RuntimeError("boom"))
    t = _transport(dev)
    t.open()
    assert wait_for(lambda: t.failure is not None)
    dev.closed = False
    t.open()
    try:
        assert t.is_open and t.failure is None
    finally:
        t.close()


# --- #56: the reader thread fails to start -----------------------------------------------


def _failing_start(monkeypatch: pytest.MonkeyPatch, times: int = 1) -> None:
    real_start = threading.Thread.start
    left = [times]

    def start(self: threading.Thread) -> None:
        if self.name == "rcd-hid-reader" and left[0] > 0:
            left[0] -= 1
            raise RuntimeError("can't start new thread")
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start)


def test_reader_start_failure_closes_the_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rule 3: never leave the handle open with nothing draining it."""
    dev = FakeDevice()
    t = _transport(dev)
    _failing_start(monkeypatch)
    with pytest.raises(TransportError, match="reader"):
        t.open()
    assert dev.closed and dev.events[-1] == "close"
    assert not t.is_open and t._dev is None and t._orphan is None
    t.close()  # idempotent, and never joins an unstarted thread


def test_open_after_a_reader_start_failure_works(monkeypatch: pytest.MonkeyPatch) -> None:
    dev = FakeDevice()
    t = _transport(dev)
    _failing_start(monkeypatch)
    with pytest.raises(TransportError):
        t.open()
    dev.closed = False
    t.open()
    assert t.is_open and t.reader_alive
    t.close()


def test_close_never_joins_an_unstarted_reader() -> None:
    """If state ever holds an unstarted thread, close() still closes the handle."""
    dev = FakeDevice()
    t = _transport(dev)
    t._dev = dev
    t._reader_done = False
    t._thread = threading.Thread(target=lambda: None, name="rcd-hid-reader")
    t.close()
    assert dev.closed and t._orphan is None


def test_open_rechecks_for_an_orphan_after_recovery_close() -> None:
    """open()'s recovery close() can orphan a handle; open() must then refuse,
    not open a second handle next to it."""
    dev = FakeDevice()
    t = _transport(dev)
    t._dev = dev  # a half-open state whose recovery close orphans the handle
    t._thread = None

    def orphaning_close() -> None:
        t._orphan, t._dev = dev, None

    t.close = orphaning_close  # type: ignore[method-assign]
    with pytest.raises(TransportError, match="still held"):
        t.open()
    assert dev.events.count("open") == 0
