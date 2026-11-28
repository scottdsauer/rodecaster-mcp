"""State tree, deltas, lookup, JSON export, diff, model detection, layout."""

from __future__ import annotations

import json

import pytest
from hypothesis import given

from rodecaster_duo_mcp.model import capabilities as caps
from rodecaster_duo_mcp.model.diff import Difference, DiffKind, diff_trees
from rodecaster_duo_mcp.model.layout import discover_layout
from rodecaster_duo_mcp.model.tree import ApplyResult, PathLookupError, StateTree, Step
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.errors import DecodeError
from rodecaster_duo_mcp.protocol.valuetree import Node
from tests import fixture_data as fx
from tests.strategies import nodes


def small_tree() -> StateTree:
    root = Node(
        "Rodecaster",
        {},
        [
            Node(
                "PHYSICALINTERFACE",
                {"onOffSw": jv.VInt(0)},
                [Node("POT"), Node("FADER", {"faderLevel": jv.VInt(0)}), Node("FADER")],
            ),
            Node("SYSTEM", {"boardType": jv.VInt(1), "systemFirmwareVersion": jv.VString("1.7.7")}),
            Node("CHANNEL", {"channelOutputMute": jv.VBool(False)}),
            Node("CHANNEL", {"channelOutputMute": jv.VBool(False)}),
            Node("MIX"),
            Node("CHANNEL", {"channelOutputMute": jv.VBool(True)}),
            Node("NETWORK", {"wifiPSK": jv.VString("hunter2")}),
        ],
    )
    return StateTree(root)


def duo() -> StateTree:
    return StateTree.from_full_sync_body(fx.full_sync_body())


# --- construction -------------------------------------------------------------


def test_from_full_sync_body() -> None:
    t = duo()
    assert t.generation == 1
    assert not t.stale
    assert t.root.type == "Rodecaster"


def test_from_full_sync_body_rejects_delta() -> None:
    body = ch.encode_change(ch.PropertyChanged((1,), "x", jv.VBool(True)))
    with pytest.raises(DecodeError, match="full sync"):
        StateTree.from_full_sync_body(body)


# --- lookup ---------------------------------------------------------------------


def test_node_at_and_get() -> None:
    t = small_tree()
    assert t.node_at(()) is t.root
    assert t.node_at((0, 1)) is not None and t.node_at((0, 1)).type == "FADER"  # type: ignore[union-attr]
    assert t.node_at((99,)) is None
    assert t.node_at((0, 9)) is None
    assert t.get((2,), "channelOutputMute") == jv.VBool(False)
    assert t.get((2,), "nope") is None
    assert t.get((42,), "x") is None


def test_runs() -> None:
    t = small_tree()
    assert t.runs("CHANNEL") == [(2, 2), (5, 1)]
    assert t.runs("FADER", parent=(0,)) == [(1, 2)]
    assert t.runs("ABSENT") == []
    with pytest.raises(PathLookupError):
        t.runs("FADER", parent=(77,))


def test_locate() -> None:
    t = small_tree()
    assert t.locate("CHANNEL", 0) == (2,)
    assert t.locate("CHANNEL", 1) == (3,)
    assert t.locate("CHANNEL", 0, run=1) == (5,)
    assert t.locate("FADER", 1, parent=(0,)) == (0, 2)
    assert t.locate_steps(("PHYSICALINTERFACE", 0), ("FADER", 1)) == (0, 2)
    for bad in [("CHANNEL", 2, 0), ("CHANNEL", 0, 2), ("ABSENT", 0, 0), ("CHANNEL", -1, 0)]:
        with pytest.raises(PathLookupError):
            t.locate(bad[0], bad[1], run=bad[2])  # type: ignore[arg-type]


def test_describe_reverses_locate() -> None:
    t = small_tree()
    assert t.describe((0, 2)) == [Step("PHYSICALINTERFACE", 0, 0), Step("FADER", 0, 1)]
    assert t.describe((5,)) == [Step("CHANNEL", 1, 0)]
    with pytest.raises(PathLookupError):
        t.describe((99,))


