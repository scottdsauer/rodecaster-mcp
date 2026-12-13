"""Configuration snapshots: capture, local store, diff against the live tree (#102).

Mock trees only; no hardware.
"""

from __future__ import annotations

import json
import stat
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mcp.client import Client

from rodecaster_mcp.domain import units
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.snapshot.capture import Snapshot, capture
from rodecaster_mcp.snapshot.compare import compare
from rodecaster_mcp.snapshot.store import (
    SnapshotNotFoundError,
    SnapshotStore,
    SnapshotUnreadableError,
    default_dir,
)
from tests.test_mcp_server import Rig, call, call_error, make_server, rig_root

MIC1 = (26,)
T0 = datetime(2026, 12, 7, 15, 30, 12, tzinfo=UTC)


def _tree() -> StateTree:
    root = rig_root()
    root.children[26].properties["hpfFrequency"] = jv.VDouble.of(0.5270460247993469)
    return StateTree(root)


def _set(tree: StateTree, path: tuple[int, ...], name: str, value: jv.Var) -> None:
    node = tree.node_at(path)
    assert node is not None
    node.properties[name] = value


# --- units ------------------------------------------------------------------------------


def test_hpf_unit_map_matches_h21() -> None:
    # DUO-PROTOCOL §9.3: 70.0 Hz <-> 0.527046, 100.1 Hz <-> 0.667046 (verified by prediction).
    assert units.hpf_hz(0.5270460247993469) == pytest.approx(70.0, abs=0.05)
    assert units.hpf_hz(0.6670458912849426) == pytest.approx(100.09, abs=0.05)
    assert units.hpf_stored(100.0) == pytest.approx(0.6667, abs=1e-4)


def test_describe_value_only_converts_known_units() -> None:
    assert units.describe("CHANNEL", "hpfFrequency", 0.5270460247993469) == "70.0 Hz"
    assert units.describe("CHANNEL", "eqLowGain", 0.59375) is None
    assert units.describe("CHANNEL", "hpfFrequency", "not a number") is None


# --- capture ----------------------------------------------------------------------------


def test_capture_skips_secrets_and_volatile() -> None:
    tree = _tree()
    net = Node("NETWORK", {"wifiPSK": jv.VString("hunter2"), "wifiOn": jv.VBool(True)})
    tree.root.children.append(net)
    pad = tree.node_at((253, 0))
    assert pad is not None
    pad.properties["padProgress"] = jv.VDouble.of(0.5)
    snap = capture(tree, label="before show", now=T0)
    net_rec = snap.nodes[(len(tree.root.children) - 1,)]
    assert net_rec.node_type == "NETWORK"
    assert "wifiPSK" not in net_rec.properties  # never stored, not even redacted
    assert net_rec.properties["wifiOn"] is True
    assert "padProgress" not in snap.nodes[(253, 0)].properties
    assert snap.nodes[MIC1].properties["hpfFrequency"] == 0.5270460247993469
    assert "hunter2" not in json.dumps(snap.to_json())


def test_capture_identity_and_id() -> None:
    snap = capture(_tree(), label="Before show #1!", now=T0)
    assert snap.id == "20261207-153012-before-show-1"
    assert snap.label == "Before show #1!"
    assert snap.taken_at == T0
    assert snap.model == "RØDECaster Duo"
    assert snap.firmware == "1.7.7"
    assert capture(_tree(), now=T0).id == "20261207-153012"


def test_snapshot_json_round_trip() -> None:
    snap = capture(_tree(), label="x", now=T0)
    again = Snapshot.from_json(json.loads(json.dumps(snap.to_json())))
    assert again == snap


def test_label_too_long_is_refused() -> None:
    with pytest.raises(ValueError, match="60"):
        capture(_tree(), label="x" * 61, now=T0)


# --- store ------------------------------------------------------------------------------


