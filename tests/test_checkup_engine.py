"""Checkup engine (#25): rules framework, report, fix_status, run_checkup tool.

The production rule set is empty until #26 / #23, so these tests use
test-only rules on the sanitized Duo fw 1.7.7 fixture. No hardware.
"""

from __future__ import annotations

from typing import Any

import pytest
from mcp.client import Client

from rodecaster_mcp import handlers
from rodecaster_mcp.checkup import catalog, engine, kb
from rodecaster_mcp.checkup import rules as registry
from rodecaster_mcp.checkup.profile import ChannelUse, CheckupProfile
from rodecaster_mcp.checkup.rules import (
    ALL_MODELS,
    CheckContext,
    EvidenceRef,
    ManualFix,
    RawFinding,
    Rule,
    ToolFix,
)
from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.capabilities import DeviceIdentity, DeviceModel
from rodecaster_mcp.model.redaction import REDACTED
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from tests.test_mcp_server import Rig, call, call_error, make_server, rig_root

DRY = engine.FixPolicy(dry_run=True, read_only=False, write_tier=1)
LIVE = engine.FixPolicy(dry_run=False, read_only=False, write_tier=2)
DUO177 = DeviceIdentity(DeviceModel.DUO, 1, "", "1.7.7", "boardType")


def tree() -> StateTree:
    return StateTree(rig_root())


def _system(root: Node) -> Node:
    return next(c for c in root.children if c.type == "SYSTEM")


# --- test-only rules ---------------------------------------------------------------------------


def _muted_in_use(ctx: CheckContext) -> list[RawFinding]:
    out = []
    for c in ctx.channels:
        use = ctx.use(c)
        if use is not None and use.in_use and chans.is_muted(ctx.tree, c.path):
            out.append(
                RawFinding(
                    evidence=(EvidenceRef(c.path, "channelOutputMute"),),
                    fix=ToolFix("unmute_channel", {"channel": c.name}),
                    title=f"{c.name} is muted but in use",
                    channel=c.name,
                )
            )
    return out


MUTED = Rule(
    id="in-use-channel-muted",
    title="In-use channel is muted",
    severity="blocker",
    models=ALL_MODELS,
    needs_profile=True,
    check=_muted_in_use,
    kb_id="L1",
)
HPF = Rule(
    id="test-hpf-off",
    title="HPF off on Channel 1",
    severity="tip",
    models=ALL_MODELS | {DeviceModel.UNKNOWN},
    needs_profile=False,
    check=lambda ctx: [
        RawFinding(
            evidence=(EvidenceRef(ctx.channels[0].path, "hpfOn"),),
            fix=ToolFix(
                "set_processing", {"channel": "Channel 1", "processor": "hpf", "enabled": True}
            ),
        )
    ],
    source="console behaviour: test",
    why="test rule",
)
MANUAL = Rule(
    id="test-manual",
    title="Do something by hand",
    severity="warning",
    models=ALL_MODELS,
    needs_profile=False,
    check=lambda ctx: [RawFinding(evidence=(), fix=ManualFix(("Press the button",)))],
    source="console behaviour: test",
    why="test rule",
)


def _boom(ctx: CheckContext) -> list[RawFinding]:
    raise RuntimeError("rule bug")


BOOM = Rule("test-boom", "Broken", "tip", ALL_MODELS, False, _boom, source="x", why="x")
PRO2_ONLY = Rule(
    "test-pro2",
    "Pro II only",
    "tip",
    frozenset({DeviceModel.PRO2}),
    False,
    _boom,
    source="x",
    why="x",
)
WAITING = Rule(
    "test-waiting", "Pending", "tip", ALL_MODELS, False, _boom, source="x", why="x", pending="H8"
)
ALL = (HPF, MANUAL, MUTED, BOOM, PRO2_ONLY, WAITING)

HOST_ON_1 = CheckupProfile(
    show_type="interview",
    channels=[ChannelUse(channel="1", in_use=True, who="host", mic_type="dynamic")],
)


