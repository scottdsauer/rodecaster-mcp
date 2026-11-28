"""Safety layer: denylist, allowlist, write gate, dry-run, approval, verification."""

from __future__ import annotations

import logging

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rodecaster_duo_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.safety import (
    ALLOWLIST,
    DENYLIST,
    ApprovalRequiredError,
    SafeWriter,
    Tier,
    WriteGate,
    WriteRefusedError,
    WriteRequest,
    WriteVerificationError,
    deny_reason,
    find_entry,
    refuse_unverified,
    verify_write,
)
from rodecaster_duo_mcp.session import DeviceSession
from rodecaster_duo_mcp.transport import MockTransport, SimulatedDevice
from tests import fixture_data as fx

MUST_DENY = [
    ("SYSTEM", "downloadInitiateRequested"),
    ("SYSTEM", "updateInitiateRequested"),
    ("SYSTEM", "updateRebootRequested"),
    ("SYSTEM", "updateResetAppRequested"),
    ("SYSTEM", "updateResetDeviceRequested"),
    ("SYSTEM", "updateResetAfterFWURequested"),
    ("SYSTEM", "updateCheckRequested"),
    ("SYSTEM", "updateViaUSB"),
    ("SYSTEM", "systemBetaMode"),
    ("SYSTEM", "systemChannelSelected"),
    ("CHANNEL", "systemChannelSelected"),  # on any node
    ("SYSTEM", "powerOffRequest"),
    ("SYSTEM", "transferModeType"),
    ("SYSTEM", "remountPadStorage"),
    ("SYSTEM", "boardType"),
    ("SYSTEM", "factoryResetRequested"),
    ("STORAGEVOLUME", "storageVolumeErase"),
    ("STORAGEVOLUME", "storageVolumeEject"),
    ("STORAGEVOLUME", "storageVolumeFormatted"),
    ("STORAGEVOLUME", "anything"),
    ("SHOWCONTROL", "showControlDelete"),
    ("SHOWCONTROL", "showControlNewFromDefault"),
    ("SHOWS", "x"),
    ("SHOW", "x"),
    ("CURRENTSHOW", "x"),
    ("RECORDINGS", "requestDeleteUID"),
    ("PADRECORDER", "padRecordClear"),
    ("PAD", "padFilePath"),
    ("TEST", "allLEDSWhite"),
    ("TEST", "toneGeneration"),
    ("NETWORK", "wifiPSK"),
    ("OAUTH", "token"),
    ("SIPADVANCED", "sipPassword"),
    ("OUTPUT", "outputMultiMode"),
    ("OUTPUT", "recordingProcessingBypass"),
    ("FADER", "faderLevel"),
    ("FADER", "faderMin"),
    ("FADER", "faderMax"),
    ("POT", "potLevel"),
    ("METER", "meterLevelL"),
    ("ENCODER", "encoderSignal"),
    ("EMERGENCYMUTE", "emergencyMuteActive"),
    ("GUI", "screenTouched"),
    ("MIX", "creenTouched"),
    ("GUI", "lang"),
    ("CHANNEL", "channelInputSource"),
    ("CHANNEL", "channelListenSource"),
    ("MIX", "mixLinkRequest"),
    ("MIX", "mixLevelWithAnchor"),
    ("MIXMINUSES", "outputMixMinus"),
    ("INPUTSOURCE", "inputPower"),
    ("INPUTSOURCE", "inputMicrophoneGain"),
    ("RCSYNCMIX", "x"),
    ("STREAMERXSTREAMMIX", "x"),
    ("SOLOMUTEBUTTON", "mutePressed"),
]


@pytest.mark.parametrize(("node_type", "name"), MUST_DENY)
def test_denylist_covers_notes_section_7(node_type: str, name: str) -> None:
    assert deny_reason(node_type, name) is not None


def test_denylist_is_case_insensitive_for_danger_words() -> None:
    assert deny_reason("SYSTEM", "FIRMWAREFLASH") is not None
    assert deny_reason("X", "somethingReboot") is not None


