"""list_pads (issue #85, phase 1): read-only, against the Duo fixtures only.

Both fixtures are sanitized (every value zeroed), so the structural facts
(record counts, paths, button counts) come straight from them, and the value
mapping (bank/slot, type labels) is tested on a copy with hand-set values.
"""

from __future__ import annotations

import pytest
from mcp.client import Client

from rodecaster_mcp.domain import pads
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.constants import SESSION_OPEN_BODY
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety.denylist import deny_node_reason, deny_reason
from tests import fixture_data as fx
from tests.test_mcp_server import Rig, call, make_server

SOUNDPADS_177 = 253
SOUNDPADS_174 = 361


def tree_177() -> StateTree:
    return StateTree.from_full_sync_body(fx.duo177_body())


def tree_174() -> StateTree:
    return StateTree.from_full_sync_body(fx.full_sync_body())


def _set_pad(root: Node, child: int, **props: jv.Var) -> None:
    pad = root.children[SOUNDPADS_177].children[child]
    assert pad.type == "PAD"
    for name, value in props.items():
        assert name in pad.properties, name  # only properties the fixture already has
        pad.properties[name] = value


def _set_board(root: Node, board: int) -> None:
    system = next(c for c in root.children if c.type == "SYSTEM")
    system.properties["boardType"] = jv.VInt(board)


# --- structure, straight from the fixtures ---------------------------------------------


def test_duo_177_fixture_structure() -> None:
    t = pads.pad_table(tree_177())
    assert t.model is DeviceModel.DUO
    assert t.pads_per_bank == 6 and t.banks == 8 and t.slots == 48
    assert t.pad_buttons == 48  # DUO-PROTOCOL §8.5
    assert t.soundpads_path == (SOUNDPADS_177,)
    assert len(t.records) == 16  # = manifest expected_pads
    assert [r.path for r in t.records] == [(SOUNDPADS_177, i) for i in range(16)]
    # Sanitized: every padIdx is 0, which list_pads must flag, not hide.
    assert t.duplicate_pad_idx == (0,)
    assert all(r.bank == 1 and r.slot == 1 for r in t.records)
    assert all(r.type_hint is None for r in t.records)  # padType 0 has no label


def test_duo_174_fixture_structure() -> None:
    t = pads.pad_table(tree_174())
    assert t.model is DeviceModel.DUO
    assert t.pad_buttons == 48
    assert t.soundpads_path == (SOUNDPADS_174,)
    assert len(t.records) == 21 == fx.manifest()["expected_pads"]


def test_counts_match_layout_discovery() -> None:
    from rodecaster_mcp.model.layout import discover_layout

    for tree in (tree_177(), tree_174()):
        assert len(pads.pad_table(tree).records) == discover_layout(tree).pads


# --- value mapping, on hand-set values -------------------------------------------------


def test_slot_type_and_mixer_mapping_on_a_duo() -> None:
    tree = tree_177()
    _set_pad(
        tree.root,
        0,
        padIdx=jv.VInt(0),
        padType=jv.VInt(1),
        padName=jv.VString("Music_Bed"),
        padFilePath=jv.VString("/Application/emmc-data/pads/1/Music_Bed.wav"),
        padGain=jv.VDouble.of(-12.0),
        padEnvStop=jv.VDouble.of(1.0),
    )
    _set_pad(tree.root, 1, padIdx=jv.VInt(7), padType=jv.VInt(3), padMixerMode=jv.VInt(4))
    _set_pad(tree.root, 2, padIdx=jv.VInt(47), padType=jv.VInt(6))
    _set_pad(tree.root, 3, padIdx=jv.VInt(48), padType=jv.VInt(99), padMixerMode=jv.VInt(4))
    for i in range(4, 16):
        _set_pad(tree.root, i, padIdx=jv.VInt(8 + i))
    t = pads.pad_table(tree)
    first, mixer, last, bad = t.records[:4]

    assert (first.bank, first.slot, first.type_hint, first.name) == (1, 1, "sound", "Music_Bed")
    assert first.file_path == "/Application/emmc-data/pads/1/Music_Bed.wav"
    assert first.gain_db == -12.0 and first.envelope.stop == 1.0
    assert first.mixer_mode is None  # only Mixer pads report a mixer mode

    assert (mixer.bank, mixer.slot) == (2, 2)
    assert (mixer.type_hint, mixer.mixer_mode, mixer.mixer_mode_hint) == ("mixer", 4, "ducking")

    assert (last.bank, last.slot, last.type_hint) == (8, 6, "system")

    assert (bad.bank, bad.slot, bad.type_hint, bad.mixer_mode) == (None, None, None, None)
    assert t.out_of_range_pad_idx == (48,)
    assert t.duplicate_pad_idx == ()


