"""HID framing: report-3 fragmentation, report-4 reassembly, report-1 guard."""

from __future__ import annotations

import inspect

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from rodecaster_mcp.protocol import constants as c
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import tcp_frame
from rodecaster_mcp.protocol.errors import DecodeError, UnsafeFrameError

# --- constants -----------------------------------------------------------------


def test_report_sizes() -> None:
    assert c.REPORT_SIZE == 256
    assert c.REPORT_PAYLOAD == 255
    assert c.MODE_REPORT_SIZE == 64
    assert c.MAX_MESSAGE_LEN == 1024 * 1024
    assert c.SESSION_OPEN_BODY == bytes.fromhex("ad10a7b0")


# --- report 1: never sent (H1) --------------------------------------------------


def test_mode_app_report_constant_is_kept_for_the_record() -> None:
    # H1 (fw 1.7.7, 2026-11-25): session-open alone gives the full sync, so the
    # frame is never sent. The constant stays as documentation.
    assert c.MODE_APP_REPORT == bytes([0x01, 0x4E]) + bytes(62)
    assert c.MODE_APP_REPORT[1] == c.MODE_APP
    assert len(c.MODE_APP_REPORT) == c.MODE_REPORT_SIZE


def test_there_is_no_report1_builder() -> None:
    assert not hasattr(hf, "mode_app_report")
    builders = [
        name
        for name, fn in inspect.getmembers(hf, inspect.isfunction)
        if fn.__module__ == hf.__name__ and "mode" in name.lower()
    ]
    assert builders == []


def test_guard_refuses_mode_app_report_too() -> None:
    with pytest.raises(UnsafeFrameError, match="report 1"):
        hf.check_outbound_report(c.MODE_APP_REPORT)


def test_guard_accepts_only_full_report3s() -> None:
    hf.check_outbound_report(hf.session_open_report())
    for report in hf.fragment(b"\x01" * 600):
        hf.check_outbound_report(report)


@pytest.mark.parametrize("mode", sorted(c.FORBIDDEN_MODE_BYTES))
def test_guard_refuses_forbidden_mode_bytes(mode: int) -> None:
    for size in (2, 24, 64):
        report = bytes([0x01, mode]) + bytes(size - 2)
        with pytest.raises(UnsafeFrameError, match="report 1"):
            hf.check_outbound_report(report)


@pytest.mark.parametrize(
    "report",
    [
        b"",
        bytes([0x01, 0x4E]),  # right byte, wrong padding length
        bytes([0x01, 0x4E]) + bytes(22),  # rodey's 24-byte form; pick one shape only
        bytes([0x01, 0x4E, 0x01]) + bytes(61),  # stray byte in the padding
        bytes([0x02]) + bytes(63),  # input report IDs are never written
        bytes([0x04]) + bytes(255),
        bytes([0x00]) + bytes(255),
        bytes([0x03]) + bytes(100),  # report 3 must be a full 256 bytes
    ],
)
def test_guard_refuses_everything_else(report: bytes) -> None:
    with pytest.raises(UnsafeFrameError):
        hf.check_outbound_report(report)


@given(st.binary(min_size=1, max_size=300))
def test_property_report1_is_never_let_through(report: bytes) -> None:
    """Fuzz: the guard only ever passes full 256-byte report 3s; report 1 never."""
    try:
        hf.check_outbound_report(report)
    except UnsafeFrameError:
        return
    assert report[0] == c.REPORT_PROPERTY_OUT
    assert report[0] != c.REPORT_MODE_OUT
    assert len(report) == c.REPORT_SIZE


@given(st.binary(max_size=300))
def test_property_every_report1_is_refused(tail: bytes) -> None:
    with pytest.raises(UnsafeFrameError, match="report 1"):
        hf.check_outbound_report(bytes([c.REPORT_MODE_OUT]) + tail)


@given(st.binary(max_size=2000))
def test_property_fragmenter_never_emits_report1(body: bytes) -> None:
    for report in hf.fragment(body):
        assert report[0] == c.REPORT_PROPERTY_OUT
        assert report[0] != c.REPORT_MODE_OUT


