"""The session recorder (#117 phase 2): simulator sessions only."""

from __future__ import annotations

import json
import time
from pathlib import Path

import anyio
import pytest
from mcp.client import Client

from rodecaster_mcp import voicecheck_handlers
from rodecaster_mcp.panel.hub import EventHub
from rodecaster_mcp.panel.recorder import Recorder
from rodecaster_mcp.panel.viewmodel import ChannelView, ConsoleView
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


def _view(simulated: bool) -> ConsoleView:
    ch = ChannelView("Channel 1", 1, False, False, None, {"hpf": True}, None)
    return ConsoleView("RØDECaster Duo", "1.7.7", simulated, (ch,))


def _lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_record_requires_the_simulator(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="RCD_RECORD"):
        build_server(Settings(record=str(tmp_path / "s.jsonl")))
    assert Settings.from_env({"RCD_RECORD": " x.jsonl "}).record == "x.jsonl"


def test_recorder_refuses_a_real_console(tmp_path: Path) -> None:
    hub = EventHub()
    rec = Recorder(hub, tmp_path / "s.jsonl")
    rec.start()
    hub.activity_start("get_status", {}, None)
    hub.update_view(_view(simulated=False))
    rec.stop()
    assert rec.refused and rec.written_to is None and not (tmp_path / "s.jsonl").exists()


def test_recorder_writes_after_a_simulated_hello(tmp_path: Path) -> None:
    hub = EventHub()
    rec = Recorder(hub, tmp_path / "s.jsonl")
    rec.start()
    hub.activity_start("get_status", {}, "look")  # before the console connected
    hub.update_view(_view(simulated=True))
    rec.stop()
    types = [e["type"] for e in _lines(tmp_path / "s.jsonl")]
    assert types == ["activity", "hello", "state"]


async def _wait_for(path: Path, needle: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists() and needle in path.read_text(encoding="utf-8"):
            return
        await anyio.sleep(0.05)
    raise AssertionError(f"{needle} never recorded")


async def test_server_records_a_session(tmp_path: Path) -> None:
    out = tmp_path / "session.jsonl"
    s = Settings(simulator="duo", dry_run=False, record=str(out))
    async with Client(build_server(s, snapshot_store=SnapshotStore(tmp_path))) as c:
        await c.call_tool("get_status", {})
        await _wait_for(out, '"state"')  # the first view lands on the next poll tick
        await c.call_tool("mute_channel", {"channel": "Channel 2", "reason": "test"})
        await _wait_for(out, '"change"')
    events = _lines(out)
    types = [e["type"] for e in events]
    assert "hello" in types and "state" in types and "change" in types
    assert all(e["v"] == 1 for e in events)


def test_recorder_never_overwrites(tmp_path: Path) -> None:
    old = tmp_path / "s.jsonl"
    old.write_text("previous session\n")
    hub = EventHub()
    rec = Recorder(hub, old)
    rec.start()
    hub.update_view(_view(simulated=True))
    rec.stop()
    assert old.read_text() == "previous session\n"
    assert rec.written_to == tmp_path / "s-2.jsonl" and rec.written_to.exists()


def test_refused_recording_leaves_old_file_alone(tmp_path: Path) -> None:
    old = tmp_path / "s.jsonl"
    old.write_text("previous session\n")
    hub = EventHub()
    rec = Recorder(hub, old)
    rec.start()
    hub.update_view(_view(simulated=False))
    rec.stop()
    assert rec.refused and old.read_text() == "previous session\n"
    assert not (tmp_path / "s-2.jsonl").exists()
