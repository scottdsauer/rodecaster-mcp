"""Protocol-layer exceptions."""

from __future__ import annotations


class ProtocolError(Exception):
    """Base class for wire-protocol errors."""


class DecodeError(ProtocolError):
    """Bytes from the device (or a fixture) could not be decoded."""


class UnsafeFrameError(ProtocolError):
    """An outbound report was refused by a safety guard. Never send it."""
