"""Rule 7 / #32: never use the console while the RØDECaster App is running.

The conftest stubs the process check to "not running"; these tests override it.
Simulated Duo 1.7.7; no hardware.
"""

from __future__ import annotations

import subprocess
from typing import Any

import pytest
from mcp.client import Client

from rodecaster_duo_mcp import app_guard
from rodecaster_duo_mcp.device import DeviceUnavailableError
from tests.test_mcp_server import Rig, call, call_error, make_server


class App:
    """A switchable 'is the RØDECaster App running' answer, counting checks."""

    def __init__(self) -> None:
        self.running = False
        self.checks = 0

    def __call__(self) -> list[str]:
        self.checks += 1
        return ["RODECaster App"] if self.running else []


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> App:
    a = App()
    monkeypatch.setattr(app_guard, "running_conflicting_apps", a)
    return a


@pytest.fixture
def rig() -> Rig:
    return Rig()


async def test_never_opens_the_console_while_the_app_runs(rig: Rig, app: App) -> None:
    app.running = True
    server, _ = make_server(rig)
    async with Client(server) as c:
        st = await call(c, "get_status")
    assert st["connected"] is False and "Quit the RØDECaster App" in st["error"]
    assert rig.opens == 0 and rig.wire == []  # not even session-open


async def test_a_write_releases_the_console_when_the_app_was_opened(rig: Rig, app: App) -> None:
    server, mgr = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "get_status")
        assert mgr.connected
        app.running = True
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert "Quit the RØDECaster App" in msg and "sent nothing" in msg
    assert rig.property_writes() == []
    assert not mgr.connected  # handed back so the app can sync


def test_the_poller_hands_the_console_back(rig: Rig, app: App) -> None:
    _, mgr = make_server(rig)
    mgr.tree()
    assert mgr.connected
    app.running = True
    mgr._apps_checked_until = 0.0  # past the read-reuse window
    assert mgr.poll_changes() == ["rodecaster://state"]
    assert not mgr.connected


def test_reads_reuse_a_recent_answer_but_writes_always_check(rig: Rig, app: App) -> None:
    _, mgr = make_server(rig)
    mgr.tree()
    before = app.checks
    for _ in range(5):
        mgr.tree()
    assert app.checks == before  # within CHECK_INTERVAL_S: no extra pgrep per read
    with mgr.write_txn():
        pass
    assert app.checks == before + 1


def test_quitting_the_app_lets_the_next_call_connect(rig: Rig, app: App) -> None:
    _, mgr = make_server(rig)
    app.running = True
    with pytest.raises(DeviceUnavailableError):
        mgr.tree()
    app.running = False
    mgr.tree()
    assert mgr.connected


# --- the real check (pgrep), with subprocess faked ------------------------------------


@pytest.fixture
def real_check(monkeypatch: pytest.MonkeyPatch) -> Any:
    # Undo the conftest stub: test the real function.
    import importlib

    module = importlib.reload(app_guard)
    return module


def test_pgrep_found_means_running(monkeypatch: pytest.MonkeyPatch, real_check: Any) -> None:
    seen: list[list[str]] = []

    def fake_run(args: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, b"123\n", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert real_check.running_conflicting_apps() == ["RODECaster App"]
    assert seen == [["pgrep", "-x", "RODECaster App"]]


def test_pgrep_not_found_means_not_running(
    monkeypatch: pytest.MonkeyPatch, real_check: Any
) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda args, **_: subprocess.CompletedProcess(args, 1, b"", b"")
    )
    assert real_check.running_conflicting_apps() == []


def test_no_pgrep_is_reported_not_crashed(monkeypatch: pytest.MonkeyPatch, real_check: Any) -> None:
    def missing(*_a: object, **_k: object) -> None:
        raise FileNotFoundError("pgrep")

    monkeypatch.setattr(subprocess, "run", missing)
    assert real_check.running_conflicting_apps() == []
