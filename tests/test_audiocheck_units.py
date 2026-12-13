"""Unit maps for processing amounts (voice check phase 3, DUO-PROTOCOL §9.3)."""

from __future__ import annotations

import pytest

from rodecaster_mcp.audiocheck.units import unit_map
from rodecaster_mcp.model.capabilities import DeviceModel

DUO = DeviceModel.DUO


@pytest.mark.parametrize(
    ("prop", "screen", "stored"),
    [
        ("hpfFrequency", 70.0, 0.527046),
        ("hpfFrequency", 100.0, 0.666667),
        ("compressorGain", 2.1, 0.233333),
        ("compressorGain", 9.0, 1.0),
        ("compressorGain", 0.0, 0.0),  # #134, SirColeslaw's Duo (fw 1.7.7)
    ],
)
def test_h21_points_round_trip(prop: str, screen: float, stored: float) -> None:
    m = unit_map(DUO, "1.7.7", prop)
    assert m is not None
    assert m.to_stored(screen) == pytest.approx(stored, abs=1e-5)
    assert m.shown(stored) == screen


@pytest.mark.parametrize(
    ("prop", "stored", "screen"),
    [
        # #134: 0.45 x 9 = 4.05, and the console shows 4.0, not 4.1
        ("compressorGain", 0.4500000774860382, 4.0),
        ("compressorGain", 0.45000019669532776, 4.0),
        ("compressorGain", 0.46, 4.1),
        ("compressorGain", 0.44, 4.0),
        ("hpfFrequency", 0.667046, 100.1),
    ],
)
def test_shown_matches_the_screen(prop: str, stored: float, screen: float) -> None:
    m = unit_map(DUO, "1.7.7", prop)
    assert m is not None
    assert m.shown(stored) == screen


def test_status_and_clamping() -> None:
    hpf = unit_map(DUO, "1.7.7", "hpfFrequency")
    gain = unit_map(DUO, "1.7.7", "compressorGain")
    assert hpf is not None and gain is not None
    assert (hpf.status, hpf.unit, gain.status, gain.unit) == ("verified", "Hz", "verified", "dB")
    assert hpf.to_stored(500.0) == 1.0 and hpf.to_screen(-1.0) == 20.0


@pytest.mark.parametrize(
    ("model", "firmware", "prop"),
    [
        (DUO, "1.7.7", "eqLowGain"),
        (DUO, "1.7.4", "hpfFrequency"),
        (DUO, None, "hpfFrequency"),
        (DeviceModel.PRO2, "1.8.0", "hpfFrequency"),
    ],
)
def test_unmapped_is_none(model: DeviceModel, firmware: str | None, prop: str) -> None:
    assert unit_map(model, firmware, prop) is None
