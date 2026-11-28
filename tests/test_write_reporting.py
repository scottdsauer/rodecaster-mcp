"""Deep-review fixes #45-#48: real writes are refused before sending or reported
truthfully after sending. Simulated Duo 1.7.7 from test_mcp_server; no hardware.
"""

from __future__ import annotations

import pytest
from mcp.client import Client

from rodecaster_duo_mcp.domain.channels import UnknownChannelError, resolve_channel
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.safety import writer as writer_module
from rodecaster_duo_mcp.safety.verify import VerificationResult, verify_write
from rodecaster_duo_mcp.session import SyncTimeoutError
from tests.test_mcp_server import MIC1, Rig, call, call_error, make_server
from tests.test_safety import _approve

MUTE = ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(True))
CHANNEL2 = (27,)
WIRELESS = 19  # Duo 1.7.7: its MIX row is in run 380, not the first run (H7, #33)


@pytest.fixture
def rig() -> Rig:
    return Rig()


# --- #45: a mute whose source row isn't mapped is refused before sending ------------------


@pytest.mark.parametrize("dry_run", [True, False])
async def test_mute_of_an_unmapped_source_is_refused_before_sending(
    rig: Rig, dry_run: bool
) -> None:
    rig.root.children[CHANNEL2[0]].properties["channelInputSource"] = jv.VInt(WIRELESS)
    server, _ = make_server(rig, dry_run=dry_run)
    async with Client(server) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 2"})
    assert "not mapped yet" in msg and "#45" in msg
    assert rig.property_writes() == []


async def test_mute_of_a_mapped_source_still_verifies(rig: Rig) -> None:
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        out = await call(c, "mute_channel", {"channel": "Channel 1"})
    assert out["sent"] is True and out["verified"] is True
    assert rig.property_writes() == [MUTE]


# --- #46: properties that stream on their own don't fail verification ----------------------


@pytest.mark.parametrize(
    ("node_type", "name", "old", "new"),
    [
        ("STORAGEVOLUME", "storageVolumeState", jv.VString("1|2"), jv.VString("1|1")),
        ("PAD", "padProgress", jv.VDouble.of(0.1), jv.VDouble.of(0.4)),
    ],
)
def test_recording_and_pad_progress_are_volatile(
    monkeypatch: pytest.MonkeyPatch, node_type: str, name: str, old: jv.Var, new: jv.Var
) -> None:
    before = Node("R", {}, [Node("CHANNEL", {"m": jv.VBool(False)}), Node(node_type, {name: old})])
    after = before.copy()
    after.children[0].properties["m"] = jv.VBool(True)
    after.children[1].properties[name] = new
    ok = _approve(monkeypatch, before, "m", jv.VBool(True))
    v = verify_write(before, after, ok)  # type: ignore[arg-type]
    assert v.ok, v.unexpected
    assert [d.name for d in v.ignored] == [name]


# --- #47: a failure after sending says the write was sent ----------------------------------


async def test_failed_verification_is_reported_as_sent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never_ok(*_a: object, **_k: object) -> VerificationResult:
        return VerificationResult(ok=False, target_changed=False, value_matches=False)

    monkeypatch.setattr(writer_module, "verify_write", never_ok)
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert rig.property_writes() == [MUTE]  # it really went out
    assert "write SENT but not verified [verification_failed]" in msg
    assert "write refused" not in msg
    assert "do not tell the user nothing happened" in msg


async def test_verification_resync_failure_is_reported_as_sent(rig: Rig) -> None:
    server, mgr = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "get_status")
        session = mgr._session
        assert session is not None

        def dead_resync() -> StateTree:
            raise SyncTimeoutError("no full sync within 10 s")

        session.resync = dead_resync  # type: ignore[method-assign]
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
        assert rig.property_writes() == [MUTE]
        assert "write SENT but not verified [verify_unavailable]" in msg
        assert "not available" not in msg
        assert mgr._session is None  # the dead session was dropped
        status = await call(c, "get_status")  # and the next call reconnects
        assert status["connected"] is True


# --- #48: '-1' is not Channel 1 -----------------------------------------------------------


@pytest.mark.parametrize("name", ["-1", "channel -1x", "_2", " - 1"])
def test_bare_separators_do_not_name_a_channel(rig: Rig, name: str) -> None:
    with pytest.raises(UnknownChannelError):
        resolve_channel(StateTree(rig.root), name)


@pytest.mark.parametrize("name", ["1", "Channel 1", "channel-1", "ch_1", "strip 1", "CH1"])
def test_channel_names_still_resolve(rig: Rig, name: str) -> None:
    assert resolve_channel(StateTree(rig.root), name).path == MIC1


# --- #63: redaction survives child indexes shifting during verification -------------------


def test_verification_error_redacts_when_children_shift() -> None:
    """A Wi-Fi scan result added under NETWORK during verification moves PROXY
    from (14, 15) to (14, 16). The error text must not print its address."""
    from rodecaster_duo_mcp.safety import SafeWriter, WriteVerificationError
    from rodecaster_duo_mcp.session import DeviceSession
    from rodecaster_duo_mcp.transport import MockTransport, SimulatedDevice
    from tests import fixture_data as fx

    dev = SimulatedDevice.from_full_sync_body(fx.duo177_body())
    proxy = dev.root.children[14].children[15]
    assert proxy.type == "PROXY"
    proxy.properties["proxyAddress"] = jv.VString("proxy.corp.example:3128")

    def scan_result_appears(_frame: ch.PropertyChanged, root: Node) -> None:
        root.children[14].children.insert(0, Node("WIFISCANRESULT", {}))

    dev.side_effect = scan_result_appears
    session = DeviceSession(MockTransport(dev), sync_timeout_s=1.0)
    session.open()
    w = SafeWriter(session, dry_run=False, approval=lambda _a, _i: True)
    with pytest.raises(WriteVerificationError) as info:
        w.write((26,), "hpfOn", jv.VBool(True))
    text = str(info.value)
    assert "proxyAddress" in text  # the diff is still described...
    assert "proxy.corp.example" not in text  # ...but the value is not
