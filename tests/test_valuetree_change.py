"""ValueTree streams and ValueTreeSynchroniser change frames."""

from __future__ import annotations

import contextlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.errors import DecodeError
from rodecaster_duo_mcp.protocol.valuetree import Node, decode_node, encode_node
from tests.strategies import names, nodes, paths, vars_


def _h(s: str) -> bytes:
    return bytes.fromhex(s)


# --- ValueTree -----------------------------------------------------------------


def test_node_stream_layout() -> None:
    node = Node("ROOT", {"a": jv.VBool(True)}, [Node("KID")])
    raw = encode_node(node)
    assert raw == b"ROOT\x00" + _h("01 01") + b"a\x00" + _h("01 01 02") + _h(
        "01 01"
    ) + b"KID\x00" + _h("00 00")
    assert decode_node(raw) == node


def test_node_duplicate_property_rejected() -> None:
    raw = b"N\x00" + _h("01 02") + b"a\x00" + _h("01 01 02") + b"a\x00" + _h("01 01 03") + _h("00")
    with pytest.raises(DecodeError, match="duplicate"):
        decode_node(raw)


def test_node_trailing_bytes_rejected() -> None:
    with pytest.raises(DecodeError, match="trailing"):
        decode_node(b"N\x00\x00\x00\xff")


def test_node_truncated_child_count_rejected() -> None:
    # Declares 2 children but carries one.
    with pytest.raises(DecodeError):
        decode_node(b"N\x00\x00" + _h("01 02") + b"K\x00\x00\x00")


def test_node_helpers() -> None:
    n = Node("CHANNEL", {"x": jv.VInt(1)})
    assert n.get("x") == jv.VInt(1)
    assert n.get("missing") is None
    assert repr(n) == "Node('CHANNEL', 1 props, 0 children)"
    assert n.copy() == n and n.copy() is not n


@given(nodes)
def test_node_round_trip(node: Node) -> None:
    raw = encode_node(node)
    assert decode_node(raw) == node
    assert encode_node(decode_node(raw)) == raw


# --- change frames: vectors from the reference and prior art -----------------


def test_property_changed_single_level_vector() -> None:
    raw = (
        _h("01 01 01 01 d9") + b"mixLevelWithAnchor\x00" + _h("01 13 05") + b"0.472441|0.472441\x00"
    )
    frame = ch.decode_change(raw)
    assert frame == ch.PropertyChanged(
        (217,), "mixLevelWithAnchor", jv.VString("0.472441|0.472441")
    )
    assert ch.encode_change(frame) == raw


def test_property_changed_two_level_vector() -> None:
    raw = _h("01 01 02 00 01 07") + b"faderLevel\x00" + _h("01 05 01 4b 00 00 00")
    frame = ch.decode_change(raw)
    assert frame == ch.PropertyChanged((0, 7), "faderLevel", jv.VInt(75))
    assert ch.encode_change(frame) == raw


def test_rode_app_noise_gate_capture_is_false_under_juce() -> None:
    # rodey tests/test_protocol.py: the RØDE app's own frame, minus the
    # 03 report ID and 14 00 00 00 length. rodey labels it True; JUCE says False.
    raw = _h("01 01 01 01 1c") + b"noiseGateOn\x00" + _h("01 01 03")
    assert len(raw) == 0x14
    assert ch.decode_change(raw) == ch.PropertyChanged((28,), "noiseGateOn", jv.VBool(False))


def test_index_256_and_above_needs_two_bytes() -> None:
    raw = ch.encode_change(ch.PropertyChanged((300,), "mixMute", jv.VBool(True)))
    assert raw.startswith(_h("01 01 01 02 2c 01"))


def test_root_child_zero_is_single_byte() -> None:
    raw = ch.encode_change(ch.PropertyChanged((0,), "onOffSw", jv.VInt(0)))
    assert raw.startswith(_h("01 01 01 00"))


@pytest.mark.parametrize(
    ("raw", "frame"),
    [
        (_h("06 01 01 01 05") + b"gone\x00", ch.PropertyRemoved((5,), "gone")),
        (_h("04 01 01 01 02 01 03"), ch.ChildRemoved((2,), 3)),
        (_h("05 01 01 01 02 01 01 01 04"), ch.ChildMoved((2,), 1, 4)),
        (
            _h("03 01 01 01 02 00")
            + b"NEW\x00"
            + _h("01 01")
            + b"p\x00"
            + _h("01 05 01 07 00 00 00 00"),
            ch.ChildAdded((2,), 0, Node("NEW", {"p": jv.VInt(7)})),
        ),
        (_h("02") + b"ROOT\x00" + _h("00 00"), ch.FullSync(Node("ROOT"))),
    ],
)
def test_other_change_types(raw: bytes, frame: ch.ChangeFrame) -> None:
    assert ch.decode_change(raw) == frame
    assert ch.encode_change(frame) == raw


def test_change_type_values() -> None:
    assert ch.ChangeType.PROPERTY_CHANGED == 1
    assert ch.ChangeType.FULL_SYNC == 2
    assert ch.ChangeType.CHILD_ADDED == 3
    assert ch.ChangeType.CHILD_REMOVED == 4
    assert ch.ChangeType.CHILD_MOVED == 5
    assert ch.ChangeType.PROPERTY_REMOVED == 6


def test_structural_flags() -> None:
    assert not ch.is_structural(ch.PropertyChanged((), "x", jv.VUndefined()))
    assert not ch.is_structural(ch.PropertyRemoved((), "x"))
    assert ch.is_structural(ch.ChildAdded((), 0, Node("N")))
    assert ch.is_structural(ch.ChildRemoved((), 0))
    assert ch.is_structural(ch.ChildMoved((), 0, 1))
    assert ch.is_structural(ch.FullSync(Node("N")))


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        _h("ff"),
        _h("00"),
        _h("07"),
        _h("04 01 01 01 02 01 03 99"),  # trailing byte
        _h("04 81 01"),  # negative depth
        _h("04 01 01 81 01 00"),  # negative index
    ],
)
def test_decode_rejects(raw: bytes) -> None:
    with pytest.raises(DecodeError):
        ch.decode_change(raw)


def test_encode_rejects_negative_path() -> None:
    with pytest.raises(ValueError, match="negative"):
        ch.encode_change(ch.ChildRemoved((-1,), 0))


_frames = st.one_of(
    st.builds(ch.PropertyChanged, paths, names, vars_()),
    st.builds(ch.PropertyRemoved, paths, names),
    st.builds(ch.ChildAdded, paths, st.integers(0, 1000), nodes),
    st.builds(ch.ChildRemoved, paths, st.integers(0, 1000)),
    st.builds(ch.ChildMoved, paths, st.integers(0, 1000), st.integers(0, 1000)),
    st.builds(ch.FullSync, nodes),
)


@given(_frames)
def test_change_round_trip(frame: ch.ChangeFrame) -> None:
    raw = ch.encode_change(frame)
    assert ch.decode_change(raw) == frame
    assert ch.encode_change(ch.decode_change(raw)) == raw


@given(st.binary(max_size=80))
def test_change_decoder_only_raises_decode_error(data: bytes) -> None:
    with contextlib.suppress(DecodeError):
        ch.decode_change(data)
