"""Safety D (#117): simulated and real snapshots never cross."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client

from rodecaster_mcp import voicecheck_handlers
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.server import Settings, build_server, snapshot_dir
from rodecaster_mcp.simulator import SimModel
from rodecaster_mcp.simulator.console import base_root
from rodecaster_mcp.snapshot.capture import Snapshot, capture
from rodecaster_mcp.snapshot.restore import make_plan
from rodecaster_mcp.snapshot.store import SnapshotStore


@pytest.fixture(autouse=True)
def _no_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)


NOW = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)


def _tree() -> StateTree:
    return StateTree(base_root(SimModel.DUO))


def test_tag_round_trips_and_untagged_is_real() -> None:
    snap = capture(_tree(), label="x", now=NOW, simulated=True)
    data = snap.to_json()
    assert data["simulated"] is True
    assert Snapshot.from_json(data).simulated is True
    del data["simulated"]
    assert Snapshot.from_json(data).simulated is False


@pytest.mark.parametrize(("snap_sim", "live_sim"), [(True, False), (False, True)])
def test_restore_refuses_a_mismatch(snap_sim: bool, live_sim: bool) -> None:
    tree = _tree()
    snap = capture(tree, label="x", now=NOW, simulated=snap_sim)
    plan = make_plan(snap, tree, WriteGate(), live_simulated=live_sim)
    assert plan.refused is not None and "simulat" in plan.refused


def test_restore_allows_a_match() -> None:
    tree = _tree()
    snap = capture(tree, label="x", now=NOW, simulated=True)
    assert make_plan(snap, tree, WriteGate(), live_simulated=True).refused is None


def test_snapshot_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RCD_SNAPSHOT_DIR", str(tmp_path))
    assert snapshot_dir(simulated=False) == tmp_path
    assert snapshot_dir(simulated=True) == tmp_path / "simulated"


async def _call(c: Client, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    r = await c.call_tool(name, args or {})
    assert not r.is_error, r.content
    assert r.structured_content is not None
    return dict(r.structured_content)


async def test_simulator_snapshots_are_tagged_and_hidden_from_real(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("RCD_SNAPSHOT_DIR", str(tmp_path))
    async with Client(build_server(Settings(simulator="duo", dry_run=False))) as c:
        await _call(c, "take_snapshot", {"label": "sim"})
        listed = await _call(c, "list_snapshots")
        assert all(x["simulated"] is True for x in listed["snapshots"]), listed
    files = list((tmp_path / "simulated").glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["simulated"] is True
    assert SnapshotStore(tmp_path).list() == []


async def test_server_refuses_a_real_snapshot_on_the_simulator(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = capture(_tree(), label="real", now=NOW)  # untagged: real
    SnapshotStore(tmp_path / "simulated").save(real)  # copied across by hand
    monkeypatch.setenv("RCD_SNAPSHOT_DIR", str(tmp_path))
    async with Client(build_server(Settings(simulator="duo", dry_run=False))) as c:
        out = await _call(c, "plan_restore", {"snapshot_id": real.id})
        assert out["refused"] is not None and "simulat" in out["refused"]
        assert out["simulated"] is True
    shutil.rmtree(tmp_path / "simulated")
