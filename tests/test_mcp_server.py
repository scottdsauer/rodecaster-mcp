"""Phase 4: the MCP surface, end to end through the SDK's in-memory client.

Every test runs against a SimulatedDevice built from the sanitized Duo
fw 1.7.7 structural fixture (all values zeroed). No hardware, no ``hid``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

import anyio
import pytest
from mcp.client import Client

from rodecaster_mcp import handlers, voicecheck_handlers
from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.constants import REPORT_PROPERTY_OUT, SESSION_OPEN_BODY
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.transport import MockTransport, SimulatedDevice
from rodecaster_mcp.transport.errors import DeviceBusyError, DeviceNotFoundError
from tests import fixture_data as fx

MIC1 = (26,)
CASCADE = [[i] for i in range(55, 68)]
MUTATING = {"mute_channel", "unmute_channel", "set_processing", "set_property", "restore_snapshot"}
RELEASE = "release_device"
READ = {
    "plan_restore",
    "server_info",
    "get_status",
    "list_channels",
    "list_pads",
    "get_routing",
    "list_properties",
    "get_property",
    "resync",
    "run_checkup",
    "list_snapshots",
    "diff_snapshot",
    "open_panel",
}
SNAPSHOT_WRITE = "take_snapshot"  # writes a local file, never the console


def fixture_root() -> Node:
    frame = ch.decode_change(fx.duo177_body())
    assert isinstance(frame, ch.FullSync)
    return frame.root


def rig_root() -> Node:
    """The 1.7.7 structure fixture with every first-run MIX cell linked, as on
    Scott's Duo (the sanitizer zeroes bools, so the fixture says unlinked)."""
    root = fixture_root()
    for i in range(55, 55 + 156):
        root.children[i].properties["mixLink"] = jv.VBool(True)
    return root


def cascade_side_effect(frame: ch.PropertyChanged, root: Node) -> None:
    """What the firmware does after a strip mute (H3): 13 mixMute cells follow."""
    if frame.name != "channelOutputMute" or len(frame.path) != 1:
        return
    src = root.children[frame.path[0]].properties["channelInputSource"]
    assert isinstance(src, jv.VInt)
    for bus in range(13):
        cell = root.children[55 + 13 * src.value + bus]
        if cell.properties.get("mixLink") == jv.VBool(True):  # rule 4, #33
            cell.properties["mixMute"] = frame.value


@dataclass
class Rig:
    root: Node = field(default_factory=rig_root)
    transports: list[MockTransport] = field(default_factory=list)
    devices: list[SimulatedDevice] = field(default_factory=list)
    fail_with: list[Exception] = field(default_factory=list)
    """Exceptions the next opens raise, in order (device absent / busy)."""
    opens: int = 0
    wire: list[bytes] = field(default_factory=list)
    """Every raw report that reached the (simulated) device, in order."""
    messages: list[bytes] = field(default_factory=list)
    """Every reassembled outbound message body the device received."""

    def factory(self) -> MockTransport:
        rig = self

        class _T(MockTransport):
            def open(self) -> None:
                if rig.fail_with:
                    raise rig.fail_with.pop(0)
                rig.opens += 1
                super().open()

            def _write_report(self, report: bytes) -> None:
                # Review L10: only report-3 bytes ever reach the device, in every test.
                assert report[0] == REPORT_PROPERTY_OUT, report[:4].hex()
                assert len(report) == 256
                rig.wire.append(report)
                super()._write_report(report)

        class _Dev(SimulatedDevice):
            def handle_message(self, body: bytes) -> list[bytes]:
                # ...and every message is session-open or one propertyChanged frame.
                if body != SESSION_OPEN_BODY:
                    assert isinstance(ch.decode_change(body), ch.PropertyChanged), body.hex()
                rig.messages.append(body)
                return super().handle_message(body)

        dev = _Dev(self.root, side_effect=cascade_side_effect)
        t = _T(dev)
        self.devices.append(dev)
        self.transports.append(t)
        return t

    @property
    def transport(self) -> MockTransport:
        return self.transports[-1]

    @property
    def device(self) -> SimulatedDevice:
        return self.devices[-1]

    def property_writes(self) -> list[ch.ChangeFrame]:
        return [f for d in self.devices for f in d.received]


def make_server(rig: Rig, **settings: Any) -> Any:
    s = Settings(**settings)
    mgr = DeviceManager(dry_run=s.dry_run, write_tier=s.write_tier, transport_factory=rig.factory)
    return build_server(s, manager=mgr), mgr


