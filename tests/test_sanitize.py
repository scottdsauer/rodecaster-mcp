"""Structural sanitizer: every value neutral, shape and types kept."""

from __future__ import annotations

import pytest
from hypothesis import given

from rodecaster_duo_mcp.model import sanitize as sz
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from tests import fixture_data as fx
from tests.strategies import nodes


def _walk(node: Node, path: tuple[int, ...] = ()) -> list[tuple[tuple[int, ...], Node]]:
    out = [(path, node)]
    for i, child in enumerate(node.children):
        out += _walk(child, (*path, i))
    return out


def _duo174() -> Node:
    frame = ch.decode_change(fx.full_sync_body())
    assert isinstance(frame, ch.FullSync)
    return frame.root


@pytest.mark.parametrize(
    ("value", "neutral"),
    [
        (jv.VInt(-7), jv.VInt(0)),
        (jv.VBool(True), jv.VBool(False)),
        (jv.VDouble.of(-3.5), jv.VDouble.of(0.0)),
        (jv.VString("sauer-net"), jv.VString("")),
        (jv.VInt64(1 << 40), jv.VInt64(0)),
        (jv.VBinary(b"\x01\x02"), jv.VBinary(b"")),
        (jv.VArray((jv.VInt(3), jv.VString("x"))), jv.VArray(())),
        (jv.VUndefined(), jv.VUndefined()),
        (jv.VUndefined(empty_frame=True), jv.VUndefined(empty_frame=True)),
    ],
)
def test_neutral_value_keeps_the_type(value: jv.Var, neutral: jv.Var) -> None:
    assert sz.neutral(value) == neutral
    assert jv.type_name(sz.neutral(value)) == jv.type_name(value)


def test_unknown_var_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown"):
        sz.neutral(jv.VUnknown(0x42, b"\x00"))


def test_sanitize_keeps_shape_names_and_types_and_zeroes_values() -> None:
    root = _duo174()
    before = root.copy()
    clean = sz.sanitize_structure(root)
    assert root == before  # the input is not modified
    a, b = _walk(root), _walk(clean)
    assert [(p, n.type, list(n.properties)) for p, n in a] == [
        (p, n.type, list(n.properties)) for p, n in b
    ]
    for (_, x), (_, y) in zip(a, b, strict=True):
        for name, value in x.properties.items():
            got = y.properties[name]
            assert jv.type_name(got) == jv.type_name(value)
            if (x.type, name) in sz.PRESERVED:
                assert got == value
            else:
                assert got == sz.neutral(value)


def test_only_model_and_firmware_constants_are_preserved() -> None:
    assert sz.PRESERVED == frozenset({("SYSTEM", "boardType"), ("SYSTEM", "systemFirmwareVersion")})


def test_sanitize_is_idempotent_on_the_174_fixture() -> None:
    once = sz.sanitize_structure(_duo174())
    assert sz.sanitize_structure(once) == once
    assert sz.is_sanitized(once)
    assert not sz.is_sanitized(_duo174())  # Yeradon's keeps "<redacted>" strings etc.


def test_is_sanitized_spots_a_leftover_value() -> None:
    clean = sz.sanitize_structure(_duo174())
    clean.children[16].properties["wifiSSID"] = jv.VString("leak")
    assert not sz.is_sanitized(clean)
    assert sz.leftover_values(clean) == [((16,), "NETWORK", "wifiSSID")]


@given(nodes)
def test_property_sanitize_is_a_fixed_point(node: Node) -> None:
    try:
        once = sz.sanitize_structure(node)
    except ValueError:
        return  # a VUnknown somewhere: refused, by design
    assert sz.sanitize_structure(once) == once
    assert sz.leftover_values(once) == []