# --- session open ---------------------------------------------------------------


def test_session_open_report() -> None:
    report = hf.session_open_report()
    assert len(report) == 256
    assert report[:9] == bytes.fromhex("03 04 00 00 00 ad 10 a7 b0")
    assert report[9:] == bytes(247)
    assert report[1:9] == c.SESSION_OPEN
    assert hf.fragment(c.SESSION_OPEN_BODY) == [report]
    assert hf.is_session_open(report)
    assert not hf.is_session_open(c.MODE_APP_REPORT)


# --- fragmentation --------------------------------------------------------------


def test_fragment_single_report() -> None:
    (report,) = hf.fragment(bytes.fromhex("aabb"))
    assert report[0] == 0x03
    assert report[1:5] == (2).to_bytes(4, "little")
    assert report[5:7] == bytes.fromhex("aabb")
    assert report[7:] == bytes(249)


def test_fragment_multi_report() -> None:
    body = bytes(i % 251 for i in range(600))
    reports = hf.fragment(body)
    assert len(reports) == 3  # ceil(604 / 255)
    assert all(len(r) == 256 and r[0] == 0x03 for r in reports)
    # Continuation reports carry no sub-header: payload bytes start at offset 1.
    framed = (600).to_bytes(4, "little") + body
    assert reports[1][1:] == framed[255:510]


def test_fragment_exact_boundary() -> None:
    assert len(hf.fragment(bytes(251))) == 1  # 4 + 251 = 255
    assert len(hf.fragment(bytes(252))) == 2


def test_fragment_rejects_oversize() -> None:
    with pytest.raises(ValueError, match="too long"):
        hf.fragment(bytes(c.MAX_MESSAGE_LEN + 1))


def test_frame_message() -> None:
    assert hf.frame_message(b"\x01\x02") == bytes.fromhex("02000000 0102")


# --- reassembly -------------------------------------------------------------------


def test_reassemble_single_and_multi() -> None:
    r = hf.Reassembler()
    body = bytes(range(256)) * 3
    reports = hf.fragment_as_device(body)
    assert all(rep[0] == 0x04 for rep in reports)
    out: list[hf.Inbound] = []
    for rep in reports:
        out += r.push(rep)
    assert out == [hf.Message(body)]
    assert not r.in_progress


def test_reassemble_back_to_back_messages() -> None:
    r = hf.Reassembler()
    out: list[hf.Inbound] = []
    for rep in hf.fragment_as_device(b"\x02one") + hf.fragment_as_device(b"\x01two" * 200):
        out += r.push(rep)
    assert out == [hf.Message(b"\x02one"), hf.Message(b"\x01two" * 200)]


def test_reassemble_routes_report2_as_ack() -> None:
    r = hf.Reassembler()
    ack = bytes([0x02, 0x41]) + b"RODECaster Duo" + bytes(47)
    assert r.push(ack) == [hf.Ack(ack[1:])]


def test_reassemble_ignores_unknown_report_ids() -> None:
    r = hf.Reassembler()
    assert r.push(bytes([0x07]) + bytes(255)) == []
    assert r.push(b"") == []
    assert r.ignored == 2


def test_reassemble_desync_drops_one_report() -> None:
    r = hf.Reassembler()
    zero_len = bytes([0x04]) + bytes(255)
    huge = bytes([0x04]) + (c.MAX_MESSAGE_LEN + 1).to_bytes(4, "little") + bytes(251)
    assert r.push(zero_len) == []
    assert r.push(huge) == []
    assert r.desyncs == 2
    assert r.push(hf.fragment_as_device(b"\x02ok")[0]) == [hf.Message(b"\x02ok")]


def test_reassemble_short_read_is_zero_padded() -> None:
    r = hf.Reassembler()
    full = hf.fragment_as_device(b"\x02abc")[0]
    assert r.push(full[:12]) == [hf.Message(b"\x02abc")]


def test_reassemble_short_first_report_without_length() -> None:
    # Review L-10: a head too short to carry its length is a desync, not a
    # zero-padded fabricated message.
    r = hf.Reassembler()
    assert r.push(bytes([0x04, 0x05])) == []
    assert r.desyncs == 1


