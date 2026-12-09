"""Safety C (#117): nothing the simulator does can count as hardware verification."""

from __future__ import annotations

from pathlib import Path

import rodecaster_mcp.simulator as simulator_pkg
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.safety.allowlist import ALLOWLIST

VERIFIED = {
    ("CHANNEL", "channelOutputMute"): {(DeviceModel.DUO, "1.7.7")},
    ("CHANNEL", "hpfOn"): {(DeviceModel.DUO, "1.7.7")},
}
"""A literal copy of today's hardware verifications. Updating it is a reviewed,
deliberate change after a desk check (rule 8), never a side effect."""


def test_verified_on_is_pinned() -> None:
    actual = {(e.node_type, e.property): set(e.verified_on) for e in ALLOWLIST if e.verified_on}
    assert actual == VERIFIED


def test_simulator_code_never_touches_verified_on() -> None:
    root = Path(simulator_pkg.__file__).parent
    for path in root.rglob("*.py"):
        assert "verified_on" not in path.read_text(encoding="utf-8"), path
