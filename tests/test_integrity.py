"""Review H-1 / L-1 / L-3 / L-9 / L-10: inbound integrity marks the tree stale.

Any lost, desynced, timed-out or undecodable inbound data means the cached
layout may no longer match the device, so the tree must go stale (and the gate
then refuses writes) until a fresh full sync.
"""

from __future__ import annotations

import pytest

from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import DecodeError
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import SafeWriter, WriteRefusedError
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.transport import MockTransport, SimulatedDevice


def _root() -> Node:
    strips = [
        Node("CHANNEL", {"channelInputSource": jv.VInt(0), "hpfOn": jv.VBool(False)})
        for _ in range(4)
    ]
    return Node("Rodecaster", {}, [Node("SYSTEM", {"boardType": jv.VInt(1)}), *strips])


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _open(clock: Clock | None = None) -> tuple[DeviceSession, MockTransport]:
    kw = {} if clock is None else {"clock": clock}
    t = MockTransport(SimulatedDevice(_root()), **kw)  # type: ignore[arg-type]
    s = DeviceSession(t, sync_timeout_s=0.5, **kw)  # type: ignore[arg-type]
    s.open()
    assert not s.require_tree().stale
    return s, t


def _two_report_delta() -> list[bytes]:
    frame = ch.PropertyChanged((1,), "hpfOn", jv.VString("x" * 300))
    reports = hf.fragment_as_device(ch.encode_change(frame))
    assert len(reports) == 2
    return reports


def _write_refused_stale(s: DeviceSession) -> None:
    w = SafeWriter(s, dry_run=True)
    with pytest.raises(WriteRefusedError) as info:
        w.write((2,), "hpfOn", jv.VBool(True))
    assert info.value.code == "stale_tree"


def test_lost_continuation_before_child_removed_refuses_write() -> None:
    """The reviewer's scenario: a continuation vanishes (e.g. hidapi's queue),
    the next message is ChildRemoved, and it must not be glued in silently."""
    s, t = _open()
    head, _lost = _two_report_delta()
    t.queue_report(head)
    t.queue_message(ch.encode_change(ch.ChildRemoved((), 0)))
    s.pump()
    assert s.require_tree().stale
    _write_refused_stale(s)


def test_counted_transport_drop_marks_stale() -> None:
    s, t = _open()
    t.dropped_reports += 1  # the transport's queue overflowed
    s.pump()
    assert s.require_tree().stale
    _write_refused_stale(s)


def test_desync_marks_stale() -> None:
    s, t = _open()
    t.queue_report(bytes([0x04]) + bytes(255))  # zero length head
    s.pump()
    assert s.require_tree().stale


def test_decode_error_marks_stale() -> None:
    s, t = _open()
    t.queue_message(b"\xff\xff")
    s.pump()
    assert s.decode_errors == 1
    assert s.require_tree().stale


def test_partial_message_timeout_marks_stale() -> None:
    clock = Clock()
    s, t = _open(clock)
    head, _ = _two_report_delta()
    t.queue_report(head)
    s.pump()
    assert not s.require_tree().stale  # just in progress
    clock.now += 1.0
    s.pump()  # nothing arrives; the half message is now too old
    assert s.require_tree().stale


def test_reassembler_timeout_on_next_report() -> None:
    clock = Clock()
    r = hf.Reassembler(clock=clock, timeout_s=0.5)
    head, tail = _two_report_delta()
    assert r.push(head) == []
    clock.now = 2.0
    assert r.push(tail) == []  # stale continuation is dropped, not glued
    assert r.integrity_errors >= 1


def test_reassembler_head_lookalike_in_continuation_is_a_desync() -> None:
    r = hf.Reassembler()
    head, _ = _two_report_delta()
    b = ch.encode_change(ch.ChildRemoved((), 0))
    assert r.push(head) == []
    out = r.push(hf.fragment_as_device(b)[0])
    assert out == [hf.Message(b)]  # recovered as its own message
    assert r.integrity_errors == 1


def test_fresh_full_sync_clears_stale() -> None:
    s, t = _open()
    t.queue_message(b"\xff\xff")
    s.pump()
    assert s.require_tree().stale
    s.resync()
    assert not s.require_tree().stale


def test_full_sync_spanning_a_drop_is_not_trusted() -> None:
    s, t = _open()
    big = _root()
    big.children[0].properties["systemName"] = jv.VString("y" * 600)
    reports = hf.fragment_as_device(ch.encode_change(ch.FullSync(big)))
    assert len(reports) >= 3
    t.queue_report(reports[0])
    s.pump()
    t.dropped_reports += 1
    for rep in reports[1:]:
        t.queue_report(rep)
    s.pump()
    assert s.require_tree().stale


