"""The recovery exception to rule 2 (spec 2026-12-07 §5): gate, send re-check, writer."""

from __future__ import annotations

import dataclasses

import pytest

from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import (
    ALLOWLIST,
    ApprovalRequiredError,
    Tier,
    WriteGate,
    WriteRefusedError,
    WriteRequest,
    WriteVerificationError,
)
from rodecaster_mcp.safety.recovery import RecoveryEvidence, recovery_refusal
from tests.test_safety import duo_tree, make_writer

DEPTH = (28,), "channelDepth"  # CHANNEL, not allowlisted, a double


def _ev(tree: StateTree, path: tuple[int, ...], name: str, value: object) -> RecoveryEvidence:
    ident = detect_model(tree.root)
    node = tree.node_at(path)
    assert node is not None
    var = node.properties[name]
    return RecoveryEvidence(
        "snap-1",
        ident.model.value,
        ident.firmware,
        path,
        node.type,
        name,
        jv.type_name(var),
        value,  # type: ignore[arg-type]
    )


def _code(fn: object) -> str:
    with pytest.raises(WriteRefusedError) as info:
        fn()  # type: ignore[operator]
    return info.value.code


# --- the gate -----------------------------------------------------------------------


def test_snapshot_value_of_a_non_allowlisted_setting_passes() -> None:
    tree = duo_tree()
    path, name = DEPTH
    req = WriteRequest(path, name, jv.VDouble.of(0.25))
    assert _code(lambda: WriteGate().check(tree, req)) == "not_allowlisted"
    ok = WriteGate().check_recovery(tree, req, _ev(tree, path, name, 0.25))
    assert ok.recovery is not None and ok.recovery.snapshot_id == "snap-1"
    assert ok.entry.tier == Tier.T3 and ok.entry.verified_on == frozenset()
    assert ok.entry not in ALLOWLIST


def test_only_the_snapshot_value_on_the_same_device_and_path() -> None:
    tree = duo_tree()
    path, name = DEPTH
    gate = WriteGate()
    req = WriteRequest(path, name, jv.VDouble.of(0.25))
    ev = _ev(tree, path, name, 0.25)
    assert _code(lambda: gate.check_recovery(tree, req, dataclasses.replace(ev, value=0.5))) == (
        "recovery_evidence"
    )
    other_fw = dataclasses.replace(ev, firmware="1.7.7")
    assert _code(lambda: gate.check_recovery(tree, req, other_fw)) == "recovery_device"
    other_model = dataclasses.replace(ev, model="RØDECaster Pro II")
    assert _code(lambda: gate.check_recovery(tree, req, other_model)) == "recovery_device"
    elsewhere = dataclasses.replace(ev, path=(29,))
    assert _code(lambda: gate.check_recovery(tree, req, elsewhere)) == "recovery_evidence"
    as_int = WriteRequest(path, name, jv.VInt(0))
    int_ev = dataclasses.replace(ev, value_type="int", value=0)
    assert _code(lambda: gate.check_recovery(tree, as_int, int_ev)) == "type_mismatch"


@pytest.mark.parametrize(
    ("node_type", "name"),
    [
        ("SYSTEM", "usb1Connected"),  # not a settings node
        ("PLAYER", "playerState"),
        ("RECORDER", "requestRecordState"),  # would start a recording
        ("PHYSICALINTERFACE", "onOffSw"),
        ("MIX", "mixLink"),  # structure: moves other cells
        ("OUTPUT", "outputBTAutoMuteActive"),  # status
        ("INPUTSOURCE", "inputId"),  # identity
        ("CHANNEL", "meterLevelL"),  # volatile
    ],
)
def test_non_settings_are_never_recoverable(node_type: str, name: str) -> None:
    assert recovery_refusal(node_type, name) is not None


def test_settings_are_recoverable() -> None:
    for node_type, name in [
        ("CHANNEL", "channelDepth"),
        ("CHANNEL", "eqMidOn"),
        ("OUTPUT", "outputPrefader"),
        ("EFFECTS_PARAMETERS", "reverbMix"),
        ("MASTERCHANNEL", "masterCompellorOn"),
    ]:
        assert recovery_refusal(node_type, name) is None, name


def test_everything_before_the_allowlist_still_applies() -> None:
    tree = duo_tree()
    gate = WriteGate()
    # Denylisted beats any evidence (rule 5).
    req = WriteRequest((15,), "systemChannelSelected", jv.VInt(-1))
    ev = _ev(tree, (15,), "systemChannelSelected", -1)
    assert _code(lambda: gate.check_recovery(tree, req, ev)) == "denylisted"
    # Never creates a property (rule 2's pollution case).
    path, name = DEPTH
    ev = dataclasses.replace(_ev(tree, path, name, 0.0), name="channelNew")
    req = WriteRequest(path, "channelNew", jv.VDouble.of(0.0))
    assert _code(lambda: gate.check_recovery(tree, req, ev)) == "not_on_node"
    # Stale tree.
    tree.mark_stale("test")
    req = WriteRequest(path, name, jv.VDouble.of(0.25))
    assert _code(lambda: gate.check_recovery(tree, req, _ev(tree, path, name, 0.25))) == (
        "stale_tree"
    )


