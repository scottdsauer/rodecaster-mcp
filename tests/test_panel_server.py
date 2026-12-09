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