def test_short_head_is_a_desync() -> None:
    # L-10: a 2-byte read must not fabricate a 5-byte zero message.
    r = hf.Reassembler()
    assert r.push(bytes([0x04, 0x05])) == []
    assert r.desyncs == 1


def test_overlong_report_marks_stale_not_raise() -> None:
    s, t = _open()
    t.queue_report(bytes([0x04]) + bytes(300))
    s.pump()
    assert s.require_tree().stale


# --- L-1: nesting is bounded with DecodeError --------------------------------------


def _nested_array(depth: int) -> bytes:
    raw = jv.encode_var(jv.VArray(()))
    for _ in range(depth):
        body = jv.encode_compressed_int(1) + raw
        raw = jv.encode_compressed_int(1 + len(body)) + bytes([jv.Marker.ARRAY]) + body
    return raw


def test_deeply_nested_array_raises_decode_error() -> None:
    with pytest.raises(DecodeError, match="nest"):
        jv.Reader(_nested_array(300)).var()


def test_moderately_nested_array_still_decodes() -> None:
    var = jv.Reader(_nested_array(8)).var()
    assert isinstance(var, jv.VArray)


def test_deep_array_in_a_delta_marks_stale() -> None:
    s, t = _open()
    body = bytes([1]) + ch.encode_path((1,)) + jv.encode_cstring("hpfOn") + _nested_array(300)
    t.queue_message(body)
    s.pump()  # must not raise RecursionError
    assert s.require_tree().stale


# --- L-3: pump is bounded ------------------------------------------------------------


def test_pump_is_bounded() -> None:
    s, t = _open()
    delta = ch.encode_change(ch.PropertyChanged((1,), "hpfOn", jv.VBool(True)))
    for _ in range(50):
        t.queue_message(delta)
    assert s.pump(max_reports=10) == 10
    assert s.pump() == 40


# --- L-9: non-canonical compressed ints are refused --------------------------------------


@pytest.mark.parametrize("raw", ["01 00", "80", "02 05 00", "81 00"])
def test_non_canonical_compressed_int_rejected(raw: str) -> None:
    with pytest.raises(DecodeError, match="canonical"):
        jv.Reader(bytes.fromhex(raw)).compressed_int()


class TickingClock(Clock):
    """Advances a little on every read, so a stalled resync times out instead of hanging."""

    def __call__(self) -> float:
        self.now += 0.01
        return self.now


@pytest.mark.parametrize("multi_report", [False, True], ids=["single", "multi"])
def test_resync_after_a_timed_out_partial_keeps_the_full_sync(multi_report: bool) -> None:
    """#64: a stale partial is still 'in progress' when the full sync's head
    arrives, so push() abandons it. That drop happened *before* the full sync
    started, so the intact full sync must be applied, not discarded."""
    clock = TickingClock()
    root = _root()
    if multi_report:
        root.children[0].properties["systemName"] = jv.VString("y" * 600)
    t = MockTransport(SimulatedDevice(root), clock=clock)
    s = DeviceSession(t, sync_timeout_s=0.5, clock=clock)
    s.open()
    head, _lost = _two_report_delta()
    t.queue_report(head)
    s.pump()  # the head is in progress; poll() ran too early to judge it
    assert s.partial_inbound
    clock.now += 1.0  # the continuation is now long overdue, but no pump has run
    tree = s.resync()  # raised SyncTimeoutError before the fix
    assert s.discarded_messages == 0
    assert not tree.stale
    assert not s.partial_inbound


def test_head_lookalike_recovery_is_still_discarded_by_the_session() -> None:
    """#64 re-baselines only after a *timeout* abandon. A head-lookalike abandon
    can be a false positive (#66) whose 'message' is really the old message's
    tail, so the session keeps discarding it: the tree is not changed by it."""
    s, t = _open()
    head, _lost = _two_report_delta()
    t.queue_report(head)
    t.queue_message(ch.encode_change(ch.ChildRemoved((), 0)))
    s.pump()
    tree = s.require_tree()
    assert tree.stale
    assert s.discarded_messages == 1
    assert len(tree.root.children) == 5  # ChildRemoved was not applied


def test_timed_out_on_push_resets_on_every_push() -> None:
    clock = Clock()
    r = hf.Reassembler(clock=clock, timeout_s=0.5)
    head, _ = _two_report_delta()
    r.push(head)
    clock.now = 2.0
    r.push(head)
    assert r.timed_out_on_push
    r.push(b"")
    assert not r.timed_out_on_push