async def call(client: Client, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    result = await client.call_tool(name, args or {})
    assert not result.is_error, result.content
    assert result.structured_content is not None
    return dict(result.structured_content)


async def call_error(client: Client, name: str, args: dict[str, Any] | None = None) -> str:
    result = await client.call_tool(name, args or {})
    assert result.is_error, result.structured_content
    text = result.content[0]
    assert text.type == "text"
    return text.text


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact tool and prompt listings below don't depend on whether the audio
    extra is installed here; the voice check tools have their own tests."""
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


@pytest.fixture
def rig() -> Rig:
    return Rig()


# --- listing --------------------------------------------------------------------------


async def test_tool_listing_full(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == READ | MUTATING | {RELEASE, SNAPSHOT_WRITE}
        rel = tools[RELEASE].annotations
        assert rel is not None and rel.read_only_hint is False
        assert rel.destructive_hint is False and rel.idempotent_hint is True
        for name in READ:
            ann = tools[name].annotations
            assert ann is not None and ann.read_only_hint is True, name
            assert tools[name].description
        for name in MUTATING:
            ann = tools[name].annotations
            assert ann is not None and ann.read_only_hint is False, name
        assert tools["set_property"].annotations.destructive_hint is True  # type: ignore[union-attr]
        assert tools["mute_channel"].annotations.idempotent_hint is True  # type: ignore[union-attr]
        assert tools["mute_channel"].output_schema is not None


async def test_read_only_mode_omits_every_mutating_tool(rig: Rig) -> None:
    server, _ = make_server(rig, read_only=True)
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        assert names == READ | {RELEASE, SNAPSHOT_WRITE}
        result = await c.call_tool("mute_channel", {"channel": "Channel 1"})
        assert result.is_error
    assert rig.property_writes() == []


async def test_listing_never_opens_the_device(rig: Rig) -> None:
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await c.list_tools()
        await c.list_resources()
        await c.list_prompts()
        await c.call_tool("server_info", {})
        await anyio.sleep(0.25)  # the poller runs, but never connects
    assert rig.transports == []
    assert not mgr.connected


# --- status and lifecycle ---------------------------------------------------------------


async def test_get_status_connected(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        st = await call(client, "get_status")
        assert st["connected"] is True and st["error"] is None
        assert st["dry_run"] is True and st["read_only"] is False and st["write_tier"] == 1
        assert st["device"]["model"] == "RØDECaster Duo"
        assert st["device"]["firmware"] == "1.7.7" and st["device"]["firmware_tested"] is True
        assert st["tree"]["stale"] is False
        assert st["layout"]["first_channel"] == 26 and st["layout"]["channels"] == 9
        assert st["layout"]["first_mix"] == 55 and st["layout"]["sources"] == 12
        assert st["recorder"] == {"record_state": 0, "mapping_verified": False}


@pytest.mark.parametrize(
    ("exc", "needle"),
    [
        (DeviceNotFoundError("No RØDECaster HID control interface found"), "not available"),
        (DeviceBusyError("could not open it: quit the RØDECaster App"), "RØDECaster App"),
    ],
)
async def test_device_absent_or_busy_is_reported_then_retried(
    rig: Rig, exc: Exception, needle: str
) -> None:
    rig.fail_with += [exc, exc]
    server, mgr = make_server(rig)
    async with Client(server) as c:
        st = await call(c, "get_status")
        assert st["connected"] is False
        assert needle in st["error"] and str(exc) in st["error"]
        msg = await call_error(c, "list_channels")
        assert "not available" in msg
        # the RØDE app was quit: the next call connects
        assert (await call(c, "get_status"))["connected"] is True
        assert mgr.connected


async def test_session_closed_when_the_server_exits(rig: Rig) -> None:
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "get_status")
        assert rig.transport.is_open
    assert not rig.transport.is_open
    assert not mgr.connected


async def test_dead_transport_reconnects_on_next_call(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        await call(client, "get_status")
        rig.transport.close()  # unplugged mid-session
        # Either the background poller or this call notices first; both drop the
        # session, and a later call reopens the same transport (review L8).
        result = await client.call_tool("list_channels", {})
        if result.is_error:
            assert "not available" in result.content[0].text  # type: ignore[union-attr]
            result = await client.call_tool("list_channels", {})
        assert not result.is_error
        assert len(result.structured_content["channels"]) == 9  # type: ignore[index]
        assert len(rig.transports) == 1 and rig.opens == 2


def test_dead_transport_reconnects_transparently_on_a_read(rig: Rig) -> None:
    """Issue #34: a read on a dead session reconnects once instead of failing."""
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    rig.transport.close()
    assert mgr.tree().generation >= 1
    assert mgr.connected and mgr.last_reconnect_reason and mgr.reconnects == 1
    assert len(rig.transports) == 1 and rig.opens == 2


# --- channels ----------------------------------------------------------------------------


async def test_list_channels(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "list_channels")
        strips = out["channels"]
        assert [c["name"] for c in strips] == [f"Channel {i}" for i in range(1, 10)]
        assert [c["path"] for c in strips] == [[26 + i] for i in range(9)]
        assert [c["master"] for c in strips] == [False] * 8 + [True]
        first = strips[0]
        assert first["muted"] is False and first["cue"] is False
        assert first["input_source"] == 0
        assert first["source_hint"] == "Mic 1" and first["mapping_verified"] is False
        assert set(first["processing"]) == set(chans.PROCESSORS)
        assert "NOT hardware-verified" in out["note"]


def test_processor_toggles_are_all_allowlisted() -> None:
    for prop in chans.PROCESSORS.values():
        entry = allowlist_module.find_entry("CHANNEL", prop)
        assert entry is not None and entry.value_type == "bool", prop


# --- mute ----------------------------------------------------------------------------------


async def test_mute_dry_run_returns_the_frame_and_sends_nothing(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "mute_channel", {"channel": "Channel 1"})
        assert out["dry_run"] is True and out["sent"] is False and out["noop"] is False
        assert out["channel"] == "Channel 1" and out["path"] == [26]
        assert out["semantic"] == "muted" and out["before"] is False and out["after"] is True
        assert out["hardware_verified"] is True and out["tier"] == 1
        # The H3 vector: CHANNEL[26].channelOutputMute = true, as the console itself sent it.
        h3 = next(
            e for e in fx.duo177_mute_events() if e["name"] == "channelOutputMute" and e["value"]
        )
        assert out["frame_hex"] == h3["body"]
        assert out["report_count"] == 1
        assert [e["path"] for e in out["expected_side_effects"]] == CASCADE
        assert {e["property"] for e in out["expected_side_effects"]} == {"mixMute"}
        # Verified on Duo 1.7.7 (#14), so the dry-run no longer warns about approval.
        assert "DRY-RUN" in out["message"] and "rule 8" not in out["message"]
        assert rig.property_writes() == []
        assert rig.root.children[26].properties["channelOutputMute"] == jv.VBool(False)


async def test_dry_run_on_a_pro2_says_approval_cannot_unlock_it(rig: Rig) -> None:
    """PR #19 review: the message must not promise that desk approval unlocks a
    real write on a model outside REAL_WRITE_MODELS."""
    system = next(c for c in rig.root.children if c.type == "SYSTEM")
    system.properties["boardType"] = jv.VInt(0)  # Pro II
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "mute_channel", {"channel": "Channel 1"})
    assert out["dry_run"] is True
    assert "refused on RØDECaster Pro II" in out["message"]
    assert "does not change that" in out["message"]
    assert "until the console's owner approves" not in out["message"]