def _mute(t: StateTree, path: tuple[int, ...]) -> None:
    node = t.node_at(path)
    assert node is not None
    node.properties["channelOutputMute"] = jv.VBool(True)  # JUCE true = muted (rule 4)


# --- Rule and fix validation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"id": "Bad_Id"}, "kebab"),
        ({"severity": "info"}, "severity"),
        ({"models": frozenset()}, "models"),
        ({"title": " "}, "title"),
        ({"kb_id": None, "source": None}, "cite"),
        ({"kb_id": None, "source": "console behaviour: H3", "why": None}, "why"),
    ],
)
def test_rule_validation(kwargs: dict[str, Any], match: str) -> None:
    base: dict[str, Any] = {
        "id": "ok-rule",
        "title": "t",
        "severity": "tip",
        "models": ALL_MODELS,
        "needs_profile": False,
        "check": _boom,
        "kb_id": "L1",
    }
    with pytest.raises(ValueError, match=match):
        Rule(**(base | kwargs))


def test_rule_with_unknown_kb_id_is_rejected() -> None:
    with pytest.raises(KeyError, match="Z9"):
        Rule("ok-rule", "t", "tip", ALL_MODELS, False, _boom, kb_id="Z9")


def test_kb_rule_takes_why_from_the_entry() -> None:
    assert MUTED.reason() == kb.KB.get("L1").summary


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("mute_channel", {}),
        ("unmute_channel", {"channel": "1", "extra": 1}),
        ("set_processing", {"channel": "1", "processor": "hpf"}),
        ("set_processing", {"channel": "1", "processor": "reverb", "enabled": True}),
        ("resync", {"channel": "1"}),
    ],
)
def test_tool_fix_validation(tool: Any, args: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        ToolFix(tool, args)


def test_manual_fix_needs_steps() -> None:
    with pytest.raises(ValueError):
        ManualFix(())


def test_registered_rules_agree_with_the_knowledge_base() -> None:
    ids = [r.id for r in catalog.RULES]
    assert len(ids) == len(set(ids))
    for r in catalog.RULES:
        if r.kb_entry is not None:
            assert r.kb_entry.rule == r.id, f"{r.id} cites {r.kb_id}, whose rule is different"


# --- engine ----------------------------------------------------------------------------------


def test_without_profile_only_profile_free_rules_run() -> None:
    report = engine.run_checkup(tree(), None, DRY, rules=ALL)
    assert report.rules_run == ["test-hpf-off", "test-manual"]
    reasons = {s.rule: s.reason for s in report.skipped}
    assert reasons == {
        "in-use-channel-muted": "no_profile",
        "test-boom": "error",
        "test-pro2": "wrong_model",
        "test-waiting": "pending",
    }
    boom = next(s for s in report.skipped if s.rule == "test-boom")
    assert "rule bug" in boom.detail


def test_findings_are_ordered_and_numbered() -> None:
    t = tree()
    _mute(t, (26,))
    report = engine.run_checkup(t, HOST_ON_1, DRY, rules=ALL)
    assert [(f.id, f.rule, f.severity) for f in report.findings] == [
        ("F1", "in-use-channel-muted", "blocker"),
        ("F2", "test-manual", "warning"),
        ("F3", "test-hpf-off", "tip"),
    ]
    f1 = report.findings[0]
    assert f1.title == "Channel 1 is muted but in use" and f1.channel == "Channel 1"
    assert f1.why == kb.KB.get("L1").summary
    assert f1.source.kind == "rode_guide" and f1.source.kb_id == "L1"
    assert f1.source.url == kb.GUIDE_URLS["duo"]
    assert f1.fix is not None and f1.fix.tool == "unmute_channel"
    assert f1.fix.args == {"channel": "Channel 1"}
    assert report.findings[1].fix is not None and report.findings[1].fix.kind == "manual"
    assert report.findings[2].source.kind == "console_behaviour"


def test_unlisted_channels_are_unknown_not_unused() -> None:
    t = tree()
    _mute(t, (27,))  # Channel 2 is muted, but the profile doesn't mention it
    report = engine.run_checkup(t, HOST_ON_1, DRY, rules=(MUTED,))
    assert report.findings == []


def test_mute_evidence_never_shows_the_raw_bool() -> None:
    t = tree()
    _mute(t, (26,))
    report = engine.run_checkup(t, HOST_ON_1, DRY, rules=(MUTED,))
    ev = report.findings[0].evidence[0]
    assert ev.value == "muted" and ev.node_type == "CHANNEL" and ev.path == [26]


def test_secret_evidence_is_redacted() -> None:
    t = tree()
    node = t.node_at((26,))
    assert node is not None
    node.properties["wifiPassword"] = jv.VString("hunter2")
    leak = Rule(
        "test-leak",
        "t",
        "tip",
        ALL_MODELS,
        False,
        lambda ctx: [RawFinding(evidence=(EvidenceRef((26,), "wifiPassword"),))],
        source="x",
        why="x",
    )
    report = engine.run_checkup(t, None, DRY, rules=(leak,))
    assert report.findings[0].evidence[0].value == REDACTED
    assert "hunter2" not in report.model_dump_json()


def test_profile_channel_errors() -> None:
    bad = CheckupProfile(show_type="solo", channels=[ChannelUse(channel="Channel 99", in_use=True)])
    with pytest.raises(engine.ProfileError, match="Channel 99"):
        engine.run_checkup(tree(), bad, DRY, rules=())
    dup = CheckupProfile(
        show_type="solo",
        channels=[
            ChannelUse(channel="1", in_use=True),
            ChannelUse(channel="channel-1", in_use=False),
        ],
    )
    with pytest.raises(engine.ProfileError, match="twice"):
        engine.run_checkup(tree(), dup, DRY, rules=())


def test_advice_skips_entries_whose_rule_ran() -> None:
    no_rules = {a.kb_id for a in engine.run_checkup(tree(), HOST_ON_1, DRY, rules=()).advice}
    with_l1 = {a.kb_id for a in engine.run_checkup(tree(), HOST_ON_1, DRY, rules=(MUTED,)).advice}
    assert "L1" in no_rules and "L1" not in with_l1
    assert no_rules - with_l1 == {"L1"}


def test_advice_follows_model_and_show_type() -> None:
    duo = engine.run_checkup(tree(), None, DRY, rules=())
    assert "H6" in {a.kb_id for a in duo.advice}  # Duo headset
    assert duo.advice[0].severity == "blocker"
    solo = engine.run_checkup(tree(), CheckupProfile(show_type="solo"), DRY, rules=())
    assert "C1" not in {a.kb_id for a in solo.advice}  # call-in only

    t = tree()
    _system(t.root).properties["boardType"] = jv.VInt(7)  # unidentified console
    unknown = engine.run_checkup(t, None, DRY, rules=ALL)
    assert unknown.device.model == "unknown"
    assert "H6" not in {a.kb_id for a in unknown.advice}
    assert unknown.rules_run == ["test-hpf-off"]  # the only rule that opts in to UNKNOWN


def test_report_versions_and_profile_echo() -> None:
    report = engine.run_checkup(tree(), HOST_ON_1, DRY, rules=ALL)
    assert report.kb_version == kb.KB.version
    assert report.rules_version == registry.rules_version(ALL)
    assert report.rules_version != registry.rules_version(())
    assert report.profile_used is not None and report.profile_used["show_type"] == "interview"
    assert report.device.model == "RØDECaster Duo" and report.device.firmware == "1.7.7"


# --- fix_status mirrors the writer ------------------------------------------------------------

MUTE_FIX = ToolFix("mute_channel", {"channel": "Channel 1"})
COMP_FIX = ToolFix(
    "set_processing", {"channel": "Channel 1", "processor": "compressor", "enabled": True}
)


@pytest.mark.parametrize(
    ("fix", "ident", "policy", "status"),
    [
        (
            MUTE_FIX,
            DUO177,
            engine.FixPolicy(dry_run=False, read_only=True, write_tier=2),
            "unavailable",
        ),
        (
            COMP_FIX,
            DUO177,
            engine.FixPolicy(dry_run=False, read_only=False, write_tier=1),
            "unavailable",
        ),
        (MUTE_FIX, DUO177, DRY, "dry_run_only"),
        (MUTE_FIX, DUO177, LIVE, "live"),
        (COMP_FIX, DUO177, LIVE, "needs_owner_approval"),
        (
            MUTE_FIX,
            DeviceIdentity(DeviceModel.DUO, 1, "", "1.7.4", "boardType"),
            LIVE,
            "needs_owner_approval",
        ),
        (
            MUTE_FIX,
            DeviceIdentity(DeviceModel.PRO2, 0, "", "1.0.0", "boardType"),
            LIVE,
            "unavailable",
        ),
        (ToolFix("resync"), DUO177, LIVE, "live"),
    ],
)
def test_fix_status(
    fix: ToolFix, ident: DeviceIdentity, policy: engine.FixPolicy, status: str
) -> None:
    got, reason = engine.fix_status(fix, ident, policy)
    assert got == status
    assert (reason is None) == (status == "live")


def test_live_fix_is_accepted_and_approval_fix_refused_by_the_real_writer() -> None:
    rig = Rig()
    mgr = DeviceManager(dry_run=False, write_tier=2, transport_factory=rig.factory)
    try:
        ident = mgr.read(lambda t: handlers._identity(t))
        assert engine.fix_status(MUTE_FIX, ident, LIVE)[0] == "live"
        out = handlers.set_mute(mgr, "Channel 1", True)  # default hook: refuse_unverified
        assert out.sent and out.verified

        assert engine.fix_status(COMP_FIX, ident, LIVE)[0] == "needs_owner_approval"
        with pytest.raises(handlers.ApprovalNeededError):
            handlers.set_processing(mgr, "Channel 1", "compressor", True)
    finally:
        mgr.close()


# --- handler and MCP tool ---------------------------------------------------------------------


def test_handler_resyncs_a_stale_tree_once() -> None:
    rig = Rig()
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    try:
        mgr.read(lambda t: t.mark_stale("test"))
        report = handlers.run_checkup(mgr, None, read_only=False)
        assert report.resynced and not report.stale
        again = handlers.run_checkup(mgr, None, read_only=False)
        assert not again.resynced
    finally:
        mgr.close()
    assert rig.property_writes() == []


async def test_run_checkup_tool(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(catalog, "RULES", (MUTED, HPF))
    rig.root.children[26].properties["channelOutputMute"] = jv.VBool(True)
    server, _ = make_server(rig)
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        ann = tools["run_checkup"].annotations
        assert ann is not None and ann.read_only_hint is True
        report = await call(client, "run_checkup", {"profile": HOST_ON_1.model_dump()})
        assert [f["rule"] for f in report["findings"]] == ["in-use-channel-muted", "test-hpf-off"]
        assert {f["fix"]["status"] for f in report["findings"]} == {"dry_run_only"}
        bare = await call(client, "run_checkup")
        assert bare["rules_run"] == ["test-hpf-off"] and bare["profile_used"] is None
        err = await call_error(
            client,
            "run_checkup",
            {"profile": {"show_type": "solo", "channels": [{"channel": "9x", "in_use": True}]}},
        )
        assert "bad_profile" in err
    assert rig.property_writes() == []  # the checkup never writes


async def test_run_checkup_is_available_read_only(rig: Rig) -> None:
    server, _ = make_server(rig, read_only=True)
    async with Client(server) as client:
        report = await call(client, "run_checkup")
        assert report["findings"] == [] and "tree-stale" in report["rules_run"]
        assert report["advice"], "advice still comes back with no rules registered"


@pytest.fixture
def rig() -> Rig:
    return Rig()