def test_reassemble_overlong_report_rejected() -> None:
    r = hf.Reassembler()
    with pytest.raises(DecodeError, match="longer"):
        r.push(bytes([0x04]) + bytes(300))


def test_reassemble_reset() -> None:
    r = hf.Reassembler()
    r.push(hf.fragment_as_device(bytes(600))[0])
    assert r.in_progress
    r.reset()
    assert not r.in_progress


def test_reassembler_accepts_report3_when_asked() -> None:
    # The mock device reassembles what the host wrote (report 3).
    r = hf.Reassembler(accept_ids=frozenset({c.REPORT_PROPERTY_OUT}))
    assert r.push(hf.session_open_report()) == [hf.Message(c.SESSION_OPEN_BODY)]
    with pytest.raises(ValueError, match="report 1"):
        hf.Reassembler(accept_ids=frozenset({c.REPORT_MODE_OUT}))


def _continuation_looks_like_head(body: bytes) -> bool:
    """Whether a continuation report of ``body`` passes the lost-continuation check."""
    pieces = [rep[1:].ljust(255, b"\x00") for rep in hf.fragment_as_device(body)[1:]]
    return any(hf._looks_like_head(piece) for piece in pieces)


@given(st.lists(st.binary(min_size=1, max_size=1500), max_size=5))
@example([bytes(251) + bytes.fromhex("0300000004")])  # #66: must be skipped, not fail
def test_property_fragment_and_reassemble_are_inverses(bodies: list[bytes]) -> None:
    # Excluded on purpose (#66): a body whose continuation report is itself a
    # valid one-report message (exact length, decodable change frame, zero
    # padding) is indistinguishable from a lost continuation. The reassembler
    # then abandons the message and the tree goes stale, the safe direction
    # (see _looks_like_head and the test below). Real bodies hit this rarely.
    assume(not any(_continuation_looks_like_head(b) for b in bodies))
    r = hf.Reassembler()
    out: list[hf.Inbound] = []
    for body in bodies:
        reports = hf.fragment_as_device(body)
        assert len(reports) == -(-(4 + len(body)) // 255)
        for rep in reports:
            out += r.push(rep)
    assert out == [hf.Message(b) for b in bodies]
    # And the host-side fragmenter produces the same bytes except the report ID.
    for body in bodies:
        assert [rep[1:] for rep in hf.fragment(body)] == [
            rep[1:] for rep in hf.fragment_as_device(body)
        ]


def test_continuation_that_looks_like_a_head_fails_safe() -> None:
    """#66: hypothesis found this body. Its second report reads as a complete
    3-byte change frame (``ChildRemoved((), 0)``), so it's treated as a lost
    continuation, as for a real drop: the message is abandoned, the tail is
    delivered as its own frame, and an integrity error is counted, which marks
    the session's tree stale so writes are refused until a full sync."""
    body = bytes(251) + bytes.fromhex("0300000004")
    assert _continuation_looks_like_head(body)
    r = hf.Reassembler()
    out: list[hf.Inbound] = []
    for rep in hf.fragment_as_device(body):
        out += r.push(rep)
    assert out == [hf.Message(bytes.fromhex("040000"))]
    assert r.integrity_errors == 1


# --- TCP frame (Yeradon fixture container) ---------------------------------------------


def test_tcp_frame_round_trip() -> None:
    raw = tcp_frame.encode_tcp_frame(b"\x02xyz")
    assert raw[:4] == bytes.fromhex("2c9eb4f2")
    assert raw[4:8] == (4).to_bytes(4, "little")
    assert tcp_frame.decode_tcp_frame(raw) == b"\x02xyz"


@pytest.mark.parametrize(
    "raw",
    [
        b"\x00" * 3,
        bytes(8),  # bad magic
        bytes.fromhex("2c9eb4f2 05000000 01"),  # truncated
        bytes.fromhex("2c9eb4f2 01000000 01 02"),  # trailing
    ],
)
def test_tcp_frame_rejects(raw: bytes) -> None:
    with pytest.raises(DecodeError):
        tcp_frame.decode_tcp_frame(raw)
