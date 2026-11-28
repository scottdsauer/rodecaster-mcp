"""Phase 2b: re-review follow-ups N-1..N-5 and the H-1 partial-inbound guard.

See docs/research/REVIEW-PR1.md, "Re-review". Mock transport and fake hid only.
"""

from __future__ import annotations

import dataclasses
import threading
import time

import pytest

from rodecaster_duo_mcp.model.capabilities import DeviceModel
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.errors import UnsafeFrameError
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.safety import (
    ALLOWLIST,
    AllowEntry,
    SafeWriter,
    Tier,
    WriteGate,
    WriteRefusedError,
    WriteRequest,
)
from rodecaster_duo_mcp.session import DeviceSession
from rodecaster_duo_mcp.transport import (
    HidTransport,
    MockTransport,
    SimulatedDevice,
    TransportError,
)
from tests.test_hid_reader import FakeDevice, FakeHid, wait_for


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _root() -> Node:
    strip = {"channelInputSource": jv.VInt(0), "hpfOn": jv.VBool(False)}
    return Node(
        "R",
        {},
        [Node("X", {}), Node("CHANNEL", dict(strip)), Node("CHANNEL", dict(strip))],
    )


def _session(clock: Clock | None = None) -> tuple[DeviceSession, MockTransport]:
    clock = clock or Clock()
    t = MockTransport(SimulatedDevice(_root()), clock=clock)
    s = DeviceSession(t, sync_timeout_s=1, clock=clock)
    s.open()
    return s, t


# --- N-1: a custom allowlist can only narrow the built-in one ------------------------


def test_gate_rejects_entries_not_in_the_builtin_allowlist() -> None:
    with pytest.raises(ValueError, match="allowlist"):
        WriteGate(allowlist=(AllowEntry("CHANNEL", "channelPanR", Tier.T1, "double"),))


def test_gate_rejects_modified_copies_of_builtin_entries() -> None:
    forged = dataclasses.replace(ALLOWLIST[1], verified_on=frozenset({(DeviceModel.DUO, "1.7.4")}))
    with pytest.raises(ValueError, match="allowlist"):
        WriteGate(allowlist=(forged,))


def test_gate_accepts_subsets() -> None:
    WriteGate(allowlist=ALLOWLIST[:2])
    WriteGate(allowlist=(dataclasses.replace(ALLOWLIST[1]),))  # equal copy is fine
    WriteGate(allowlist=())


# --- N-2: outbound guard and private transport ---------------------------------------------


def _raw_send(t: MockTransport, path: tuple[int, ...], name: str, value: jv.Var) -> None:
    for rep in hf.fragment(ch.encode_change(ch.PropertyChanged(path, name, value))):
        t.write(rep)


@pytest.mark.parametrize(
    "name",
    [
        "outputMultiMode",  # OUTPUT-scoped deny rule (USB re-enumeration)
        "inputPower",  # INPUTSOURCE-scoped deny rule (48 V)
        "recordingProcessingBypass",
        "inventedProp",  # not on the allowlist at all
        "channelPanR",  # real property, not allowlisted
    ],
)
def test_outbound_guard_refuses_scoped_denies_and_unlisted_names(name: str) -> None:
    t = MockTransport()
    t.open()
    with pytest.raises(UnsafeFrameError):
        _raw_send(t, (13,), name, jv.VInt(1))
    assert t.writes == []


def test_outbound_guard_still_allows_allowlisted_names_and_session_open() -> None:
    t = MockTransport()
    t.open()
    t.write(hf.session_open_report())
    _raw_send(t, (28,), "hpfOn", jv.VBool(True))
    assert len(t.writes) == 2


def test_session_transport_is_private() -> None:
    s, _ = _session()
    assert not hasattr(s, "transport")


# --- H-1 follow-up: no gating while a partial inbound message is held -----------------------


def test_gate_refuses_while_partial_inbound() -> None:
    s, _ = _session()
    with pytest.raises(WriteRefusedError) as info:
        WriteGate().check(
            s.require_tree(), WriteRequest((1,), "hpfOn", jv.VBool(True)), partial_inbound=True
        )
    assert info.value.code == "partial_inbound"


def test_lost_continuation_then_plausible_length_is_refused() -> None:
    """The reviewer's h1c.py: a continuation is lost, and the next message is a
    multi-report frame whose second report starts with a plausible length."""
    s, t = _session()
    m1 = hf.fragment_as_device(
        ch.encode_change(ch.PropertyChanged((0,), "pad", jv.VString("z" * 400)))
    )
    big = hf.fragment_as_device(
        ch.encode_change(ch.ChildAdded((), 0, Node("NEW", {"p": jv.VBinary(b"\x01\x00" * 300)})))
    )
    for rep in [m1[0], *big]:  # m1[1] was lost
        t.queue_report(rep)
    with pytest.raises(WriteRefusedError) as info:
        SafeWriter(s, dry_run=True).write((2,), "hpfOn", jv.VBool(True))
    assert info.value.code in {"partial_inbound", "stale_tree"}


