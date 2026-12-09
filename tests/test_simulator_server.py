"""The MCP server under RCD_SIMULATOR (#117): safety A and B, end to end."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client

from rodecaster_mcp import app_guard, device, server, voicecheck_handlers
from rodecaster_mcp.server import INSTRUCTIONS, Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore
from rodecaster_mcp.transport import MockTransport
from rodecaster_mcp.transport.errors import DeviceNotFoundError


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


@pytest.fixture
def no_hid(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> Any:
        raise AssertionError("simulator mode built the real transport")

    monkeypatch.setattr(device, "default_transport_factory", boom)


def sim_server(tmp_path: Path, model: str = "duo", **kw: Any) -> Any:
    s = Settings(simulator=model, dry_run=kw.pop("dry_run", False), **kw)
    return build_server(s, snapshot_store=SnapshotStore(tmp_path))


async def call(c: Client, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    r = await c.call_tool(name, args or {})
    assert not r.is_error, r.content
    assert r.structured_content is not None
    return dict(r.structured_content)


def test_settings_from_env() -> None:
    s = Settings.from_env({"RCD_SIMULATOR": "duo"})
    assert (s.simulator, s.dry_run) == ("duo", False)
    s = Settings.from_env({"RCD_SIMULATOR": "duo", "RCD_DRY_RUN": "1"})
    assert (s.simulator, s.dry_run) == ("duo", True)
    s = Settings.from_env({})
    assert (s.simulator, s.dry_run) == (None, True)


async def test_duo_status_and_real_write(tmp_path: Path, no_hid: None) -> None:
    async with Client(sim_server(tmp_path)) as c:
        st = await call(c, "get_status")
        assert st["connected"] is True and st["simulated"] is True
        assert st["device"]["model"] == "RØDECaster Duo"
        info = await call(c, "server_info")
        assert info["simulated"] is True and info["dry_run"] is False
        out = await call(c, "mute_channel", {"channel": "Channel 1"})
        assert out["sent"] is True and out["simulated"] is True and out["dry_run"] is False
        chans = (await call(c, "list_channels"))["channels"]
        assert next(ch for ch in chans if ch["name"] == "Channel 1")["muted"] is True


async def test_pro2_real_write_refused(tmp_path: Path, no_hid: None) -> None:
    async with Client(sim_server(tmp_path, "pro2")) as c:
        st = await call(c, "get_status")
        assert st["simulated"] is True and st["device"]["model"] == "RØDECaster Pro II"
        r = await c.call_tool("mute_channel", {"channel": "Channel 1"})
        assert r.is_error


async def test_app_guard_skipped(
    tmp_path: Path, no_hid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_guard, "running_conflicting_apps", lambda: ["RØDE Central"])
    async with Client(sim_server(tmp_path)) as c:
        assert (await call(c, "get_status"))["connected"] is True


async def test_no_fallback_to_the_simulator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Absent(MockTransport):
        def open(self) -> None:
            raise DeviceNotFoundError("no console")

    monkeypatch.setattr(device, "default_transport_factory", Absent)
    srv = build_server(Settings(), snapshot_store=SnapshotStore(tmp_path))
    async with Client(srv) as c:
        st = await call(c, "get_status")
        assert st["connected"] is False and st["simulated"] is False


async def test_voice_check_not_available_in_simulator(tmp_path: Path) -> None:
    from rodecaster_mcp.voicecheck_handlers import VoiceCheckState, record_voice_check

    mgr = device.DeviceManager(dry_run=False, simulated=True)
    with pytest.raises(Exception, match="simulator"):
        record_voice_check(mgr, VoiceCheckState(None), "Channel 1", 10, True)


def test_instructions_mention_the_simulator() -> None:
    assert "RCD_SIMULATOR" in INSTRUCTIONS and "simulated" in INSTRUCTIONS


def test_approval_prefix() -> None:
    assert server.simulator_prefix(simulated=True, message="Approve?") == "[SIMULATOR] Approve?"
    assert server.simulator_prefix(simulated=False, message="Approve?") == "Approve?"


def test_no_hid_import_in_a_fresh_process(tmp_path: Path) -> None:
    code = (
        "import sys, anyio\n"
        "from mcp.client import Client\n"
        "from rodecaster_mcp.server import build_server\n"
        "async def main():\n"
        "    async with Client(build_server()) as c:\n"
        "        r = await c.call_tool('get_status', {})\n"
        "        print(r.structured_content['simulated'], r.structured_content['connected'])\n"
        "anyio.run(main)\n"
        "print('hid' in sys.modules)\n"
    )
    env = {**os.environ, "RCD_SIMULATOR": "duo", "RCD_SNAPSHOT_DIR": str(tmp_path)}
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["True", "True", "False"], json.dumps(out.stdout)


def test_manager_must_agree_with_settings(tmp_path: Path) -> None:
    mgr = device.DeviceManager(dry_run=False, transport_factory=MockTransport)
    with pytest.raises(ValueError, match="simulated"):
        build_server(Settings(simulator="duo", dry_run=False), manager=mgr)
    sim = device.DeviceManager(dry_run=True, simulated=True, transport_factory=MockTransport)
    with pytest.raises(ValueError, match="simulated"):
        build_server(Settings(), manager=sim)


def test_real_start_does_not_load_the_simulator(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "from rodecaster_mcp.server import build_server\n"
        "build_server()\n"
        "print('rodecaster_mcp.simulator.show' in sys.modules)\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "RCD_SIMULATOR"}
    env["RCD_SNAPSHOT_DIR"] = str(tmp_path)
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False"], out.stdout