async def test_mute_output_never_exposes_raw_polarity(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "mute_channel", {"channel": "1"})
        forbidden = {"value", "wire", "wire_value", "raw", "polarity"}
        assert not forbidden & set(out)


@pytest.mark.parametrize("name", ["Channel 2", "channel-2", "2", "  CHANNEL 2 ", "strip 2"])
async def test_channel_name_forms(rig: Rig, name: str) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "unmute_channel", {"channel": name})
        assert out["channel"] == "Channel 2" and out["path"] == [27]
        assert out["noop"] is True and out["frame_hex"] is None


async def test_unknown_channel_is_refused(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(client, "mute_channel", {"channel": "Channel 42"})
        assert "unknown_channel" in msg and "Channel 1" in msg
        msg = await call_error(client, "mute_channel", {"channel": "drums"})
        assert "unknown_channel" in msg
        assert rig.property_writes() == []


async def test_source_labels_are_refused_until_h7(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(client, "mute_channel", {"channel": "Mic 1"})
        assert "H7" in msg and "list_channels" in msg


async def test_master_strip_mute_is_refused(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(client, "mute_channel", {"channel": "Channel 9"})
        assert "invalid_value" in msg and "master" in msg


async def test_real_write_of_unverified_property_is_refused(rig: Rig) -> None:
    # Duo 1.7.4: tested, but nothing is verified on it (#14 verified only 1.7.7).
    rig.root.children[13].properties["systemFirmwareVersion"] = jv.VString("1.7.4")
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        msg = await call_error(
            c, "set_processing", {"channel": "Channel 1", "processor": "hpf", "enabled": True}
        )
        assert "not_hardware_verified" in msg and "rule 8" in msg
        msg = await call_error(c, "set_property", {"path": [26], "name": "hpfOn", "value": True})
        assert "not_hardware_verified" in msg
    assert rig.property_writes() == []
    assert rig.root.children[26].properties["channelOutputMute"] == jv.VBool(False)


def _verified_allowlist() -> tuple[allowlist_module.AllowEntry, ...]:
    return tuple(
        replace(e, verified_on=frozenset({(DeviceModel.DUO, "1.7.7")}))
        if (e.node_type, e.property) == ("CHANNEL", "channelOutputMute")
        else e
        for e in allowlist_module.ALLOWLIST
    )


async def test_real_write_of_verified_mute_is_sent_and_verified(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulates the state after Phase 3 flips the entry; the gate must be built after this.
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        out = await call(c, "mute_channel", {"channel": "Channel 1"})
        assert out["sent"] is True and out["dry_run"] is False and out["verified"] is True
        assert out["hardware_verified"] is True and out["message"].startswith("Sent")
        writes = rig.property_writes()
        assert writes == [ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(True))]
        assert rig.root.children[26].properties["channelOutputMute"] == jv.VBool(True)
        listed = await call(c, "list_channels")
        assert listed["channels"][0]["muted"] is True
        routing = await call(c, "get_routing", {"channel": "Channel 1"})
        assert all(cell["muted"] for cell in routing["rows"][0]["cells"])


async def test_real_write_verification_failure_is_reported(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "get_status")
        rig.device.ignore_writes = True  # the console drops the write
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
        assert "verification_failed" in msg


# --- processing ------------------------------------------------------------------------------


async def test_set_processing_hpf_dry_run(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(
            client, "set_processing", {"channel": "Channel 2", "processor": "hpf", "enabled": True}
        )
        assert out["property"] == "hpfOn" and out["semantic"] == "enabled"
        assert out["before"] is False and out["after"] is True and out["dry_run"] is True
        assert out["expected_side_effects"] == []
        assert rig.property_writes() == []


async def test_set_processing_tier2_needs_the_tier(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        args = {"channel": "Channel 1", "processor": "compressor", "enabled": True}
        msg = await call_error(client, "set_processing", args)
        assert "[tier]" in msg
        server, _ = make_server(rig, write_tier=2)
        async with Client(server) as c:
            out = await call(c, "set_processing", args)
            assert out["property"] == "compressorOn" and out["tier"] == 2 and out["dry_run"]


async def test_set_processing_rejects_unknown_processor(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        result = await client.call_tool(
            "set_processing", {"channel": "Channel 1", "processor": "reverb", "enabled": True}
        )
        assert result.is_error


# --- raw escape hatch ---------------------------------------------------------------------------


async def test_set_property_allowlisted_dry_run(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "set_property", {"path": [26], "name": "hpfOn", "value": True})
        assert out["semantic"] == "raw" and out["before"] is False and out["after"] is True
        assert out["dry_run"] is True and out["frame_hex"]
        assert rig.property_writes() == []


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({"path": [13], "name": "systemChannelSelected", "value": 1}, "denylisted"),
        ({"path": [13], "name": "updateRebootRequested", "value": True}, "denylisted"),
        ({"path": [13], "name": "updateResetDeviceRequested", "value": True}, "denylisted"),
        ({"path": [26], "name": "channelPan", "value": 0.5}, "not_allowlisted"),
        ({"path": [26], "name": "channelInputSource", "value": 1}, "denylisted"),
        ({"path": [26], "name": "hpfOn", "value": 1}, "type_mismatch"),
        ({"path": [26], "name": "noSuchProperty", "value": True}, "not_on_node"),
        ({"path": [9999], "name": "hpfOn", "value": True}, "unknown_path"),
        ({"path": [], "name": "hpfOn", "value": True}, "root"),
        ({"path": [26], "name": "channelOutputMute", "value": True}, "use_task_tool"),
        ({"path": [55], "name": "mixMute", "value": True}, "no_task_tool"),
        ({"path": [11], "name": "outputMonMute", "value": True}, "no_task_tool"),
    ],
)
async def test_set_property_refusals(rig: Rig, args: dict[str, Any], code: str) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(client, "set_property", args)
        assert f"[{code}]" in msg
        assert rig.property_writes() == []


@pytest.mark.parametrize(("path", "name"), [([55], "mixMute"), ([11], "outputMonMute")])
async def test_bus_mute_refusal_does_not_point_at_mute_channel(
    rig: Rig, path: list[int], name: str
) -> None:
    """#65: a bus-send or monitor mute has no task tool, and mute_channel would
    silence the whole strip on every bus, so the refusal must not suggest it."""
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(client, "set_property", {"path": path, "name": name, "value": True})
        assert "Use mute_channel" not in msg
        assert "whole" in msg and "every bus" in msg
        assert "tier" in msg  # the real tier reason is still shown
        assert rig.property_writes() == []


async def test_fader_writes_are_refused(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(
            client, "set_property", {"path": [0, 4], "name": "faderLevel", "value": 90}
        )
        assert "fader" in msg.lower() and ("[denylisted]" in msg or "[fader]" in msg)
        assert rig.property_writes() == []


async def test_tier3_entry_refused_at_default_tier(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        msg = await call_error(
            client, "set_property", {"path": [26], "name": "hpfFrequency", "value": 0.5}
        )
        assert "[tier]" in msg


# --- stale tree -------------------------------------------------------------------------------


async def test_stale_tree_refuses_writes_until_resync(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        await call(client, "get_status")
        # A structural notification from the console: indexes may have shifted.
        rig.transport.queue_message(ch.encode_change(ch.ChildMoved((), 700, 699)))
        msg = await call_error(client, "mute_channel", {"channel": "Channel 1"})
        assert "[stale_tree]" in msg and "resync" in msg
        st = await call(client, "get_status")
        assert st["tree"]["stale"] is True and st["tree"]["stale_reason"]
        fresh = await call(client, "resync")
        assert fresh["stale"] is False
        out = await call(client, "mute_channel", {"channel": "Channel 1"})
        assert out["dry_run"] is True
        assert rig.property_writes() == []


# --- routing and raw reads -------------------------------------------------------------------


async def test_get_routing(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "get_routing")
        assert out["first_mix"] == 55 and out["sources"] == 12 and out["buses_per_source"] == 13
        assert len(out["rows"]) == 12 and all(len(r["cells"]) == 13 for r in out["rows"])
        assert out["mapping_verified"] is False
        cell = out["rows"][1]["cells"][2]
        assert cell["path"] == [55 + 13 + 2] and cell["bus_hint"] == "Headphone 3"
        assert cell["muted"] is False and cell["disabled"] is False
        one = await call(client, "get_routing", {"channel": "Channel 1"})
        assert [r["source"] for r in one["rows"]] == [0]
        assert "Channel 1" in one["rows"][0]["channels"]
        assert [
            r["source"] for r in (await call(client, "get_routing", {"source": 3}))["rows"]
        ] == [3]
        assert "unknown_source" in await call_error(client, "get_routing", {"source": 12})
        assert "unknown_channel" in await call_error(client, "get_routing", {"channel": "nope"})


async def test_list_properties(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        root = await call(client, "list_properties", {"path": []})
        assert root["node_type"] and root["properties"] == []
        assert {"type": "CHANNEL", "start": 26, "count": 9} in root["children"]
        strip = await call(client, "list_properties", {"path": [26]})
        assert strip["node_type"] == "CHANNEL"
        assert strip["steps"] == [{"type": "CHANNEL", "run": 0, "index": 0}]
        props = {p["name"]: p for p in strip["properties"]}
        assert props["hpfOn"]["allowlist"] == {
            "tier": 1,
            "hardware_verified": True,
            "verified_on": ["RØDECaster Duo 1.7.7"],
            "polarity_sensitive": False,
        }
        assert props["channelPan"]["allowlist"] is None
        system = await call(client, "list_properties", {"path": [13]})
        sprops = {p["name"]: p for p in system["properties"]}
        assert sprops["systemChannelSelected"]["denylisted"]
        assert sprops["updateRebootRequested"]["denylisted"]
        assert "unknown_path" in await call_error(client, "list_properties", {"path": [5000]})


async def test_get_property(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        out = await call(client, "get_property", {"path": [13], "name": "systemFirmwareVersion"})
        assert out["value"] == "1.7.7" and out["type"] == "string" and out["redacted"] is False
        assert "not_on_node" in await call_error(
            client, "get_property", {"path": [13], "name": "x"}
        )


# --- redaction --------------------------------------------------------------------------------

SECRETS: dict[tuple[int, str], str] = {
    (14, "wifiPSK"): "hunter2-PSK-sentinel",
    (14, "wifiSSID"): "SauerHome-SSID-sentinel",
    (14, "ipAddress"): "192.168.77.123",
    (14, "wifiIpAddress"): "10.11.12.13",
    (14, "btConnectedAddress"): "AA:BB:CC:DD:EE:FF",
    (13, "systemSerialNumber"): "SN-SENTINEL-998877",
    (242, "currentShowUUID"): "0badc0de-uuid-sentinel",
    (701, "userName"): "scott-username-sentinel@example.com",
    (701, "userCode"): "OAUTH-CODE-SENTINEL",
}


@pytest.fixture
def secret_rig() -> Rig:
    rig = Rig()
    for (idx, name), secret in SECRETS.items():
        node = rig.root.children[idx]
        assert isinstance(node.properties.get(name), jv.VString), (idx, name)
        node.properties[name] = jv.VString(secret)
    return rig


async def test_no_secret_leaks_through_tools_or_resources(secret_rig: Rig) -> None:
    server, _ = make_server(secret_rig)
    texts: list[str] = []
    async with Client(server) as c:
        for name, args in [
            ("get_status", {}),
            ("list_channels", {}),
            ("get_routing", {}),
            ("list_properties", {"path": []}),
            *[("list_properties", {"path": [i]}) for i in (13, 14, 242, 701)],
            *[("get_property", {"path": [i], "name": n}) for (i, n) in SECRETS],
        ]:
            result = await c.call_tool(name, args)
            assert not result.is_error, (name, result.content)
            texts.append(json.dumps(result.structured_content))
            texts += [b.text for b in result.content if b.type == "text"]
        for uri in (
            "rodecaster://state",
            "rodecaster://protocol",
            "rodecaster://channels/channel-1",
        ):
            res = await c.read_resource(uri)
            texts += [getattr(r, "text", "") for r in res.contents]
        prop = await call(c, "get_property", {"path": [14], "name": "wifiPSK"})
        assert prop["redacted"] is True and prop["value"] == "<redacted>"
    blob = "\n".join(texts)
    assert "<redacted>" in blob
    for secret in SECRETS.values():
        assert secret not in blob, secret


# --- resources ----------------------------------------------------------------------------------


async def test_resources_listed_and_readable(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        uris = {str(r.uri) for r in (await client.list_resources()).resources}
        assert {"rodecaster://state", "rodecaster://protocol"} <= uris
        templates = {
            t.uri_template for t in (await client.list_resource_templates()).resource_templates
        }
        assert "rodecaster://channels/{name}" in templates

        state = json.loads((await client.read_resource("rodecaster://state")).contents[0].text)  # type: ignore[union-attr]
        assert state["device"]["model"] == "RØDECaster Duo"
        assert state["tree"]["root"]["children"][26]["type"] == "CHANNEL"

        proto = json.loads((await client.read_resource("rodecaster://protocol")).contents[0].text)  # type: ignore[union-attr]
        assert proto["layout"]["first_mix"] == 55 and proto["layout"]["first_channel"] == 26
        assert proto["addressing"]["source_mapping_verified"] is False
        assert {"type": "MIX", "start": 55, "count": 156} in proto["root_runs"]
        verified = {e["property"] for e in proto["allowlist"] if e["hardware_verified"]}
        assert verified == {"channelOutputMute", "hpfOn"}

        for name in ("channel-3", "3", "Channel%203"):
            doc = json.loads(
                (await client.read_resource(f"rodecaster://channels/{name}")).contents[0].text  # type: ignore[union-attr]
            )
            assert doc["name"] == "Channel 3" and doc["path"] == [28]


async def test_best_practices_resource_is_static_and_per_model(rig: Rig) -> None:
    server, mgr = make_server(rig)
    async with Client(server) as client:
        templates = {
            t.uri_template for t in (await client.list_resource_templates()).resource_templates
        }
        assert "rodecaster://best-practices/{model}" in templates
        duo = json.loads(
            (await client.read_resource("rodecaster://best-practices/duo")).contents[0].text  # type: ignore[union-attr]
        )
        pro2 = json.loads(
            (await client.read_resource("rodecaster://best-practices/pro2")).contents[0].text  # type: ignore[union-attr]
        )
        assert duo["model"] == "duo" and pro2["model"] == "pro2"
        assert "H6" in {e["id"] for e in duo["entries"]}
        assert "H6" not in {e["id"] for e in pro2["entries"]}
        with pytest.raises(Exception, match="unknown model"):
            await client.read_resource("rodecaster://best-practices/pro3")
    # Static data: reading it never opens the console.
    assert rig.transports == [] and not mgr.connected


async def test_instructions_and_prompts_point_at_best_practices(rig: Rig) -> None:
    from rodecaster_mcp import server as server_module

    assert "rodecaster://best-practices/duo" in server_module.INSTRUCTIONS
    assert "rodecaster://best-practices/pro2" in server_module.INSTRUCTIONS
    server, _ = make_server(rig)
    async with Client(server) as client:
        pre = await client.get_prompt("podcast-preflight", {})
        ts = await client.get_prompt("troubleshoot-audio", {"symptom": "no audio"})
        for prompt in (pre, ts):
            text = prompt.messages[0].content.text  # type: ignore[union-attr]
            assert "rodecaster://best-practices/" in text


async def test_unknown_channel_resource_errors(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        with pytest.raises(Exception, match=r"unknown channel|no channel"):
            await client.read_resource("rodecaster://channels/channel-99")


async def test_resource_reports_absent_device(rig: Rig) -> None:
    rig.fail_with.append(DeviceNotFoundError("No RØDECaster HID control interface found"))
    server, _ = make_server(rig)
    async with Client(server) as c:
        with pytest.raises(Exception, match="not available"):
            await c.read_resource("rodecaster://state")


# --- subscriptions --------------------------------------------------------------------------------


async def _events_until(sub: Any, want: set[str], timeout: float = 3.0) -> set[str]:
    seen: set[str] = set()
    with anyio.fail_after(timeout):
        async for event in sub:
            seen.add(event.uri)
            if want <= seen:
                break
    return seen


async def test_inbound_notification_publishes_resource_updated(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        await call(client, "get_status")  # opens the device and takes the baseline (L4)
        want = {"rodecaster://state", "rodecaster://channels/channel-1"}
        async with client.listen(
            resource_subscriptions=[*want, "rodecaster://channels/channel-2"]
        ) as sub:
            # The console reports a physical Mic 1 mute press (H3 notifications).
            for event in fx.duo177_mute_events():
                if event["press"] == "mute":
                    rig.transport.queue_message(bytes.fromhex(event["body"]))
            seen = await _events_until(sub, want)
        assert want <= seen
        assert "rodecaster://channels/channel-2" not in seen
        listed = await call(client, "list_channels")
        assert listed["channels"][0]["muted"] is True


async def test_structural_change_publishes_protocol_update(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        await call(client, "get_status")
        async with client.listen(resource_subscriptions=["rodecaster://protocol"]) as sub:
            rig.transport.queue_message(ch.encode_change(ch.ChildRemoved((), 30)))
            seen = await _events_until(sub, {"rodecaster://protocol"})
        assert "rodecaster://protocol" in seen


def test_poll_changes_is_quiet_without_a_session(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    assert mgr.poll_changes() == []
    assert rig.transports == []


# --- prompts ---------------------------------------------------------------------------


async def test_prompts(rig: Rig) -> None:
    server, _ = make_server(rig)
    async with Client(server) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
        assert names == {"console-checkup", "podcast-preflight", "troubleshoot-audio"}
        pre = await client.get_prompt("podcast-preflight", {"guests": "host on Channel 1"})
        text = pre.messages[0].content.text  # type: ignore[union-attr]
        assert "get_status" in text and "host on Channel 1" in text and "dry-run" in text
        ts = await client.get_prompt("troubleshoot-audio", {"symptom": "guest is silent"})
        text = ts.messages[0].content.text  # type: ignore[union-attr]
        assert "guest is silent" in text and "get_routing" in text


async def test_prompts_and_instructions_are_device_neutral(rig: Rig) -> None:
    # Issue #12: the server serves the Duo and (soon) the Pro II, so the text an
    # assistant reads must not assume a Duo. get_status reports the real model.
    from rodecaster_mcp import server as server_module

    assert "for RØDECaster consoles" in server_module.INSTRUCTIONS  # not "a Duo console"
    assert "Pro II" in server_module.INSTRUCTIONS
    server, _ = make_server(rig)
    async with Client(server) as client:
        pre = await client.get_prompt("podcast-preflight", {})
        ts = await client.get_prompt("troubleshoot-audio", {"symptom": "no audio"})
        ck = await client.get_prompt("console-checkup", {})
        for prompt in (pre, ts, ck):
            text = prompt.messages[0].content.text  # type: ignore[union-attr]
            assert "RØDECaster Duo" not in text and not DUO_ASSUMED.search(text)
            assert re.search(r"\bmodel\b", text)  # tells the assistant to note the model


DUO_ASSUMED = re.compile(r"\b(?:on|a|an|the|your|this)\s+(?:RØDECaster\s+)?Duo\b", re.I)
"""Wording that assumes the console is a Duo ("on the Duo", "your RØDECaster Duo").
Naming the Duo in a factual list ("Tested firmware: RØDECaster Duo: 1.7.7") is fine."""


def test_assistant_facing_text_does_not_assume_a_duo() -> None:
    """#20 review: every fixed string an assistant reads, not just the prompts."""
    from rodecaster_mcp import handlers as handlers_module
    from rodecaster_mcp import schemas as schemas_module
    from rodecaster_mcp import server as server_module

    texts = [server_module.INSTRUCTIONS, handlers_module.UNVERIFIED_NOTE]
    for model in vars(schemas_module).values():
        if isinstance(model, type) and hasattr(model, "model_fields"):
            texts += [f.description or "" for f in model.model_fields.values()]
    for text in texts:
        assert not DUO_ASSUMED.search(text), (DUO_ASSUMED.search(text), text)


def test_instructions_say_other_models_refuse_every_real_write() -> None:
    from rodecaster_mcp import server as server_module

    assert "only possible on: RØDECaster Duo" in server_module.INSTRUCTIONS
    assert "every real\nwrite is refused, even with approval" in server_module.INSTRUCTIONS
    assert "RØDECaster Pro II: none yet" in server_module.INSTRUCTIONS


def test_unavailable_message_does_not_name_a_model() -> None:
    from rodecaster_mcp.device import _unavailable

    msg = _unavailable(DeviceNotFoundError("no RØDECaster HID control interface found"))
    assert "RØDECaster Duo" not in msg and msg.startswith("The RØDECaster console is not available")


# --- unit-level handler checks ------------------------------------------------------------------


def test_handlers_never_expose_the_transport() -> None:
    import inspect

    from rodecaster_mcp import server as server_module

    for mod in (handlers, server_module):
        src = inspect.getsource(mod)
        assert "_transport" not in src and "send_approved(" not in src
    mgr = DeviceManager(dry_run=True, transport_factory=Rig().factory)
    assert not hasattr(mgr, "transport")


def test_default_factory_is_never_used_in_tests() -> None:
    mgr = DeviceManager(dry_run=True)
    with pytest.raises(AssertionError, match="real HID transport"):
        mgr.tree()


async def test_set_property_int_and_double_coercion(rig: Rig) -> None:
    server, _ = make_server(rig, write_tier=3)
    async with Client(server) as client:
        bank = await call(client, "set_property", {"path": [5], "name": "selectedBank", "value": 2})
        assert bank["node_type"] == "GUI" and bank["after"] == 2 and bank["tier"] == 2
        freq = await call(
            client, "set_property", {"path": [26], "name": "hpfFrequency", "value": 1}
        )
        assert freq["after"] == 1.0 and freq["tier"] == 3
        msg = await call_error(
            client, "set_property", {"path": [5], "name": "selectedBank", "value": 2.5}
        )
        assert "[type_mismatch]" in msg
        msg = await call_error(
            client, "set_property", {"path": [26], "name": "hpfFrequency", "value": 1.5}
        )
        assert "[invalid_value]" in msg
    assert rig.property_writes() == []


def test_poll_changes_drops_a_dead_session(rig: Rig) -> None:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    assert mgr.poll_changes() == []  # baseline
    rig.transport.close()
    assert mgr.poll_changes() == ["rodecaster://state"]
    assert not mgr.connected and mgr.last_error