def test_duo_lookup_matches_known_positions() -> None:
    t = duo()
    assert t.locate("CHANNEL", 0) == (28,)
    assert t.locate("MIX", 0) == (62,)
    assert t.locate("MIX", 0, run=1) == (380,)
    assert t.locate("INPUTSOURCE", 0) == (328,)
    assert t.locate("SYSTEM", 0) == (15,)
    assert t.locate_steps(("PHYSICALINTERFACE", 0), ("FADER", 3)) == (0, 7)
    assert t.locate_steps(("SOUNDPADS", 0), ("PAD", 20)) == (361, 20)
    for path in [(28,), (300,), (0, 7), (361, 5)]:
        steps = t.describe(path)
        assert (
            t.locate_steps(*[(s.type, s.index) for s in steps], runs=[s.run for s in steps]) == path
        )


# --- deltas -------------------------------------------------------------------------


def test_apply_property_changed() -> None:
    t = small_tree()
    r = t.apply(ch.PropertyChanged((2,), "channelOutputMute", jv.VBool(True)))
    assert r is ApplyResult.APPLIED
    assert t.get((2,), "channelOutputMute") == jv.VBool(True)
    assert t.generation == 2  # every delta bumps the generation (review M-6)


def test_apply_property_changed_new_property_appends() -> None:
    # The device creates properties that do not exist (that is the pollution
    # hazard); mirror it so the cache matches the device.
    t = small_tree()
    t.apply(ch.PropertyChanged((2,), "newThing", jv.VInt(1)))
    assert list(t.node_at((2,)).properties)[-1] == "newThing"  # type: ignore[union-attr]


def test_apply_to_missing_path_marks_stale() -> None:
    t = small_tree()
    assert t.apply(ch.PropertyChanged((99,), "x", jv.VInt(1))) is ApplyResult.STALE
    assert t.stale


def test_apply_property_removed() -> None:
    t = small_tree()
    assert t.apply(ch.PropertyRemoved((2,), "channelOutputMute")) is ApplyResult.APPLIED
    assert t.get((2,), "channelOutputMute") is None
    assert t.apply(ch.PropertyRemoved((2,), "channelOutputMute")) is ApplyResult.STALE


@pytest.mark.parametrize(
    "frame",
    [
        ch.ChildAdded((), 1, Node("NEW")),
        ch.ChildRemoved((), 1),
        ch.ChildMoved((), 1, 3),
    ],
)
def test_structural_changes_mark_stale(frame: ch.ChangeFrame) -> None:
    t = small_tree()
    before = len(t.root.children)
    assert t.apply(frame) is ApplyResult.STRUCTURAL
    assert t.stale
    assert t.generation == 2
    if isinstance(frame, ch.ChildAdded):
        assert len(t.root.children) == before + 1 and t.root.children[1].type == "NEW"
    elif isinstance(frame, ch.ChildRemoved):
        assert len(t.root.children) == before - 1
    else:
        assert t.root.children[3].type == "SYSTEM"


def test_structural_change_on_missing_parent() -> None:
    t = small_tree()
    assert t.apply(ch.ChildRemoved((50,), 0)) is ApplyResult.STALE
    assert t.apply(ch.ChildRemoved((), 50)) is ApplyResult.STALE
    assert t.apply(ch.ChildMoved((), 50, 0)) is ApplyResult.STALE
    assert t.apply(ch.ChildAdded((), 500, Node("X"))) is ApplyResult.STALE


def test_full_sync_replaces_and_clears_stale() -> None:
    t = small_tree()
    t.apply(ch.ChildRemoved((), 1))
    assert t.stale
    assert t.apply(ch.FullSync(Node("Rodecaster"))) is ApplyResult.REPLACED
    assert not t.stale
    assert t.generation == 3
    assert t.root.children == []


# --- JSON export --------------------------------------------------------------------


def test_to_json_shape_and_redaction() -> None:
    t = small_tree()
    j = t.to_json()
    assert j["generation"] == 1
    assert j["stale"] is False
    root = j["root"]
    assert root["type"] == "Rodecaster"
    assert root["children"][2] == {
        "type": "CHANNEL",
        "path": [2],
        "properties": {"channelOutputMute": False},
        "children": [],
    }
    assert root["children"][6]["properties"]["wifiPSK"] == "<redacted>"
    assert t.to_json(redact=False)["root"]["children"][6]["properties"]["wifiPSK"] == "hunter2"
    json.dumps(j)  # serialisable


def test_duo_json_export_serialises() -> None:
    text = json.dumps(duo().to_json())
    assert '"systemFirmwareVersion": "1.7.4"' in text


