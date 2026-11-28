"""JUCE compressed ints and ``var`` encoding (protocol/juce_var.py)."""

from __future__ import annotations

import contextlib
import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.errors import DecodeError
from tests.strategies import vars_

# --- compressed int ----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "encoded"),
    [
        (0, "00"),
        (1, "01 01"),
        (28, "01 1c"),
        (255, "01 ff"),
        (256, "02 00 01"),
        (702, "02 be 02"),
        (0x10000, "03 00 00 01"),
        (0xFFFFFFFF, "04 ff ff ff ff"),
        (-1, "81 01"),
        (-300, "82 2c 01"),
    ],
)
def test_compressed_int_vectors(value: int, encoded: str) -> None:
    raw = bytes.fromhex(encoded)
    assert jv.encode_compressed_int(value) == raw
    assert jv.Reader(raw).compressed_int() == value


@given(st.integers(min_value=-(2**32 - 1), max_value=2**32 - 1))
def test_compressed_int_round_trip(value: int) -> None:
    raw = jv.encode_compressed_int(value)
    r = jv.Reader(raw)
    assert r.compressed_int() == value
    assert r.at_end()


@pytest.mark.parametrize("value", [2**32, -(2**32), 2**40])
def test_compressed_int_out_of_range(value: int) -> None:
    with pytest.raises(ValueError, match="compressed int"):
        jv.encode_compressed_int(value)


def test_compressed_int_rejects_more_than_four_bytes() -> None:
    with pytest.raises(DecodeError, match="compressed int"):
        jv.Reader(bytes.fromhex("05 01 02 03 04 05")).compressed_int()


def test_compressed_int_truncated() -> None:
    with pytest.raises(DecodeError):
        jv.Reader(bytes.fromhex("02 01")).compressed_int()
    with pytest.raises(DecodeError):
        jv.Reader(b"").compressed_int()


def test_non_negative_compressed_int() -> None:
    with pytest.raises(DecodeError, match="negative"):
        jv.Reader(bytes.fromhex("81 01")).index()
    assert jv.Reader(bytes.fromhex("01 05")).index() == 5


# --- var markers: the JUCE convention, NOT rodey's swapped one ---------------


def test_markers_follow_juce() -> None:
    assert jv.Marker.INT == 0x01
    assert jv.Marker.BOOL_TRUE == 0x02  # rodey has these two swapped
    assert jv.Marker.BOOL_FALSE == 0x03
    assert jv.Marker.DOUBLE == 0x04
    assert jv.Marker.STRING == 0x05
    assert jv.Marker.INT64 == 0x06
    assert jv.Marker.ARRAY == 0x07
    assert jv.Marker.BINARY == 0x08
    assert jv.Marker.UNDEFINED == 0x09


@pytest.mark.parametrize(
    ("var", "encoded"),
    [
        (jv.VBool(True), "01 01 02"),
        (jv.VBool(False), "01 01 03"),
        (jv.VInt(75), "01 05 01 4b 00 00 00"),
        (jv.VInt(-1), "01 05 01 ff ff ff ff"),
        (jv.VDouble.of(1.0), "01 09 04 00 00 00 00 00 00 f0 3f"),
        (jv.VInt64(1), "01 09 06 01 00 00 00 00 00 00 00"),
        (jv.VString("ab"), "01 04 05 61 62 00"),
        (jv.VString(""), "01 02 05 00"),
        (jv.VBinary(bytes.fromhex("010102010102")), "01 07 08 01 01 02 01 01 02"),
        (jv.VArray((jv.VInt(1), jv.VBool(True))), "01 0d 07 01 02 01 05 01 01 00 00 00 01 01 02"),
        (jv.VUndefined(), "01 01 09"),
        (jv.VUndefined(empty_frame=True), "00"),
        (jv.VUnknown(0x0A, b"\x01\x02"), "01 03 0a 01 02"),
    ],
)
def test_var_vectors(var: jv.Var, encoded: str) -> None:
    raw = bytes.fromhex(encoded)
    assert jv.encode_var(var) == raw
    r = jv.Reader(raw)
    assert r.var() == var
    assert r.at_end()


