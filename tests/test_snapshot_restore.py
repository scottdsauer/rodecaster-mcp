"""Restore planning (#102): what a restore would write, fold, or leave by hand."""

from __future__ import annotations

from dataclasses import replace

from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import Tier
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.snapshot.capture import capture
from rodecaster_mcp.snapshot.restore import make_plan, to_var
from tests.test_snapshot import T0, _set, _sources, _tree

T1 = WriteGate(max_tier=Tier.T1)
T3 = WriteGate(max_tier=Tier.T3)


def test_tier1_setting_is_planned_back_to_the_snapshot_value() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert plan.refused is None
    [w] = plan.writes
    assert (w.path, w.name, w.target, w.current) == ((26,), "hpfOn", False, True)
    assert w.tier == 1 and w.hardware_verified is True
    assert w.change.restore_summary == "Channel 1 hpfOn: True -> False"
    assert plan.by_hand == [] and plan.follows == []


def test_higher_tier_is_by_hand_at_tier1_and_planned_at_tier3() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfFrequency", jv.VDouble.of(0.6670458912849426))
    [hand] = make_plan(snap, tree, T1).by_hand
    assert "tier" in hand.reason
    [w] = make_plan(snap, tree, T3).writes
    assert w.tier == 3 and w.hardware_verified is False
    assert w.change.restore_summary == "Channel 1 hpfFrequency: 100.1 Hz -> 70.0 Hz"


def test_not_allowlisted_is_by_hand() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelInputSource", jv.VInt(5))
    plan = make_plan(snap, tree, T3)
    assert plan.writes == []
    [hand] = plan.by_hand
    assert hand.change.name == "channelInputSource"


def test_strip_mute_folds_its_linked_mix_sends() -> None:
    tree = _tree()
    _sources(tree, ch1=0)
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelOutputMute", jv.VBool(True))
    for cell in range(55, 68):
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    plan = make_plan(snap, tree, T3)
    [w] = plan.writes
    assert w.change.restore_summary == "Channel 1 channelOutputMute: muted -> unmuted"
    assert [c.path for c in plan.follows] == [(cell,) for cell in range(55, 68)]
    assert plan.by_hand == []


def test_other_firmware_is_refused() -> None:
    tree = _tree()
    snap = replace(capture(tree, now=T0), firmware="1.7.4")
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert plan.refused is not None and "1.7.4" in plan.refused
    assert plan.writes == [] and plan.by_hand == []


def test_structure_change_is_refused() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    snap = replace(snap, nodes={p: n for p, n in snap.nodes.items() if p != (253, 0)})
    plan = make_plan(snap, tree, T1)
    assert plan.refused is not None and "added or removed" in plan.refused


def test_mutes_go_first_and_plan_id_is_stable() -> None:
    tree = _tree()
    _sources(tree, ch1=0)
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    _set(tree, (27,), "hpfOn", jv.VBool(True))
    _set(tree, (26,), "channelOutputMute", jv.VBool(True))
    for cell in range(55, 68):
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    a, b = make_plan(snap, tree, T1), make_plan(snap, tree, T1)
    assert [(w.path, w.name) for w in a.writes] == [
        ((26,), "channelOutputMute"),
        ((26,), "hpfOn"),
        ((27,), "hpfOn"),
    ]
    assert a.plan_id == b.plan_id and len(a.plan_id) == 12


def test_to_var_only_builds_matching_types() -> None:
    assert to_var(jv.VBool(False), True) == jv.VBool(True)
    assert to_var(jv.VInt(1), 3) == jv.VInt(3)
    assert to_var(jv.VDouble.of(0.5), 1) == jv.VDouble.of(1.0)
    assert to_var(jv.VInt(1), True) is None
    assert to_var(jv.VString("a"), "b") is None
    assert to_var(None, 1) is None
