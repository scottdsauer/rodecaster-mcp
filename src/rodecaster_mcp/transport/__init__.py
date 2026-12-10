"""USB HID transport layer.

- :class:`Transport`: the interface. ``write()`` runs the outbound report guard.
- :class:`HidTransport`: hidapi, one handle, always-on reader thread.
  ``hid`` is imported lazily inside ``open()``; importing this package never
  loads it.
- :class:`MockTransport` + :class:`SimulatedDevice`: in-memory, for tests.

Rules (CLAUDE.md): match on VID + usage page + product name (or manufacturer RØDE on
interface 9 when Windows reports a generic product string), never on PID;
never stop draining input while open; one process holds the device; report a
busy device clearly.
"""

from rodecaster_mcp.transport.base import Transport
from rodecaster_mcp.transport.errors import (
    AmbiguousDeviceError,
    DeviceBusyError,
    DeviceNotFoundError,
    TransportClosedError,
    TransportError,
)
from rodecaster_mcp.transport.hid_transport import HidDeviceInfo, HidTransport, select_device
from rodecaster_mcp.transport.mock import MockTransport, SimulatedDevice

__all__ = [
    "AmbiguousDeviceError",
    "DeviceBusyError",
    "DeviceNotFoundError",
    "HidDeviceInfo",
    "HidTransport",
    "MockTransport",
    "SimulatedDevice",
    "Transport",
    "TransportClosedError",
    "TransportError",
    "select_device",
]
