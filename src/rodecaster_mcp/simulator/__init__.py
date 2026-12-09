"""A virtual RØDECaster console (#117): run the server with no hardware.

``RCD_SIMULATOR=duo`` (or ``pro2``) makes the server talk to a simulated
console built from the shipped, sanitized structure fixtures. It never
constructs the USB transport and never imports ``hid``.
"""

from rodecaster_mcp.simulator.console import SimModel
from rodecaster_mcp.simulator.device import SimulatedDevice

__all__ = ["SimModel", "SimulatedDevice"]
