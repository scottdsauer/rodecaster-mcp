"""Restore planning (#102): what a restore would write, fold, or leave by hand."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import ToolError

from rodecaster_mcp import server as server_module
from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.safety.allowlist import Tier
from rodecaster_mcp.safety.gate import WriteGate, WriteRefusedError, WriteRequest
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot import handlers as snap_handlers
from rodecaster_mcp.snapshot.capture import capture, check_label
from rodecaster_mcp.snapshot.restore import make_plan, to_var
from tests.test_elicit_approval import Owner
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


def test_by_hand_strip_mute_folds_its_unmapped_sends() -> None:
    # Desk session 2026-12-07: Channel 2 (source 19, wireless) can't be written
    # (unmapped mix row, H8), so its mute is by hand; the 12 linked sends it
    # moved go back with it and must not be listed as 12 more chores.
    tree = _tree()
    _sources(tree, ch1=0, ch2=19)
    snap = capture(tree, now=T0)
    _set(tree, (27,), "channelOutputMute", jv.VBool(True))
    cells = (*range(380, 384), *range(385, 393))
    for cell in cells:
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert plan.writes == []
    [hand] = plan.by_hand
    assert hand.change.restore_summary == "Channel 2 channelOutputMute: muted -> unmuted"
    assert "12 linked mix sends follow it" in hand.reason
    assert [c.path for c in plan.follows] == [(cell,) for cell in cells]


class _RefuseStripMutes(WriteGate):
    def check(self, tree: Any, req: WriteRequest, **kw: Any) -> Any:
        if req.name == "channelOutputMute":
            raise WriteRefusedError("polarity", "stand-in refusal")
        return super().check(tree, req, **kw)


def test_by_hand_mapped_strip_mute_folds_its_linked_sends() -> None:
    # A mapped strip mute the gate refuses (e.g. polarity unverified on a new
    # firmware) still owns its linked sends.
    tree = _tree()
    _sources(tree, ch1=0)
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelOutputMute", jv.VBool(True))
    for cell in range(55, 68):
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    plan = make_plan(snap, tree, _RefuseStripMutes(max_tier=Tier.T3))
    [hand] = plan.by_hand
    assert hand.change.name == "channelOutputMute"
    assert "13 linked mix sends follow it" in hand.reason
    assert [c.path for c in plan.follows] == [(cell,) for cell in range(55, 68)]


def test_screen_navigation_is_listed_apart_not_as_by_hand() -> None:
    # Desk session 2026-12-07: opening Channel 1 on the touchscreen to switch
    # its HPF off also moved these two SYSTEM properties.
    tree = _tree()
    system = next(i for i, n in enumerate(tree.root.children) if n.type == "SYSTEM")
    _set(tree, (system,), "systemChannelSelected", jv.VInt(-1))
    _set(tree, (system,), "assignableMeterSource", jv.VInt(0))
    snap = capture(tree, now=T0)
    _set(tree, (system,), "systemChannelSelected", jv.VInt(0))
    _set(tree, (system,), "assignableMeterSource", jv.VInt(2))
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert [w.name for w in plan.writes] == ["hpfOn"]
    assert plan.by_hand == []
    assert sorted(c.name for c in plan.screen) == ["assignableMeterSource", "systemChannelSelected"]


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

    def flaky(
        m: object, path: tuple[int, ...], name: str, target: object, recovery: object = None
    ) -> object:
        calls.append(path)
        if len(calls) == 2:
            raise ToolError("write refused [boom]: test")
        return real(m, path, name, target, recovery)  # type: ignore[arg-type]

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


# --- final review fixes ------------------------------------------------------------------

HPF_100HZ = jv.VDouble.of(0.6670458912849426)


def _two_step_rig(rig: Rig, mgr: DeviceManager) -> None:
    """A verified strip mute, then an unverified tier-3 HPF frequency, both by hand."""
    _hand_change(rig, mgr, (26,), "channelOutputMute", jv.VBool(True))
    _hand_change(rig, mgr, (26,), "hpfFrequency", HPF_100HZ)


def _approval_server(rig: Rig, approval: str) -> tuple[Any, DeviceManager]:
    s = Settings(dry_run=False, write_tier=3, approval=approval)
    mgr = DeviceManager(dry_run=False, write_tier=3, transport_factory=rig.factory)
    return build_server(s, manager=mgr), mgr


async def test_approval_after_sent_writes_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, mgr = _approval_server(rig, "off")
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _two_step_rig(rig, mgr)
        plan = await call(c, "plan_restore")
        assert plan["write_count"] == 2 and plan["needs_approval"] == 1
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert [s["sent"] for s in out["done"]] == [True]
        assert out["failed"] is None
        pending = out["awaiting_approval"]
        assert pending["summary"].startswith("Channel 1 hpfFrequency")
        assert "not_hardware_verified" in pending["message"]
        assert out["message"].startswith("1 restored; Channel 1 hpfFrequency")
        assert "same plan_id" in out["message"] and "Nothing was sent" not in out["message"]
        assert len(rig.property_writes()) == 1
        # Again: the mute is a no-op, so nothing was sent and the approval error surfaces.
        err = await call_error(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert "not_hardware_verified" in err
    assert len(rig.property_writes()) == 1


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_approve_then_resume_completes_the_restore(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, mgr = _approval_server(rig, "elicit")
    owner = Owner()
    async with Client(server, elicitation_callback=owner, mode=mode) as c:
        await call(c, "take_snapshot")
        _two_step_rig(rig, mgr)
        plan = await call(c, "plan_restore")
        first = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert first["awaiting_approval"] is not None and owner.prompts == []
        assert first["auto_snapshot"] is not None
        second = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert len(owner.prompts) == 1 and "hpfFrequency" in owner.prompts[0]
    assert second["failed"] is None and second["awaiting_approval"] is None
    assert second["auto_snapshot"] == first["auto_snapshot"]  # one forced snapshot per plan
    mute, hpf = second["done"]
    assert mute["noop"] is True and mute["sent"] is False and mute["owner_approved"] is False
    assert hpf["sent"] is True and hpf["verified"] is True and hpf["owner_approved"] is True
    assert first["done"][0]["owner_approved"] is False  # verified: no approval needed
    assert [f.name for f in rig.property_writes()] == ["channelOutputMute", "hpfFrequency"]
    restored = rig.root.children[26].properties["hpfFrequency"]
    assert restored == Rig().root.children[26].properties["hpfFrequency"] != HPF_100HZ


async def test_structure_change_after_planning_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, mgr = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        _hand_change(rig, mgr, (26,), "channelOutputMute", jv.VBool(True))
        plan = await call(c, "plan_restore")
        assert plan["plan_id"]
        rig.root.children[253].children.pop()  # a pad removed after planning
        mgr.read(lambda tree: tree.mark_stale("x"))
        err = await call_error(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        listed = await call(c, "list_snapshots")
    assert "stale_plan" in err and "added or removed" in err and "Nothing was sent" in err
    assert rig.property_writes() == []
    assert [s["label"] for s in listed["snapshots"]] == ["before"]  # no auto snapshot


def test_check_plan_refuses_a_node_whose_type_changed() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert snap_handlers._check_plan(plan)(tree) == []
    [w] = plan.writes
    moved = replace(w, change=replace(w.change, node_type="MIX"))
    stale = snap_handlers._check_plan(replace(plan, writes=[moved]))(tree)
    assert stale == ["Channel 1 hpfOn: True -> False (the item there changed)"]


async def test_hand_change_back_still_takes_the_forced_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, mgr = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        _hand_change(rig, mgr, (26,), "channelOutputMute", jv.VBool(True))
        plan = await call(c, "plan_restore")
        _hand_change(rig, mgr, (26,), "channelOutputMute", jv.VBool(False))  # back by hand
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert out["auto_snapshot"] is not None
        assert [s["noop"] for s in out["done"]] == [True]
        again = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        listed = await call(c, "list_snapshots")
    assert again["auto_snapshot"] == out["auto_snapshot"]
    labels = [s["label"] for s in listed["snapshots"]]
    assert labels.count("auto: before restore_snapshot") == 1
    assert rig.property_writes() == []


async def test_reissued_plan_id_takes_a_fresh_forced_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        snap = await call(c, "take_snapshot", {"label": "before"})
        sid = snap["id"]
        await call(c, "mute_channel", {"channel": "Channel 1"})
        plan1 = await call(c, "plan_restore", {"snapshot_id": sid})
        out1 = await call(c, "restore_snapshot", {"plan_id": plan1["plan_id"]})
        assert out1["auto_snapshot"] is not None
        await call(c, "mute_channel", {"channel": "Channel 1"})  # inside the burst window
        plan2 = await call(c, "plan_restore", {"snapshot_id": sid})
        assert plan2["plan_id"] == plan1["plan_id"]
        out2 = await call(c, "restore_snapshot", {"plan_id": plan2["plan_id"]})
        assert out2["auto_snapshot"] is not None
        listed = await call(c, "list_snapshots")
    labels = [s["label"] for s in listed["snapshots"]]
    assert labels.count("auto: before restore_snapshot") == 2
    assert labels.count("auto: before mute_channel") == 1  # burst hook only fired once


async def test_sent_but_unverified_step_is_reported_as_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, mgr = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "channelOutputMute", jv.VBool(True))
        _hand_change(rig, mgr, (27,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        rig.device.ignore_writes = True  # the console drops the write
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    failed = out["failed"]
    assert failed["sent"] is True and failed["verified"] is False
    assert "write SENT but not verified [verification_failed]" in failed["message"]
    assert "SENT" in out["message"] and "Nothing was sent" not in out["message"]
    assert out["done"] == [] and out["not_attempted"] == ["Channel 2 hpfOn: True -> False"]
    assert len(rig.property_writes()) == 1


def test_sent_not_verified_error_is_a_tool_error() -> None:
    assert issubclass(snap_handlers.handlers.SentNotVerifiedError, ToolError)


async def test_limit_never_truncates_the_writes() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        _hand_change(rig, mgr, (27,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore", {"limit": 1})
        assert plan["plan_id"] and len(plan["writes"]) == 2 and plan["truncated"] is False
        _hand_change(rig, mgr, (26,), "channelInputSource", jv.VInt(5))
        _hand_change(rig, mgr, (27,), "channelInputSource", jv.VInt(5))
        plan = await call(c, "plan_restore", {"limit": 1})
    assert len(plan["writes"]) == 2 and plan["by_hand_count"] == 2
    assert len(plan["by_hand"]) == 1 and plan["truncated"] is True


async def test_read_only_plan_says_restore_is_unavailable() -> None:
    rig = Rig()
    server, mgr = make_server(rig, read_only=True)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
    assert "read-only" in plan["message"] and "call restore_snapshot" not in plan["message"]
    assert "not available with RCD_READ_ONLY" in server_module.INSTRUCTIONS


def test_user_labels_cannot_use_the_auto_prefix() -> None:
    check_label("auto: before mute_channel")  # automatic snapshots may
    for label in ("auto: mine", "AUTO: mine", "Auto: x"):
        with pytest.raises(ValueError, match="automatic"):
            check_label(label, user=True)
    check_label("autotune check", user=True)


async def test_take_snapshot_refuses_an_auto_label() -> None:
    server, _ = make_server(Rig())
    async with Client(server) as c:
        err = await call_error(c, "take_snapshot", {"label": "Auto: before show"})
        listed = await call(c, "list_snapshots")
    assert "bad_label" in err and listed["snapshots"] == []


# --- the recovery exception (spec §5) -----------------------------------------------------


def test_recovery_plans_non_allowlisted_and_higher_tier_settings() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelDepth", jv.VDouble.of(0.75))  # not allowlisted
    _set(tree, (26,), "hpfFrequency", jv.VDouble.of(0.6670458912849426))  # tier 3
    plain = make_plan(snap, tree, T1)
    assert plain.writes == [] and len(plain.by_hand) == 2
    plan = make_plan(snap, tree, T1, recovery=True)
    assert plan.by_hand == []
    by_name = {w.name: w for w in plan.writes}
    depth, hpf = by_name["channelDepth"], by_name["hpfFrequency"]
    assert depth.recovery is not None and depth.allowlisted is False
    assert depth.recovery.value == depth.target and depth.recovery.snapshot_id == snap.id
    assert hpf.recovery is not None and hpf.allowlisted is True
    assert not depth.hardware_verified and not hpf.hardware_verified
    assert plan.plan_id != plain.plan_id


def test_recovery_still_refuses_non_settings_with_both_reasons() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelInputSource", jv.VInt(5))  # denylisted: leaks ungated audio
    inputs = next(i for i, n in enumerate(tree.root.children) if n.type == "INPUTSOURCE")
    _set(tree, (inputs,), "inputId", jv.VInt(99))  # identity: never recovered
    plan = make_plan(snap, tree, T1, recovery=True)
    assert plan.writes == []
    reasons = {h.change.name: h.reason for h in plan.by_hand}
    assert "recovery: write refused [denylisted]" in reasons["channelInputSource"]
    assert "not_allowlisted" in reasons["inputId"]
    assert "recovery: write refused [not_recoverable]" in reasons["inputId"]


def test_recovery_still_folds_sends_under_a_by_hand_strip_mute() -> None:
    # Channel 2 (source 19): with recovery on, its 12 mixMute cells (tier 3,
    # allowlisted) become writable, but the strip mute is still refused (no
    # mapped cascade, rule 4). They must follow it, never be written one by one.
    tree = _tree()
    _sources(tree, ch1=0, ch2=19)
    snap = capture(tree, now=T0)
    _set(tree, (27,), "channelOutputMute", jv.VBool(True))
    cells = (*range(380, 384), *range(385, 393))
    for cell in cells:
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    plan = make_plan(snap, tree, T1, recovery=True)
    assert plan.writes == []
    [hand] = plan.by_hand
    assert "invalid_value" in hand.reason and "12 linked mix sends follow it" in hand.reason
    assert [c.path for c in plan.follows] == [(cell,) for cell in cells]


async def test_recovery_restore_asks_the_owner_with_a_code_and_verifies() -> None:
    rig = Rig()
    s = Settings(dry_run=False, approval="elicit")
    mgr = DeviceManager(dry_run=False, write_tier=1, transport_factory=rig.factory)
    server = build_server(s, manager=mgr)
    owner = Owner()
    async with Client(server, elicitation_callback=owner) as c:
        await call(c, "take_snapshot", {"label": "before show"})
        _hand_change(rig, mgr, (26,), "channelDepth", jv.VDouble.of(0.75))
        plain = await call(c, "plan_restore")
        assert plain["write_count"] == 0 and plain["by_hand_count"] == 1
        plan = await call(c, "plan_restore", {"recovery": True})
        [item] = plan["writes"]
        assert item["recovery"] is True and item["allowlisted"] is False
        assert "recovery exception" in plan["message"]
        assert rig.property_writes() == []
        # Nothing sent yet, so the owner is asked inside this call.
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        listed = await call(c, "list_snapshots")
    # #110: the handler re-runs after the approval; it still reports the snapshot.
    [auto] = [x["id"] for x in listed["snapshots"] if x["label"].startswith("auto: before restore")]
    assert out["auto_snapshot"] == auto
    [prompt] = owner.prompts
    assert "channelDepth" in prompt and "NOT on the allowlist" in prompt
    [step] = out["done"]
    assert step["sent"] and step["verified"] and step["owner_approved"]
    assert (
        rig.root.children[26].properties["channelDepth"]
        == Rig().root.children[26].properties["channelDepth"]
    )


async def test_recovery_restore_is_refused_without_approval_mode() -> None:
    rig = Rig()
    s = Settings(dry_run=False, approval="off")
    mgr = DeviceManager(dry_run=False, write_tier=1, transport_factory=rig.factory)
    server = build_server(s, manager=mgr)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "channelDepth", jv.VDouble.of(0.75))
        plan = await call(c, "plan_restore", {"recovery": True})
        err = await call_error(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert "not_hardware_verified" in err and rig.property_writes() == []


async def test_recovery_restore_with_the_wrong_code_sends_nothing() -> None:
    rig = Rig()
    s = Settings(dry_run=False, approval="elicit")
    mgr = DeviceManager(dry_run=False, write_tier=1, transport_factory=rig.factory)
    server = build_server(s, manager=mgr)
    owner = Owner(code="00000")  # never a valid 4-digit code
    async with Client(server, elicitation_callback=owner) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "channelDepth", jv.VDouble.of(0.75))
        plan = await call(c, "plan_restore", {"recovery": True})
        await call_error(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert len(owner.prompts) == 1 and rig.property_writes() == []


async def test_binary_change_is_by_hand_not_a_crash() -> None:
    """A changed binary property (the encoder's knob counter, desk 2026-12-07) is
    stored as a dict in the snapshot; planning used it as a set key and crashed."""
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        _hand_change(rig, mgr, (4,), "encoderSignal", jv.VBinary(bytes.fromhex("0105")))
        plan = await call(c, "plan_restore")
    assert plan["write_count"] == 1
    assert [h["property"] for h in plan["by_hand"]] == ["encoderSignal"]


def test_check_plan_ignores_float_jitter() -> None:
    """#139: the planned property re-stored as a slightly different double is not stale."""
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfFrequency", jv.VDouble.of(0.6670458912849426))
    plan = make_plan(snap, tree, T3)
    [w] = [w for w in plan.writes if w.name == "hpfFrequency"]
    _set(tree, (26,), "hpfFrequency", jv.VDouble.of(0.6670461297035217))
    assert snap_handlers._check_plan(plan)(tree) == []
    _set(tree, (26,), "hpfFrequency", jv.VDouble.of(0.7))
    assert snap_handlers._check_plan(plan)(tree) == [w.change.restore_summary]
