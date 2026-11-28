"""JUCE compressed integers, C strings and ``juce::var`` values.

Wire formats (JUCE ``OutputStream`` / ``var::writeToStream``), as used by
``ValueTreeSynchroniser`` on the RØDECaster:

* **compressed int**: one size byte (low 7 bits = number of magnitude bytes,
  at most 4; bit 7 = negative), then the magnitude little-endian. Zero is the
  single byte ``00``.
* **C string**: UTF-8 bytes then a NUL.
* **var**: ``compressed_int(1 + len(payload)) | marker | payload``. A frame of
  length 0 is a void var.

Var markers follow JUCE. ``0x02`` is **true** and ``0x03`` is **false**; rodey
has these two swapped (see docs/research/PRIOR-ART-NOTES.md §3.4).

Decoding is lossless: decode then encode reproduces the input bytes. A frame
whose payload does not match its marker's canonical encoding (a wrong length,
a string without its NUL, a non-canonical nested int) is kept as
:class:`VUnknown` with the raw payload rather than being "fixed up".

Ported from the behaviour of Yeradon/rodecaster-protocol ``src/juce_var.rs``
(MIT); written independently.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Final

from rodecaster_duo_mcp.protocol.errors import DecodeError

_MAX_MAGNITUDE: Final[int] = 2**32 - 1
"""A compressed int carries at most 4 magnitude bytes."""

MAX_VAR_NESTING: Final[int] = 16
"""Arrays nested deeper than this are refused (DecodeError, never RecursionError)."""


class NestingError(DecodeError):
    """Vars nested deeper than :data:`MAX_VAR_NESTING`."""


class Marker(IntEnum):
    """``juce::var`` ``VariantStreamMarkers``."""

    INT = 0x01
    BOOL_TRUE = 0x02
    BOOL_FALSE = 0x03
    DOUBLE = 0x04
    STRING = 0x05
    INT64 = 0x06
    ARRAY = 0x07
    BINARY = 0x08
    UNDEFINED = 0x09


# --- value types -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VInt:
    """32-bit signed int (marker 0x01, 4 bytes LE)."""

    value: int


@dataclass(frozen=True, slots=True)
class VBool:
    """Boolean (marker 0x02 true / 0x03 false, no payload)."""

    value: bool


@dataclass(frozen=True, slots=True)
class VDouble:
    """IEEE-754 double (marker 0x04). Stored as raw bits so NaN payloads round-trip."""

    bits: int

    @classmethod
    def of(cls, value: float) -> VDouble:
        return cls(struct.unpack("<Q", struct.pack("<d", value))[0])

    @property
    def value(self) -> float:
        result: float = struct.unpack("<d", struct.pack("<Q", self.bits))[0]
        return result


@dataclass(frozen=True, slots=True)
class VString:
    """UTF-8 string (marker 0x05; payload is the bytes plus one NUL)."""

    value: str


@dataclass(frozen=True, slots=True)
class VInt64:
    """64-bit signed int (marker 0x06, 8 bytes LE)."""

    value: int


@dataclass(frozen=True, slots=True)
class VArray:
    """Array (marker 0x07): compressed-int count, then that many vars."""

    items: tuple[Var, ...]


@dataclass(frozen=True, slots=True)
class VBinary:
    """Binary blob / ``MemoryBlock`` (marker 0x08): the rest of the frame."""

    data: bytes


@dataclass(frozen=True, slots=True)
class VUndefined:
    """Void var: marker 0x09, or (``empty_frame=True``) a zero-length frame ``00``."""

    empty_frame: bool = False


@dataclass(frozen=True, slots=True)
class VUnknown:
    """Unrecognised marker, or a known marker with a non-canonical payload. Kept raw."""

    marker: int
    payload: bytes


Var = VInt | VBool | VDouble | VString | VInt64 | VArray | VBinary | VUndefined | VUnknown


# --- encoding ----------------------------------------------------------------


def encode_compressed_int(value: int) -> bytes:
    """Encode ``value`` as a JUCE compressed int."""
    magnitude = abs(value)
    if magnitude > _MAX_MAGNITUDE:
        raise ValueError(f"compressed int out of range: {value}")
    body = b""
    while magnitude:
        body += bytes([magnitude & 0xFF])
        magnitude >>= 8
    size = len(body) | (0x80 if value < 0 else 0)
    return bytes([size]) + body


def encode_cstring(text: str) -> bytes:
    """Encode a NUL-terminated UTF-8 string."""
    if "\x00" in text:
        raise ValueError(f"string contains NUL: {text!r}")
    return text.encode("utf-8") + b"\x00"


def _payload(var: Var) -> tuple[int, bytes]:
    match var:
        case VInt(value):
            if not -(2**31) <= value < 2**31:
                raise ValueError(f"VInt out of int32 range: {value}")
            return Marker.INT, struct.pack("<i", value)
        case VBool(value):
            return (Marker.BOOL_TRUE if value else Marker.BOOL_FALSE), b""
        case VDouble(bits):
            return Marker.DOUBLE, struct.pack("<Q", bits)
        case VString(value):
            return Marker.STRING, encode_cstring(value)
        case VInt64(value):
            if not -(2**63) <= value < 2**63:
                raise ValueError(f"VInt64 out of int64 range: {value}")
            return Marker.INT64, struct.pack("<q", value)
        case VArray(items):
            return Marker.ARRAY, encode_compressed_int(len(items)) + b"".join(
                encode_var(v) for v in items
            )
        case VBinary(data):
            return Marker.BINARY, data
        case VUndefined():
            return Marker.UNDEFINED, b""
        case VUnknown(marker, payload):
            return marker, payload


def encode_var(var: Var) -> bytes:
    """Encode a var as ``compressed_int(1 + len) | marker | payload``."""
    if isinstance(var, VUndefined) and var.empty_frame:
        return b"\x00"
    marker, payload = _payload(var)
    return encode_compressed_int(1 + len(payload)) + bytes([marker]) + payload


# --- decoding ----------------------------------------------------------------


class Reader:
    """A bounds-checked cursor over a byte string. Every failure is a DecodeError."""

    __slots__ = ("_data", "_pos")

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self._data = data
        self._pos = pos

    @property
    def pos(self) -> int:
        return self._pos

    def remaining(self) -> int:
        return len(self._data) - self._pos

    def at_end(self) -> bool:
        return self._pos >= len(self._data)

    def take(self, n: int) -> bytes:
        if n < 0 or self._pos + n > len(self._data):
            raise DecodeError(f"truncated: need {n} bytes at offset {self._pos}")
        chunk = self._data[self._pos : self._pos + n]
        self._pos += n
        return chunk

    def u8(self) -> int:
        return self.take(1)[0]

    def compressed_int(self) -> int:
        size = self.u8()
        count = size & 0x7F
        if count > 4:
            raise DecodeError(f"compressed int with {count} bytes at offset {self._pos - 1}")
        raw = self.take(count)
        if (count and raw[-1] == 0) or size == 0x80:
            # JUCE never writes a zero high byte or a "negative zero"; refusing
            # them keeps decode -> encode byte-exact for paths and counts too.
            raise DecodeError(f"non-canonical compressed int at offset {self._pos - count - 1}")
        value = int.from_bytes(raw, "little")
        return -value if size & 0x80 else value

    def index(self) -> int:
        """A compressed int that must be non-negative (counts, child indexes)."""
        value = self.compressed_int()
        if value < 0:
            raise DecodeError(f"unexpected negative count/index {value}")
        return value

    def cstring(self) -> str:
        end = self._data.find(b"\x00", self._pos)
        if end < 0:
            raise DecodeError(f"string at offset {self._pos} has no NUL terminator")
        raw = self._data[self._pos : end]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DecodeError(f"string at offset {self._pos} is not UTF-8") from exc
        self._pos = end + 1
        return text

    def var(self, _depth: int = 0) -> Var:
        if _depth > MAX_VAR_NESTING:
            raise NestingError(f"var arrays nested deeper than {MAX_VAR_NESTING}")
        start = self._pos
        length = self.compressed_int()
        if length <= 0:
            var: Var = VUndefined(empty_frame=True)
        else:
            marker = self.u8()
            payload = self.take(length - 1)
            var = _interpret(marker, payload, _depth)
        if encode_var(var) != self._data[start : self._pos]:
            raise DecodeError(f"non-canonical var length frame at offset {start}")
        return var


def _interpret(marker: int, payload: bytes, depth: int) -> Var:
    """Decode a known marker strictly; fall back to VUnknown if not canonical."""
    try:
        var = _decode_known(marker, payload, depth)
        if var is not None and _payload(var) == (marker, payload):
            return var
    except NestingError:
        raise
    except (DecodeError, UnicodeDecodeError, ValueError):
        pass
    return VUnknown(marker, payload)


def _decode_known(marker: int, payload: bytes, depth: int) -> Var | None:
    match marker:
        case Marker.INT if len(payload) == 4:
            return VInt(struct.unpack("<i", payload)[0])
        case Marker.BOOL_TRUE:
            return VBool(True)
        case Marker.BOOL_FALSE:
            return VBool(False)
        case Marker.DOUBLE if len(payload) == 8:
            return VDouble(struct.unpack("<Q", payload)[0])
        case Marker.STRING if payload.endswith(b"\x00"):
            return VString(payload[:-1].decode("utf-8"))
        case Marker.INT64 if len(payload) == 8:
            return VInt64(struct.unpack("<q", payload)[0])
        case Marker.ARRAY:
            r = Reader(payload)
            items = tuple(r.var(depth + 1) for _ in range(r.index()))
            return VArray(items) if r.at_end() else None
        case Marker.BINARY:
            return VBinary(payload)
        case Marker.UNDEFINED:
            return VUndefined()
        case _:
            return None


# --- helpers -------------------------------------------------------------------


def type_name(var: Var) -> str:
    """Short type label, e.g. ``"bool"``; used for type-match checks and logs."""
    match var:
        case VUnknown(marker, _):
            return f"unknown(0x{marker:02x})"
        case _:
            return {
                VInt: "int",
                VBool: "bool",
                VDouble: "double",
                VString: "string",
                VInt64: "int64",
                VArray: "array",
                VBinary: "binary",
                VUndefined: "undefined",
            }[type(var)]


JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]


def to_python(var: Var) -> JsonValue:
    """Convert a var to a JSON-compatible value (lossy only for exotic doubles)."""
    match var:
        case VInt(v) | VInt64(v):
            return v
        case VBool(v):
            return v
        case VDouble(bits):
            f = var.value
            if f != f or f in (float("inf"), float("-inf")):
                return {"double_bits": f"{bits:016x}"}
            return f
        case VString(v):
            return v
        case VArray(items):
            return [to_python(i) for i in items]
        case VBinary(data):
            return {"binary": data.hex()}
        case VUndefined():
            return None
        case VUnknown(marker, payload):
            return {"unknown_marker": marker, "raw": payload.hex()}
