"""Review findings M-1..M-6, L-4..L-8, L-11 for the safety layer."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rodecaster_mcp.domain import mute
from rodecaster_mcp.model.capabilities import DeviceIdentity, DeviceModel, detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import constants as c
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import UnsafeFrameError
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import (
    ALLOWLIST,
    AllowEntry,
    ApprovalRequiredError,
    ApprovedWrite,
    SafeWriter,
    Tier,
    VerifyPolicy,
    WriteGate,
    WriteRefusedError,
    WriteRequest,
    WriteVerificationError,
    deny_reason,
    find_entry,
)
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.safety.gate import clear_for_send
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.transport import MockTransport, SimulatedDevice
from tests import fixture_data as fx


def root(board: int = 1, fw: str = "1.7.7") -> Node:
    strips = [
        Node(
            "CHANNEL",
            {
                "channelInputSource": jv.VInt(0),
                "channelOutputMute": jv.VBool(False),
                "hpfOn": jv.VBool(False),
            },
        )
        for _ in range(3)
    ]
    system = Node("SYSTEM", {"boardType": jv.VInt(board), "systemFirmwareVersion": jv.VString(fw)})
    gui = Node("GUI", {"metering": jv.VInt(0)})
    recorder = Node("RECORDER", {"requestRecordState": jv.VInt(0), "recordState": jv.VInt(0)})
    # One MIX source row of 13 buses, so source 0 is addressable and a strip mute
    # is allowed (#45). Unlinked, so this simulator (no cascade) has none to show.
    mix = [Node("MIX", {"mixMute": jv.VBool(False), "mixLink": jv.VBool(False)}) for _ in range(13)]
    minuses = [Node("MIXMINUSES", {}) for _ in range(13)]
    return Node("Rodecaster", {}, [system, gui, recorder, *strips, *mix, *minuses])


STRIP = (3,)  # first CHANNEL


def setup(
    node: Node | None = None, **writer_kw: object
) -> tuple[SafeWriter, MockTransport, SimulatedDevice]:
    dev = SimulatedDevice(node or root())
    t = MockTransport(dev)
    writer_kw.setdefault("dry_run", False)
    # The session's own dry-run switch must be off too for real sends (#51).
    s = DeviceSession(t, sync_timeout_s=0.5, dry_run=bool(writer_kw["dry_run"]))
    s.open()
    return SafeWriter(s, **writer_kw), t, dev  # type: ignore[arg-type]


def yes(_: ApprovedWrite, _ident: DeviceIdentity) -> bool:
    return True


# --- M-1: approvals are unforgeable; report-3 content is checked ---------------------


def test_approved_write_cannot_be_constructed_outside_the_gate() -> None:
    entry = find_entry("CHANNEL", "hpfOn")
    assert entry is not None
    with pytest.raises(TypeError, match="gate"):
        ApprovedWrite(
            WriteRequest(STRIP, "hpfOn", jv.VBool(True)), entry, "CHANNEL", jv.VBool(False), 1
        )


def test_dataclass_replace_cannot_forge_either() -> None:
    tree = StateTree(root())
    ok = WriteGate().check(tree, WriteRequest(STRIP, "hpfOn", jv.VBool(True)))
    with pytest.raises(TypeError, match="gate"):
        replace(ok, request=WriteRequest((4,), "hpfOn", jv.VBool(True)))


def test_send_approved_reruns_the_gate() -> None:
    w, _, dev = setup()
    tree = w.session.require_tree()
    ok = w.gate.check(tree, WriteRequest(STRIP, "channelOutputMute", jv.VBool(True)))
    tree.root.children[3].properties["channelInputSource"] = jv.VInt(-1)  # silent change
    with pytest.raises(WriteRefusedError):
        w.session.send_approved(clear_for_send(ok, w.gate))
    assert dev.received == []


@pytest.mark.parametrize(
    "frame",
    [
        ch.ChildRemoved((), 0),
        ch.ChildAdded((), 0, Node("X")),
        ch.ChildMoved((), 0, 1),
        ch.PropertyRemoved((3,), "hpfOn"),
        ch.FullSync(Node("R")),
        ch.PropertyChanged((15,), "updateInitiateRequested", jv.VBool(True)),
        ch.PropertyChanged((15,), "systemChannelSelected", jv.VInt(-1)),
    ],
)
def test_transport_refuses_non_property_and_denied_messages(frame: ch.ChangeFrame) -> None:
    t = MockTransport()
    t.open()
    reports = hf.fragment(ch.encode_change(frame))
    with pytest.raises(UnsafeFrameError):
        for r in reports:
            t.write(r)
    assert t.writes == []


def test_transport_refuses_undecodable_report3() -> None:
    t = MockTransport()
    t.open()
    with pytest.raises(UnsafeFrameError):
        t.write(hf.fragment(b"\x01\xff\xff")[0])
    with pytest.raises(UnsafeFrameError):
        t.write(bytes([0x03]) + bytes(255))  # zero-length head
    assert t.writes == []


def test_transport_holds_multi_report_message_until_validated() -> None:
    t = MockTransport()
    t.open()
    frame = ch.PropertyChanged((3,), "hpfOn", jv.VString("y" * 400))
    reports = hf.fragment(ch.encode_change(frame))
    assert len(reports) == 2
    t.write(reports[0])
    assert t.writes == []  # held: nothing reaches the wire before the whole message checks out
    t.write(reports[1])
    assert t.writes == reports


def test_transport_allows_session_open_and_refuses_mode_app() -> None:
    t = MockTransport()
    t.open()
    t.write(hf.session_open_report())
    with pytest.raises(UnsafeFrameError, match="report 1"):
        t.write(c.MODE_APP_REPORT)
    assert t.writes == [hf.session_open_report()]


# --- M-2: ancestors are checked -------------------------------------------------------------


def test_pad_effects_are_denied_via_ancestor() -> None:
    tree = StateTree.from_full_sync_body(fx.full_sync_body())
    gate = WriteGate(max_tier=Tier.T3)
    assert tree.root.children[364].type == "PADEFFECTS"
    for k in range(7):
        with pytest.raises(WriteRefusedError) as info:
            gate.check(tree, WriteRequest((364, k), "reverbOn", jv.VBool(True)))
        assert info.value.code == "denylisted"
    gate.check(tree, WriteRequest((38,), "reverbOn", jv.VBool(True)))  # root-level slot is fine


def test_allowlisted_type_under_unexpected_parent_is_refused() -> None:
    nested = Node("Rodecaster", {}, [Node("GROUP", {}, [*root().children[3:]])])
    tree = StateTree(nested)
    with pytest.raises(WriteRefusedError) as info:
        WriteGate().check(tree, WriteRequest((0, 0), "hpfOn", jv.VBool(True)))
    assert info.value.code == "wrong_parent"


def test_every_entry_declares_its_parents() -> None:
    assert all(isinstance(e.parents, tuple) for e in ALLOWLIST)
    assert deny_reason("PADEFFECTS", "anything") is not None


# --- M-3 / M-4: momentary entries removed; verification policies ------------------------------


def test_momentary_and_trigger_entries_removed() -> None:
    assert find_entry("PADBUTTON", "padButtonPressed") is None
    assert find_entry("RECORDER", "requestRecordState") is None
    # Only the strip mute declares side effects (its H3 mixMute cascade).
    declared = {(e.node_type, e.property) for e in ALLOWLIST if e.verification != VerifyPolicy()}
    assert declared == {("CHANNEL", "channelOutputMute")}


def allow_only(monkeypatch: pytest.MonkeyPatch, *entries: AllowEntry) -> None:
    """TEST-ONLY: replace the built-in allowlist. Production code cannot do this:
    WriteGate accepts only subsets of ALLOWLIST (review N-1)."""
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", tuple(entries))


def test_declared_side_effects_are_accepted_and_others_are_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = AllowEntry(
        "RECORDER",
        "requestRecordState",
        Tier.T1,
        "int",
        verification=VerifyPolicy(side_effects=(("RECORDER", "recordState"),)),
    )

    def side_effect(frame: ch.PropertyChanged, r: Node) -> None:
        r.children[2].properties["recordState"] = jv.VInt(2)

    allow_only(monkeypatch, entry)
    w, _, dev = setup(gate=WriteGate(), approval=yes)
    dev.side_effect = side_effect
    result = w.write((2,), "requestRecordState", jv.VInt(2))
    assert result.verification is not None and result.verification.ok
    assert [d.name for d in result.verification.expected] == ["recordState"]

    # Without the declaration the same side effect fails verification.
    allow_only(monkeypatch, replace_policy(entry))
    w2, _, dev2 = setup(gate=WriteGate(), approval=yes)
    dev2.side_effect = side_effect
    with pytest.raises(WriteVerificationError):
        w2.write((2,), "requestRecordState", jv.VInt(2))


def replace_policy(entry: AllowEntry) -> AllowEntry:
    return AllowEntry(entry.node_type, entry.property, entry.tier, entry.value_type)


# --- M-5 / H1: report 1 is never sent ----------------------------------------------------------


def test_report1_never_sent() -> None:
    t = MockTransport(SimulatedDevice(root()))
    s = DeviceSession(t, env={})
    s.open()
    assert t.writes == [hf.session_open_report()]
    assert all(w[0] != c.REPORT_MODE_OUT for w in t.writes)


@pytest.mark.parametrize("dry_run", ["0", "1"])
def test_report1_never_sent_even_if_the_old_flag_is_set(
    dry_run: str, caplog: pytest.LogCaptureFixture
) -> None:
    t = MockTransport(SimulatedDevice(root()))
    with caplog.at_level(logging.WARNING):
        DeviceSession(t, env={"RCD_DRY_RUN": dry_run, "RCD_SEND_MODE_APP": "1"}).open()
    assert t.writes == [hf.session_open_report()]
    assert "RCD_SEND_MODE_APP" in caplog.text  # the removed flag is called out, not obeyed


def test_session_has_no_report1_option() -> None:
    import inspect

    params = inspect.signature(DeviceSession).parameters
    assert not {"send_mode_app", "mode_app_pause_s"} & set(params)


def test_sync_timeout_points_at_session_open_not_report1() -> None:
    s = DeviceSession(MockTransport(), sync_timeout_s=0.02, env={})
    with pytest.raises(Exception, match="session-open") as info:
        s.open()
    msg = str(info.value)
    assert "report 1" not in msg.lower()
    assert "MODE_APP" not in msg


# --- M-6: generation on every delta; check-then-send is atomic ---------------------------------


def test_every_delta_bumps_generation_and_invalidates_approvals() -> None:
    w, t, dev = setup()
    tree = w.session.require_tree()
    gen = tree.generation
    ok = w.gate.check(tree, WriteRequest(STRIP, "hpfOn", jv.VBool(True)))
    t.queue_message(ch.encode_change(ch.PropertyChanged((4,), "hpfOn", jv.VBool(True))))
    w.session.pump()
    assert tree.generation == gen + 1
    with pytest.raises(WriteRefusedError) as info:
        w.session.send_approved(clear_for_send(ok, w.gate))
    assert info.value.code == "stale_generation"
    assert dev.received == []


def test_writer_holds_the_session_lock_from_check_to_verify() -> None:
    blocked: list[bool] = []
    threads: list[threading.Thread] = []

    def hook(_: ApprovedWrite, _ident: DeviceIdentity) -> bool:
        th = threading.Thread(target=w.session.pump)
        threads.append(th)
        th.start()
        time.sleep(0.05)
        blocked.append(th.is_alive())  # pump must wait for the writer
        return True

    w, _, _ = setup(root(fw="1.7.4"), approval=hook)  # unverified there: the hook runs
    w.write(STRIP, "hpfOn", jv.VBool(True))
    threads[0].join(2)
    assert blocked == [True]
    assert not threads[0].is_alive()


# --- L-4: GUI.metering is not volatile ---------------------------------------------------------


def test_gui_metering_change_is_unexpected() -> None:
    def side_effect(frame: ch.PropertyChanged, r: Node) -> None:
        r.children[1].properties["metering"] = jv.VInt(1)

    w, _, dev = setup(approval=yes)
    dev.side_effect = side_effect
    with pytest.raises(WriteVerificationError) as info:
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert [d.name for d in info.value.result.unexpected] == ["metering"]


# --- L-5: no-op writes -----------------------------------------------------------------------


@pytest.mark.parametrize("dry_run", [True, False])
def test_noop_write_is_not_sent(dry_run: bool) -> None:
    w, t, dev = setup(dry_run=dry_run, approval=yes)
    before = list(t.writes)
    result = w.write(STRIP, "hpfOn", jv.VBool(False))  # already False
    assert result.noop and not result.sent
    assert t.writes == before and dev.received == []


# --- L-6: case-insensitive denylist, more danger words ------------------------------------------


@pytest.mark.parametrize(
    ("node_type", "name"),
    [
        ("storagevolume", "x"),
        ("Network", "x"),
        ("SIPADVANCED", "icecastpassword"),
        ("SYSTEM", "doUpdateNow"),
        ("SYSTEM", "restartRequest"),
        ("SYSTEM", "wipeAll"),
        ("SYSTEM", "SYSTEMCHANNELSELECTED"),
        ("fader", "x"),
    ],
)
def test_denylist_case_insensitive_and_new_words(node_type: str, name: str) -> None:
    assert deny_reason(node_type, name) is not None


# --- L-7: mute writes need approval while polarity is unverified ---------------------------------


def test_verified_mute_entry_needs_no_polarity_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    # H3 verified polarity (fw 1.7.7), so a mute entry that were itself
    # hardware-verified would need no approval. (The real entry is not yet.)
    entries = tuple(replace_verified(e) for e in ALLOWLIST if e.node_type == "CHANNEL")
    allow_only(monkeypatch, *entries)
    w, _, dev = setup(gate=WriteGate())
    assert mute.mute_polarity_verified(detect_model(root()))
    w.write(STRIP, "channelOutputMute", jv.VBool(True))
    assert dev.received[-1] == ch.PropertyChanged(STRIP, "channelOutputMute", jv.VBool(True))


def test_mute_needs_approval_if_polarity_were_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    from rodecaster_mcp.safety import writer as writer_module

    monkeypatch.setattr(writer_module, "mute_polarity_verified", lambda _ident: False)
    entries = tuple(replace_verified(e) for e in ALLOWLIST if e.node_type == "CHANNEL")
    allow_only(monkeypatch, *entries)
    w, _, dev = setup(gate=WriteGate())
    with pytest.raises(ApprovalRequiredError, match="polarity"):
        w.write(STRIP, "channelOutputMute", jv.VBool(True))
    assert dev.received == []
    w.write(STRIP, "hpfOn", jv.VBool(True))  # a verified non-mute entry needs no approval
    assert dev.received[-1] == ch.PropertyChanged(STRIP, "hpfOn", jv.VBool(True))


def test_real_hpf_on_other_firmware_still_needs_approval() -> None:
    w, _, dev = setup(root(fw="1.7.4"))
    with pytest.raises(ApprovalRequiredError, match="hardware-verified") as info:
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert "polarity" not in str(info.value)
    assert dev.received == []


def test_real_mute_and_hpf_on_duo_177_need_no_approval() -> None:
    """Verified at the desk 2026-11-28 (#14): the builtin entries send without asking."""
    w, _, dev = setup()
    w.write(STRIP, "channelOutputMute", jv.VBool(True))
    assert dev.received[-1] == ch.PropertyChanged(STRIP, "channelOutputMute", jv.VBool(True))
    w.write(STRIP, "hpfOn", jv.VBool(True))
    assert dev.received[-1] == ch.PropertyChanged(STRIP, "hpfOn", jv.VBool(True))


def replace_verified(e: AllowEntry) -> AllowEntry:
    return AllowEntry(
        e.node_type,
        e.property,
        e.tier,
        e.value_type,
        e.validate,
        verified_on=frozenset({(DeviceModel.DUO, "1.7.7")}),
        polarity_sensitive=e.polarity_sensitive,
        parents=e.parents,
    )


def test_mute_entries_are_polarity_sensitive() -> None:
    sensitive = {(e.node_type, e.property) for e in ALLOWLIST if e.polarity_sensitive}
    assert ("CHANNEL", "channelOutputMute") in sensitive
    assert ("MIX", "mixMute") in sensitive
    assert ("CHANNEL", "hpfOn") not in sensitive


def test_session_open_logs_effective_polarity(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        DeviceSession(MockTransport(SimulatedDevice(root())), env={}).open()
    assert "mute polarity" in caplog.text.lower()
    assert "hardware-verified" in caplog.text


# --- L-8: model and firmware -----------------------------------------------------------------


def test_real_write_refused_unless_duo() -> None:
    w, _, dev = setup(root(board=0), approval=yes)
    with pytest.raises(WriteRefusedError) as info:
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert info.value.code == "model"
    assert dev.received == []


def test_dry_run_allowed_on_other_models() -> None:
    w, _, _ = setup(root(board=0), dry_run=True)
    assert w.write(STRIP, "hpfOn", jv.VBool(True)).dry_run


def test_untested_firmware_warns(caplog: pytest.LogCaptureFixture) -> None:
    w, _, _ = setup(root(fw="9.9.9"), approval=yes)
    with caplog.at_level(logging.WARNING):
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert "9.9.9" in caplog.text


# --- L-11: report-1 near misses --------------------------------------------------


@given(
    mode=st.integers(0, 255),
    size=st.sampled_from([2, 24, 63, 64, 65]),
    flip=st.one_of(st.none(), st.tuples(st.integers(2, 63), st.integers(1, 255))),
)
def test_report1_near_misses_are_refused(
    mode: int, size: int, flip: tuple[int, int] | None
) -> None:
    report = bytearray([0x01, mode]) + bytearray(max(0, size - 2))
    if flip is not None and flip[0] < len(report):
        report[flip[0]] = flip[1]
    report_b = bytes(report)
    with pytest.raises(UnsafeFrameError):
        hf.check_outbound_report(report_b)