# --- diff -----------------------------------------------------------------------------


def test_diff_identical_is_empty() -> None:
    assert diff_trees(small_tree().root, small_tree().root) == []


def test_diff_property_changes() -> None:
    a, b = small_tree(), small_tree()
    b.apply(ch.PropertyChanged((2,), "channelOutputMute", jv.VBool(True)))
    b.apply(ch.PropertyChanged((3,), "added", jv.VInt(1)))
    b.apply(ch.PropertyRemoved((0,), "onOffSw"))
    assert diff_trees(a.root, b.root) == [
        Difference(DiffKind.PROPERTY_REMOVED, (0,), "onOffSw", jv.VInt(0), None),
        Difference(
            DiffKind.PROPERTY_CHANGED, (2,), "channelOutputMute", jv.VBool(False), jv.VBool(True)
        ),
        Difference(DiffKind.PROPERTY_ADDED, (3,), "added", None, jv.VInt(1)),
    ]


def test_diff_type_change_counts_as_changed() -> None:
    a, b = small_tree(), small_tree()
    b.apply(ch.PropertyChanged((2,), "channelOutputMute", jv.VInt(1)))
    (d,) = diff_trees(a.root, b.root)
    assert d.kind is DiffKind.PROPERTY_CHANGED


def test_diff_structure() -> None:
    a, b = small_tree(), small_tree()
    b.root.children.append(Node("EXTRA"))
    b.root.children[1].type = "RENAMED"
    del b.root.children[0].children[2]
    kinds = [(d.kind, d.path) for d in diff_trees(a.root, b.root)]
    assert (DiffKind.CHILD_REMOVED, (0, 2)) in kinds
    assert (DiffKind.NODE_TYPE_CHANGED, (1,)) in kinds
    assert (DiffKind.CHILD_ADDED, (7,)) in kinds


def test_difference_str() -> None:
    d = Difference(DiffKind.PROPERTY_CHANGED, (2,), "m", jv.VBool(False), jv.VBool(True))
    assert "property_changed" in str(d) and "(2,)" in str(d)


@given(nodes)
def test_diff_of_self_is_empty(node: Node) -> None:
    assert diff_trees(node, node.copy()) == []


def test_duo_diff_against_itself_is_empty() -> None:
    assert diff_trees(duo().root, duo().root) == []


# --- model detection ---------------------------------------------------------------------


def test_detect_duo_fixture() -> None:
    ident = caps.detect_model(duo().root)
    assert ident.model is caps.DeviceModel.DUO
    assert ident.board_type == 1
    assert ident.firmware == "1.7.4"
    assert ident.source == "boardType"


@pytest.mark.parametrize(
    ("props", "model", "source"),
    [
        ({"boardType": jv.VInt(0)}, caps.DeviceModel.PRO2, "boardType"),
        ({"boardType": jv.VInt(1)}, caps.DeviceModel.DUO, "boardType"),
        # #55: an explicit but unknown boardType is a new model, whatever its name.
        (
            {"boardType": jv.VInt(7), "systemName": jv.VString("My DUO")},
            caps.DeviceModel.UNKNOWN,
            "none",
        ),
        ({"systemName": jv.VString("My DUO")}, caps.DeviceModel.DUO, "systemName"),
        ({"systemName": jv.VString("RODECaster Pro II")}, caps.DeviceModel.PRO2, "systemName"),
        ({"systemName": jv.VString("<redacted>")}, caps.DeviceModel.UNKNOWN, "none"),
        ({}, caps.DeviceModel.UNKNOWN, "none"),
    ],
)
def test_detect_model_rules(props: dict[str, jv.Var], model: caps.DeviceModel, source: str) -> None:
    root = Node("Rodecaster", {}, [Node("SYSTEM", props)])
    ident = caps.detect_model(root)
    assert ident.model is model
    assert ident.source == source


def test_detect_model_without_system_node() -> None:
    assert caps.detect_model(Node("Rodecaster")).model is caps.DeviceModel.UNKNOWN


# --- layout counts: the manifest contract -------------------------------------------------


