"""Pin the safety-critical protocol constants. See CLAUDE.md safety rules."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rodecaster_duo_mcp.protocol import constants as c


def test_device_matching_constants() -> None:
    assert c.VENDOR_ID == 0x19F7
    assert c.HID_USAGE_PAGE == 0xFF00
    assert c.HID_USAGE == 1
    assert c.HID_INTERFACE == 9


def test_report_ids() -> None:
    assert c.ReportId.MODE_OUT == 1
    assert c.ReportId.RESPONSE_IN == 2
    assert c.ReportId.PROPERTY_OUT == 3
    assert c.ReportId.NOTIFY_IN == 4
    assert (c.REPORT_MODE_OUT, c.REPORT_RESPONSE_IN, c.REPORT_PROPERTY_OUT, c.REPORT_NOTIFY_IN) == (
        1,
        2,
        3,
        4,
    )
    assert len({int(r) for r in c.ReportId}) == len(c.ReportId)


def test_mode_app_is_the_only_allowed_mode_byte() -> None:
    assert c.MODE_APP == 0x4E
    assert c.ALLOWED_MODE_BYTES == frozenset({0x4E})


def test_forbidden_mode_bytes() -> None:
    assert c.FORBIDDEN_MODE_BYTES == frozenset({0x4D, 0x55})
    assert isinstance(c.FORBIDDEN_MODE_BYTES, frozenset)


def test_mode_app_not_forbidden() -> None:
    assert c.MODE_APP not in c.FORBIDDEN_MODE_BYTES
    assert c.ALLOWED_MODE_BYTES.isdisjoint(c.FORBIDDEN_MODE_BYTES)


@given(st.integers(min_value=0, max_value=0xFF))
def test_every_byte_is_either_mode_app_or_not_allowed(b: int) -> None:
    if b in c.ALLOWED_MODE_BYTES:
        assert b == c.MODE_APP
        assert b not in c.FORBIDDEN_MODE_BYTES


def test_session_open_body() -> None:
    assert c.SESSION_OPEN == bytes([0x04, 0x00, 0x00, 0x00, 0xAD, 0x10, 0xA7, 0xB0])
    assert isinstance(c.SESSION_OPEN, bytes)  # immutable
    assert len(c.SESSION_OPEN) == 8


def test_documented_duo_ids() -> None:
    assert c.DOC_DUO_COMPOSITE_PID == 0x83B5
    assert c.DOC_DUO_HID_PID == 0x0093
    assert c.DOC_DUO_BCD_DEVICE == 0x0177


def test_no_pid_matching_constant_exported() -> None:
    # PIDs change with firmware; there must be no PRODUCT_ID-style matching constant.
    names = {n for n in dir(c) if not n.startswith("_")}
    assert not {n for n in names if "PID" in n and not n.startswith("DOC_")}