def test_allowlisted_keeps_its_validator_but_not_the_tier() -> None:
    tree = duo_tree()
    gate = WriteGate(max_tier=Tier.T1)
    req = WriteRequest((28,), "hpfFrequency", jv.VDouble.of(0.5))
    assert _code(lambda: gate.check(tree, req)) == "tier"
    ok = gate.check_recovery(tree, req, _ev(tree, (28,), "hpfFrequency", 0.5))
    assert ok.entry in ALLOWLIST and ok.allowlisted  # its own entry, not synthetic
    assert ok.recovery is not None  # so the writer asks and the send re-checks the same way
    # The tier bypass is tied to the evidence too (review finding 3).
    wrong = _ev(tree, (28,), "hpfFrequency", 0.75)
    assert _code(lambda: gate.check_recovery(tree, req, wrong)) == "recovery_evidence"
    # A strip mute on a source without a mapped cascade is still refused (rule 4).
    tree.node_at((28,)).properties["channelInputSource"] = jv.VInt(19)  # type: ignore[union-attr]
    req = WriteRequest((28,), "channelOutputMute", jv.VBool(True))
    ev = _ev(tree, (28,), "channelOutputMute", True)
    assert _code(lambda: gate.check_recovery(tree, req, ev)) == "invalid_value"


def test_a_narrowed_gate_never_recovers_what_it_left_out() -> None:
    tree = duo_tree()
    narrow = WriteGate(allowlist=tuple(e for e in ALLOWLIST if e.property != "hpfFrequency"))
    req = WriteRequest((28,), "hpfFrequency", jv.VDouble.of(0.5))
    ev = _ev(tree, (28,), "hpfFrequency", 0.5)
    assert _code(lambda: narrow.check_recovery(tree, req, ev)) == "not_allowlisted"


# --- the writer and the send re-check ------------------------------------------------


def test_recovery_write_always_asks_the_owner() -> None:
    w, t, dev = make_writer(dry_run=False)
    tree = w.session.require_tree()
    path, name = DEPTH
    before = list(t.writes)
    with pytest.raises(ApprovalRequiredError, match="NOT on the allowlist"):
        w.write(path, name, jv.VDouble.of(0.25), recovery=_ev(tree, path, name, 0.25))
    assert t.writes == before and dev.received == []


def test_approved_recovery_write_is_sent_and_verified() -> None:
    w, _t, dev = make_writer(dry_run=False, approval=lambda _a, _i: True)
    tree = w.session.require_tree()
    path, name = DEPTH
    ev = _ev(tree, path, name, 0.25)
    result = w.write(path, name, jv.VDouble.of(0.25), recovery=ev)
    assert result.sent and result.verification is not None and result.verification.ok
    assert dev.received == [ch.PropertyChanged(path, name, jv.VDouble.of(0.25))]


def test_recovery_write_with_a_side_effect_fails_verification() -> None:
    # Strict: a non-allowlisted property declares no side effects, so any other
    # change during the write fails it.
    w, _t, dev = make_writer(dry_run=False, approval=lambda _a, _i: True)
    tree = w.session.require_tree()
    path, name = DEPTH

    def nudge(_frame: object, root: Node) -> None:
        root.children[29].properties["channelDepth"] = jv.VDouble.of(0.75)

    dev.side_effect = nudge
    with pytest.raises(WriteVerificationError):
        w.write(path, name, jv.VDouble.of(0.25), recovery=_ev(tree, path, name, 0.25))


def test_dry_run_recovery_still_runs_the_recovery_gate() -> None:
    w, _t, dev = make_writer(dry_run=True)
    tree = w.session.require_tree()
    path, name = DEPTH
    bad = _ev(tree, path, name, 0.5)
    with pytest.raises(WriteRefusedError, match="recovery_evidence"):
        w.write(path, name, jv.VDouble.of(0.25), recovery=bad)
    result = w.write(path, name, jv.VDouble.of(0.25), recovery=_ev(tree, path, name, 0.25))
    assert result.dry_run and not result.sent and dev.received == []


# --- the transport's outbound guard ----------------------------------------------------


def _body(name: str) -> bytes:
    return ch.encode_change(ch.PropertyChanged((28,), name, jv.VDouble.of(0.25)))


def test_outbound_guard_passes_one_armed_recovery_body_only() -> None:
    from rodecaster_mcp.protocol.errors import UnsafeFrameError
    from rodecaster_mcp.transport.outbound import check_outbound_message

    with pytest.raises(UnsafeFrameError, match="not on the allowlist"):
        check_outbound_message(_body("channelDepth"))
    check_outbound_message(_body("channelDepth"), recovery=True)
    with pytest.raises(UnsafeFrameError, match="recovery write"):
        check_outbound_message(_body("outputBTAutoMuteActive"), recovery=True)


