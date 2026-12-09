"""The virtual desk (#117 phase 2b): a hand on the simulated console."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
import pytest
from mcp.client import Client

from rodecaster_mcp import voicecheck_handlers
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.panel.host import PanelHost
from rodecaster_mcp.panel.hub import EventHub, Subscription
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.simulator import SimModel, simulated_device
from rodecaster_mcp.simulator.desk import Desk, DeskError
from rodecaster_mcp.snapshot.store import SnapshotStore
from rodecaster_mcp.transport import MockTransport


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


def _desk() -> tuple[Desk, MockTransport]:
    dev = simulated_device(SimModel.DUO)
    t = MockTransport(dev)
    t.open()
    return Desk(dev), t


def _strip(desk: Desk, n: int) -> tuple[int, ...]:
    return chans.channels(StateTree(desk.device.root))[n - 1].path


def test_mute_button_like_the_firmware() -> None:
    desk, t = _desk()
    assert desk.press_mute(1) is True
    root = desk.device.root
    tree = StateTree(root)
    assert chans.is_muted(tree, _strip(desk, 1)) is True
    lay = discover_layout(tree)
    cells = [lay.mix_cell(0, b) for b in range(lay.mixes_per_source)]
    assert all(tree.get(c, "mixMute") == jv.VBool(True) for c in cells)  # Mic 1's row
    assert t._inbound, "the host was notified"
    assert desk.press_mute(1) is False  # a second press unmutes


def test_wireless_fader_mutes_without_cascade() -> None:
    desk, _ = _desk()
    before = desk.device.root.copy()
    desk.press_mute(2)  # starts muted in the show: this unmutes
    tree = StateTree(desk.device.root)
    assert chans.is_muted(tree, _strip(desk, 2)) is False
    changed = [
        i
        for i, (a, b) in enumerate(zip(before.children, desk.device.root.children, strict=True))
        if a != b
    ]
    assert changed == [_strip(desk, 2)[0]]  # only the strip: the button went down and up


def test_fader() -> None:
    desk, _ = _desk()
    assert desk.move_fader(3, 0.5) == 64
    root = desk.device.root
    pi = next(c for c in root.children if c.type == "PHYSICALINTERFACE")
    faders = [c for c in pi.children if c.type == "FADER"]
    assert faders[2].properties["faderLevel"] == jv.VInt(64)
    tree = StateTree(root)
    lay = discover_layout(tree)
    cell = lay.mix_cell(7, 0)  # USB 1's row
    assert tree.get(cell, "mixLevelWithAnchor") == jv.VString("0.503937|0.503937")


@pytest.mark.parametrize(
    "action",
    [
        {"action": "mute", "fader": 5},
        {"action": "fader", "fader": 1, "level": 2},
        {"action": "fader", "fader": 1, "level": True},
        {"action": "processing", "channel": "Channel 1", "processor": "reverb", "enabled": True},
        {"action": "processing", "channel": "Channel 99", "processor": "eq", "enabled": True},
        {"action": "explode"},
    ],
)
def test_desk_refuses_what_the_console_has_no_control_for(action: dict[str, Any]) -> None:
    desk, _ = _desk()
    with pytest.raises(DeskError):
        desk.act(action)


# --- the endpoint ------------------------------------------------------------------------


def _post(
    url: str, body: Any, *, token: str | None, origin: str | None, ctype: str = "application/json"
) -> tuple[int, Any]:
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    headers = {"Content-Type": ctype, "Host": parts.netloc}
    if token is not None:
        headers["X-Panel-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    data = json.dumps(body).encode()
    conn.request("POST", "/desk", body=data, headers=headers)
    r = conn.getresponse()
    raw = r.read()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw


def test_desk_is_404_without_a_simulator() -> None:
    h = PanelHost(EventHub())
    h.start()
    try:
        origin = f"http://127.0.0.1:{h.port}"
        status, _ = _post(h.url, {"action": "mute", "fader": 1}, token=h.token, origin=origin)
        assert status == 404
    finally:
        h.stop()


def test_desk_guards() -> None:
    seen: list[dict[str, Any]] = []
    h = PanelHost(EventHub(), desk=lambda a: seen.append(a) or {"ok": True})
    h.start()
    try:
        good = f"http://127.0.0.1:{h.port}"
        body = {"action": "mute", "fader": 1}
        assert _post(h.url, body, token=None, origin=good)[0] == 403
        assert _post(h.url, body, token="nope", origin=good)[0] == 403
        assert _post(h.url, body, token=h.token, origin="https://evil.example")[0] == 403
        assert _post(h.url, body, token=h.token, origin=None)[0] == 403
        assert _post(h.url, body, token=h.token, origin=good, ctype="text/plain")[0] == 415
        assert seen == []
        assert _post(h.url, body, token=h.token, origin=good) == (200, {"ok": True})
        assert seen == [body]
        conn = http.client.HTTPConnection("127.0.0.1", h.port, timeout=5)
        conn.request("OPTIONS", "/desk", headers={"Host": f"127.0.0.1:{h.port}"})
        assert conn.getresponse().status == 405
    finally:
        h.stop()


def _drain(sub: Subscription) -> list[dict[str, Any]]:
    out = []
    while (e := sub.get(timeout=0)) is not None:
        out.append(e)
    return out


async def test_a_desk_press_reaches_claude_as_at_the_console(tmp_path: Path) -> None:
    hub = EventHub()
    srv = build_server(
        Settings(simulator="duo", dry_run=False), snapshot_store=SnapshotStore(tmp_path), hub=hub
    )
    sub = hub.subscribe()
    async with Client(srv) as c:
        url = dict((await c.call_tool("open_panel", {})).structured_content or {})["url"]
        await anyio.sleep(0.3)
        origin = url.split("/?")[0]
        token = url.split("token=")[1]
        status, out = await anyio.to_thread.run_sync(
            lambda: _post(url, {"action": "mute", "fader": 1}, token=token, origin=origin)
        )
        assert (status, out) == (200, {"muted": True})
        seen: list[dict[str, Any]] = []
        with anyio.fail_after(5):
            while not any(e["type"] == "change" and e["field"] == "muted" for e in seen):
                seen += _drain(sub)
                await anyio.sleep(0.05)
        change = next(e for e in seen if e["type"] == "change" and e["field"] == "muted")
        assert (change["channel"], change["to"], change["cause"]) == ("Channel 1", True, None)
        chans_out = dict((await c.call_tool("list_channels", {})).structured_content or {})
        assert chans_out["channels"][0]["muted"] is True  # Claude sees the hand's change
        await anyio.to_thread.run_sync(
            lambda: _post(
                url, {"action": "fader", "fader": 4, "level": 0.25}, token=token, origin=origin
            )
        )
        with anyio.fail_after(5):
            while not any(e["type"] == "change" and e["field"] == "level" for e in seen):
                seen += _drain(sub)
                await anyio.sleep(0.05)
    hello = next(e for e in seen if e["type"] == "hello")
    assert hello["desk"] == "interactive"


async def test_claude_still_cannot_move_a_fader(tmp_path: Path) -> None:
    srv = build_server(
        Settings(simulator="duo", dry_run=False, write_tier=3),
        snapshot_store=SnapshotStore(tmp_path),
    )
    async with Client(srv) as c:
        r = await c.call_tool("set_property", {"path": [0, 4], "name": "faderLevel", "value": 100})
        assert r.is_error  # rule 6: faders are not motorised, on any console


def test_a_failed_action_changes_nothing() -> None:
    desk, t = _desk()
    before = desk.device.root.copy()
    queued = len(t._inbound)
    with pytest.raises(ValueError, match="no node"):
        desk.device.human(
            [((0, 43), "mutePressed", jv.VBool(True)), ((9999,), "x", jv.VBool(True))]
        )
    assert desk.device.root == before and len(t._inbound) == queued  # all or nothing


def test_an_unexpected_desk_failure_still_answers() -> None:
    def boom(_: dict[str, Any]) -> dict[str, Any]:
        raise IndexError("bug")

    h = PanelHost(EventHub(), desk=boom)
    h.start()
    try:
        origin = f"http://127.0.0.1:{h.port}"
        status, out = _post(h.url, {"action": "mute", "fader": 1}, token=h.token, origin=origin)
        assert status == 500 and "error" in out
    finally:
        h.stop()


async def test_read_only_means_no_hands(tmp_path: Path) -> None:
    hub = EventHub()
    srv = build_server(
        Settings(simulator="duo", dry_run=False, read_only=True),
        snapshot_store=SnapshotStore(tmp_path),
        hub=hub,
    )
    sub = hub.subscribe()
    async with Client(srv) as c:
        url = dict((await c.call_tool("open_panel", {})).structured_content or {})["url"]
        origin, token = url.split("/?")[0], url.split("token=")[1]
        status, _ = await anyio.to_thread.run_sync(
            lambda: _post(url, {"action": "mute", "fader": 1}, token=token, origin=origin)
        )
        assert status == 404
        seen: list[dict[str, Any]] = []
        with anyio.fail_after(5):
            while not any(e["type"] == "hello" for e in seen):
                seen += _drain(sub)
                await anyio.sleep(0.05)
    assert next(e for e in seen if e["type"] == "hello")["desk"] == "mirror"
