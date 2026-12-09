"""A virtual RØDECaster console (#117): run the server with no hardware.

``RCD_SIMULATOR=duo`` (or ``pro2``) makes the server talk to a simulated
console built from the shipped, sanitized structure fixtures. It never
constructs the USB transport and never imports ``hid``.

``transport.mock`` imports :class:`SimulatedDevice` from here, so this module
stays light: the factory (and the show loader behind it) load on first use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rodecaster_mcp.simulator.console import SimModel
from rodecaster_mcp.simulator.device import SimulatedDevice

if TYPE_CHECKING:
    from rodecaster_mcp.simulator.factory import simulated_device, simulator_factory

__all__ = ["SimModel", "SimulatedDevice", "simulated_device", "simulator_factory"]


def __getattr__(name: str) -> Any:
    if name in ("simulated_device", "simulator_factory"):
        from rodecaster_mcp.simulator import factory

        return getattr(factory, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