def test_store_save_list_load_latest(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path / "snaps")
    first = capture(_tree(), label="a", now=T0)
    second = capture(_tree(), now=T0.replace(minute=45))
    p1 = store.save(first)
    store.save(second)
    assert [s.id for s in store.list()] == [second.id, first.id]  # newest first
    assert store.latest() == second
    assert store.load(first.id) == first
    assert stat.S_IMODE((tmp_path / "snaps").stat().st_mode) == 0o700
    assert stat.S_IMODE(p1.stat().st_mode) == 0o600


def test_store_latest_user_skips_auto_snapshots(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    assert store.latest_user() is None
    auto_only = store.save(capture(_tree(), label="auto: before mute_channel", now=T0))
    assert store.latest_user() is None  # callers fall back to latest()
    assert auto_only.stem == store.latest().id  # type: ignore[union-attr]
    named = capture(_tree(), label="before show", now=T0.replace(minute=40))
    unlabelled = capture(_tree(), now=T0.replace(minute=41))
    store.save(named)
    store.save(unlabelled)
    store.save(capture(_tree(), label="auto: before restore_snapshot", now=T0.replace(minute=42)))
    assert store.latest_user() == unlabelled  # no label is still the user's own


def test_tools_default_to_the_users_newest_snapshot(tmp_path: Path) -> None:
    from rodecaster_mcp.snapshot.handlers import _load

    store = SnapshotStore(tmp_path)
    auto_first = capture(_tree(), label="auto: before mute_channel", now=T0)
    store.save(auto_first)
    assert _load(store, None) == auto_first  # only automatic ones: use the newest
    mine = capture(_tree(), label="before show", now=T0.replace(minute=40))
    store.save(mine)
    store.save(capture(_tree(), label="auto: before restore_snapshot", now=T0.replace(minute=50)))
    assert _load(store, None) == mine


def test_store_same_second_gets_a_suffix(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    a = store.save(capture(_tree(), now=T0))
    b = store.save(capture(_tree(), now=T0))
    assert a.name == "20261207-153012.json"
    assert b.name == "20261207-153012-2.json"
    assert {s.id for s in store.list()} == {"20261207-153012", "20261207-153012-2"}


def test_store_missing_and_empty(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path / "none")
    assert store.list() == []
    assert store.latest() is None
    with pytest.raises(SnapshotNotFoundError):
        store.load("nope")


@pytest.mark.parametrize("bad", ["../etc/passwd", "a/b", "", ".hidden", "20261207-153012\n"])
def test_store_rejects_path_like_ids(tmp_path: Path, bad: str) -> None:
    with pytest.raises(SnapshotNotFoundError):
        SnapshotStore(tmp_path).load(bad)


def test_store_skips_unreadable_files(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    store.save(capture(_tree(), now=T0))
    (tmp_path / "junk.json").write_text("{not json")
    assert [s.id for s in store.list()] == ["20261207-153012"]


def test_default_dir_follows_env(tmp_path: Path) -> None:
    assert default_dir({"RCD_SNAPSHOT_DIR": str(tmp_path / "x")}) == tmp_path / "x"
    assert default_dir({"XDG_STATE_HOME": str(tmp_path)}) == (
        tmp_path / "rodecaster-mcp" / "snapshots"
    )
    assert default_dir({"HOME": str(tmp_path)}) == (
        tmp_path / ".local" / "state" / "rodecaster-mcp" / "snapshots"
    )


# --- compare ----------------------------------------------------------------------------


def test_no_changes() -> None:
    tree = _tree()
    diff = compare(capture(tree, now=T0), tree)
    assert diff.changes == []
    assert diff.added_nodes == [] and diff.removed_nodes == []
    assert diff.same_device


def test_hpf_change_is_named_and_in_hz() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, MIC1, "hpfFrequency", jv.VDouble.of(0.6670458912849426))
    [c] = compare(snap, tree).changes
    assert (c.path, c.node_type, c.name, c.kind) == (MIC1, "CHANNEL", "hpfFrequency", "changed")
    assert c.where == "Channel 1"
    assert c.before == 0.5270460247993469 and c.after == 0.6670458912849426
    assert c.summary == "Channel 1 hpfFrequency: 70.0 Hz -> 100.1 Hz"


def test_float_jitter_is_not_a_change() -> None:
    """#139 (SirColeslaw, Duo 1.7.7): the same screen value stored as a slightly
    different double is not a change; it is counted, not listed."""
    tree = _tree()
    _set(tree, MIC1, "compressorGain", jv.VDouble.of(0.4500000774860382))
    snap = capture(tree, now=T0)
    _set(tree, MIC1, "compressorGain", jv.VDouble.of(0.45000019669532776))
    diff = compare(snap, tree)
    assert diff.changes == []
    assert [(c.name, c.before, c.after) for c in diff.jitter] == [
        ("compressorGain", 0.4500000774860382, 0.45000019669532776)
    ]


def test_a_small_real_float_change_is_still_a_change() -> None:
    tree = _tree()
    _set(tree, MIC1, "compressorGain", jv.VDouble.of(0.45))
    snap = capture(tree, now=T0)
    _set(tree, MIC1, "compressorGain", jv.VDouble.of(0.4501))
    diff = compare(snap, tree)
    assert [c.name for c in diff.changes] == ["compressorGain"] and diff.jitter == []


def test_unknown_units_show_raw_values() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, MIC1, "eqLowGain", jv.VDouble.of(0.75))
    [c] = compare(snap, tree).changes
    assert c.summary.endswith("eqLowGain: 0.0 -> 0.75")


def test_property_added_and_removed() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    node = tree.node_at(MIC1)
    assert node is not None
    del node.properties["hpfOn"]
    node.properties["brandNew"] = jv.VInt(3)
    kinds = {(c.name, c.kind) for c in compare(snap, tree).changes}
    assert kinds == {("hpfOn", "removed"), ("brandNew", "added")}


def test_structural_changes_are_listed_not_diffed() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    tree.root.children.append(Node("RECORDING", {"recordingTotalCount": jv.VInt(1)}))
    diff = compare(snap, tree)
    assert [(n.path, n.node_type) for n in diff.added_nodes] == [
        ((len(tree.root.children) - 1,), "RECORDING")
    ]
    assert diff.changes == []  # properties of an added node aren't "changes"


def test_secret_and_volatile_changes_are_ignored() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    pad = tree.node_at((253, 0))
    assert pad is not None
    pad.properties["padProgress"] = jv.VDouble.of(0.9)
    show = next(c for c in tree.root.children if c.type == "CURRENTSHOW")
    show.properties["currentShowUUID"] = jv.VString("changed")
    assert compare(snap, tree).changes == []


def test_different_device_is_flagged() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    other = Snapshot.from_json({**snap.to_json(), "firmware": "1.7.4"})
    assert not compare(other, tree).same_device


def test_an_added_subtree_is_one_entry() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    rec = Node("RECORDING", {}, [Node("TRACK", {}), Node("TRACK", {})])
    tree.root.children.append(rec)
    diff = compare(snap, tree)
    assert [n.node_type for n in diff.added_nodes] == ["RECORDING"]


# --- MCP tools --------------------------------------------------------------------------


async def test_tools_take_list_and_diff() -> None:
    rig = Rig()
    server, _mgr = make_server(rig)
    async with Client(server) as client:
        err = await call_error(client, "diff_snapshot")
        assert "no_snapshot" in err
        taken = await call(client, "take_snapshot", {"label": "before H21"})
        assert taken["label"] == "before H21"
        assert taken["model"] == "RØDECaster Duo"
        listed = await call(client, "list_snapshots")
        assert [s["id"] for s in listed["snapshots"]] == [taken["id"]]
        clean = await call(client, "diff_snapshot")
        assert clean["change_count"] == 0 and clean["same_device"] is True
        # The console changes HPF by hand: the device pushes the new value.
        rig.device.root.children[26].properties["hpfFrequency"] = jv.VDouble.of(0.6670458912849426)
        await call(client, "resync")
        diff = await call(client, "diff_snapshot", {"snapshot_id": taken["id"]})
        assert diff["change_count"] == 1
        [c] = diff["changes"]
        assert c["where"] == "Channel 1" and c["name"] == "hpfFrequency"
        assert c["summary"].endswith("-> 100.1 Hz")
        assert "unknown_snapshot" in await call_error(
            client, "diff_snapshot", {"snapshot_id": "20990101-000000"}
        )


async def test_diff_tool_counts_float_jitter() -> None:
    rig = Rig()
    server, _mgr = make_server(rig)
    async with Client(server) as client:
        await call(client, "get_status")  # opens the device
        rig.device.root.children[26].properties["compressorGain"] = jv.VDouble.of(0.73000001907)
        await call(client, "resync")
        taken = await call(client, "take_snapshot")
        rig.device.root.children[26].properties["compressorGain"] = jv.VDouble.of(0.73000025749)
        await call(client, "resync")
        diff = await call(client, "diff_snapshot", {"snapshot_id": taken["id"]})
    assert diff["change_count"] == 0 and diff["changes"] == []
    assert diff["float_jitter_count"] == 1


async def test_diff_limit_truncates() -> None:
    rig = Rig()
    server, _ = make_server(rig)
    async with Client(server) as client:
        await call(client, "take_snapshot")
        for i in range(26, 30):
            rig.device.root.children[i].properties["eqLowGain"] = jv.VDouble.of(0.9)
        await call(client, "resync")
        diff = await call(client, "diff_snapshot", {"limit": 2})
        assert diff["change_count"] == 4 and len(diff["changes"]) == 2 and diff["truncated"]


# --- review fixes -------------------------------------------------------------------------


def test_capture_drops_oauth_and_scoped_secrets(tmp_path: Path) -> None:
    tree = _tree()
    tree.root.children.append(Node("OAUTH", {"anything": jv.VString("tok-123")}))
    tree.root.children.append(
        Node("NETWORK", {"wiredIPv4Address": jv.VString("192.168.1.9"), "wifi": jv.VBool(True)})
    )
    store = SnapshotStore(tmp_path)
    path = store.save(capture(tree, now=T0))
    text = path.read_text()
    assert "tok-123" not in text and "192.168.1.9" not in text
    assert '"wifi": true' in text


def test_saving_never_overwrites_and_cleans_up(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    snap = capture(_tree(), now=T0)
    paths = [store.save(snap) for _ in range(3)]
    assert [p.name for p in paths] == [
        "20261207-153012.json",
        "20261207-153012-2.json",
        "20261207-153012-3.json",
    ]
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
    assert store.load("20261207-153012-3").id == "20261207-153012-3"


def test_existing_directory_is_not_chmodded(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    SnapshotStore(shared).save(capture(_tree(), now=T0))
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755


def test_corrupt_snapshot_is_unreadable_not_a_crash(tmp_path: Path) -> None:
    (tmp_path / "20261207-153012.json").write_text("{broken")
    with pytest.raises(SnapshotUnreadableError):
        SnapshotStore(tmp_path).load("20261207-153012")


def test_renamed_file_is_not_listed(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    p = store.save(capture(_tree(), now=T0))
    p.rename(tmp_path / "20261207-999999.json")
    assert store.list() == []


def test_label_with_control_characters_is_refused() -> None:
    with pytest.raises(ValueError, match="control"):
        capture(_tree(), label="evil\x1b[2J", now=T0)


def test_mid_run_insert_flags_structure_changed() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    pads = tree.node_at((253,))
    assert pads is not None
    pads.children.insert(0, Node("PAD", {"padName": jv.VString("new")}))
    diff = compare(snap, tree)
    assert diff.structure_changed
    assert not compare(snap, _tree()).structure_changed


async def test_snapshot_tools_never_write_and_resync_when_stale() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as client:
        await call(client, "take_snapshot")
        mgr.read(lambda tree: tree.mark_stale("test"))
        diff = await call(client, "diff_snapshot")
        assert diff["resynced"] is True
        assert diff["structure_changed"] is False
        assert "bad_label" in await call_error(client, "take_snapshot", {"label": "x" * 61})
    assert rig.property_writes() == []


# --- readable labels (live run 2026-12-07: Channel 2 mute, 13 changes) ----------------------


def _sources(tree: StateTree, **by_strip: int) -> None:
    """Give strips their input sources (the sanitized fixture zeroes them all)."""
    for i in range(9):
        _set(tree, (26 + i,), "channelInputSource", jv.VInt(by_strip.get(f"ch{i + 1}", -1)))


def test_mutes_read_as_muted_not_bools() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (27,), "channelOutputMute", jv.VBool(True))
    [c] = compare(snap, tree).changes
    assert c.summary == "Channel 2 channelOutputMute: unmuted -> muted"
    assert (c.before, c.after) == (False, True)  # raw values kept for restore


def test_mute_polarity_unverified_firmware_shows_the_raw_value() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (27,), "channelOutputMute", jv.VBool(True))
    [c] = compare(snap, tree).changes
    assert "polarity unverified" in replace(c, mutes_readable=False).summary


def test_first_run_mix_send_is_named_by_strip_and_bus() -> None:
    tree = _tree()
    _sources(tree, ch1=0, ch4=8)
    snap = capture(tree, now=T0)
    _set(tree, (55 + 7,), "mixMute", jv.VBool(True))  # source 0, bus 7
    _set(tree, (55 + 13 * 8 + 1,), "mixMute", jv.VBool(True))  # source 8, bus 1
    _set(tree, (55 + 13 * 3,), "mixMute", jv.VBool(True))  # source 3: no strip
    wheres = [c.where for c in compare(snap, tree).changes]
    assert wheres == [
        "Channel 1 send to bus 7 (USB 1?)",
        "Source 3 send to bus 0 (Headphone 1?)",
        "Channel 4 send to bus 1 (Headphone 2?)",
    ]


def test_unmapped_sends_are_tied_to_the_only_strip_mute() -> None:
    # What Scott's Duo did: Channel 2 (source 19, wireless) mute moved 12 linked
    # cells in the unmapped MIX run at 380 (bus 4 is unlinked).
    tree = _tree()
    _sources(tree, ch1=0, ch2=19)
    snap = capture(tree, now=T0)
    _set(tree, (27,), "channelOutputMute", jv.VBool(True))
    for p in (*range(380, 384), *range(385, 393)):
        _set(tree, (p,), "mixMute", jv.VBool(True))
    changes = compare(snap, tree).changes
    assert len(changes) == 13
    assert changes[1].summary == "Mix send [380] (with Channel 2 mute) mixMute: unmuted -> muted"
    assert all(c.where.endswith("(with Channel 2 mute)") for c in changes[1:])


def test_unmapped_sends_are_not_guessed_when_two_strips_changed() -> None:
    tree = _tree()
    _sources(tree, ch1=0, ch2=19)
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelOutputMute", jv.VBool(True))
    _set(tree, (27,), "channelOutputMute", jv.VBool(True))
    _set(tree, (380,), "mixMute", jv.VBool(True))
    [send] = [c for c in compare(snap, tree).changes if c.path == (380,)]
    assert send.where == "Mix send [380]"


def test_mute_properties_match_the_polarity_sensitive_allowlist() -> None:
    from rodecaster_mcp.domain.mute import MUTE_PROPERTIES
    from rodecaster_mcp.safety.allowlist import ALLOWLIST

    assert {(e.node_type, e.property) for e in ALLOWLIST if e.polarity_sensitive} == MUTE_PROPERTIES
