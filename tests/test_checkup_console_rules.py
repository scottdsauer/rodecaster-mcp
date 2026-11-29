"""Console-state checkup rules (#26): each rule fires on a hand-built tree and stays
quiet on its counterpart; snapshots on the Duo fixtures. No hardware."""

from __future__ import annotations

import pytest

from rodecaster_mcp.checkup import catalog, engine
from rodecaster_mcp.checkup import console_rules as cr
from rodecaster_mcp.checkup.profile import ChannelUse, CheckupProfile
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.schemas import CheckupReport
from tests import fixture_data as fx
from tests.test_mcp_server import rig_root

DRY = engine.FixPolicy(dry_run=True, read_only=False, write_tier=2)
CH1, CH2, CH3, MASTER = (26,), (27,), (28,), (34,)


def tree() -> StateTree:
    return StateTree(rig_root())


def setp(t: StateTree, path: tuple[int, ...], name: str, value: jv.Var) -> None:
    node = t.node_at(path)
    assert node is not None and name in node.properties, (path, name)
    node.properties[name] = value


def mute(t: StateTree, path: tuple[int, ...], muted: bool = True) -> None:
    setp(t, path, "channelOutputMute", jv.VBool(muted))  # JUCE true = muted (rule 4)


def system(t: StateTree) -> Node:
    return next(c for c in t.root.children if c.type == "SYSTEM")


def run(t: StateTree, profile: CheckupProfile | None = None) -> CheckupReport:
    return engine.run_checkup(t, profile, DRY)


def rules_found(report: CheckupReport) -> list[tuple[str, str | None]]:
    return [(f.rule, f.channel) for f in report.findings]


def profile(*uses: tuple[str, bool], show: str = "interview") -> CheckupProfile:
    return CheckupProfile(
        show_type=show,  # type: ignore[arg-type]
        channels=[ChannelUse(channel=c, in_use=u, who="host" if u else None) for c, u in uses],
    )


# --- registry ---------------------------------------------------------------------------------


def test_registry_holds_the_first_rule_set() -> None:
    assert {r.id for r in catalog.RULES} == {
        "in-use-channel-muted",
        "unused-channel-live",
        "strip-live-without-source",
        "processing-bypassed",
        "firmware-untested",
        "tree-stale",
    }


def test_mute_reading_rules_run_on_the_duo_only() -> None:
    # Pro II polarity is unverified (CLAUDE.md rule 4): never judge its mutes yet.
    for rule in (cr.IN_USE_CHANNEL_MUTED, cr.UNUSED_CHANNEL_LIVE, cr.STRIP_LIVE_WITHOUT_SOURCE):
        assert rule.models == cr.DUO_ONLY, rule.id


def test_pro2_skips_duo_only_rules() -> None:
    t = tree()
    system(t).properties["boardType"] = jv.VInt(0)  # Pro II
    report = run(t, profile(("1", True)))
    skipped = {s.rule: s.reason for s in report.skipped}
    assert skipped == {r.id: "wrong_model" for r in catalog.RULES if r.models == cr.DUO_ONLY}
    assert [f.rule for f in report.findings] == ["firmware-untested"]  # Pro II: none tested


# --- in-use-channel-muted ---------------------------------------------------------------------


def test_in_use_channel_muted_fires() -> None:
    t = tree()
    mute(t, CH1)
    report = run(t, profile(("Channel 1", True)))
    f = report.findings[0]
    assert (f.rule, f.severity, f.channel) == ("in-use-channel-muted", "blocker", "Channel 1")
    assert f.title == "Channel 1 (host) is in use but muted"
    assert f.fix is not None and (f.fix.tool, f.fix.args) == (
        "unmute_channel",
        {"channel": "Channel 1"},
    )
    assert f.evidence[0].value == "muted"
    assert f.source.kb_id == "L1"


def test_in_use_channel_muted_quiet() -> None:
    t = tree()
    mute(t, CH2)  # muted, but the profile doesn't mention it (unknown, not in use)
    assert rules_found(run(t, profile(("1", True)))) == []
    mute(t, CH1)
    assert rules_found(run(t, profile(("1", False)))) == []  # muted and not in use: correct


# --- unused-channel-live ----------------------------------------------------------------------


def test_unused_channel_live_fires() -> None:
    report = run(tree(), profile(("1", True), ("2", False)))
    assert rules_found(report) == [("unused-channel-live", "Channel 2")]
    f = report.findings[0]
    assert f.fix is not None and f.fix.tool == "mute_channel" and f.evidence[0].value == "unmuted"


def test_unused_channel_live_quiet() -> None:
    t = tree()
    mute(t, CH2)
    assert rules_found(run(t, profile(("1", True), ("2", False)))) == []
    assert rules_found(run(tree(), None)) == []  # no profile: nothing is assumed unused


def test_master_strip_is_never_flagged() -> None:
    t = tree()
    mute(t, MASTER)
    assert rules_found(run(t, profile(("9", True)))) == []
    assert rules_found(run(tree(), profile(("9", False)))) == []


# --- strip-live-without-source ----------------------------------------------------------------


def test_strip_live_without_source_fires() -> None:
    t = tree()
    setp(t, CH3, "channelInputSource", jv.VInt(-1))
    report = run(t)
    assert rules_found(report) == [("strip-live-without-source", "Channel 3")]
    ev = {e.property: e.value for e in report.findings[0].evidence}
    assert ev == {"channelInputSource": -1, "channelOutputMute": "unmuted"}