def test_allowlist_and_denylist_are_disjoint() -> None:
    for entry in ALLOWLIST:
        assert deny_reason(entry.node_type, entry.property) is None, entry


def test_only_tier1_is_verified_and_only_on_duo_177() -> None:
    assert ALLOWLIST
    """Only the Tier 1 pair is verified, and only on Duo 1.7.7 (#14, 2026-11-28)."""
    verified = {(e.node_type, e.property): e.verified_on for e in ALLOWLIST if e.verified_on}
    duo177 = frozenset({(DeviceModel.DUO, "1.7.7")})
    assert verified == {
        ("CHANNEL", "channelOutputMute"): duo177,
        ("CHANNEL", "hpfOn"): duo177,
    }


def test_tier1_is_exactly_the_reversible_smoke_set() -> None:
    tier1 = {(e.node_type, e.property) for e in ALLOWLIST if e.tier is Tier.T1}
    assert tier1 == {("CHANNEL", "channelOutputMute"), ("CHANNEL", "hpfOn")}


def test_allowlist_has_no_duplicates_and_no_faders() -> None:
    keys = [(e.node_type, e.property) for e in ALLOWLIST]
    assert len(keys) == len(set(keys))
    assert not [k for k in keys if k[0] == "FADER" or k[1].startswith("fader")]


def test_denylist_entries_have_reasons() -> None:
    assert all(rule.reason for rule in DENYLIST)


def test_find_entry() -> None:
    entry = find_entry("CHANNEL", "hpfOn")
    assert entry is not None and entry.tier is Tier.T1
    assert find_entry("CHANNEL", "nope") is None


# --- the write gate -------------------------------------------------------------------


def duo_tree() -> StateTree:
    tree = StateTree.from_full_sync_body(fx.full_sync_body())
    # The sanitized fixture zeroes values; give strip 0 a real source.
    assert tree.node_at((28,)) is not None
    return tree


def refused(gate: WriteGate, tree: StateTree, req: WriteRequest) -> str:
    with pytest.raises(WriteRefusedError) as info:
        gate.check(tree, req)
    return info.value.code


def test_gate_permits_tier1_mute_on_a_strip() -> None:
    tree = duo_tree()
    ok = WriteGate().check(tree, WriteRequest((28,), "channelOutputMute", jv.VBool(True)))
    assert ok.node_type == "CHANNEL"
    assert ok.previous == jv.VBool(False)
    assert ok.entry.tier is Tier.T1


@pytest.mark.parametrize(
    ("req", "code"),
    [
        (WriteRequest((9999,), "channelOutputMute", jv.VBool(True)), "unknown_path"),
        (WriteRequest((), "x", jv.VBool(True)), "root"),
        (WriteRequest((28,), "notAProperty", jv.VBool(True)), "not_on_node"),
        (WriteRequest((28,), "channelOutputMute", jv.VInt(1)), "type_mismatch"),
        (WriteRequest((28,), "channelCueEnable", jv.VBool(True)), "tier"),
        (WriteRequest((28,), "channelPanOn", jv.VBool(True)), "not_allowlisted"),
        (WriteRequest((28,), "channelInputSource", jv.VInt(1)), "denylisted"),
        (WriteRequest((15,), "systemChannelSelected", jv.VInt(-1)), "denylisted"),
        (WriteRequest((0, 7), "faderLevel", jv.VInt(90)), "denylisted"),
        (WriteRequest((37,), "channelOutputMute", jv.VBool(True)), "invalid_value"),  # master strip
        # Pollution: EFFECTS_PARAMETERS[38] carries a stray channelOutputMute.
        (WriteRequest((38,), "channelOutputMute", jv.VBool(True)), "not_allowlisted"),
    ],
)
def test_gate_refusals(req: WriteRequest, code: str) -> None:
    assert refused(WriteGate(), duo_tree(), req) == code