def test_writer_waits_for_a_healthy_partial_to_complete() -> None:
    s, t = _session()
    frame = ch.PropertyChanged((1,), "hpfOn", jv.VBool(True))
    m = hf.fragment_as_device(
        ch.encode_change(ch.PropertyChanged((0,), "x", jv.VString("z" * 400)))
    )
    t.queue_report(m[0])
    s.pump()
    assert s.partial_inbound
    t.queue_report(m[1])  # the continuation is there; the writer pumps it first
    result = SafeWriter(s, dry_run=True).write(frame.path, frame.name, frame.value)
    assert result.dry_run and not s.partial_inbound


# --- N-4: partial timeout measured at arrival, not consumption -------------------------------


def test_late_pump_of_promptly_arrived_continuation_is_not_stale() -> None:
    clock = Clock()
    s, t = _session(clock)
    m = hf.fragment_as_device(
        ch.encode_change(ch.PropertyChanged((0,), "x", jv.VString("z" * 400)))
    )
    t.queue_report(m[0])
    s.pump()
    t.queue_report(m[1])  # arrives promptly (stamped now)...
    clock.now += 1.0  # ...but the session pumps late
    s.pump()
    assert not s.require_tree().stale


def test_continuation_that_really_arrives_late_is_stale() -> None:
    clock = Clock()
    s, t = _session(clock)
    m = hf.fragment_as_device(
        ch.encode_change(ch.PropertyChanged((0,), "x", jv.VString("z" * 400)))
    )
    t.queue_report(m[0])
    s.pump()
    clock.now += 1.0
    t.queue_report(m[1])
    s.pump()
    assert s.require_tree().stale


def test_hid_transport_stamps_arrival_in_the_reader() -> None:
    dev = FakeDevice([bytes([4, 1]) + bytes(254)])
    t = HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5)
    before = time.monotonic()
    t.open()
    try:
        assert wait_for(lambda: not dev.reports)
        time.sleep(0.05)
        got = t.read_stamped(0.5)
        assert got is not None
        report, at = got
        assert report == bytes([4, 1]) + bytes(254)
        assert before <= at <= time.monotonic() - 0.04  # stamped on arrival, not on read
    finally:
        t.close()


# --- N-3: a hung reader on close leaves no orphaned handle ----------------------------------


class HangingDevice(FakeDevice):
    def __init__(self) -> None:
        super().__init__()
        self.hang_s = 0.0
        self.hanging = threading.Event()

    def read(self, size: int, timeout_ms: int) -> list[int]:
        if self.hang_s:
            self.hanging.set()
            time.sleep(self.hang_s)  # ignores its timeout, like a wedged binding
            self.hang_s = 0.0
        return super().read(size, timeout_ms)


def test_hung_reader_on_close_marks_failed_and_closes_handle_later() -> None:
    dev = HangingDevice()
    t = HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5, close_timeout_s=0.05)
    t.open()
    dev.hang_s = 0.4
    assert dev.hanging.wait(1)
    t.close()
    assert not t.is_open
    assert t.failure is not None
    assert not dev.closed  # not closed under the blocked read...
    with pytest.raises(TransportError, match="hung"):
        t.open()  # ...and no second handle while the orphan exists
    assert wait_for(lambda: dev.closed, timeout=2)  # ...but closed once the reader exits
    assert "read" not in dev.events[dev.events.index("close") :]


# --- N-5: a multi-report send that fails partway marks the transport failed ----------------


class FlakyMock(MockTransport):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def _write_report(self, report: bytes) -> None:
        self.calls += 1
        if self.calls == 2:
            raise OSError("write failed")
        super()._write_report(report)


def test_partial_outbound_send_marks_transport_failed() -> None:
    t = FlakyMock()
    t.open()
    reports = hf.fragment(
        ch.encode_change(ch.PropertyChanged((1,), "hpfOn", jv.VString("z" * 400)))
    )
    assert len(reports) == 2
    with pytest.raises(OSError):
        for r in reports:
            t.write(r)
    assert t.failure is not None
    assert not t.is_open


def test_no_allowlisted_name_is_denied_by_the_outbound_guard() -> None:
    from rodecaster_duo_mcp.safety.denylist import deny_property_reason

    assert [e.property for e in ALLOWLIST if deny_property_reason(e.property)] == []
