"""Automatic snapshots before real writes (#102)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from mcp.client import Client

from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.auto import AUTO_PREFIX, AutoSnapshotError, AutoSnapshots
from rodecaster_mcp.snapshot.capture import capture
from rodecaster_mcp.snapshot.store import SnapshotStore
from tests.test_mcp_server import Rig, _verified_allowlist, call, call_error
from tests.test_snapshot import T0, _tree


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.n = 0

    def mono(self) -> float:
        return self.t

    def now(self) -> datetime:
        self.n += 1
        return T0 + timedelta(seconds=self.n)


def test_one_snapshot_per_burst(tmp_path: Path) -> None:
    clock = Clock()
    auto = AutoSnapshots(SnapshotStore(tmp_path), monotonic=clock.mono, now=clock.now)
    tree = _tree()
    first = auto.before_write(tree, "mute_channel")
    assert first is not None and first.label == "auto: before mute_channel"
    clock.t += 599
    assert auto.before_write(tree, "set_processing") is None
    clock.t += 599  # still one burst: each write extends it
    assert auto.before_write(tree, "set_processing") is None
    clock.t += 601
    assert auto.before_write(tree, "set_property") is not None
    assert auto.before_write(tree, "restore_snapshot", force=True) is not None
    assert len(SnapshotStore(tmp_path).list()) == 3


def test_prune_keeps_newest_autos_and_every_labelled_snapshot(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    tree = _tree()
    store.save(capture(tree, label="before show", now=T0))
    for i in range(25):
        store.save(capture(tree, label=f"{AUTO_PREFIX}before x", now=T0 + timedelta(seconds=i + 1)))
    assert store.prune_auto(20) == 5
    labels = [s.label for s in store.list()]
    assert labels.count("before show") == 1
    assert sum(1 for label in labels if label and label.startswith(AUTO_PREFIX)) == 20


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_failed_save_raises_and_retries_next_time(tmp_path: Path) -> None:
    clock = Clock()
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)
    try:
        auto = AutoSnapshots(SnapshotStore(locked), monotonic=clock.mono, now=clock.now)
        with pytest.raises(AutoSnapshotError):
            auto.before_write(_tree(), "mute_channel")
        with pytest.raises(AutoSnapshotError):  # not marked as done
            auto.before_write(_tree(), "mute_channel")
    finally:
        os.chmod(locked, 0o700)


def _server(rig: Rig, store: SnapshotStore, *, dry_run: bool) -> object:
    s = Settings(dry_run=dry_run)
    mgr = DeviceManager(dry_run=dry_run, write_tier=s.write_tier, transport_factory=rig.factory)
    return build_server(s, manager=mgr, snapshot_store=store)


async def test_real_write_takes_one_auto_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    store = SnapshotStore(tmp_path)
    async with Client(_server(rig, store, dry_run=False)) as c:
        await call(c, "mute_channel", {"channel": "Channel 1"})
        await call(c, "unmute_channel", {"channel": "Channel 1"})
        listed = await call(c, "list_snapshots")
    assert [s["label"] for s in listed["snapshots"]] == ["auto: before mute_channel"]


async def test_dry_run_takes_no_auto_snapshot(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    async with Client(_server(Rig(), store, dry_run=True)) as c:
        await call(c, "mute_channel", {"channel": "Channel 1"})
    assert store.list() == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
async def test_failed_auto_snapshot_blocks_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)
    try:
        async with Client(_server(rig, SnapshotStore(locked), dry_run=False)) as c:
            err = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    finally:
        os.chmod(locked, 0o700)
    assert "auto_snapshot_failed" in err and "Nothing was sent" in err
    assert rig.property_writes() == []


def test_prune_failure_is_best_effort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: SnapshotStore, keep: int) -> int:
        raise OSError("disk says no")

    monkeypatch.setattr(SnapshotStore, "prune_auto", boom)
    clock = Clock()
    auto = AutoSnapshots(SnapshotStore(tmp_path), monotonic=clock.mono, now=clock.now)
    snap = auto.before_write(_tree(), "mute_channel")
    assert snap is not None
    assert auto.before_write(_tree(), "mute_channel") is None  # burst recorded
    assert len(SnapshotStore(tmp_path).list()) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
async def test_refused_write_takes_no_auto_snapshot(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)  # a snapshot attempt would fail with auto_snapshot_failed
    try:
        async with Client(_server(Rig(), SnapshotStore(locked), dry_run=False)) as c:
            err = await call_error(
                c, "set_property", {"path": [26], "name": "channelPan", "value": 0.5}
            )
    finally:
        os.chmod(locked, 0o700)
    assert "not_allowlisted" in err and "auto_snapshot_failed" not in err
    assert store.list() == []


async def test_refused_write_leaves_snapshot_store_empty(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path)
    async with Client(_server(Rig(), store, dry_run=False)) as c:
        err = await call_error(
            c, "set_property", {"path": [26], "name": "channelPan", "value": 0.5}
        )
    assert "not_allowlisted" in err
    assert store.list() == []