def test_gate_refuses_faders_even_if_not_denylisted(monkeypatch: pytest.MonkeyPatch) -> None:
    from rodecaster_duo_mcp.safety import gate as gate_mod

    monkeypatch.setattr(gate_mod, "deny_reason", lambda *_: None)
    tree = duo_tree()
    assert refused(WriteGate(), tree, WriteRequest((0, 7), "faderLevel", jv.VInt(90))) == "fader"


def test_gate_refuses_mute_on_unassigned_strip() -> None:
    tree = duo_tree()
    tree.apply(ch.PropertyChanged((28,), "channelInputSource", jv.VInt(-1)))
    req = WriteRequest((28,), "channelOutputMute", jv.VBool(True))
    assert refused(WriteGate(), tree, req) == "invalid_value"


def test_gate_refuses_on_stale_tree_and_wrong_generation() -> None:
    tree = duo_tree()
    req = WriteRequest((28,), "channelOutputMute", jv.VBool(True), generation=99)
    assert refused(WriteGate(), tree, req) == "stale_generation"
    tree.apply(ch.ChildMoved((), 1, 2))
    req = WriteRequest((28,), "channelOutputMute", jv.VBool(True))
    assert refused(WriteGate(), tree, req) == "stale_tree"


@pytest.mark.parametrize(
    ("path", "name", "value", "ok"),
    [
        ((7,), "selectedBank", jv.VInt(7), True),
        ((7,), "selectedBank", jv.VInt(8), False),
        ((13,), "outputMonMute", jv.VBool(True), True),
        ((28,), "compressorOn", jv.VBool(True), True),
    ],
)
def test_tier2_validators(path: tuple[int, ...], name: str, value: jv.Var, ok: bool) -> None:
    gate = WriteGate(max_tier=Tier.T2)
    req = WriteRequest(path, name, value)
    if ok:
        gate.check(duo_tree(), req)
    else:
        assert refused(gate, duo_tree(), req) == "invalid_value"


@pytest.mark.parametrize(
    ("path", "name", "value", "ok"),
    [
        ((13,), "outputMonLevel", jv.VDouble.of(0.5), True),
        ((13,), "outputMonLevel", jv.VDouble.of(1.5), False),
        ((13,), "outputMonLevel", jv.VDouble.of(float("nan")), False),
        ((1,), "duckerDepth", jv.VDouble.of(-30.0), True),
        ((1,), "duckerDepth", jv.VDouble.of(5.0), False),
        ((28,), "hpfFrequency", jv.VDouble.of(0.3), True),
        ((62,), "mixMute", jv.VBool(True), True),
        ((380,), "mixMute", jv.VBool(True), False),  # second MIX run: unknown (H8)
        ((38,), "reverbOn", jv.VBool(True), True),
    ],
)
def test_tier3_validators(path: tuple[int, ...], name: str, value: jv.Var, ok: bool) -> None:
    gate = WriteGate(max_tier=Tier.T3)
    req = WriteRequest(path, name, value)
    if ok:
        gate.check(duo_tree(), req)
    else:
        assert refused(gate, duo_tree(), req) == "invalid_value"


def test_mix_mute_refused_on_disabled_cell() -> None:
    tree = duo_tree()
    tree.apply(ch.PropertyChanged((62,), "mixDisabled", jv.VBool(True)))
    req = WriteRequest((62,), "mixMute", jv.VBool(True))
    assert refused(WriteGate(max_tier=Tier.T3), tree, req) == "invalid_value"


_DUO = duo_tree()
_ALL_NAMES = sorted({n for node in [_DUO.root, *_DUO.root.children] for n in node.properties})


