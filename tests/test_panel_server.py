"""The server feeds the panel's hub (#117 phase 2): activity, reasons, changes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp.client import Client

from rodecaster_mcp import voicecheck_handlers
from rodecaster_mcp.panel.hub import EventHub, Subscription
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


def _server(tmp_path: Path, hub: EventHub, **kw: Any) -> Any:
    s = Settings(simulator="duo", dry_run=kw.pop("dry_run", False), **kw)
    return build_server(s, snapshot_store=SnapshotStore(tmp_path), hub=hub)


def _drain(sub: Subscription) -> list[dict[str, Any]]:
    out = []
    while (e := sub.get(timeout=0)) is not None:
        out.append(e)
    return out


async def _until(sub: Subscription, pred: Any, seen: list[dict[str, Any]]) -> dict[str, Any]:
    with anyio.fail_after(5):
        while True:
            seen.extend(_drain(sub))
            for e in seen:
                if pred(e):
                    return e
            await anyio.sleep(0.05)


async def test_mute_with_reason_streams_activity_and_change(tmp_path: Path) -> None:
    hub = EventHub()
    sub = hub.subscribe()
    seen: list[dict[str, Any]] = []
    async with Client(_server(tmp_path, hub)) as c:
        await c.call_tool("get_status", {})
        await _until(sub, lambda e: e["type"] == "state", seen)
        r = await c.call_tool("mute_channel", {"channel": "Channel 1", "reason": "cut the mic"})
        assert not r.is_error
        start = await _until(
            sub, lambda e: e["type"] == "activity" and e.get("tool") == "mute_channel", seen
        )
        assert start["phase"] == "start" and start["reason"] == "cut the mic"
        assert start["args"] == {"channel": "Channel 1"}
        end = await _until(
            sub, lambda e: e.get("id") == start["id"] and e.get("phase") == "end", seen
        )
        assert end["outcome"] == "sent"
        change = await _until(
            sub, lambda e: e["type"] == "change" and e["channel"] == "Channel 1", seen
        )
        assert (change["field"], change["to"], change["cause"]) == ("muted", True, start["id"])
    hello = next(e for e in seen if e["type"] == "hello")
    assert hello["simulated"] is True and hello["show"] == "meeting"


async def test_snapshot_event_and_refusal(tmp_path: Path) -> None:
    hub = EventHub()
    sub = hub.subscribe()
    seen: list[dict[str, Any]] = []
    async with Client(_server(tmp_path, hub)) as c:
        await c.call_tool("take_snapshot", {"label": "before call", "reason": "safety net"})
        snap = await _until(sub, lambda e: e["type"] == "snapshot", seen)
        assert snap["action"] == "taken" and snap["label"] == "before call"
        r = await c.call_tool("mute_channel", {"channel": "Channel 99"})
        assert r.is_error
        end = await _until(
            sub, lambda e: e.get("phase") == "end" and e.get("tool") == "mute_channel", seen
        )
        assert end["outcome"] == "refused" and "99" in end["detail"]
        assert not end["detail"].startswith("Error executing tool")


async def test_dry_run_outcome(tmp_path: Path) -> None:
    hub = EventHub()
    sub = hub.subscribe()
    seen: list[dict[str, Any]] = []
    async with Client(_server(tmp_path, hub, dry_run=True)) as c:
        await c.call_tool("mute_channel", {"channel": "Channel 1"})
        end = await _until(
            sub, lambda e: e.get("phase") == "end" and e.get("tool") == "mute_channel", seen
        )
        assert end["outcome"] == "dry_run"


async def test_reason_is_optional_and_bounded(tmp_path: Path) -> None:
    async with Client(_server(tmp_path, EventHub())) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        for name in (
            "mute_channel",
            "unmute_channel",
            "set_processing",
            "set_property",
            "restore_snapshot",
            "take_snapshot",
        ):
            props = tools[name].input_schema["properties"]
            assert "reason" in props, name
            assert "reason" not in tools[name].input_schema.get("required", []), name
        r = await c.call_tool("mute_channel", {"channel": "Channel 1", "reason": "x" * 201})
        assert r.is_error


def test_restore_outcomes() -> None:
    from types import SimpleNamespace

    from rodecaster_mcp.server import _outcome

    def r(**data: Any) -> Any:
        base = {
            "plan_id": "p",
            "dry_run": False,
            "done": [],
            "failed": None,
            "awaiting_approval": None,
            "not_attempted": [],
            "message": "m",
        }
        return SimpleNamespace(is_error=False, structured_content={**base, **data})

    sent = {"sent": True}
    assert _outcome(r(done=[sent]))[0] == "sent"
    assert _outcome(r(done=[sent], failed={"sent": False}, not_attempted=["x"]))[0] == "partial"
    assert _outcome(r(failed={"sent": False}))[0] == "refused"
    assert _outcome(r(done=[sent], awaiting_approval={"x": 1}))[0] == "approval_needed"
    assert _outcome(r(dry_run=True))[0] == "dry_run"
    assert _outcome(r())[0] == "noop"


async def test_change_at_the_console_after_a_resync(tmp_path: Path) -> None:
    """A full sync builds a new tree whose generation restarts; the panel must still see it."""
    from rodecaster_mcp.device import DeviceManager
    from rodecaster_mcp.protocol import juce_var as jv
    from rodecaster_mcp.simulator import SimModel, simulated_device
    from rodecaster_mcp.transport import MockTransport

    dev = simulated_device(SimModel.DUO)
    mgr = DeviceManager(dry_run=False, simulated=True, transport_factory=lambda: MockTransport(dev))
    hub = EventHub()
    srv = build_server(
        Settings(simulator="duo", dry_run=False),
        manager=mgr,
        snapshot_store=SnapshotStore(tmp_path),
        hub=hub,
    )
    sub = hub.subscribe()
    seen: list[dict[str, Any]] = []
    async with Client(srv) as c:
        await c.call_tool("get_status", {})
        await _until(sub, lambda e: e["type"] == "state", seen)
        dev.root.children[26 + 4].properties["channelOutputMute"] = jv.VBool(True)  # by hand
        await anyio.sleep(0.3)  # let the get_status window close
        await c.call_tool("resync", {})
        change = await _until(
            sub, lambda e: e["type"] == "change" and e["channel"] == "Channel 5", seen
        )
        assert change["to"] is True and change["cause"] is None


async def test_late_joiner_gets_current_state_not_a_burst(tmp_path: Path) -> None:
    hub = EventHub()
    async with Client(_server(tmp_path, hub)) as c:
        await c.call_tool("get_status", {})
        await c.call_tool("mute_channel", {"channel": "Channel 1"})
        await anyio.sleep(0.4)  # nobody is watching
        sub = hub.subscribe()
        await anyio.sleep(0.3)
        events = _drain(sub)
    assert [e["type"] for e in events][:2] == ["hello", "state"]
    assert events[1]["channels"][0]["muted"] is True
    assert not [e for e in events if e["type"] == "change"]
