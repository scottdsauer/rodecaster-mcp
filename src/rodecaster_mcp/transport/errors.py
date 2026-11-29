"""Transport exceptions."""

from __future__ import annotations


class TransportError(Exception):
    """The transport failed (I/O error, device gone, reader thread died)."""


class TransportClosedError(TransportError):
    """The transport is not open."""


class DeviceNotFoundError(TransportError):
    """No matching RØDECaster HID control interface was found."""


class AmbiguousDeviceError(DeviceNotFoundError):
    """More than one matching interface; pass an explicit path."""


class DeviceBusyError(TransportError):
    """The interface exists but could not be opened (most likely held by another process)."""