def test_duo_layout_matches_manifest() -> None:
    m = fx.manifest()
    lay = discover_layout(duo())
    assert lay.faders == m["expected_faders"] == 9
    assert lay.channels == m["expected_channels"] == 10
    assert lay.sources == m["expected_sources"] == 19
    assert lay.mixes_per_source == m["expected_mixes_per_source"] == 13
    assert lay.input_sources == m["expected_input_sources"] == 19
    assert lay.headphones == m["expected_headphones"] == 4
    assert lay.effects == m["expected_effects"] == 11
    assert lay.pads == m["expected_pads"] == 21
    assert lay.sip_call_slots == m["expected_sip_call_slots"] == 3
    assert lay.sip_registrations == m["expected_sip_registrations"] == 2
    assert lay.first_channel == 28
    assert lay.first_mix == 62
    assert lay.mix_cell(0, 0) == (62,)
    assert lay.mix_cell(18, 12) == (62 + 13 * 18 + 12,)
    with pytest.raises(PathLookupError):
        lay.mix_cell(19, 0)
    with pytest.raises(PathLookupError):
        lay.mix_cell(0, 13)


def test_layout_of_minimal_tree() -> None:
    lay = discover_layout(small_tree())
    assert lay.faders == 2
    assert lay.channels == 2
    assert lay.sources == 0  # one MIX node is not a whole 13-wide row
    assert lay.pads == 0
    assert lay.first_mix is None
    with pytest.raises(PathLookupError):
        lay.mix_cell(0, 0)


# --- layout on firmware 1.7.7: split runs (H6) ---------------------------------------------


def split_run_tree(*, minuses: tuple[int, ...] = (10, 3), first_mix_run: int = 156) -> StateTree:
    """The 1.7.7 root shape in miniature: CHANNEL, MIXMINUSES and MIX are split into
    several runs, and the first MIXMINUSES run is shorter than 13."""
    kids = [Node("PHYSICALINTERFACE"), *(Node("HEADPHONE") for _ in range(4))]
    kids += [Node("CHANNEL") for _ in range(9)]
    kids += [Node("MIXMINUSES") for _ in range(minuses[0])]
    kids += [Node("MIX", {"mixMute": jv.VBool(False)}) for _ in range(first_mix_run)]
    kids += [Node("INPUTSOURCE"), Node("MIX"), Node("MIX"), Node("MIX")]
    kids += [Node("CHANNEL"), Node("MIX")]
    for n in minuses[1:]:
        kids += [Node("MIXMINUSES") for _ in range(n)]
        kids += [Node("MIX")]
    return StateTree(Node("Rodecaster", {}, kids))


def test_layout_with_split_mixminuses_counts_all_runs() -> None:
    tree = split_run_tree()
    lay = discover_layout(tree)
    assert lay.first_channel == 5
    assert lay.channels == 9
    assert lay.first_mix == 5 + 9 + 10
    assert lay.sources == 12
    assert lay.mix_cell(0, 0) == (24,)
    assert lay.mix_cell(11, 12) == (24 + 13 * 11 + 12,)
    with pytest.raises(PathLookupError):
        lay.mix_cell(12, 0)  # beyond the first run: not addressable until H8
    assert lay.channel_runs == ((5, 9), (184, 1))
    assert lay.mix_runs[0] == (24, 156)
    assert len(lay.mix_runs) == 4


@pytest.mark.parametrize("minuses", [(10,), (10, 2), (10, 4), (13, 1)])
def test_layout_refuses_mix_when_mixminuses_total_is_not_13(minuses: tuple[int, ...]) -> None:
    lay = discover_layout(split_run_tree(minuses=minuses))
    assert lay.sources == 0
    assert lay.first_mix is None


def test_layout_refuses_mix_when_first_run_is_not_a_multiple_of_13() -> None:
    lay = discover_layout(split_run_tree(first_mix_run=155))
    assert lay.sources == 0
    assert lay.first_mix is None


def test_layout_refuses_mix_run_before_the_first_channel() -> None:
    # The matrix has always followed the strips; a MIX run ahead of them is not
    # the 1.7.4 or 1.7.7 shape, so it is not trusted.
    kids = [Node("MIX") for _ in range(13)] + [Node("CHANNEL")]
    kids += [Node("MIXMINUSES") for _ in range(13)]
    lay = discover_layout(StateTree(Node("Rodecaster", {}, kids)))
    assert lay.first_mix is None and lay.sources == 0


def test_duo_174_layout_runs() -> None:
    lay = discover_layout(duo())
    assert lay.channel_runs == ((28, 10),)
    assert lay.mix_runs == ((62, 247), (380, 143))