@settings(max_examples=300, deadline=None)
@given(
    path=st.lists(st.integers(min_value=0, max_value=800), min_size=0, max_size=3).map(tuple),
    name=st.one_of(st.sampled_from(_ALL_NAMES), st.text(max_size=20)),
    value=st.one_of(st.booleans().map(jv.VBool), st.integers(-3, 300).map(jv.VInt)),
    tier=st.sampled_from(list(Tier)),
)
def test_property_gate_never_permits_unknown_or_denied(
    path: tuple[int, ...], name: str, value: jv.Var, tier: Tier
) -> None:
    try:
        ok = WriteGate(max_tier=tier).check(_DUO, WriteRequest(path, name, value))
    except WriteRefusedError:
        return
    node = _DUO.node_at(path)
    assert node is not None and path != ()
    assert name in node.properties
    assert deny_reason(node.type, name) is None
    assert find_entry(node.type, name) is ok.entry
    assert ok.entry.tier <= tier
    assert node.type != "FADER"


@settings(max_examples=200, deadline=None)
@given(rule=st.sampled_from(MUST_DENY), tier=st.sampled_from(list(Tier)))
def test_property_gate_refuses_denylisted_even_when_present(
    rule: tuple[str, str], tier: Tier
) -> None:
    node_type, name = rule
    tree = StateTree(Node("R", {}, [Node(node_type, {name: jv.VBool(False)})]))
    with pytest.raises(WriteRefusedError):
        WriteGate(max_tier=tier).check(tree, WriteRequest((0,), name, jv.VBool(True)))


# --- SafeWriter: dry-run, approval, verification ------------------------------------


def make_writer(**kw: object) -> tuple[SafeWriter, MockTransport, SimulatedDevice]:
    dev = SimulatedDevice.from_full_sync_body(fx.full_sync_body())
    dev.root.children[28].properties["channelInputSource"] = jv.VInt(0)
    t = MockTransport(dev)
    session = DeviceSession(t, sync_timeout_s=1.0)
    session.open()
    return SafeWriter(session, **kw), t, dev  # type: ignore[arg-type]


def test_dry_run_is_default_from_env_and_never_sends(caplog: pytest.LogCaptureFixture) -> None:
    w, t, dev = make_writer(env={})
    assert w.dry_run is True
    sent_before = list(t.writes)
    with caplog.at_level(logging.INFO, logger="rodecaster_duo_mcp.safety"):
        result = w.write((28,), "channelOutputMute", jv.VBool(True))
    assert result.dry_run and not result.sent
    assert t.writes == sent_before
    assert dev.received == []
    assert result.reports == hf.fragment(
        ch.encode_change(ch.PropertyChanged((28,), "channelOutputMute", jv.VBool(True)))
    )
    assert "DRY-RUN" in caplog.text and result.reports[0][:8].hex(" ") in caplog.text
    assert w.dry_run_log[-1].reports == result.reports


def test_dry_run_still_runs_the_gate() -> None:
    w, _, _ = make_writer(dry_run=True)
    with pytest.raises(WriteRefusedError):
        w.write((15,), "systemChannelSelected", jv.VInt(-1))


def test_dry_run_env_off() -> None:
    w, _, _ = make_writer(env={"RCD_DRY_RUN": "0"})
    assert w.dry_run is False


def test_real_write_of_unverified_property_refused_by_default() -> None:
    w, t, dev = make_writer(dry_run=False)
    before = list(t.writes)
    with pytest.raises(ApprovalRequiredError, match="hardware"):
        w.write((28,), "channelOutputMute", jv.VBool(True))
    assert t.writes == before
    assert dev.received == []


def test_default_approval_hook_refuses() -> None:
    tree = duo_tree()
    ok = WriteGate().check(tree, WriteRequest((28,), "hpfOn", jv.VBool(True)))
    assert refuse_unverified(ok, detect_model(tree.root)) is False