def test_double_preserves_bits() -> None:
    d = jv.VDouble.of(0.5)
    assert d.value == 0.5
    nan = jv.VDouble(0x7FF4000000000001)  # a signalling NaN payload
    assert math.isnan(nan.value)
    assert jv.Reader(jv.encode_var(nan)).var() == nan


def test_int_range_checked() -> None:
    with pytest.raises(ValueError, match="int32"):
        jv.encode_var(jv.VInt(2**31))
    with pytest.raises(ValueError, match="int64"):
        jv.encode_var(jv.VInt64(2**63))


def test_string_with_nul_rejected_on_encode() -> None:
    with pytest.raises(ValueError, match="NUL"):
        jv.encode_var(jv.VString("a\x00b"))


@pytest.mark.parametrize(
    "encoded",
    [
        "01 03 01 4b 00",  # int with a 2-byte payload
        "01 02 02 00",  # bool with a stray payload byte
        "01 03 05 61 62",  # string without the trailing NUL
        "01 04 05 61 00 00",  # string with two NULs
        "01 03 05 ff 00",  # string that is not UTF-8
        "01 05 04 00 00 00 00",  # double with 4 bytes
        "01 02 09 00",  # undefined with a payload
        "01 03 07 01 00",  # array whose element does not fill the frame exactly
    ],
)
def test_malformed_known_types_are_preserved_raw(encoded: str) -> None:
    raw = bytes.fromhex(encoded)
    var = jv.Reader(raw).var()
    assert isinstance(var, jv.VUnknown)
    assert jv.encode_var(var) == raw


def test_var_truncated() -> None:
    with pytest.raises(DecodeError):
        jv.Reader(bytes.fromhex("01 05 01 4b")).var()


def test_negative_var_length_is_void_frame() -> None:
    # JUCE treats numBytes <= 0 as a void var. A negative length is not
    # canonical, so we refuse it rather than lose bytes on re-encode.
    with pytest.raises(DecodeError):
        jv.Reader(bytes.fromhex("81 01")).var()


def test_cstring() -> None:
    r = jv.Reader(b"CHANNEL\x00rest")
    assert r.cstring() == "CHANNEL"
    assert r.remaining() == 4
    with pytest.raises(DecodeError, match="NUL"):
        jv.Reader(b"no-terminator").cstring()
    with pytest.raises(DecodeError, match="UTF-8"):
        jv.Reader(b"\xff\x00").cstring()


def test_encode_cstring_rejects_nul() -> None:
    assert jv.encode_cstring("abc") == b"abc\x00"
    with pytest.raises(ValueError, match="NUL"):
        jv.encode_cstring("a\x00")


def test_reader_u8_and_end() -> None:
    r = jv.Reader(b"\x07")
    assert r.u8() == 7
    assert r.at_end()
    with pytest.raises(DecodeError):
        r.u8()


def test_to_python() -> None:
    assert jv.to_python(jv.VInt(3)) == 3
    assert jv.to_python(jv.VBool(True)) is True
    assert jv.to_python(jv.VDouble.of(0.25)) == 0.25
    assert jv.to_python(jv.VString("x")) == "x"
    assert jv.to_python(jv.VInt64(9)) == 9
    assert jv.to_python(jv.VArray((jv.VInt(1),))) == [1]
    assert jv.to_python(jv.VBinary(b"\x01\xff")) == {"binary": "01ff"}
    assert jv.to_python(jv.VUndefined()) is None
    assert jv.to_python(jv.VUnknown(0x0B, b"\xaa")) == {"unknown_marker": 11, "raw": "aa"}
    assert jv.to_python(jv.VDouble.of(math.inf)) == {"double_bits": "7ff0000000000000"}


def test_type_name() -> None:
    assert jv.type_name(jv.VBool(False)) == "bool"
    assert jv.type_name(jv.VInt(0)) == "int"
    assert jv.type_name(jv.VUnknown(1, b"")) == "unknown(0x01)"


@given(vars_())
def test_var_round_trip(var: jv.Var) -> None:
    raw = jv.encode_var(var)
    r = jv.Reader(raw)
    assert r.var() == var
    assert r.at_end()


@given(st.binary(max_size=64))
def test_decoder_never_crashes_unexpectedly(data: bytes) -> None:
    # Arbitrary bytes either decode or raise DecodeError; nothing else.
    with contextlib.suppress(DecodeError):
        jv.Reader(data).var()
