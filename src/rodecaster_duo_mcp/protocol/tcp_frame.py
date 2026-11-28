"""Yeradon's TCP-bridge frame, used only to read the third-party Duo fixture.

``u32le magic 0xF2B49E2C | u32le payload_len | payload``. This is how the
on-device ``rc_audio_mixer`` service frames messages over TCP. It is **not**
the USB HID framing; see :mod:`rodecaster_duo_mcp.protocol.hid_framing`.
"""

from __future__ import annotations

from typing import Final

from rodecaster_duo_mcp.protocol.errors import DecodeError

TCP_MAGIC: Final[int] = 0xF2B49E2C


def encode_tcp_frame(payload: bytes) -> bytes:
    return TCP_MAGIC.to_bytes(4, "little") + len(payload).to_bytes(4, "little") + payload


def decode_tcp_frame(data: bytes) -> bytes:
    """Return the payload of exactly one TCP frame (no trailing bytes allowed)."""
    if len(data) < 8:
        raise DecodeError("TCP frame shorter than its 8-byte header")
    if int.from_bytes(data[:4], "little") != TCP_MAGIC:
        raise DecodeError(f"bad TCP frame magic {data[:4].hex()}")
    length = int.from_bytes(data[4:8], "little")
    if len(data) != 8 + length:
        raise DecodeError(f"TCP frame declares {length} payload bytes, has {len(data) - 8}")
    return data[8:]
