"""Restore planning (#102): what a restore would write, fold, or leave by hand."""

from __future__ import annotations

from dataclasses import replace

import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import ToolError

from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.safety.allowlist import Tier
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.snapshot import handlers as snap_handlers
from rodecaster_mcp.snapshot.capture import capture
from rodecaster_mcp.snapshot.restore import make_plan, to_var
from tests.test_mcp_server import Rig, _verified_allowlist, call, call_error, make_server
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


# --- tools ---------------------------------------------------------------------------------


def _hand_change(
    rig: Rig, mgr: DeviceManager, path: tuple[int, ...], name: str, value: jv.Var
) -> None:
    """Change the simulated console 'by hand'; the server sees it after a resync."""
    rig.root.children[path[0]].properties[name] = value
    mgr.read(lambda tree: tree.mark_stale("hand change"))


async def test_plan_then_dry_run_restore_sends_nothing() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        assert plan["write_count"] == 1 and plan["plan_id"]
        assert plan["writes"][0]["summary"] == "Channel 1 hpfOn: True -> False"
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert out["dry_run"] is True and out["failed"] is None
    assert [s["sent"] for s in out["done"]] == [False]
    assert rig.property_writes() == []


async def test_real_restore_of_a_verified_mute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        await call(c, "mute_channel", {"channel": "Channel 1"})
        plan = await call(c, "plan_restore")
        assert [w["summary"] for w in plan["writes"]] == [
            "Channel 1 channelOutputMute: muted -> unmuted"
        ]
        assert plan["follow_count"] == 13
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert out["done"][0]["sent"] is True and out["done"][0]["verified"] is True
        assert out["auto_snapshot"] is not None
        listed = await call(c, "list_snapshots")
    assert rig.root.children[26].properties["channelOutputMute"] == jv.VBool(False)
    labels = [s["label"] for s in listed["snapshots"]]
    assert "auto: before restore_snapshot" in labels and "auto: before mute_channel" in labels


async def test_stale_plan_is_refused() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(False))  # back by hand...
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))  # ...and changed again: fine
        ok = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert ok["failed"] is None
        _hand_change(rig, mgr, (26,), "channelInputSource", jv.VInt(5))  # not in the plan: fine
        rig.root.children[26].properties["hpfOn"] = jv.VInt(7)  # type changed: stale
        mgr.read(lambda tree: tree.mark_stale("x"))
        err = await call_error(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert "stale_plan" in err and "Nothing was sent" in err


async def test_unknown_plan_is_refused() -> None:
    server, _ = make_server(Rig())
    async with Client(server) as c:
        assert "unknown_plan" in await call_error(c, "restore_snapshot", {"plan_id": "nope"})


async def test_restore_stops_at_the_first_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    calls: list[tuple[int, ...]] = []
    real = snap_handlers.handlers.restore_property

    def flaky(m: object, path: tuple[int, ...], name: str, target: object) -> object:
        calls.append(path)
        if len(calls) == 2:
            raise ToolError("write refused [boom]: test")
        return real(m, path, name, target)  # type: ignore[arg-type]

    monkeypatch.setattr(snap_handlers.handlers, "restore_property", flaky)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        for p in (26, 27, 28):
            _hand_change(rig, mgr, (p,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert len(out["done"]) == 1
    assert out["failed"]["summary"] == "Channel 2 hpfOn: True -> False"
    assert "boom" in out["failed"]["message"]
    assert out["not_attempted"] == ["Channel 3 hpfOn: True -> False"]


async def test_refused_plan_has_no_plan_id() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        rig.root.children[253].children.pop()  # a pad removed: structure changed
        mgr.read(lambda tree: tree.mark_stale("x"))
        plan = await call(c, "plan_restore")
    assert plan["plan_id"] is None and "added or removed" in plan["refused"]


async def test_restore_tool_is_absent_when_read_only() -> None:
    server, _ = make_server(Rig(), read_only=True)
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert "plan_restore" in names and "restore_snapshot" not in names
