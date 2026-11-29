"""Issue #34: survive the HID reader dying (hidapi read errors) without a failed call.

On 2026-11-27 (Duo fw 1.7.7) three consecutive ``OSError('read error')`` stopped
the reader and the next call raised ``TransportError: HID reader stopped``. The
device stayed enumerated, and a fresh session synced cleanly.
"""

from __future__ import annotations

from typing import Any

import pytest
from mcp.client import Client

from rodecaster_mcp.device import DeviceManager, DeviceUnavailableError
from rodecaster_mcp.transport.errors import TransportError
from tests.test_mcp_server import Rig, call, make_server


def _kill_reader(rig: Rig) -> None:
    """Make the current transport behave like HidTransport after its reader stopped."""
    t = rig.transport
    epoch = t.open_epoch
    orig = t.read_stamped

    def read_stamped(timeout: float) -> Any:
        if t.open_epoch == epoch:
            raise TransportError("HID reader stopped: OSError('read error')")
        return orig(timeout)

    t.read_stamped = read_stamped  # type: ignore[method-assign]


@pytest.fixture
def rig() -> Rig:
    return Rig()


def test_read_reconnects_after_reader_death(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    _kill_reader(rig)
    tree = mgr.tree()
    assert tree.generation >= 1
    assert mgr.reconnects == 1 and "reader stopped" in (mgr.last_reconnect_reason or "")
    assert mgr.last_error is None  # the fresh session is healthy
    assert rig.opens == 2


def test_resync_reconnects_after_reader_death(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    _kill_reader(rig)
    assert mgr.resync().generation >= 1
    assert mgr.reconnects == 1


def test_reconnects_only_once(rig: Rig) -> None:
    """If the fresh session fails too, the error surfaces; no reconnect loop."""
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    t = rig.transport

    def always_dead(timeout: float) -> Any:
        raise TransportError("HID reader stopped: OSError('read error')")

    t.read_stamped = always_dead  # type: ignore[method-assign]
    with pytest.raises(DeviceUnavailableError, match="reader stopped"):
        mgr.tree()
    assert mgr.reconnects == 1


def test_released_session_is_not_reopened_by_a_racing_read(rig: Rig) -> None:
    """_fail reports False for a session that release() already dropped."""
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    with mgr._lock:
        old = mgr._session
    assert old is not None
    mgr.release()
    assert mgr._fail(TransportError("late"), old) is False
    assert not mgr.connected and rig.opens == 1


async def test_tool_call_survives_reader_death(rig: Rig) -> None:
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "get_status")
        _kill_reader(rig)
        out = await call(c, "list_channels")
        assert len(out["channels"]) == 9
        status = await call(c, "get_status")
        assert status["connected"] is True
        if status["reconnects"]:  # the poller may have noticed first and dropped it
            assert "reader stopped" in status["last_reconnect_reason"]
    assert mgr.reconnects <= 1


async def test_write_tool_after_reader_death_never_retries_the_write(rig: Rig) -> None:
    server, _mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "get_status")
        _kill_reader(rig)
        result = await c.call_tool("mute_channel", {"channel": "Channel 1"})
        if result.is_error:  # the write itself found the dead session
            text = result.content[0]
            assert text.type == "text" and "not available" in text.text
        # Dry-run either way, so nothing reached the device; a later read works.
        assert rig.property_writes() == []
        assert (await call(c, "list_channels"))["channels"]


def test_resync_timeout_does_not_reconnect(rig: Rig) -> None:
    """#50: a sync timeout usually means the RØDECaster App holds the console;
    reconnecting would send session-open again and take it back."""
    from rodecaster_mcp.session import SyncTimeoutError

    _, mgr = make_server(rig)
    mgr.tree()
    assert mgr._session is not None

    def timeout() -> Any:
        raise SyncTimeoutError("no full sync within 10 s")

    mgr._session.resync = timeout  # type: ignore[method-assign]
    opens = rig.opens
    with pytest.raises(DeviceUnavailableError):
        mgr.resync()
    assert rig.opens == opens  # no reopen, no second session-open
    assert mgr.reconnects == 0


# --- #53: the poller already dropped the dead session ------------------------------------


def test_read_retries_when_the_poller_dropped_the_session_first(rig: Rig) -> None:
    """The race: read() took the session, then the poller hit the dead reader and
    dropped it before read()'s own pump failed. The read still reconnects once."""
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    old = mgr._session
    assert old is not None

    def pump(*_a: Any, **_k: Any) -> int:
        mgr._fail(TransportError("HID reader stopped: OSError('read error')"), old)  # the poller
        raise TransportError("this device session was closed")

    old.pump = pump  # type: ignore[method-assign]
    assert mgr.tree().generation >= 1
    assert mgr.reconnects == 1
    assert "reader stopped" in (mgr.last_reconnect_reason or "")
    assert rig.opens == 2


def test_reconnect_after_the_poller_won_is_counted(rig: Rig) -> None:
    """The poller dropped the dead session outright; the next read reconnects
    silently, but get_status must still show the reconnect and its reason."""
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    _kill_reader(rig)
    assert mgr.poll_changes() == ["rodecaster://state"]
    assert not mgr.connected
    mgr.tree()
    assert mgr.reconnects == 1
    assert "reader stopped" in (mgr.last_reconnect_reason or "")


def test_release_after_a_failure_is_not_an_automatic_reconnect(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    old = mgr._session
    assert old is not None
    _kill_reader(rig)
    mgr.poll_changes()
    mgr.release()  # the user handed the console back
    assert mgr._fail(TransportError("late"), old) is False
    mgr.tree()
    assert mgr.reconnects == 0


def test_write_retries_a_pre_send_pump_failure_once(rig: Rig) -> None:
    """write_txn's pump runs before anything is sent, so a dead session there is
    provably harmless to retry on a fresh one (#53)."""
    from rodecaster_mcp import handlers

    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    _kill_reader(rig)
    out = handlers.set_mute(mgr, "Channel 1", muted=True)
    assert out.dry_run is True
    assert mgr.reconnects == 1
    assert rig.property_writes() == []


def test_write_failure_after_the_pump_is_never_retried(rig: Rig) -> None:
    """Inside the write body it is unknown whether a frame went out: no retry."""
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    runs = 0
    with pytest.raises(DeviceUnavailableError), mgr.write_txn():
        runs += 1
        raise TransportError("died mid-write")
    assert runs == 1 and rig.opens == 1
    assert not mgr.connected
