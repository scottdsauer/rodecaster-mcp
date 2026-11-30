"""Mute polarity: hardware-verified true = muted (H3, fw 1.7.7), decided in one function."""

from __future__ import annotations

import ast
import inspect
import logging
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

import rodecaster_mcp
from rodecaster_mcp import config
from rodecaster_mcp.domain import mute
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import find_entry
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.transport import MockTransport, SimulatedDevice
from tests import fixture_data as fx


def test_true_is_muted_and_hardware_verified_on_duo_177_and_pro2_180() -> None:
    assert mute.MUTE_POLARITY is mute.MutePolarity.TRUE_IS_MUTED
    assert dict(mute.MUTE_POLARITY_VERIFIED) == {
        (DeviceModel.DUO, "1.7.7"): "2026-11-25",
        (DeviceModel.PRO2, "1.8.0"): "2026-11-30",
    }
    assert mute.polarity_verified_summary() == (
        "RØDECaster Duo 1.7.7 (2026-11-25), RØDECaster Pro II 1.8.0 (2026-11-30)"
    )


def test_mapping() -> None:
    assert mute.mute_to_wire(True) == jv.VBool(True)
    assert mute.mute_to_wire(False) == jv.VBool(False)
    assert mute.wire_is_muted(jv.VBool(True)) is True
    assert mute.wire_is_muted(jv.VBool(False)) is False


def test_mapping_matches_the_captured_h3_notifications() -> None:
    # Pressing Mic 1 mute sent channelOutputMute = 02 (JUCE true); unmute sent 03.
    for e in fx.duo177_mute_events():
        if e["name"] == "channelOutputMute":
            frame_value = jv.VBool(e["value"])
            assert mute.wire_is_muted(frame_value) is (e["press"] == "mute")
            assert e["body"].endswith("0102" if e["press"] == "mute" else "0103")


def test_there_is_no_polarity_override() -> None:
    assert not hasattr(mute, "polarity_from_env")
    assert not hasattr(mute, "ENV_MUTE_POLARITY")
    assert "polarity" not in inspect.signature(mute.mute_to_wire).parameters
    assert "polarity" not in inspect.signature(mute.wire_is_muted).parameters
    assert "RCD_MUTE_POLARITY" in config.REMOVED_ENV_FLAGS


def test_old_polarity_env_flag_is_ignored_loudly(caplog: pytest.LogCaptureFixture) -> None:
    t = MockTransport(SimulatedDevice(Node("Rodecaster")))
    with caplog.at_level(logging.WARNING):
        s = DeviceSession(t, env={"RCD_MUTE_POLARITY": "false_is_muted"})
    assert "RCD_MUTE_POLARITY" in caplog.text and "ignored" in caplog.text
    assert not hasattr(s, "mute_polarity")
    assert mute.mute_to_wire(True) == jv.VBool(True)


def test_mute_entry_is_verified_only_on_duo_177() -> None:
    # Scott approved and verified mute + unmute of Mic 1 at the desk, 2026-11-28 (#14).
    entry = find_entry("CHANNEL", "channelOutputMute")
    assert entry is not None
    assert entry.verified_on == frozenset({(DeviceModel.DUO, "1.7.7")})
    assert entry.polarity_sensitive is True


def test_wire_is_muted_rejects_non_bool() -> None:
    with pytest.raises(TypeError):
        mute.wire_is_muted(jv.VInt(1))


@given(st.booleans())
def test_round_trip(muted: bool) -> None:
    assert mute.wire_is_muted(mute.mute_to_wire(muted)) is muted


def test_polarity_decision_is_in_one_function() -> None:
    # Only _apply_polarity may mention MutePolarity members in a comparison.
    src = inspect.getsource(mute)
    tree = ast.parse(src)
    users = {
        fn.name
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef)
        for node in ast.walk(fn)
        if isinstance(node, ast.Attribute) and node.attr in {"TRUE_IS_MUTED", "FALSE_IS_MUTED"}
    }
    assert users == {"_apply_polarity"}


def test_nothing_else_in_the_package_decides_polarity() -> None:
    pkg = Path(rodecaster_mcp.__file__).parent
    offenders = [
        p.relative_to(pkg).as_posix()
        for p in pkg.rglob("*.py")
        if p.name != "mute.py"
        and ("TRUE_IS_MUTED" in p.read_text() or "FALSE_IS_MUTED" in p.read_text())
    ]
    assert offenders == []