def test_approved_real_write_is_sent_and_verified() -> None:
    asked: list[str] = []

    def approve(ok: object, _ident: object) -> bool:
        asked.append(str(ok))
        return True

    w, _t, dev = make_writer(dry_run=False, approval=approve)
    opens = dev.session_opens
    result = w.write((28,), "channelOutputMute", jv.VBool(True))
    assert asked
    assert result.sent and not result.dry_run
    assert dev.received == [ch.PropertyChanged((28,), "channelOutputMute", jv.VBool(True))]
    assert dev.session_opens == opens + 1  # verification resent session-open
    v = result.verification
    assert v is not None and v.ok and v.target_changed
    assert v.unexpected == []
    assert w.session.require_tree().get((28,), "channelOutputMute") == jv.VBool(True)


def test_real_mute_write_needs_explicit_approval() -> None:
    # Polarity is verified (H3), but no real mute write has been approved yet.
    w, _, _ = make_writer(dry_run=False)
    with pytest.raises(ApprovalRequiredError, match=r"console.s owner.*rule 8"):
        w.write((28,), "channelOutputMute", jv.VBool(True))


def test_verification_fails_when_device_ignores_write() -> None:
    w, _, dev = make_writer(dry_run=False, approval=lambda _a, _i: True)
    dev.ignore_writes = True
    with pytest.raises(WriteVerificationError) as info:
        w.write((28,), "channelOutputMute", jv.VBool(True))
    assert not info.value.result.target_changed
    assert not info.value.result.ok


def test_verification_fails_when_something_else_changed() -> None:
    w, _, dev = make_writer(dry_run=False, approval=lambda _a, _i: True)

    def side_effect(frame: ch.PropertyChanged, root: Node) -> None:
        root.children[29].properties["channelOutputMute"] = jv.VBool(True)

    dev.side_effect = side_effect
    with pytest.raises(WriteVerificationError) as info:
        w.write((28,), "channelOutputMute", jv.VBool(True))
    assert info.value.result.target_changed
    assert [(d.path, d.name) for d in info.value.result.unexpected] == [
        ((29,), "channelOutputMute")
    ]


def _approve(monkeypatch: pytest.MonkeyPatch, node: Node, name: str, value: jv.Var) -> object:
    from rodecaster_duo_mcp.safety import allowlist as allowlist_module
    from rodecaster_duo_mcp.safety.allowlist import AllowEntry

    # TEST-ONLY: swap the built-in allowlist (WriteGate only accepts its subsets).
    entry = AllowEntry("CHANNEL", name, Tier.T1, jv.type_name(value))
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", (entry,))
    return WriteGate().check(StateTree(node), WriteRequest((0,), name, value))


def test_verification_ignores_volatile_properties(monkeypatch: pytest.MonkeyPatch) -> None:
    before = Node(
        "R",
        {},
        [
            Node("CHANNEL", {"m": jv.VBool(False)}),
            Node("METER", {"meterLevelL": jv.VDouble.of(0)}),
        ],
    )
    after = before.copy()
    after.children[0].properties["m"] = jv.VBool(True)
    after.children[1].properties["meterLevelL"] = jv.VDouble.of(0.7)
    ok = _approve(monkeypatch, before, "m", jv.VBool(True))
    v = verify_write(before, after, ok)  # type: ignore[arg-type]
    assert v.ok
    assert [d.name for d in v.ignored] == ["meterLevelL"]


def test_verification_requires_the_target_to_change(monkeypatch: pytest.MonkeyPatch) -> None:
    # Review L-5: "already had that value" is not proof the device applied it.
    node = Node("R", {}, [Node("CHANNEL", {"m": jv.VBool(True)})])
    ok = _approve(monkeypatch, node, "m", jv.VBool(False))
    v = verify_write(node, node.copy(), ok)  # type: ignore[arg-type]
    assert not v.ok and not v.target_changed and not v.value_matches


def test_writer_pumps_pending_deltas_before_gating() -> None:
    w, t, _ = make_writer(dry_run=True)
    # A notification that the strip lost its source arrives just before the write.
    t.queue_message(ch.encode_change(ch.PropertyChanged((28,), "channelInputSource", jv.VInt(-1))))
    with pytest.raises(WriteRefusedError):
        w.write((28,), "channelOutputMute", jv.VBool(True))
