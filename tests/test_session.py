"""DeviceSession: handshake order, full-sync wait, deltas, resync. Mock transport only."""

from __future__ import annotations

import pytest

from rodecaster_mcp import config
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import UnsafeFrameError
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety.gate import WriteGate, WriteRequest, clear_for_send
from rodecaster_mcp.session import DeviceSession, SessionNotReadyError, SyncTimeoutError
from rodecaster_mcp.transport import MockTransport, SimulatedDevice
from tests import fixture_data as fx


def _root() -> Node:
    return Node("Rodecaster", {}, [Node("CHANNEL", {"channelOutputMute": jv.VBool(False)})])


def _session(**kw: object) -> tuple[DeviceSession, MockTransport, SimulatedDevice]:
    dev = SimulatedDevice(_root())
    t = MockTransport(dev)
    s = DeviceSession(t, sync_timeout_s=0.2, **kw)  # type: ignore[arg-type]
    return s, t, dev


def test_open_sends_session_open_only() -> None:
    # H1 (fw 1.7.7): session-open alone produces the full sync; report 1 is never sent.
    s, t, _ = _session()
    tree = s.open()
    assert t.writes == [hf.session_open_report()]
    assert tree.root.children[0].type == "CHANNEL"
    assert s.tree is tree


def test_report1_env_flag_is_gone() -> None:
    assert not hasattr(config, "send_mode_app_from_env")
    assert not hasattr(config, "ENV_SEND_MODE_APP")


def test_open_with_the_duo_fixture() -> None:
    t = MockTransport(SimulatedDevice.from_full_sync_body(fx.full_sync_body()))
    s = DeviceSession(t)
    tree = s.open()
    assert len(tree.root.children) == 702


def test_sync_timeout() -> None:
    t = MockTransport()  # nothing answers
    s = DeviceSession(t, sync_timeout_s=0.05)
    with pytest.raises(SyncTimeoutError):
        s.open()


def test_deltas_before_first_sync_are_ignored_and_after_are_applied() -> None:
    s, t, _ = _session()
    t.open()
    t.queue_message(ch.encode_change(ch.PropertyChanged((0,), "channelOutputMute", jv.VBool(True))))
    tree = s.open()
    assert tree.get((0,), "channelOutputMute") == jv.VBool(False)
    t.queue_message(ch.encode_change(ch.PropertyChanged((0,), "channelOutputMute", jv.VBool(True))))
    assert s.pump() == 1
    assert tree.get((0,), "channelOutputMute") == jv.VBool(True)


def test_garbage_message_is_counted_not_fatal() -> None:
    s, t, _ = _session()
    s.open()
    t.queue_message(b"\xff\xff")
    assert s.pump() == 0
    assert s.decode_errors == 1


def test_resync_replaces_tree_and_bumps_generation() -> None:
    s, _, dev = _session()
    tree = s.open()
    dev.root.children[0].properties["channelOutputMute"] = jv.VBool(True)
    again = s.resync()
    assert again is tree
    assert tree.generation == 2
    assert tree.get((0,), "channelOutputMute") == jv.VBool(True)


def test_send_approved_requires_a_gate_approval() -> None:
    root = Node(
        "Rodecaster",
        {},
        [Node("CHANNEL", {"channelInputSource": jv.VInt(0), "hpfOn": jv.VBool(False)})],
    )
    dev = SimulatedDevice(root)
    root.children.insert(0, Node("SYSTEM", {"boardType": jv.VInt(1)}))  # a Duo (#51)
    s = DeviceSession(MockTransport(dev), sync_timeout_s=0.2, dry_run=False)
    tree = s.open()
    gate = WriteGate()
    ok = gate.check(tree, WriteRequest((1,), "hpfOn", jv.VBool(True)))
    s.send_approved(clear_for_send(ok, gate))
    assert dev.received[-1] == ch.PropertyChanged((1,), "hpfOn", jv.VBool(True))
    with pytest.raises(UnsafeFrameError, match="cleared by SafeWriter"):
        s.send_approved(ch.ChildRemoved((), 0))  # type: ignore[arg-type]
    with pytest.raises(UnsafeFrameError, match="cleared by SafeWriter"):
        s.send_approved(ok)  # type: ignore[arg-type]


def test_tree_required_before_use() -> None:
    s, _, _ = _session()
    with pytest.raises(SessionNotReadyError):
        s.require_tree()


def test_close_and_context_manager() -> None:
    s, t, _ = _session()
    with s:
        assert t.is_open
    assert not t.is_open
