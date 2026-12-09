"""The transport factory the server uses under ``RCD_SIMULATOR`` (#117)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from rodecaster_mcp.simulator.console import SimModel, base_root, mute_cascade
from rodecaster_mcp.simulator.device import SimulatedDevice
from rodecaster_mcp.simulator.show import apply_show, builtin_show

KEEP: Final = 256
"""Recent frames and reports a simulator keeps for debugging; it runs for hours."""

if TYPE_CHECKING:
    from rodecaster_mcp.transport.mock import MockTransport


def simulated_device(model: SimModel) -> SimulatedDevice:
    """A fresh simulated console of ``model``, started from its built-in show."""
    root = base_root(model)
    show = builtin_show(model)
    if show is not None:
        apply_show(root, show)
    device = SimulatedDevice(root, side_effect=mute_cascade, keep=KEEP)
    # Like the Duo on fw 1.7.7 (#107): a strip mute's cascade arrives as
    # notifications just after the next full sync, not inside it.
    device.late_side_effects = model is SimModel.DUO
    return device


class SimulatorFactory:
    """Each call returns a new transport over **one** shared simulated console, so
    a reconnect (or release and reopen) keeps the console's state, like hardware.
    ``device`` is that console, for the virtual desk (#117 phase 2b)."""

    def __init__(self, model: SimModel) -> None:
        self.model = model
        self.device = simulated_device(model)

    def __call__(self) -> MockTransport:
        # Imported here: transport.mock imports this package's device module.
        from rodecaster_mcp.transport.mock import MockTransport

        return MockTransport(self.device, keep=KEEP)


def simulator_factory(model: SimModel) -> SimulatorFactory:
    return SimulatorFactory(model)
