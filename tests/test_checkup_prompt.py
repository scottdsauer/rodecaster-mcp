"""Checkup prompt and MCP integration (#27). No hardware.

The end-to-end tests run the production rule catalog through the MCP client and
then call the fix a finding names, exactly as the prompt tells the assistant to,
so the report's fix.status is checked against what the server really does.
"""

from __future__ import annotations

from typing import Any

import pytest
from mcp.client import Client

from rodecaster_mcp.protocol import juce_var as jv
from tests.test_mcp_server import Rig, call, call_error, make_server

HOST_ON_1: dict[str, Any] = {
    "show_type": "interview",
    "channels": [{"channel": "Channel 1", "in_use": True, "who": "host", "mic_type": "dynamic"}],
}
MIC1 = 26  # CHANNEL[26] = Channel 1 on the Duo fw 1.7.7 fixture


@pytest.fixture
def rig() -> Rig:
    return Rig()


async def _prompt(rig: Rig, args: dict[str, str] | None = None, **settings: Any) -> str:
    server, _ = make_server(rig, **settings)
    async with Client(server) as client:
        result = await client.get_prompt("console-checkup", args or {})
    return result.messages[0].content.text  # type: ignore[union-attr]


def _finding(report: dict[str, Any], rule: str) -> dict[str, Any]:
    found = [f for f in report["findings"] if f["rule"] == rule]
    assert len(found) == 1, [f["rule"] for f in report["findings"]]
    return found[0]


# --- prompt text --------------------------------------------------------------------------------


async def test_checkup_prompt_and_tool_are_listed(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        prompts = {p.name: p for p in (await client.list_prompts()).prompts}
        tools = {t.name for t in (await client.list_tools()).tools}
    assert "console-checkup" in prompts and "run_checkup" in tools
    assert {a.name for a in prompts["console-checkup"].arguments or []} == {
        "show_type",
        "channels",
    }
    assert rig.transports == []  # listing never opens the console


async def test_checkup_prompt_requires_an_explicit_yes_per_fix(rig: Rig) -> None:
    text = await _prompt(rig)
    assert "run_checkup" in text
    assert "explicit yes to that specific fix" in text and "never batch" in text
    for status in ("live", "dry_run_only", "needs_owner_approval", "unavailable"):
        assert status in text
    assert "fix.tool" in text and "fix.args" in text
    assert "opinion" in text  # own suggestions are labelled, not passed off as RØDE's
    assert "unknown, not unused" in text  # unlisted channels are never assumed unused
    assert "rodecaster://best-practices/" in text
    assert "run the checkup again" in text
    assert "dry-run (nothing is sent)" in text  # the default server is in dry-run


async def test_checkup_prompt_asks_for_the_profile_unless_given(rig: Rig) -> None:
    bare = await _prompt(rig)
    assert "The user said" not in bare and "ask" in bare
    given = await _prompt(
        rig, {"show_type": "interview", "channels": "host on Channel 1 (dynamic)"}
    )
    assert "show type: interview" in given and "host on Channel 1 (dynamic)" in given


async def test_checkup_prompt_reports_live_mode(rig: Rig) -> None:
    text = await _prompt(rig, dry_run=False)
    assert "live mode" in text and "dry-run (nothing is sent)" not in text


async def test_checkup_prompt_read_only_offers_manual_steps_only(rig: Rig) -> None:
    text = await _prompt(rig, read_only=True)
    assert "read-only" in text and "fix.tool" not in text
    assert "run_checkup" in text


async def test_preflight_runs_the_checkup(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        pre = await client.get_prompt("podcast-preflight", {"guests": "guest on Channel 2"})
    text = pre.messages[0].content.text  # type: ignore[union-attr]
    assert "run_checkup" in text and "guest on Channel 2" in text
    assert "says yes to that fix" in text


# --- MCP end to end: fix.status matches what the server does ------------------------------------


async def test_live_fix_from_the_report_is_sent_and_verified(rig: Rig) -> None:
    rig.root.children[MIC1].properties["channelOutputMute"] = jv.VBool(True)
    server, _ = make_server(rig, dry_run=False, write_tier=2)
    async with Client(server) as client:
        report = await call(client, "run_checkup", {"profile": HOST_ON_1})
        assert rig.property_writes() == []  # the checkup itself never writes
        finding = _finding(report, "in-use-channel-muted")
        assert finding["severity"] == "blocker"
        fix = finding["fix"]
        assert fix["kind"] == "tool" and fix["status"] == "live"

        out = await call(client, fix["tool"], fix["args"])
        assert out["sent"] is True and out["dry_run"] is False

        again = await call(client, "run_checkup", {"profile": HOST_ON_1})
        assert "in-use-channel-muted" not in {f["rule"] for f in again["findings"]}
    assert len(rig.property_writes()) == 1


async def test_needs_owner_approval_fix_is_refused(rig: Rig) -> None:
    strip = rig.root.children[MIC1].properties
    strip["hpfOn"] = jv.VBool(True)
    strip["channelBypassProcessing"] = jv.VBool(True)
    server, _ = make_server(rig, dry_run=False, write_tier=2)
    async with Client(server) as client:
        report = await call(client, "run_checkup", {"profile": HOST_ON_1})
        fix = _finding(report, "processing-bypassed")["fix"]
        assert fix["status"] == "needs_owner_approval"

        err = await call_error(client, fix["tool"], fix["args"])
        assert "not_hardware_verified" in err
    assert rig.property_writes() == []  # refused before anything was sent


async def test_dry_run_fix_sends_nothing(rig: Rig) -> None:
    rig.root.children[MIC1].properties["channelOutputMute"] = jv.VBool(True)
    server, _ = make_server(rig)  # default: dry-run
    async with Client(server) as client:
        report = await call(client, "run_checkup", {"profile": HOST_ON_1})
        fix = _finding(report, "in-use-channel-muted")["fix"]
        assert fix["status"] == "dry_run_only"
        out = await call(client, fix["tool"], fix["args"])
        assert out["dry_run"] is True and out["sent"] is False
    assert rig.property_writes() == []


async def test_read_only_server_reports_fixes_unavailable(rig: Rig) -> None:
    rig.root.children[MIC1].properties["channelOutputMute"] = jv.VBool(True)
    server, _ = make_server(rig, read_only=True)
    async with Client(server) as client:
        tools = {t.name for t in (await client.list_tools()).tools}
        report = await call(client, "run_checkup", {"profile": HOST_ON_1})
    fix = _finding(report, "in-use-channel-muted")["fix"]
    assert fix["status"] == "unavailable" and fix["status_reason"]
    assert fix["tool"] not in tools  # the named tool isn't even registered
    assert rig.property_writes() == []
