"""Transport ABC, MockTransport/SimulatedDevice, and HidTransport argument checks.

HidTransport is never opened against real hardware here: every test that
touches it passes a fake ``hid`` module, and none starts the reader thread.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Any

import pytest

from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import constants as c
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.errors import UnsafeFrameError
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.transport import (
    DeviceBusyError,
    DeviceNotFoundError,
    HidDeviceInfo,
    HidTransport,
    MockTransport,
    SimulatedDevice,
    TransportClosedError,
    select_device,
)
from rodecaster_mcp.transport.errors import AmbiguousDeviceError
from tests import fixture_data as fx


def _drain(t: MockTransport) -> list[hf.Inbound]:
    r = hf.Reassembler()
    out: list[hf.Inbound] = []
    while (rep := t.read(0)) is not None:
        out += r.push(rep)
    return out


# --- MockTransport ------------------------------------------------------------


def test_mock_records_writes_and_guards_them() -> None:
    t = MockTransport()
    t.open()
    t.write(hf.session_open_report())
    assert t.writes == [hf.session_open_report()]
    with pytest.raises(UnsafeFrameError):
        t.write(bytes([0x01, 0x4D]) + bytes(62))
    with pytest.raises(UnsafeFrameError):
        t.write(bytes([0x01, 0x55]) + bytes(62))
    assert t.writes == [hf.session_open_report()]  # refused frames never recorded


def test_mock_requires_open() -> None:
    t = MockTransport()
    assert not t.is_open
    with pytest.raises(TransportClosedError):
        t.write(hf.session_open_report())
    with pytest.raises(TransportClosedError):
        t.read(0)


def test_mock_context_manager_and_queue() -> None:
    with MockTransport(inbound=[b"\x04abc"]) as t:
        assert t.is_open
        t.queue_message(b"\x02x")
        assert t.read(0) == b"\x04abc"
        assert t.read(0) is not None
        assert t.read(0) is None
    assert not t.is_open
    t.close()  # idempotent


def test_simulated_device_replays_full_sync_on_session_open() -> None:
    dev = SimulatedDevice.from_full_sync_body(fx.full_sync_body())
    with MockTransport(dev) as t:
        t.write(hf.session_open_report())
        assert _drain(t) == [hf.Message(fx.full_sync_body())]


def test_mock_transport_refuses_report1() -> None:
    dev = SimulatedDevice(Node("Rodecaster"))
    with MockTransport(dev) as t:
        with pytest.raises(UnsafeFrameError, match="report 1"):
            t.write(c.MODE_APP_REPORT)
        assert t.writes == [] and _drain(t) == []


def test_reassembler_still_surfaces_report2_acks() -> None:
    # H2: no ACK has ever arrived on fw 1.7.7, but one would still be recorded.
    with MockTransport() as t:
        t.queue_report(bytes([c.REPORT_RESPONSE_IN]) + b"A" + bytes(62))
        (ack,) = _drain(t)
        assert isinstance(ack, hf.Ack) and ack.data.startswith(b"A")


def test_simulated_device_applies_writes_without_echo() -> None:
    dev = SimulatedDevice(Node("R", {}, [Node("CHANNEL", {"hpfOn": jv.VBool(False)})]))
    with MockTransport(dev) as t:
        body = ch.encode_change(ch.PropertyChanged((0,), "hpfOn", jv.VBool(True)))
        for rep in hf.fragment(body):
            t.write(rep)
        assert _drain(t) == []  # no echo, like the real device
        assert dev.root.children[0].properties["hpfOn"] == jv.VBool(True)
        assert dev.received == [ch.PropertyChanged((0,), "hpfOn", jv.VBool(True))]


def test_simulated_device_creates_missing_properties_like_the_real_one() -> None:
    dev = SimulatedDevice(Node("R", {}, [Node("CHANNEL")]))
    dev.handle_message(ch.encode_change(ch.PropertyChanged((0,), "junk", jv.VInt(1))))
    assert "junk" in dev.root.children[0].properties
    dev.handle_message(ch.encode_change(ch.PropertyChanged((9,), "junk", jv.VInt(1))))  # no node


def test_simulated_device_can_ignore_writes_and_add_side_effects() -> None:
    def side_effect(frame: ch.PropertyChanged, root: Node) -> None:
        root.children[1].properties["other"] = jv.VInt(5)

    dev = SimulatedDevice(
        Node("R", {}, [Node("A", {"x": jv.VInt(0)}), Node("B", {"other": jv.VInt(0)})]),
        side_effect=side_effect,
    )
    dev.handle_message(ch.encode_change(ch.PropertyChanged((0,), "x", jv.VInt(1))))
    assert dev.root.children[1].properties["other"] == jv.VInt(5)
    dev.ignore_writes = True
    dev.handle_message(ch.encode_change(ch.PropertyChanged((0,), "x", jv.VInt(2))))
    assert dev.root.children[0].properties["x"] == jv.VInt(1)


def test_simulated_device_ignores_garbage() -> None:
    dev = SimulatedDevice(Node("R"))
    assert dev.handle_message(b"\xff") == []
    assert dev.handle_message(ch.encode_change(ch.ChildRemoved((), 0))) == []


# --- HidTransport: device selection (pure) ----------------------------------------------------


def _info(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "path": b"/dev/a",
        "vendor_id": 0x19F7,
        "product_id": 0x0093,
        "usage_page": 0xFF00,
        "usage": 1,
        "interface_number": 9,
        "product_string": "RODECaster Duo",
        "serial_number": "X",
    }
    base.update(kw)
    return base


def test_select_device_matches_vid_usage_page_and_name() -> None:
    info = select_device([_info()])
    assert info == HidDeviceInfo(b"/dev/a", "RODECaster Duo", 0xFF00, 1, 9)


def test_select_device_ignores_pid() -> None:
    # Any PID is fine; the PID changes with firmware.
    assert select_device([_info(product_id=0x1234)]).path == b"/dev/a"


@pytest.mark.parametrize(
    "override",
    [
        {"vendor_id": 0x1234},
        {"usage_page": 0x000C},
        {"product_string": "Some Other Thing"},
        {"product_string": None},
    ],
)
def test_select_device_rejects_non_matching(override: dict[str, Any]) -> None:
    with pytest.raises(DeviceNotFoundError):
        select_device([_info(**override)])


def test_select_device_accepts_unicode_product_name() -> None:
    assert select_device([_info(product_string="RØDECaster Duo")]).product == "RØDECaster Duo"


def test_select_device_accepts_windows_generic_product_from_rode_on_interface_9() -> None:
    # Duo fw 1.7.7 on Windows 11: hidapi reports the interface string as the product.
    info = select_device([_info(product_string="HID Interface", manufacturer_string="RØDE")])
    assert info == HidDeviceInfo(b"/dev/a", "HID Interface", 0xFF00, 1, 9)


@pytest.mark.parametrize(
    "override",
    [
        {"manufacturer_string": "Someone Else"},
        {"manufacturer_string": None},
        {"interface_number": 3},
        {"interface_number": -1},
        {"usage_page": 0x000C},
        {"vendor_id": 0x1234},
    ],
)
def test_select_device_generic_product_needs_rode_on_interface_9(override: dict[str, Any]) -> None:
    info = _info(product_string="HID Interface", manufacturer_string="RØDE")
    info.update(override)
    with pytest.raises(DeviceNotFoundError):
        select_device([info])


def test_select_device_disambiguates_by_usage_then_interface() -> None:
    # Prior art: the Pro II exposes a second 0xFF00 interface (interface 3).
    infos = [
        _info(path=b"/dev/mute", interface_number=3, usage=2),
        _info(path=b"/dev/ctl"),
    ]
    assert select_device(infos).path == b"/dev/ctl"
    infos = [_info(path=b"/dev/x", interface_number=3), _info(path=b"/dev/ctl")]
    assert select_device(infos).path == b"/dev/ctl"


def test_select_device_ambiguous() -> None:
    with pytest.raises(AmbiguousDeviceError):
        select_device([_info(path=b"/dev/a"), _info(path=b"/dev/b")])


def test_select_device_explicit_path() -> None:
    infos = [_info(path=b"/dev/a"), _info(path=b"/dev/b")]
    assert select_device(infos, path=b"/dev/b").path == b"/dev/b"
    with pytest.raises(DeviceNotFoundError):
        select_device(infos, path=b"/dev/zzz")


def test_select_device_duplicate_entries_for_same_path() -> None:
    assert select_device([_info(), _info()]).path == b"/dev/a"


# --- HidTransport: constructor and open errors (fake hid module) --------------------------


class FakeHidModule:
    def __init__(self, infos: list[dict[str, Any]], open_error: Exception | None = None) -> None:
        self.infos = infos
        self.open_error = open_error
        self.enumerate_calls: list[tuple[int, int]] = []

    def enumerate(self, vid: int = 0, pid: int = 0) -> list[dict[str, Any]]:
        self.enumerate_calls.append((vid, pid))
        return self.infos

    def device(self) -> FakeHidModule:
        return self

    def open_path(self, path: bytes) -> None:
        if self.open_error is not None:
            raise self.open_error


def test_hid_transport_constructor_does_not_import_hid() -> None:
    code = (
        "import sys; from rodecaster_mcp.transport import HidTransport; "
        "HidTransport(); assert 'hid' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"read_timeout_ms": 0}, "read_timeout_ms"),
        ({"read_timeout_ms": 5000}, "read_timeout_ms"),
        ({"queue_limit": 0}, "queue_limit"),
        ({"product_match": ""}, "product_match"),
    ],
)
def test_hid_transport_rejects_bad_arguments(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        HidTransport(**kwargs)


def test_hid_transport_not_open_by_default() -> None:
    t = HidTransport(hid_module=FakeHidModule([]))
    assert not t.is_open
    with pytest.raises(TransportClosedError):
        t.read(0)
    t.close()  # closing an unopened transport is a no-op


def test_hid_transport_open_not_found() -> None:
    fake = FakeHidModule([])
    with pytest.raises(DeviceNotFoundError, match="RØDECaster"):
        HidTransport(hid_module=fake).open()
    assert fake.enumerate_calls == [(c.VENDOR_ID, 0)]  # VID only; never a PID


def test_hid_transport_open_busy_gives_clear_error() -> None:
    fake = FakeHidModule([_info()], open_error=OSError("open failed"))
    with pytest.raises(DeviceBusyError, match="RØDECaster App"):
        HidTransport(hid_module=fake).open()


# --- #54: only the main control interface (9) is ever opened ----------------------------


def test_select_device_refuses_a_secondary_port_interface() -> None:
    """Prior art O: the Pro II's secondary port exposes a 0xFF00 interface 3."""
    secondary = _info(
        path=b"/dev/secondary", interface_number=3, product_string="RØDECaster Pro II"
    )
    with pytest.raises(DeviceNotFoundError, match="main USB-C port"):
        select_device([secondary])


def test_select_device_prefers_interface_9_when_both_ports_are_connected() -> None:
    main = _info(path=b"/dev/main")
    secondary = _info(path=b"/dev/secondary", interface_number=3)
    assert select_device([secondary, main]).path == b"/dev/main"


def test_select_device_accepts_an_unreported_interface_number() -> None:
    """Platforms that report -1 still work (no interface to compare)."""
    assert select_device([_info(interface_number=-1)]).path == b"/dev/a"


def test_select_device_keeps_the_usage_1_collection_of_a_path() -> None:
    other = _info(usage=2)
    assert select_device([other, _info()]).usage == 1
