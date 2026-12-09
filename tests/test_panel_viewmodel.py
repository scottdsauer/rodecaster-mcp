"""Panel view model (#117 phase 2): only mapped fields, never raw values."""

from __future__ import annotations

import json

import pytest

from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.panel.viewmodel import build_view, diff_views
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.simulator import SimModel, simulated_device

SECRET = "hunter2-wifi-password"
SERIAL = "SERIAL-RCD-0042"


def _tree(model: SimModel = SimModel.DUO) -> StateTree:
    return StateTree(simulated_device(model).root)


def _ch(view: object, name: str) -> object:
    return next(c for c in view.channels if c.name == name)  # type: ignore[attr-defined]


def test_duo_meeting_show() -> None:
    view = build_view(_tree(), simulated=True)
    assert view.model == "RØDECaster Duo" and view.firmware == "1.7.7" and view.simulated
    assert len(view.channels) == 9
    ch1 = _ch(view, "Channel 1")
    assert ch1.muted is False and ch1.processing["compressor"] is True  # type: ignore[attr-defined]
    assert ch1.hpf_hz == pytest.approx(80.0)  # type: ignore[attr-defined]
    assert _ch(view, "Channel 3").muted is True  # type: ignore[attr-defined]


def test_pro2_has_no_hz() -> None:
    view = build_view(_tree(SimModel.PRO2), simulated=True)
    assert all(c.hpf_hz is None for c in view.channels)


def test_diff_views() -> None:
    tree = _tree()
    before = build_view(tree, simulated=True)
    ch2 = _ch(before, "Channel 2")
    node = tree.root.children[26 + ch2.number - 1]  # type: ignore[attr-defined]
    node.properties["channelOutputMute"] = jv.VBool(True)
    node.properties["eqOn"] = jv.VBool(True)
    changes = diff_views(before, build_view(tree, simulated=True))
    got = {(c.channel, c.field, c.before, c.after) for c in changes}
    assert ("Channel 2", "muted", False, True) in got
    assert ("Channel 2", "processing.eq", False, True) in got


def test_secrets_canary() -> None:
    tree = _tree()

    def plant(node: object) -> None:
        props = node.properties  # type: ignore[attr-defined]
        for name, value in list(props.items()):
            # systemFirmwareVersion is a mapped field (shown on purpose); plant elsewhere.
            if isinstance(value, jv.VString) and name != "systemFirmwareVersion":
                props[name] = jv.VString(SECRET)
        props["systemSerialNumber"] = jv.VString(SERIAL)
        props["channelFooBar"] = jv.VBool(True)
        for child in node.children:  # type: ignore[attr-defined]
            plant(child)

    plant(tree.root)
    text = json.dumps(build_view(tree, simulated=True).to_json())
    assert SECRET not in text and SERIAL not in text and "channelFooBar" not in text


def test_simulator_hides_source_hints() -> None:
    assert all(c.source_hint is None for c in build_view(_tree(), simulated=True).channels)
    real = build_view(_tree(), simulated=False)
    assert real.channels[0].source_hint == "Mic 1"