def test_strip_live_without_source_quiet() -> None:
    t = tree()
    setp(t, CH3, "channelInputSource", jv.VInt(-1))
    mute(t, CH3)
    assert rules_found(run(t)) == []
    t = tree()
    setp(t, CH3, "channelInputSource", jv.VInt(-1))
    assert rules_found(run(t, profile(("3", True)))) == []  # the user says it's in use


# --- processing-bypassed ----------------------------------------------------------------------


def test_processing_bypassed_fires() -> None:
    t = tree()
    setp(t, CH1, "channelBypassProcessing", jv.VBool(True))
    setp(t, CH1, "compressorOn", jv.VBool(True))
    setp(t, CH1, "hpfOn", jv.VBool(True))
    report = run(t)
    assert rules_found(report) == [("processing-bypassed", "Channel 1")]
    f = report.findings[0]
    assert [e.property for e in f.evidence] == ["channelBypassProcessing", "hpfOn", "compressorOn"]
    assert f.fix is not None and f.fix.args == {
        "channel": "Channel 1",
        "processor": "bypass_processing",
        "enabled": False,
    }
    assert f.fix.status == "dry_run_only"


@pytest.mark.parametrize("case", ["bypass-only", "blocks-not-bypassed", "not-in-use"])
def test_processing_bypassed_quiet(case: str) -> None:
    t = tree()
    if case != "blocks-not-bypassed":
        setp(t, CH1, "channelBypassProcessing", jv.VBool(True))
    if case != "bypass-only":
        setp(t, CH1, "compressorOn", jv.VBool(True))
    prof = profile(("1", False)) if case == "not-in-use" else None
    assert "processing-bypassed" not in {f.rule for f in run(t, prof).findings}


# --- firmware-untested ------------------------------------------------------------------------


def test_firmware_untested_fires() -> None:
    t = tree()
    system(t).properties["systemFirmwareVersion"] = jv.VString("1.8.0-beta")
    report = run(t)
    assert rules_found(report) == [("firmware-untested", None)]
    f = report.findings[0]
    assert f.title == "Firmware 1.8.0-beta is untested with this server"
    assert f.fix is not None and f.fix.kind == "manual"
    assert f.fix.steps is not None and "1.7.4, 1.7.7" in f.fix.steps[0]
    assert {e.property: e.value for e in f.evidence}["systemFirmwareVersion"] == "1.8.0-beta"


def test_firmware_untested_on_an_unidentified_console() -> None:
    t = tree()
    system(t).properties["boardType"] = jv.VInt(9)
    report = run(t)
    assert [f.title for f in report.findings] == ["The console model couldn't be identified"]


def test_firmware_untested_quiet() -> None:
    assert rules_found(run(tree())) == []  # 1.7.7 is tested


# --- tree-stale -------------------------------------------------------------------------------


def test_tree_stale_fires() -> None:
    t = tree()
    t.mark_stale("structural change ChildAdded")
    report = run(t)
    assert rules_found(report) == [("tree-stale", None)]
    f = report.findings[0]
    assert "ChildAdded" in f.title
    assert f.fix is not None and f.fix.tool == "resync" and f.fix.status == "live"
    assert report.stale


def test_tree_stale_quiet() -> None:
    assert rules_found(run(tree())) == []


# --- snapshots --------------------------------------------------------------------------------


def _fixture_tree(body: bytes) -> StateTree:
    frame = ch.decode_change(body)
    assert isinstance(frame, ch.FullSync)
    return StateTree(frame.root)


def snapshot(report: CheckupReport) -> list[tuple[str, str, str | None]]:
    return [(f.rule, f.severity, f.channel) for f in report.findings]


def test_snapshot_duo177_fixture() -> None:
    t = _fixture_tree(fx.duo177_body())
    bare = run(t)
    assert snapshot(bare) == []
    assert bare.rules_run == [
        "tree-stale",
        "firmware-untested",
        "strip-live-without-source",
        "processing-bypassed",
    ]
    assert {s.rule: s.reason for s in bare.skipped} == {
        "in-use-channel-muted": "no_profile",
        "unused-channel-live": "no_profile",
    }
    described = run(t, profile(("1", True), ("2", True), ("3", False), ("4", False)))
    assert snapshot(described) == [
        ("unused-channel-live", "warning", "Channel 3"),
        ("unused-channel-live", "warning", "Channel 4"),
    ]


def test_snapshot_duo174_fixture() -> None:
    report = run(_fixture_tree(fx.full_sync_body()))
    assert report.device.firmware == "1.7.4" and report.device.firmware_tested
    assert snapshot(report) == SNAPSHOT_174


SNAPSHOT_174: list[tuple[str, str, str | None]] = []
"""Yeradon's Duo 1.7.4 dump, no profile. Its values are zeroed (every strip on
source 0, unmuted, not bypassed), so no profile-free rule fires; the snapshot
pins that the rule set runs cleanly on the older layout."""


def test_advice_drops_entries_covered_by_a_rule_that_ran() -> None:
    report = run(tree(), profile(("1", True)))
    kb_ids = {a.kb_id for a in report.advice}
    assert {"L1", "R1", "P1", "F2", "F3"}.isdisjoint(kb_ids)  # their rules ran
    assert {"L3", "S5", "G1"} <= kb_ids  # host-not-on-channel-1 isn't written yet; G1 is advice