def test_pro2_uses_eight_pads_per_bank() -> None:
    tree = tree_177()
    _set_board(tree.root, 0)
    _set_pad(tree.root, 0, padIdx=jv.VInt(7))
    _set_pad(tree.root, 1, padIdx=jv.VInt(8))
    t = pads.pad_table(tree)
    assert t.model is DeviceModel.PRO2 and t.pads_per_bank == 8 and t.slots == 64
    assert (t.records[0].bank, t.records[0].slot) == (1, 8)
    assert (t.records[1].bank, t.records[1].slot) == (2, 1)


def test_unknown_model_gives_no_bank_or_slot() -> None:
    tree = tree_177()
    _set_board(tree.root, 5)
    _set_pad(tree.root, 0, padIdx=jv.VInt(3))
    t = pads.pad_table(tree)
    assert t.model is DeviceModel.UNKNOWN
    assert t.pads_per_bank is None and t.slots is None
    assert (t.records[0].bank, t.records[0].slot) == (None, None)
    assert t.out_of_range_pad_idx == ()


def test_non_finite_floats_read_as_none() -> None:
    tree = tree_177()
    _set_pad(
        tree.root, 0, padGain=jv.VDouble.of(float("nan")), padEnvStop=jv.VDouble.of(float("inf"))
    )
    r = pads.pad_table(tree).records[0]
    assert r.gain_db is None and r.envelope.stop is None


def test_no_soundpads_node() -> None:
    tree = tree_177()
    del tree.root.children[SOUNDPADS_177]
    t = pads.pad_table(tree)
    assert t.soundpads_path is None and t.records == ()


def test_mapping_is_not_marked_verified() -> None:
    assert pads.MAPPING_VERIFIED is False  # flip only after desk check H13


# --- pads stay unwritable ---------------------------------------------------------------


@pytest.mark.parametrize("node_type", ["SOUNDPADS", "PAD", "PADEFFECTS", "PADRECORDER"])
def test_pad_nodes_stay_denylisted(node_type: str) -> None:
    assert deny_node_reason(node_type) is not None


@pytest.mark.parametrize("name", ["transferModeType", "remountPadStorage"])
def test_transfer_mode_stays_denylisted(name: str) -> None:
    assert deny_reason("SYSTEM", name) is not None


# --- the MCP tool -------------------------------------------------------------------------


async def test_list_pads_tool_is_read_only_and_sends_only_session_open() -> None:
    rig = Rig()
    server, _ = make_server(rig, read_only=True)
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        ann = tools["list_pads"].annotations
        assert ann is not None and ann.read_only_hint is True
        out = await call(client, "list_pads")
    assert out["model"] == DeviceModel.DUO.value
    assert out["pad_buttons"] == 48 and out["soundpads_path"] == [SOUNDPADS_177]
    assert len(out["pads"]) == 16 and out["duplicate_pad_idx"] == [0]
    assert out["mapping_verified"] is False and "H13" in out["note"]
    assert set(out["pads"][0]["envelope"]) == {"start", "fade_in", "fade_out", "stop"}
    assert rig.messages and all(m == SESSION_OPEN_BODY for m in rig.messages)
    assert rig.property_writes() == []
