"""Issue #51: the only frame-sending method enforces its own checks.

``DeviceSession.send_approved`` used to accept any gate-issued ApprovedWrite,
including one from a DRY-RUN write or from an ApprovalRequiredError, and
re-check it against a caller-supplied gate. It now needs a single-use
SendClearance that only SafeWriter issues, after its dry-run, model and owner
approval checks, and it refuses on its own when the session is dry-run or the
model may not receive real writes. Mock only; no hardware.
"""

from __future__ import annotations

import inspect
import pathlib

import pytest

from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import UnsafeFrameError
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import SafeWriter, WriteRefusedError
from rodecaster_mcp.safety.gate import (
    SendClearance,
    Tier,
    WriteGate,
    WriteRequest,
    clear_for_send,
)
from rodecaster_mcp.safety.writer import ApprovalRequiredError
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.transport import MockTransport, SimulatedDevice
from tests.test_safety_review import STRIP, root


def _writer(
    *, session_dry_run: bool, writer_dry_run: bool, node: Node | None = None
) -> tuple[SafeWriter, SimulatedDevice]:
    dev = SimulatedDevice(node or root())
    s = DeviceSession(MockTransport(dev), sync_timeout_s=0.5, dry_run=session_dry_run)
    s.open()
    return SafeWriter(s, dry_run=writer_dry_run), dev


def test_a_dry_run_approval_cannot_be_sent() -> None:
    """The review's repro: take the approval from a DRY-RUN write and send it."""
    w, dev = _writer(session_dry_run=True, writer_dry_run=True)
    result = w.write(STRIP, "hpfOn", jv.VBool(True))
    assert result.dry_run
    with pytest.raises(TypeError):
        w.session.send_approved(result.approved, w.gate)  # type: ignore[call-arg]
    assert dev.received == []


def test_an_approval_required_error_cannot_be_sent() -> None:
    # Mute is verified on Duo 1.7.7 (#42), so use 1.7.4, where it is not.
    w, dev = _writer(session_dry_run=False, writer_dry_run=False, node=root(fw="1.7.4"))
    with pytest.raises(ApprovalRequiredError) as info:
        w.write(STRIP, "channelOutputMute", jv.VBool(True))
    with pytest.raises((TypeError, UnsafeFrameError)):
        w.session.send_approved(info.value.approved)  # type: ignore[arg-type]
    assert dev.received == []


def test_a_dry_run_session_refuses_even_a_cleared_send() -> None:
    """Two independent switches: the session's own dry_run is enforced too."""
    w, dev = _writer(session_dry_run=True, writer_dry_run=False)
    with pytest.raises(WriteRefusedError) as info:
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert info.value.code == "dry_run"
    assert dev.received == []


def test_session_refuses_a_model_without_real_writes() -> None:
    node = root()
    node.children[0].properties["boardType"] = jv.VInt(99)  # not a Duo
    w, dev = _writer(session_dry_run=False, writer_dry_run=False, node=node)
    tree = w.session.require_tree()
    ok = w.gate.check(tree, WriteRequest(STRIP, "hpfOn", jv.VBool(True)))
    with pytest.raises(WriteRefusedError) as info:
        w.session.send_approved(clear_for_send(ok, w.gate))
    assert info.value.code == "model"
    assert dev.received == []


def test_a_clearance_is_single_use() -> None:
    w, dev = _writer(session_dry_run=False, writer_dry_run=False)
    tree = w.session.require_tree()
    ok = w.gate.check(tree, WriteRequest(STRIP, "hpfOn", jv.VBool(True)))
    clearance = clear_for_send(ok, w.gate)
    w.session.send_approved(clearance)
    with pytest.raises(UnsafeFrameError, match="already used"):
        w.session.send_approved(clearance)
    assert len(dev.received) == 1


def test_the_clearance_pins_the_writers_gate() -> None:
    """The re-check uses the gate the writer cleared with, not one the caller picks."""
    assert "gate" not in inspect.signature(DeviceSession.send_approved).parameters
    w, _dev = _writer(session_dry_run=False, writer_dry_run=False)
    tree = w.session.require_tree()
    ok = WriteGate(max_tier=Tier.T3).check(tree, WriteRequest(STRIP, "hpfOn", jv.VBool(True)))
    assert clear_for_send(ok, w.gate).gate is w.gate


def test_clearance_cannot_be_constructed_directly() -> None:
    w, _ = _writer(session_dry_run=True, writer_dry_run=True)
    approved = w.write(STRIP, "hpfOn", jv.VBool(True)).approved
    with pytest.raises(TypeError, match="SafeWriter"):
        SendClearance(approved, w.gate)


def test_only_the_writer_clears_sends() -> None:
    src = pathlib.Path(inspect.getfile(SafeWriter)).parents[1]
    callers = sorted(
        str(p.relative_to(src))
        for p in src.rglob("*.py")
        if "clear_for_send(" in p.read_text() and p.name != "gate.py"
    )
    assert callers == ["safety/writer.py"]


def test_the_normal_write_path_still_sends() -> None:
    w, dev = _writer(session_dry_run=False, writer_dry_run=False)
    w.approval = lambda _a, _i: True  # type: ignore[assignment]
    result = w.write(STRIP, "hpfOn", jv.VBool(True))
    assert result.sent and len(dev.received) == 1


def test_clearance_cannot_be_copied() -> None:
    import copy
    import pickle

    w, _ = _writer(session_dry_run=False, writer_dry_run=False)
    ok = w.gate.check(w.session.require_tree(), WriteRequest(STRIP, "hpfOn", jv.VBool(True)))
    clearance = clear_for_send(ok, w.gate)
    for dup in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError, match="cannot be"):
            dup(clearance)