def test_armed_pass_is_single_use_and_exact() -> None:
    from rodecaster_mcp.protocol import hid_framing as hf
    from rodecaster_mcp.protocol.errors import UnsafeFrameError
    from rodecaster_mcp.transport.outbound import OutboundStager

    def send(stager: OutboundStager, body: bytes) -> None:
        for report in hf.fragment(body):
            stager.stage(report)

    stager = OutboundStager()
    stager.allow_recovery_once(_body("channelDepth"))
    with pytest.raises(UnsafeFrameError):  # a different body spends the pass
        send(stager, _body("channelPunch"))
    stager.reset()
    with pytest.raises(UnsafeFrameError):  # and it does not come back
        send(stager, _body("channelDepth"))
    stager.allow_recovery_once(_body("channelDepth"))
    send(stager, _body("channelDepth"))
    stager.reset()
    with pytest.raises(UnsafeFrameError):
        send(stager, _body("channelDepth"))


def test_only_the_session_arms_a_recovery_pass() -> None:
    import inspect
    import pathlib

    from rodecaster_mcp.safety import SafeWriter

    src = pathlib.Path(inspect.getfile(SafeWriter)).parents[1]
    callers = sorted(
        str(p.relative_to(src))
        for p in src.rglob("*.py")
        if "allow_recovery_once(" in p.read_text()
        and p.relative_to(src).as_posix() not in {"transport/base.py", "transport/outbound.py"}
    )
    assert callers == ["session.py"]


# --- review fixes ----------------------------------------------------------------------


def test_unknown_firmware_is_never_a_match() -> None:
    tree = duo_tree()
    path, name = DEPTH
    req = WriteRequest(path, name, jv.VDouble.of(0.25))
    ev = dataclasses.replace(_ev(tree, path, name, 0.25), firmware=None)
    assert _code(lambda: WriteGate().check_recovery(tree, req, ev)) == "recovery_device"


def test_recovery_only_addresses_the_first_run() -> None:
    from tests.test_snapshot import _tree

    tree = _tree()  # Duo 1.7.7: a second CHANNEL run at 259
    node = tree.node_at((259,))
    assert node is not None and node.type == "CHANNEL"
    name = next(n for n, v in node.properties.items() if isinstance(v, jv.VDouble))
    name = name if recovery_refusal("CHANNEL", name) is None else "channelDepth"
    if name not in node.properties:
        pytest.skip("no recoverable double on the second CHANNEL run")
    value = jv.to_python(node.properties[name])
    req = WriteRequest((259,), name, node.properties[name])
    ev = _ev(tree, (259,), name, value)
    assert _code(lambda: WriteGate().check_recovery(tree, req, ev)) == "invalid_value"


def test_verified_allowlisted_entry_above_tier_still_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rodecaster_mcp.safety import allowlist as allowlist_module

    w, t, _dev = make_writer(dry_run=False)
    tree = w.session.require_tree()
    ident = detect_model(tree.root)
    key = frozenset({(ident.model, ident.firmware)})
    patched = tuple(
        dataclasses.replace(e, verified_on=key) if e.property == "hpfFrequency" else e
        for e in allowlist_module.ALLOWLIST
    )
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", patched)
    w.gate = WriteGate(max_tier=Tier.T1)  # type: ignore[misc]
    before = list(t.writes)
    with pytest.raises(ApprovalRequiredError, match="above the enabled write tier"):
        w.write(
            (28,),
            "hpfFrequency",
            jv.VDouble.of(0.5),
            recovery=_ev(tree, (28,), "hpfFrequency", 0.5),
        )
    assert t.writes == before


def test_allowlisted_above_tier_recovery_write_is_sent_and_verified() -> None:
    # Review finding 1: the send re-check used to refuse it on tier.
    w, _t, dev = make_writer(dry_run=False, approval=lambda _a, _i: True)
    w.gate = WriteGate(max_tier=Tier.T1)  # type: ignore[misc]
    tree = w.session.require_tree()
    ev = _ev(tree, (28,), "hpfFrequency", 0.5)
    result = w.write((28,), "hpfFrequency", jv.VDouble.of(0.5), recovery=ev)
    assert result.sent and result.verification is not None and result.verification.ok
    assert dev.received == [ch.PropertyChanged((28,), "hpfFrequency", jv.VDouble.of(0.5))]


def test_a_failed_send_never_leaves_the_pass_armed() -> None:
    from rodecaster_mcp.transport.errors import TransportClosedError

    w, t, _dev = make_writer(dry_run=False, approval=lambda _a, _i: True)
    tree = w.session.require_tree()
    path, name = DEPTH

    def broken(_report: bytes) -> None:
        raise TransportClosedError("unplugged")

    t._write_report = broken  # type: ignore[method-assign]
    with pytest.raises(Exception):  # noqa: B017 - the session wraps transport errors
        w.write(path, name, jv.VDouble.of(0.25), recovery=_ev(tree, path, name, 0.25))
    assert t._outbound._recovery is None


def test_approval_form_says_recovery() -> None:
    from rodecaster_mcp.safety.approval import approval_summary

    tree = duo_tree()
    path, name = DEPTH
    ok = WriteGate().check_recovery(
        tree, WriteRequest(path, name, jv.VDouble.of(0.25)), _ev(tree, path, name, 0.25)
    )
    assert approval_summary(ok, "1234").startswith("RECOVERY of a setting NOT on the allowlist")
