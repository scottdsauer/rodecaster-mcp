"""Phase 4b: fixes for the PR #5 review (docs/research/REVIEW-PR1.md, "PR #5 review").

Simulated console only (the sanitized fw 1.7.7 fixture); no hardware.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import anyio
import pytest
from mcp.client import Client

from rodecaster_mcp import config, handlers
from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.model.diff import Difference, DiffKind
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.constants import SESSION_OPEN_BODY
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.safety.gate import WriteRefusedError
from rodecaster_mcp.server import Settings
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.transport.errors import TransportClosedError
from tests.test_mcp_server import (
    Rig,
    _verified_allowlist,
    call,
    call_error,
    cascade_side_effect,
    make_server,
)

SSID = "SauerHome-SSID-sentinel"
IP = "192.168.77.123"


@pytest.fixture
def rig() -> Rig:
    return Rig()


# --- P5-H1: verification failures never echo secret values ------------------------------------


def test_difference_text_redacts_secrets() -> None:
    d = Difference(DiffKind.PROPERTY_CHANGED, (14,), "wifiSSID", jv.VString(""), jv.VString(SSID))
    assert SSID not in str(d) and SSID not in d.describe("NETWORK")
    assert "<redacted>" in d.describe("NETWORK")
    # Scoped patterns (NETWORK *gateway*) need the node type; without it, redact anyway.
    g = Difference(DiffKind.PROPERTY_CHANGED, (14,), "gateway", jv.VString(""), jv.VString(IP))
    assert IP not in str(g) and IP not in g.describe("NETWORK")
    assert IP in g.describe("CHANNEL")  # not a secret on an unrelated node
    plain = Difference(DiffKind.PROPERTY_CHANGED, (26,), "hpfOn", jv.VBool(False), jv.VBool(True))
    assert "VBool(value=True)" in str(plain)
    # The raw values stay on the object for code.
    assert d.after == jv.VString(SSID)


async def test_verification_failure_does_not_leak_secrets(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())

    def side_effect(frame: ch.PropertyChanged, root: Node) -> None:
        cascade_side_effect(frame, root)
        # Something unrelated changes during the verification window (Wi-Fi roam, DHCP).
        root.children[14].properties["wifiSSID"] = jv.VString(SSID)
        root.children[14].properties["ipAddress"] = jv.VString(IP)

    server, _ = make_server(rig, dry_run=False)
    caplog.set_level(logging.DEBUG)
    async with Client(server) as c:
        await call(c, "get_status")
        rig.device.side_effect = side_effect
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert "verification_failed" in msg and "wifiSSID" in msg and "<redacted>" in msg
    for secret in (SSID, IP):
        assert secret not in msg
        assert secret not in caplog.text


# --- M1: reads take a consistent snapshot under the session lock -----------------------------


def test_reads_are_consistent_while_the_poller_mutates(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    stop = threading.Event()

    def poller() -> None:
        i = 0
        while not stop.is_set():
            # The console adds and removes a property (JUCE appends new names).
            rig.transport.queue_message(
                ch.encode_change(ch.PropertyChanged((14,), f"p{i % 50}", jv.VInt(i)))
            )
            rig.transport.queue_message(ch.encode_change(ch.PropertyRemoved((14,), f"p{i % 50}")))
            mgr.poll_changes()
            i += 1

    old = __import__("sys").getswitchinterval()
    __import__("sys").setswitchinterval(1e-6)
    th = threading.Thread(target=poller)
    th.start()
    try:
        deadline = time.monotonic() + 2.0
        n = 0
        while time.monotonic() < deadline and n < 400:
            handlers.state_json(mgr)  # used to raise "dictionary changed size during iteration"
            handlers.list_properties(mgr, [14])
            n += 1
    finally:
        stop.set()
        th.join()
        __import__("sys").setswitchinterval(old)
    assert n > 0


# --- M2: channel resolution and the write are atomic --------------------------------------------


def _shifted_root(rig: Rig) -> Node:
    root = rig.root.copy()
    root.children.insert(0, Node("TEST"))
    return root


async def test_shift_between_resolve_and_write_is_re_resolved(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = handlers._resolve
    injected: list[int] = []

    def resolve_then_shift(tree: Any, channel: Any) -> Any:
        c = real(tree, channel)
        if not injected:
            injected.append(1)
            # Lands after this resolve but before the writer's own pump: a structural
            # change followed by a fresh full sync with every root index shifted by one.
            shifted = _shifted_root(rig)
            rig.transport.queue_message(ch.encode_change(ch.ChildAdded((), 0, Node("TEST"))))
            rig.transport.queue_message(ch.encode_change(ch.FullSync(shifted)))
        return c

    monkeypatch.setattr(handlers, "_resolve", resolve_then_shift)
    server, _ = make_server(rig)
    async with Client(server) as c:
        await call(c, "get_status")
        out = await call(c, "mute_channel", {"channel": "Channel 1"})
    assert injected
    assert out["path"] == [27]  # Channel 1 after the shift, not the stale (26,)
    assert (
        out["frame_hex"]
        == ch.encode_change(ch.PropertyChanged((27,), "channelOutputMute", jv.VBool(True))).hex()
    )
    assert rig.property_writes() == []


async def test_constant_churn_refuses_after_bounded_retries(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = handlers._resolve
    calls: list[int] = []

    def resolve_then_delta(tree: Any, channel: Any) -> Any:
        calls.append(1)
        rig.transport.queue_message(
            ch.encode_change(ch.PropertyChanged((26,), "channelDepth", jv.VDouble.of(len(calls))))
        )
        return real(tree, channel)

    monkeypatch.setattr(handlers, "_resolve", resolve_then_delta)
    server, _ = make_server(rig)
    async with Client(server) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert "[stale_generation]" in msg and len(calls) == handlers.WRITE_ATTEMPTS


# --- M3: releasing the console, partial opens, lifespan cancellation -----------------------------


@pytest.mark.parametrize("read_only", [False, True])
async def test_release_device_hands_the_console_back(rig: Rig, read_only: bool) -> None:
    server, mgr = make_server(rig, read_only=read_only)
    async with Client(server) as c:
        assert (await call(c, "release_device"))["released"] is False
        await call(c, "get_status")
        assert rig.transport.is_open
        out = await call(c, "release_device")
        assert out["released"] is True and "RØDECaster App" in out["message"]
        assert not rig.transport.is_open and not mgr.connected
        assert (await call(c, "release_device"))["released"] is False
        assert (await call(c, "list_channels"))["channels"]  # reconnects lazily
        assert rig.opens == 2


def test_unexpected_error_during_open_closes_the_handle(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: DeviceSession) -> Any:
        raise RuntimeError("malformed full sync")

    monkeypatch.setattr(DeviceSession, "resync", boom)
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    with pytest.raises(RuntimeError, match="malformed"):
        mgr.tree()
    assert rig.opens == 1 and not rig.transport.is_open
    assert not mgr.connected


async def test_missing_hidapi_is_reported_clearly(rig: Rig) -> None:
    rig.fail_with.append(ImportError("No module named 'hid'"))
    server, _ = make_server(rig)
    async with Client(server) as c:
        st = await call(c, "get_status")
    assert st["connected"] is False and "hidapi" in st["error"]


async def test_lifespan_closes_the_device_when_cancelled(rig: Rig) -> None:
    server, mgr = make_server(rig)
    lifespan = server.settings.lifespan
    assert lifespan is not None

    async def run() -> None:
        async with lifespan(server):
            await anyio.to_thread.run_sync(mgr.tree)
            await anyio.sleep_forever()

    async with anyio.create_task_group() as tg:
        tg.start_soon(run)
        with anyio.fail_after(5):
            while not mgr.connected:
                await anyio.sleep(0.01)
        tg.cancel_scope.cancel()
    assert not rig.transport.is_open
    assert not mgr.connected


# --- L1 / L8: failure handling across reconnects ------------------------------------------------


def test_stale_failure_does_not_drop_the_new_session(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    s1 = mgr._session
    assert s1 is not None
    rig.transport.close()  # unplugged
    assert mgr.poll_changes() == ["rodecaster://state"]  # the poller drops S1
    mgr.tree()  # another call reconnects: S2
    s2 = mgr._session
    assert s2 is not None and s2 is not s1
    mgr._fail(RuntimeError("late failure from S1"), s1)  # a tool still holding S1
    assert mgr._session is s2 and rig.transport.is_open


def test_reconnects_reuse_one_transport(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    mgr.release()
    mgr.tree()
    assert len(rig.transports) == 1 and rig.opens == 2


def test_busy_message_names_both_holders() -> None:
    from rodecaster_mcp.device import _unavailable
    from rodecaster_mcp.transport.errors import DeviceBusyError, TransportError

    msg = _unavailable(DeviceBusyError("could not open it"))
    assert "release_device" in msg
    hung = _unavailable(TransportError("a previous HID handle is still held by a hung reader"))
    assert "RØDECaster App" not in hung and "hung reader" in hung


# --- L7: capabilities match what is served --------------------------------------------


async def test_subscribe_capability_matches_the_protocol_era(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server, mode="legacy") as c:
        caps = c.server_capabilities.resources
        assert caps is not None and not caps.subscribe  # legacy resources/subscribe: not served
    async with Client(server) as c:
        assert c.protocol_version == "2026-07-28"
        caps = c.server_capabilities.resources
        assert caps is not None and caps.subscribe  # served via subscriptions/listen
        async with c.listen(resource_subscriptions=["rodecaster://state"]) as sub:
            assert sub.honored.resource_subscriptions == ["rodecaster://state"]  # type: ignore[union-attr]


# --- L9: empty flags fail safe -------------------------------------------------------------------


@pytest.mark.parametrize("raw", ["", "  "])
def test_empty_flags_mean_the_default(raw: str) -> None:
    assert config.dry_run_from_env({"RCD_DRY_RUN": raw}) is True
    assert config.read_only_from_env({"RCD_READ_ONLY": raw}) is False
    s = Settings.from_env({"RCD_DRY_RUN": raw, "RCD_READ_ONLY": raw})
    assert s.dry_run is True and s.read_only is False


# --- N1 / N2: strict, bounded set_property values ----------------------------------------------


@pytest.mark.parametrize("value", ["1", "true", "0.5", None, [1]])
async def test_set_property_value_types_are_strict(rig: Rig, value: Any) -> None:
    server, _ = make_server(rig, write_tier=3)
    async with Client(server) as c:
        r = await c.call_tool(
            "set_property", {"path": [26], "name": "hpfFrequency", "value": value}
        )
        assert r.is_error
    assert rig.property_writes() == []


@pytest.mark.parametrize(
    ("path", "name", "value"),
    [([26], "hpfFrequency", 10**400), ([5], "selectedBank", 2**40)],
)
async def test_out_of_range_numbers_are_refused(
    rig: Rig, path: list[int], name: str, value: int
) -> None:
    server, _ = make_server(rig, write_tier=3)
    async with Client(server) as c:
        msg = await call_error(c, "set_property", {"path": path, "name": name, "value": value})
    assert "[invalid_value]" in msg


# --- N4: the preflight prompt matches the mode ---------------------------------------------------


async def test_preflight_prompt_in_read_only_mode(rig: Rig) -> None:
    server, _ = make_server(rig, read_only=True)
    async with Client(server) as c:
        p = await c.get_prompt("podcast-preflight", {})
    text = p.messages[0].content.text  # type: ignore[union-attr]
    assert "read-only" in text and "mute_channel" not in text


# --- L10: only report 3, only session-open or propertyChanged, on the wire -----------------------


async def test_a_whole_session_puts_only_session_open_on_the_wire(rig: Rig) -> None:
    server, _ = make_server(rig, write_tier=3)
    async with Client(server) as c:
        for name, args in [
            ("get_status", {}),
            ("list_channels", {}),
            ("get_routing", {}),
            ("list_properties", {"path": [26]}),
            ("get_property", {"path": [13], "name": "systemFirmwareVersion"}),
            ("resync", {}),
            ("mute_channel", {"channel": "Channel 1"}),
            ("unmute_channel", {"channel": "Channel 1"}),
            ("set_processing", {"channel": "Channel 1", "processor": "eq", "enabled": True}),
            ("set_property", {"path": [26], "name": "hpfFrequency", "value": 0.5}),
            ("set_property", {"path": [13], "name": "systemChannelSelected", "value": 255}),
            ("release_device", {}),
            ("get_status", {}),
        ]:
            await c.call_tool(name, args)
        for uri in ("rodecaster://state", "rodecaster://protocol"):
            await c.read_resource(uri)
    assert rig.wire and all(r[0] == 3 and len(r) == 256 for r in rig.wire)
    assert rig.messages and set(rig.messages) == {SESSION_OPEN_BODY}  # dry-run: nothing else


# --- R-H1: a dropped session is dead, even after the shared transport is reopened -------------


def _zombie(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> tuple[DeviceManager, Any, Any]:
    """Thread A got (S1, W1); release_device dropped S1; another call reconnected as S2."""
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    mgr = DeviceManager(dry_run=False, transport_factory=rig.factory)
    s1, w1 = mgr._ensure()
    assert mgr.release()
    return mgr, s1, w1


def test_zombie_session_cannot_write_into_a_shifted_layout(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    mgr, s1, w1 = _zombie(rig, monkeypatch)
    rig.root.children.insert(0, Node("SOMETHING"))  # the RØDE app changed the layout
    mgr.tree()  # S2 reopens the same transport and sees the new layout
    assert rig.root.children[26].type == "STREAMERXMIXPRESET"
    assert s1.closed and s1.tree.stale  # the pre-release cache is distrusted
    with s1.lock:
        with pytest.raises(TransportClosedError):
            s1.pump()
        with pytest.raises((TransportClosedError, WriteRefusedError)):
            w1.write((26,), "channelOutputMute", jv.VBool(True))
    assert rig.property_writes() == []
    assert "channelOutputMute" not in rig.root.children[26].properties  # no pollution


def test_zombie_session_cannot_resync_or_send(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    mgr, s1, w1 = _zombie(rig, monkeypatch)
    mgr.tree()
    s2 = mgr._session
    with s1.lock:
        with pytest.raises(TransportClosedError):
            s1.resync()  # would otherwise eat S2's input and look fresh again
        with pytest.raises(TransportClosedError):
            s1.require_tree()
        with pytest.raises(TransportClosedError):
            w1.write((26,), "channelOutputMute", jv.VBool(True))
    with pytest.raises(TransportClosedError):
        s1.open()
    assert rig.property_writes() == []
    assert mgr._session is s2 and s2 is not None and not s2.tree.stale
    assert s2.tree.root.children[26].properties["channelOutputMute"] == jv.VBool(False)


def test_session_refuses_a_transport_reopened_behind_its_back() -> None:
    # Belt and braces: even an un-closed session refuses once the epoch moves.
    rig = Rig()
    t = rig.factory()
    s = DeviceSession(t)
    s.open()
    t.close()
    t.open()  # someone else reopened it
    with pytest.raises(TransportClosedError, match="reopened"):
        s.pump()


def test_poller_skips_a_dropped_session_quietly(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    s1 = mgr._session
    assert s1 is not None
    mgr.release()
    mgr.tree()  # S2
    assert mgr.poll_changes() == ["rodecaster://state"]  # the release notice (#52)
    rig.transport.queue_message(
        ch.encode_change(ch.PropertyChanged((26,), "channelOutputMute", jv.VBool(True)))
    )
    # The poller picked S1 just before the release: it must not pump it.
    monkeypatch_session = mgr._session
    mgr._session = s1
    try:
        assert mgr.poll_changes() == []
    finally:
        mgr._session = monkeypatch_session
    # S2 still gets the notification (S1 did not steal its reports).
    assert "rodecaster://channels/channel-1" in mgr.poll_changes()
    assert mgr.last_error is None
