"""The panel's local host (#117 phase 2; safety F): 127.0.0.1, token, Host, GET only."""

from __future__ import annotations

import http.client
import json
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp.client import Client

from rodecaster_mcp import voicecheck_handlers
from rodecaster_mcp.panel.host import PanelHost
from rodecaster_mcp.panel.hub import EventHub
from rodecaster_mcp.panel.viewmodel import ChannelView, ConsoleView
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore


@pytest.fixture
def host() -> Iterator[PanelHost]:
    hub = EventHub()
    ch = ChannelView("Channel 1", 1, False, False, None, {"hpf": True}, None)
    hub.update_view(ConsoleView("RØDECaster Duo", "1.7.7", True, (ch,)))
    h = PanelHost(hub, keepalive_s=1.0)
    h.start()
    yield h
    h.stop()


def _req(
    host: PanelHost, path: str, *, method: str = "GET", hostname: str | None = None
) -> http.client.HTTPResponse:
    conn = http.client.HTTPConnection("127.0.0.1", host.port, timeout=5)
    conn.putrequest(method, path, skip_host=True)
    conn.putheader("Host", hostname or f"127.0.0.1:{host.port}")
    conn.endheaders()
    return conn.getresponse()


def test_binds_loopback_only(host: PanelHost) -> None:
    assert host._server is not None
    assert host._server.server_address[0] == "127.0.0.1" and host.port > 0
    assert host.url.startswith(f"http://127.0.0.1:{host.port}/?token=")
    assert len(host.token) >= 40


def test_token_required(host: PanelHost) -> None:
    assert _req(host, "/events").status == 403
    assert _req(host, "/events?token=wrong").status == 403


def test_wrong_host_refused(host: PanelHost) -> None:
    r = _req(host, f"/events?token={host.token}", hostname="evil.example:80")
    assert r.status == 421
    assert _req(host, "/", hostname=f"localhost:{host.port}").status in (200, 404)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_read_only(host: PanelHost, method: str) -> None:
    assert _req(host, "/events", method=method).status == 405


def test_security_headers(host: PanelHost) -> None:
    r = _req(host, "/nope")
    assert r.status == 404
    assert r.getheader("Content-Security-Policy") == "default-src 'self'"
    assert r.getheader("Referrer-Policy") == "no-referrer"
    assert r.getheader("X-Content-Type-Options") == "nosniff"


def test_stream_starts_with_hello_and_state(host: PanelHost) -> None:
    r = _req(host, f"/events?token={host.token}")
    assert r.status == 200 and r.getheader("Content-Type") == "text/event-stream"
    assert r.getheader("Transfer-Encoding") == "chunked"
    events = []
    while len(events) < 2:
        line = r.readline().decode()  # http.client de-chunks
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    assert [e["type"] for e in events] == ["hello", "state"]


def test_a_client_that_never_reads_does_not_block_publish(host: PanelHost) -> None:
    sock = socket.create_connection(("127.0.0.1", host.port))
    sock.sendall(
        f"GET /events?token={host.token} HTTP/1.1\r\nHost: 127.0.0.1:{host.port}\r\n\r\n".encode()
    )
    time.sleep(0.2)
    start = time.monotonic()
    for i in range(5000):
        host.hub.publish("snapshot", action="taken", id=str(i), label="x" * 200)
    assert time.monotonic() - start < 2.0
    sock.close()


def test_static_files_when_present(host: PanelHost) -> None:
    static = Path(__file__).parent.parent / "src/rodecaster_mcp/panel/static"
    for path, name, ctype in (
        ("/", "index.html", "text/html"),
        ("/panel.js", "panel.js", "text/javascript"),
        ("/panel.css", "panel.css", "text/css"),
        ("/desk.js", "desk.js", "text/javascript"),
    ):
        r = _req(host, path)
        if (static / name).exists():
            assert r.status == 200 and r.getheader("Content-Type", "").startswith(ctype)
            assert r.read() == (static / name).read_bytes()
        else:
            assert r.status == 404


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


async def test_open_panel_tool(tmp_path: Path) -> None:
    srv = build_server(
        Settings(simulator="duo", dry_run=False), snapshot_store=SnapshotStore(tmp_path)
    )
    async with Client(srv) as c:
        r = await c.call_tool("open_panel", {})
        assert not r.is_error
        out: dict[str, Any] = dict(r.structured_content or {})
        assert out["simulated"] is True and out["connected"] is True
        assert out["url"].startswith("http://127.0.0.1:")
        again = dict((await c.call_tool("open_panel", {})).structured_content or {})
        assert again["url"] == out["url"]  # one host per server
        await anyio.sleep(0)


def test_non_ascii_token_is_a_403(host: PanelHost) -> None:
    assert _req(host, "/events?token=%C3%A9").status == 403


def test_restart_streams_again() -> None:
    hub = EventHub()
    ch = ChannelView("Channel 1", 1, False, False, None, {"hpf": True}, None)
    hub.update_view(ConsoleView("RØDECaster Duo", "1.7.7", True, (ch,)))
    h = PanelHost(hub)
    h.start()
    h.stop()
    h.start()
    try:
        r = _req(h, f"/events?token={h.token}")
        line = ""
        while not line.startswith("data: "):
            line = r.readline().decode()
        assert json.loads(line[6:])["type"] == "hello"
    finally:
        h.stop()
