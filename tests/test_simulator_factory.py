"""RCD_SIMULATOR parsing and the simulator transport factory (#117)."""

from __future__ import annotations

import pytest

from rodecaster_mcp.config import simulator_from_env
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.simulator import SimModel, simulator_factory


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, None),
        ({"RCD_SIMULATOR": ""}, None),
        ({"RCD_SIMULATOR": " DUO "}, "duo"),
        ({"RCD_SIMULATOR": "pro2"}, "pro2"),
    ],
)
def test_env_parsing(env: dict[str, str], expected: str | None) -> None:
    assert simulator_from_env(env) == expected


def test_env_parsing_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="RCD_SIMULATOR"):
        simulator_from_env({"RCD_SIMULATOR": "pro3"})


def _sync(factory: object) -> DeviceSession:
    s = DeviceSession(factory(), dry_run=True, sync_timeout_s=2.0)  # type: ignore[operator]
    s.open()
    return s


def test_duo_factory_starts_from_the_show() -> None:
    s = _sync(simulator_factory(SimModel.DUO))
    try:
        tree = s.require_tree()
        assert detect_model(tree.root).model is DeviceModel.DUO
        ch1 = chans.resolve_channel(tree, "Channel 1")
        assert chans.processing_state(tree, ch1.path)["hpf"] is True
        ch3 = chans.resolve_channel(tree, "Channel 2")  # Wireless, muted in the show
        assert chans.is_muted(tree, ch3.path) is True
    finally:
        s.close()


def test_factory_calls_share_one_device() -> None:
    factory = simulator_factory(SimModel.DUO)
    a, b = factory(), factory()
    assert a.device is b.device
    assert a.device is not None and a.device.late_side_effects is True


def test_pro2_factory() -> None:
    s = _sync(simulator_factory(SimModel.PRO2))
    try:
        assert detect_model(s.require_tree().root).model is DeviceModel.PRO2
    finally:
        s.close()
