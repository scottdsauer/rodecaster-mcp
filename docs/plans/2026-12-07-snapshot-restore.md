# Snapshot restore and automatic snapshots: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `plan_restore` (read-only) and `restore_snapshot(plan_id)` (writes through SafeWriter), plus an automatic snapshot before real writes, per `docs/specs/2026-12-07-snapshot-restore-design.md` sections 1–3.

**Architecture:** A pure planner (`snapshot/restore.py`) diffs a snapshot against the live tree and sorts every change with the real `WriteGate.check` (non-mutating). An `AutoSnapshots` helper (`snapshot/auto.py`) is attached to `DeviceManager.before_write` and called from `handlers._write` just before a real write. The tools live in `snapshot/handlers.py` and `server.py`; restore writes each item through a new `handlers.restore_property`, which reuses `handlers._write` (gate, dry-run, approval, send, verify).

**Tech Stack:** Python 3.12, mcp 2.x MCPServer, pydantic, pytest (mock transport; no hardware).

## Global Constraints

- No change to `src/rodecaster_mcp/safety/` or to the CLAUDE.md safety rules. No new allowlist entries.
- Every console write goes through `handlers._write` (SafeWriter). Dry-run (`RCD_DRY_RUN`, default on) sends nothing.
- `restore_snapshot` is registered only in `server._register_mutating_tools` (absent under `RCD_READ_ONLY`). `plan_restore` is read-only (`_READ`).
- Restore refuses a snapshot from a different model or firmware, and any diff with `structure_changed`.
- Restore stops at the first failed write and reports done / failed / not attempted. An `ApprovalNeededError` is re-raised (the server's approval flow handles it; a re-run is idempotent because already-restored items are no-ops).
- Auto snapshot: label `auto: before <tool>`; once per burst (a burst ends after 600 s with no real write); always before a real restore that has not started; keep the newest 20 `auto: ` snapshots; never prune user-labelled ones; a failed auto snapshot refuses the write with `write refused [auto_snapshot_failed]` and sends nothing.
- Mute values are shown as muted / unmuted (`PropertyChange._show`), never raw bools in summaries.
- Tests never touch hardware. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Checks before each commit: `uv run pytest -q`, `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`.

---

### Task 1: The restore planner

**Files:**
- Modify: `src/rodecaster_mcp/snapshot/compare.py` (add `PropertyChange.restore_summary`)
- Create: `src/rodecaster_mcp/snapshot/restore.py`
- Test: `tests/test_snapshot_restore.py`

**Interfaces:**
- Consumes: `compare(snapshot, tree) -> SnapshotDiff` (`PropertyChange.before` = snapshot value, `.after` = live value), `WriteGate.check(tree, WriteRequest) -> ApprovedWrite` (raises `WriteRefusedError`), `find_entry(node_type, name)`, `AllowEntry.verification.expected(tree, path, value) -> tuple[(path, name, jv.Var), ...]`, `AllowEntry.verified_for(ident)`.
- Produces:
  - `PropertyChange.restore_summary -> str` (live -> snapshot, e.g. `"Channel 1 hpfOn: True -> False"`)
  - `RestoreWrite(change: PropertyChange, tier: int, hardware_verified: bool)` with `.path`, `.name`, `.target` (snapshot value), `.current` (live value)
  - `ByHand(change: PropertyChange, reason: str)`
  - `RestorePlan(snapshot: Snapshot, plan_id: str, writes: list[RestoreWrite], follows: list[PropertyChange], by_hand: list[ByHand], refused: str | None)`
  - `make_plan(snapshot: Snapshot, tree: StateTree, gate: WriteGate) -> RestorePlan`
  - `to_var(live: jv.Var | None, value: JsonValue) -> jv.Var | None`

- [ ] **Step 1: Write the failing tests** in `tests/test_snapshot_restore.py`:

```python
"""Restore planning (#102): what a restore would write, fold, or leave by hand."""

from __future__ import annotations

from dataclasses import replace

from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import Tier
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.snapshot.capture import capture
from rodecaster_mcp.snapshot.restore import make_plan, to_var
from tests.test_snapshot import T0, _set, _sources, _tree

T1 = WriteGate(max_tier=Tier.T1)
T3 = WriteGate(max_tier=Tier.T3)


def test_tier1_setting_is_planned_back_to_the_snapshot_value() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert plan.refused is None
    [w] = plan.writes
    assert (w.path, w.name, w.target, w.current) == ((26,), "hpfOn", False, True)
    assert w.tier == 1 and w.hardware_verified is True
    assert w.change.restore_summary == "Channel 1 hpfOn: True -> False"
    assert plan.by_hand == [] and plan.follows == []


def test_higher_tier_is_by_hand_at_tier1_and_planned_at_tier3() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfFrequency", jv.VDouble.of(0.6670458912849426))
    [hand] = make_plan(snap, tree, T1).by_hand
    assert "tier" in hand.reason
    [w] = make_plan(snap, tree, T3).writes
    assert w.tier == 3 and w.hardware_verified is False
    assert w.change.restore_summary == "Channel 1 hpfFrequency: 100.1 Hz -> 70.0 Hz"


def test_not_allowlisted_is_by_hand() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelInputSource", jv.VInt(5))
    plan = make_plan(snap, tree, T3)
    assert plan.writes == []
    [hand] = plan.by_hand
    assert hand.change.name == "channelInputSource"


def test_strip_mute_folds_its_linked_mix_sends() -> None:
    tree = _tree()
    _sources(tree, ch1=0)
    snap = capture(tree, now=T0)
    _set(tree, (26,), "channelOutputMute", jv.VBool(True))
    for cell in range(55, 68):
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    plan = make_plan(snap, tree, T3)
    [w] = plan.writes
    assert w.change.restore_summary == "Channel 1 channelOutputMute: muted -> unmuted"
    assert [c.path for c in plan.follows] == [(cell,) for cell in range(55, 68)]
    assert plan.by_hand == []


def test_other_firmware_is_refused() -> None:
    tree = _tree()
    snap = replace(capture(tree, now=T0), firmware="1.7.4")
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    plan = make_plan(snap, tree, T1)
    assert plan.refused is not None and "1.7.4" in plan.refused
    assert plan.writes == [] and plan.by_hand == []


def test_structure_change_is_refused() -> None:
    tree = _tree()
    snap = capture(tree, now=T0)
    snap = replace(snap, nodes={p: n for p, n in snap.nodes.items() if p != (253, 0)})
    plan = make_plan(snap, tree, T1)
    assert plan.refused is not None and "added or removed" in plan.refused


def test_mutes_go_first_and_plan_id_is_stable() -> None:
    tree = _tree()
    _sources(tree, ch1=0)
    snap = capture(tree, now=T0)
    _set(tree, (26,), "hpfOn", jv.VBool(True))
    _set(tree, (27,), "hpfOn", jv.VBool(True))
    _set(tree, (26,), "channelOutputMute", jv.VBool(True))
    for cell in range(55, 68):
        _set(tree, (cell,), "mixMute", jv.VBool(True))
    a, b = make_plan(snap, tree, T1), make_plan(snap, tree, T1)
    assert [(w.path, w.name) for w in a.writes] == [
        ((26,), "channelOutputMute"),
        ((26,), "hpfOn"),
        ((27,), "hpfOn"),
    ]
    assert a.plan_id == b.plan_id and len(a.plan_id) == 12


def test_to_var_only_builds_matching_types() -> None:
    assert to_var(jv.VBool(False), True) == jv.VBool(True)
    assert to_var(jv.VInt(1), 3) == jv.VInt(3)
    assert to_var(jv.VDouble.of(0.5), 1) == jv.VDouble.of(1.0)
    assert to_var(jv.VInt(1), True) is None
    assert to_var(jv.VString("a"), "b") is None
    assert to_var(None, 1) is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_snapshot_restore.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rodecaster_mcp.snapshot.restore'`.

- [ ] **Step 3: Add `restore_summary` to `PropertyChange`** in `src/rodecaster_mcp/snapshot/compare.py`, right after the `summary` property:

```python
    @property
    def restore_summary(self) -> str:
        """What a restore would do: live value -> snapshot value."""
        return f"{self.where} {self.name}: {self._show(self.after)} -> {self._show(self.before)}"
```

- [ ] **Step 4: Create `src/rodecaster_mcp/snapshot/restore.py`:**

```python
"""Plan a restore (#102): which snapshot values can be written back, and how.

Every change in ``compare(snapshot, tree)`` lands in exactly one bucket:

* ``writes``: a changed property the write gate accepts now (allowlisted, at
  the enabled tier, right type, validator ok). Restore writes these through
  SafeWriter, so dry-run and owner approval still apply;
* ``follows``: a ``mixMute`` cell that a planned strip mute moves by itself
  (the linked cells, CLAUDE.md rule 4); not written separately;
* ``by_hand``: anything else, with the gate's reason.

A snapshot from another model or firmware, or a diff with added or removed
nodes (positions may have shifted), is refused as a whole. Planning never
writes: ``WriteGate.check`` only inspects the tree.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import find_entry
from rodecaster_mcp.safety.gate import WriteGate, WriteRefusedError, WriteRequest
from rodecaster_mcp.snapshot.capture import JsonValue, Path, Snapshot
from rodecaster_mcp.snapshot.compare import PropertyChange, compare


@dataclass(frozen=True)
class RestoreWrite:
    change: PropertyChange
    tier: int
    hardware_verified: bool

    @property
    def path(self) -> Path:
        return self.change.path

    @property
    def name(self) -> str:
        return self.change.name

    @property
    def target(self) -> JsonValue:
        """The snapshot value restore writes."""
        return self.change.before

    @property
    def current(self) -> JsonValue:
        """The live value when the plan was made."""
        return self.change.after


@dataclass(frozen=True)
class ByHand:
    change: PropertyChange
    reason: str


@dataclass(frozen=True)
class RestorePlan:
    snapshot: Snapshot
    plan_id: str
    writes: list[RestoreWrite]
    follows: list[PropertyChange]
    by_hand: list[ByHand]
    refused: str | None = None


def to_var(live: jv.Var | None, value: JsonValue) -> jv.Var | None:
    """The snapshot value as a var of the live property's type, or None."""
    if isinstance(live, jv.VBool) and isinstance(value, bool):
        return jv.VBool(value)
    if isinstance(live, jv.VInt) and isinstance(value, int) and not isinstance(value, bool):
        return jv.VInt(value)
    if (
        isinstance(live, jv.VDouble)
        and isinstance(value, int | float)
        and not isinstance(value, bool)
    ):
        return jv.VDouble.of(float(value))
    return None


def _order(w: RestoreWrite) -> tuple[int, Path, str]:
    if (w.change.node_type, w.name) == ("CHANNEL", "channelOutputMute"):
        rank = 0
    elif isinstance(w.target, bool):
        rank = 1
    else:
        rank = 2
    return rank, w.path, w.name


def _plan_id(snapshot: Snapshot, writes: list[RestoreWrite]) -> str:
    body = json.dumps([snapshot.id, [[list(w.path), w.name, w.target] for w in writes]])
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def make_plan(snapshot: Snapshot, tree: StateTree, gate: WriteGate) -> RestorePlan:
    diff = compare(snapshot, tree)
    refused = None
    if not diff.same_device:
        refused = (
            f"the snapshot is from {snapshot.model} {snapshot.firmware}, but the console "
            f"is {diff.live_model} {diff.live_firmware}; settings can move between firmware"
        )
    elif diff.structure_changed:
        refused = (
            "pads, recordings or other items were added or removed since the snapshot, so "
            "settings may have moved position; restoring by position could change the "
            "wrong one"
        )
    if refused is not None:
        return RestorePlan(snapshot, "", [], [], [], refused)

    ident = detect_model(tree.root)
    writes: list[RestoreWrite] = []
    by_hand: list[ByHand] = []
    for c in diff.changes:
        if c.kind != "changed":
            by_hand.append(ByHand(c, f"the property was {c.kind} since the snapshot"))
            continue
        value = to_var(tree.get(c.path, c.name), c.before)
        if value is None:
            by_hand.append(ByHand(c, "only on/off, whole-number and number settings can be written"))
            continue
        try:
            approved = gate.check(tree, WriteRequest(c.path, c.name, value))
        except WriteRefusedError as exc:
            by_hand.append(ByHand(c, str(exc)))
            continue
        writes.append(RestoreWrite(c, int(approved.entry.tier), approved.entry.verified_for(ident)))

    expected: set[tuple[Path, str, JsonValue]] = set()
    for w in writes:
        entry = find_entry(w.change.node_type, w.name)
        value = to_var(tree.get(w.path, w.name), w.target)
        if entry is None or value is None:  # pragma: no cover - the gate accepted it
            continue
        for path, name, var in entry.verification.expected(tree, w.path, value):
            expected.add((path, name, jv.to_python(var)))

    def follows(c: PropertyChange) -> bool:
        return (c.path, c.name, c.before) in expected

    follow = [w.change for w in writes if follows(w.change)]
    follow += [h.change for h in by_hand if follows(h.change)]
    writes = sorted((w for w in writes if not follows(w.change)), key=_order)
    by_hand = [h for h in by_hand if not follows(h.change)]
    follow.sort(key=lambda c: (c.path, c.name))
    return RestorePlan(snapshot, _plan_id(snapshot, writes), writes, follow, by_hand)
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_snapshot_restore.py -q`
Expected: 8 passed. If `find_entry`'s signature differs, read `src/rodecaster_mcp/safety/allowlist.py` and adapt the call (no edits to `safety/`).

- [ ] **Step 6: Full checks and commit**

```bash
uv run pytest -q && uv run ruff check && uv run ruff format --check && uv run mypy src
git add src/rodecaster_mcp/snapshot/compare.py src/rodecaster_mcp/snapshot/restore.py tests/test_snapshot_restore.py
git commit -m "Restore planner: sort snapshot changes into writes, follows and by-hand (#102)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Automatic snapshots before real writes

**Files:**
- Create: `src/rodecaster_mcp/snapshot/auto.py`
- Modify: `src/rodecaster_mcp/snapshot/store.py` (add `prune_auto`)
- Modify: `src/rodecaster_mcp/device.py` (`DeviceManager.before_write` attribute)
- Modify: `src/rodecaster_mcp/handlers.py` (`_write` calls the hook)
- Modify: `src/rodecaster_mcp/server.py` (`build_server` wires the hook when not read-only)
- Test: `tests/test_snapshot_auto.py`

**Interfaces:**
- Consumes: `capture(tree, *, label, now)`, `SnapshotStore.save/list`, `handlers._write(mgr, tool, resolve)`.
- Produces:
  - `AUTO_PREFIX = "auto: "`
  - `class AutoSnapshotError(RuntimeError)`
  - `class AutoSnapshots(store, *, idle_s=600.0, keep=20, monotonic=time.monotonic, now=None)` with `before_write(tree, tool, *, force=False) -> Snapshot | None`
  - `SnapshotStore.prune_auto(keep: int) -> int`
  - `DeviceManager.before_write: Callable[[StateTree, str], None] | None` (default None)
  - `server.auto_hook(auto: AutoSnapshots) -> Callable[[StateTree, str], None]` (raises `ToolError("write refused [auto_snapshot_failed]: ... Nothing was sent.")`)

- [ ] **Step 1: Write the failing tests** in `tests/test_snapshot_auto.py`:

```python
"""Automatic snapshots before real writes (#102)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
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
```

(`_verified_allowlist` is the helper `tests/test_mcp_server.py` already uses for real-write tests; if it has another name, use that one.)

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_snapshot_auto.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rodecaster_mcp.snapshot.auto'`.

- [ ] **Step 3: Add `prune_auto` to `SnapshotStore`** in `src/rodecaster_mcp/snapshot/store.py` (after `latest`):

```python
    def prune_auto(self, keep: int) -> int:
        """Delete all but the newest ``keep`` automatic snapshots; return how many went.

        Only snapshots whose label starts with ``auto: `` are touched.
        """
        from rodecaster_mcp.snapshot.auto import AUTO_PREFIX

        autos = [s for s in self.list() if s.label and s.label.startswith(AUTO_PREFIX)]
        gone = 0
        for snap in autos[keep:]:
            with contextlib.suppress(FileNotFoundError):
                (self.directory / f"{snap.id}.json").unlink()
                gone += 1
        return gone
```

- [ ] **Step 4: Create `src/rodecaster_mcp/snapshot/auto.py`:**

```python
"""Automatic snapshots before real writes (#102).

Before the first real (not dry-run) write of a burst, save a snapshot labelled
``auto: before <tool>``. A burst ends after ``idle_s`` (600 s) with no real
write, so a session of tweaks gets one snapshot. ``force`` (restore) always
saves. Only the newest ``keep`` (20) automatic snapshots are kept; snapshots
the user labelled are never pruned. If saving fails, the caller must refuse
the write: the point is that a "before" always exists.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from typing import Final

from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.snapshot.capture import Snapshot, capture
from rodecaster_mcp.snapshot.store import SnapshotStore

AUTO_PREFIX: Final = "auto: "
IDLE_S: Final = 600.0
KEEP: Final = 20


class AutoSnapshotError(RuntimeError):
    """The automatic snapshot could not be saved; the write must not go ahead."""


def _now() -> datetime:
    return datetime.now().astimezone()


class AutoSnapshots:
    def __init__(
        self,
        store: SnapshotStore,
        *,
        idle_s: float = IDLE_S,
        keep: int = KEEP,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.idle_s = idle_s
        self.keep = keep
        self._monotonic = monotonic
        self._now = now or _now
        self._last: float | None = None

    def before_write(self, tree: StateTree, tool: str, *, force: bool = False) -> Snapshot | None:
        """Save a snapshot if one is due; return it, or None if the burst already has one."""
        t = self._monotonic()
        due = force or self._last is None or t - self._last > self.idle_s
        if not due:
            self._last = t
            return None
        try:
            snap = capture(tree, label=f"{AUTO_PREFIX}before {tool}", now=self._now())
            self.store.save(snap)
            self.store.prune_auto(self.keep)
        except (OSError, ValueError) as exc:
            raise AutoSnapshotError(f"could not save the automatic snapshot: {exc}") from exc
        self._last = t
        return snap
```

- [ ] **Step 5: Add the hook attribute to `DeviceManager`** in `src/rodecaster_mcp/device.py`, inside `__init__` next to `self.write_tier = Tier(write_tier)`:

```python
        self.before_write: Callable[[StateTree, str], None] | None = None
        """Called with the tree and tool name just before a real write (auto snapshot, #102)."""
```

(`Callable` and `StateTree` are already imported in `device.py`; add the imports if not.)

- [ ] **Step 6: Call the hook in `handlers._write`.** In `src/rodecaster_mcp/handlers.py`, inside `_write`, replace

```python
            with mgr.write_txn() as (tree, writer):
                target = resolve(tree)
                try:
```

with

```python
            with mgr.write_txn() as (tree, writer):
                target = resolve(tree)
                if (
                    not writer.dry_run
                    and mgr.before_write is not None
                    and tree.get(target.path, target.name) != target.value
                ):
                    mgr.before_write(tree, tool)  # auto snapshot; raises to refuse (#102)
                try:
```

- [ ] **Step 7: Wire it in `server.build_server`.** In `src/rodecaster_mcp/server.py` add the import `from rodecaster_mcp.snapshot.auto import AutoSnapshotError, AutoSnapshots`, add this module-level function:

```python
def auto_hook(auto: AutoSnapshots) -> Callable[[StateTree, str], None]:
    """``DeviceManager.before_write``: an auto snapshot, or refuse the write (#102)."""

    def hook(tree: StateTree, tool: str) -> None:
        try:
            auto.before_write(tree, tool)
        except AutoSnapshotError as exc:
            raise ToolError(f"write refused [auto_snapshot_failed]: {exc}. Nothing was sent.") from exc

    return hook
```

and in `build_server` replace

```python
    _register_snapshot_tools(mcp, mgr, snapshot_store or SnapshotStore(default_dir()))
    if not settings.read_only:
        _register_mutating_tools(mcp, settings, mgr)
```

with

```python
    store = snapshot_store or SnapshotStore(default_dir())
    _register_snapshot_tools(mcp, mgr, store)
    if not settings.read_only:
        mgr.before_write = auto_hook(AutoSnapshots(store))
        _register_mutating_tools(mcp, settings, mgr)
```

(Import `StateTree` and `ToolError` in `server.py` if they are not already.)

- [ ] **Step 8: Run the tests**

Run: `uv run pytest tests/test_snapshot_auto.py -q` → 6 passed. Then `uv run pytest -q` (the existing real-write tests now also save auto snapshots into the `RCD_SNAPSHOT_DIR` temp dir from `tests/conftest.py`; they must still pass).

- [ ] **Step 9: Full checks and commit**

```bash
uv run pytest -q && uv run ruff check && uv run ruff format --check && uv run mypy src
git add src/rodecaster_mcp/snapshot/auto.py src/rodecaster_mcp/snapshot/store.py src/rodecaster_mcp/device.py src/rodecaster_mcp/handlers.py src/rodecaster_mcp/server.py tests/test_snapshot_auto.py
git commit -m "Automatic snapshot before the first real write of a burst (#102)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `plan_restore` and `restore_snapshot` tools, docs

**Files:**
- Modify: `src/rodecaster_mcp/handlers.py` (add `restore_property`)
- Modify: `src/rodecaster_mcp/schemas.py` (restore output models)
- Modify: `src/rodecaster_mcp/snapshot/handlers.py` (`PlanRegistry`, `plan_restore`, `restore_snapshot`)
- Modify: `src/rodecaster_mcp/server.py` (register both tools; INSTRUCTIONS line)
- Modify: `tests/test_mcp_server.py` (`READ` gains `plan_restore`, `MUTATING` gains `restore_snapshot`)
- Modify: `README.md`, `STATUS.md`, `CLAUDE.md` (layout line), `src/rodecaster_mcp/snapshot/__init__.py` (docstring)
- Test: `tests/test_snapshot_restore.py` (append tool tests)

**Interfaces:**
- Consumes: `make_plan`, `RestorePlan`, `RestoreWrite`, `ByHand` (Task 1); `AutoSnapshots`, `AutoSnapshotError`, `server.auto_hook` (Task 2); `handlers._write`, `_Target`, `_coerce`, `_value`, `ApprovalNeededError`; `snapshot.handlers._fresh`, `info`.
- Produces:
  - `handlers.restore_property(mgr, path: tuple[int, ...], name: str, target: JsonValue) -> WriteOutcome`
  - `snapshot.handlers.PlanRegistry` with `issue(plan)`, `get(plan_id) -> RestorePlan | None` (15-minute TTL)
  - `snapshot.handlers.plan_restore(mgr, store, plans, snapshot_id, limit) -> RestorePlanOut`
  - `snapshot.handlers.restore_snapshot(mgr, plans, auto, plan_id) -> RestoreOutcomeOut`
  - schemas `RestoreItemOut`, `RestorePlanOut`, `RestoreStepOut`, `RestoreOutcomeOut`

- [ ] **Step 1: Write the failing tool tests** (append to `tests/test_snapshot_restore.py`):

```python
# --- tools ---------------------------------------------------------------------------------

import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import ToolError

from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.snapshot import handlers as snap_handlers
from tests.test_mcp_server import Rig, _verified_allowlist, call, call_error, make_server


def _hand_change(rig: Rig, mgr: object, path: tuple[int, ...], name: str, value: jv.Var) -> None:
    """Change the simulated console 'by hand'; the server sees it after a resync."""
    rig.root.children[path[0]].properties[name] = value
    mgr.read(lambda tree: tree.mark_stale("hand change"))  # type: ignore[attr-defined]


async def test_plan_then_dry_run_restore_sends_nothing() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        assert plan["write_count"] == 1 and plan["plan_id"]
        assert plan["writes"][0]["summary"] == "Channel 1 hpfOn: True -> False"
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert out["dry_run"] is True and out["failed"] is None
    assert [s["sent"] for s in out["done"]] == [False]
    assert rig.property_writes() == []


async def test_real_restore_of_a_verified_mute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowlist_module, "ALLOWLIST", _verified_allowlist())
    rig = Rig()
    server, _ = make_server(rig, dry_run=False)
    async with Client(server) as c:
        await call(c, "take_snapshot", {"label": "before"})
        await call(c, "mute_channel", {"channel": "Channel 1"})
        plan = await call(c, "plan_restore")
        assert [w["summary"] for w in plan["writes"]] == [
            "Channel 1 channelOutputMute: muted -> unmuted"
        ]
        assert plan["follow_count"] == 13
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert out["done"][0]["sent"] is True and out["done"][0]["verified"] is True
        assert out["auto_snapshot"] is not None
        listed = await call(c, "list_snapshots")
    assert rig.root.children[26].properties["channelOutputMute"] == jv.VBool(False)
    labels = [s["label"] for s in listed["snapshots"]]
    assert "auto: before restore_snapshot" in labels and "auto: before mute_channel" in labels


async def test_stale_plan_is_refused() -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(False))  # back by hand...
        _hand_change(rig, mgr, (26,), "hpfOn", jv.VBool(True))  # ...and changed again: fine
        ok = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
        assert ok["failed"] is None
        _hand_change(rig, mgr, (26,), "channelInputSource", jv.VInt(5))  # not in the plan: fine
        rig.root.children[26].properties["hpfOn"] = jv.VInt(7)  # type changed: stale
        mgr.read(lambda tree: tree.mark_stale("x"))
        err = await call_error(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert "stale_plan" in err and "Nothing was sent" in err


async def test_unknown_plan_is_refused() -> None:
    server, _ = make_server(Rig())
    async with Client(server) as c:
        assert "unknown_plan" in await call_error(c, "restore_snapshot", {"plan_id": "nope"})


async def test_restore_stops_at_the_first_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    calls: list[tuple[int, ...]] = []
    real = snap_handlers.handlers.restore_property

    def flaky(m: object, path: tuple[int, ...], name: str, target: object) -> object:
        calls.append(path)
        if len(calls) == 2:
            raise ToolError("write refused [boom]: test")
        return real(m, path, name, target)  # type: ignore[arg-type]

    monkeypatch.setattr(snap_handlers.handlers, "restore_property", flaky)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        for p in (26, 27, 28):
            _hand_change(rig, mgr, (p,), "hpfOn", jv.VBool(True))
        plan = await call(c, "plan_restore")
        out = await call(c, "restore_snapshot", {"plan_id": plan["plan_id"]})
    assert len(out["done"]) == 1
    assert out["failed"]["summary"] == "Channel 2 hpfOn: True -> False"
    assert "boom" in out["failed"]["message"]
    assert out["not_attempted"] == ["Channel 3 hpfOn: True -> False"]


async def test_refused_plan_has_no_plan_id(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig()
    server, mgr = make_server(rig)
    async with Client(server) as c:
        await call(c, "take_snapshot")
        rig.root.children[253].children.pop()  # a pad removed: structure changed
        mgr.read(lambda tree: tree.mark_stale("x"))
        plan = await call(c, "plan_restore")
    assert plan["plan_id"] is None and "added or removed" in plan["refused"]


async def test_restore_tool_is_absent_when_read_only() -> None:
    server, _ = make_server(Rig(), read_only=True)
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert "plan_restore" in names and "restore_snapshot" not in names
```

(Move the new imports to the top of the file to satisfy ruff. `rig.root.children[253]` is the SOUNDPADS bank used by the existing pad test; if pads sit elsewhere, use the path from `test_capture_skips_secrets_and_volatile`.)

- [ ] **Step 2: Run to see them fail**

Run: `uv run pytest tests/test_snapshot_restore.py -q`
Expected: the 8 planner tests pass; the tool tests fail (`plan_restore` unknown tool).

- [ ] **Step 3: Add `restore_property` to `src/rodecaster_mcp/handlers.py`** (after `set_property`):

```python
def restore_property(
    mgr: DeviceManager, path: tuple[int, ...], name: str, target: Any
) -> WriteOutcome:
    """Write one snapshot value back (restore_snapshot, #102), through the normal path.

    Mutes are shown as muted / unmuted via ``domain.mute``; the value written is
    the exact one the console reported when the snapshot was taken.
    """
    if not isinstance(target, bool | int | float):
        raise ToolError(f"refused [type_mismatch]: {target!r} is not a bool or number")

    def resolve(tree: StateTree) -> _Target:
        node = tree.node_at(path)
        current = node.properties.get(name) if node is not None else None
        if node is None or current is None:
            raise ToolError(f"refused [unknown_path]: {list(path)}.{name} is not in the tree")
        var = _coerce(current, target)
        if (node.type, name) in mute.MUTE_PROPERTIES:
            return _Target(
                path=path,
                name=name,
                value=var,
                semantic="muted",
                before=mute.wire_is_muted(current),
                after=mute.wire_is_muted(var),
            )
        return _Target(
            path=path,
            name=name,
            value=var,
            semantic="raw",
            before=_value(node.type, name, current)[0],
            after=jv.to_python(var),
        )

    return _write(mgr, "restore_snapshot", resolve)
```

- [ ] **Step 4: Add the schemas** to `src/rodecaster_mcp/schemas.py` (next to `SnapshotDiffOut`):

```python
class RestoreItemOut(BaseModel):
    summary: str = Field(description="What changes: live value -> snapshot value")
    path: list[int]
    node_type: str
    property: str
    tier: int | None = None
    hardware_verified: bool | None = Field(
        None, description="False: the first real write asks the owner for approval"
    )
    reason: str | None = Field(None, description="Why it must be changed by hand")


class RestorePlanOut(BaseModel):
    snapshot: SnapshotInfo
    plan_id: str | None = Field(
        description="Pass to restore_snapshot after the user says yes; null if nothing to write"
    )
    refused: str | None = Field(description="Why this snapshot can't be restored at all")
    dry_run: bool
    resynced: bool
    write_count: int
    writes: list[RestoreItemOut]
    needs_approval: int = Field(description="Writes that will ask the owner's approval")
    follow_count: int
    follows: list[RestoreItemOut] = Field(
        description="Linked mix-send mutes that follow a strip mute by themselves"
    )
    by_hand_count: int
    by_hand: list[RestoreItemOut]
    truncated: bool
    message: str


class RestoreStepOut(BaseModel):
    summary: str
    sent: bool = False
    noop: bool = False
    dry_run: bool = False
    verified: bool | None = None
    message: str


class RestoreOutcomeOut(BaseModel):
    plan_id: str
    dry_run: bool
    auto_snapshot: str | None = Field(description="Id of the snapshot taken before restoring")
    done: list[RestoreStepOut]
    failed: RestoreStepOut | None
    not_attempted: list[str]
    message: str
```

- [ ] **Step 5: Add the tool logic** to `src/rodecaster_mcp/snapshot/handlers.py`. Add imports:

```python
import time

from rodecaster_mcp import handlers
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.schemas import RestoreItemOut, RestoreOutcomeOut, RestorePlanOut, RestoreStepOut
from rodecaster_mcp.snapshot.auto import AutoSnapshotError, AutoSnapshots
from rodecaster_mcp.snapshot.restore import ByHand, RestorePlan, RestoreWrite, make_plan
from rodecaster_mcp.snapshot.compare import PropertyChange
```

Factor the snapshot lookup out of `diff_snapshot` into `_load(store, snapshot_id) -> Snapshot` (same errors: `no_snapshot`, `unknown_snapshot`, `unreadable_snapshot`) and use it in both. Then add:

```python
PLAN_TTL_S = 900.0


class PlanRegistry:
    """Plans issued by plan_restore, by id, for 15 minutes (in memory only)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._plans: dict[str, tuple[RestorePlan, float]] = {}

    def issue(self, plan: RestorePlan) -> None:
        self._plans[plan.plan_id] = (plan, self._clock())

    def get(self, plan_id: str) -> RestorePlan | None:
        entry = self._plans.get(plan_id)
        if entry is None or self._clock() - entry[1] > PLAN_TTL_S:
            self._plans.pop(plan_id, None)
            return None
        return entry[0]


def _item(c: PropertyChange, **extra: object) -> RestoreItemOut:
    return RestoreItemOut(
        summary=c.restore_summary,
        path=list(c.path),
        node_type=c.node_type,
        property=c.name,
        **extra,  # type: ignore[arg-type]
    )


def plan_restore(
    mgr: DeviceManager,
    store: SnapshotStore,
    plans: PlanRegistry,
    snapshot_id: str | None,
    limit: int,
) -> RestorePlanOut:
    snap = _load(store, snapshot_id)
    gate = WriteGate(max_tier=mgr.write_tier)
    plan, resynced = _fresh(mgr, lambda tree: make_plan(snap, tree, gate))
    plan_id = plan.plan_id if plan.refused is None and plan.writes else None
    if plan_id is not None:
        plans.issue(plan)
    needs = sum(1 for w in plan.writes if not w.hardware_verified)
    if plan.refused is not None:
        message = f"Can't restore this snapshot: {plan.refused}. Nothing will be written."
    elif not plan.writes and not plan.by_hand:
        message = "The console already matches the snapshot."
    else:
        message = (
            f"{len(plan.writes)} setting(s) can be restored"
            + (f" ({needs} will ask for the owner's approval)" if needs else "")
            + f"; {len(plan.by_hand)} must be changed by hand. Show the user this plan and "
            "call restore_snapshot with plan_id only after they say yes."
            + (" Dry-run is on: nothing will be sent." if mgr.dry_run else "")
        )
    return RestorePlanOut(
        snapshot=info(snap),
        plan_id=plan_id,
        refused=plan.refused,
        dry_run=mgr.dry_run,
        resynced=resynced,
        write_count=len(plan.writes),
        writes=[
            _item(w.change, tier=w.tier, hardware_verified=w.hardware_verified)
            for w in plan.writes[:limit]
        ],
        needs_approval=needs,
        follow_count=len(plan.follows),
        follows=[_item(c) for c in plan.follows[:limit]],
        by_hand_count=len(plan.by_hand),
        by_hand=[_item(h.change, reason=h.reason) for h in plan.by_hand[:limit]],
        truncated=max(len(plan.writes), len(plan.follows), len(plan.by_hand)) > limit,
        message=message,
    )


def _check_plan(plan: RestorePlan) -> Callable[[StateTree], tuple[list[str], bool]]:
    """Each planned property must still hold its planned-from or its target value."""

    def check(tree: StateTree) -> tuple[list[str], bool]:
        stale: list[str] = []
        started = False
        for w in plan.writes:
            live = tree.get(w.path, w.name)
            now = jv.to_python(live) if live is not None else None
            if now == w.target and type(now) is type(w.target):
                started = True
            elif not (now == w.current and type(now) is type(w.current)):
                stale.append(w.change.restore_summary)
        return stale, started

    return check


def restore_snapshot(
    mgr: DeviceManager, plans: PlanRegistry, auto: AutoSnapshots | None, plan_id: str
) -> RestoreOutcomeOut:
    plan = plans.get(plan_id)
    if plan is None:
        raise ToolError(
            f"refused [unknown_plan]: no plan {plan_id!r} (plans last 15 minutes); "
            "call plan_restore first. Nothing was sent."
        )
    (stale, started), _ = _fresh(mgr, _check_plan(plan))
    if stale:
        raise ToolError(
            "refused [stale_plan]: the console changed since plan_restore ("
            + "; ".join(stale[:5])
            + "). Call plan_restore again. Nothing was sent."
        )
    auto_id = None
    if not mgr.dry_run and not started and auto is not None:
        try:
            snap = mgr.read(lambda tree: auto.before_write(tree, "restore_snapshot", force=True))
        except AutoSnapshotError as exc:
            raise ToolError(
                f"refused [auto_snapshot_failed]: {exc}. Nothing was sent."
            ) from exc
        auto_id = snap.id if snap is not None else None

    done: list[RestoreStepOut] = []
    for i, w in enumerate(plan.writes):
        summary = w.change.restore_summary
        try:
            out = handlers.restore_property(mgr, w.path, w.name, w.target)
        except handlers.ApprovalNeededError:
            raise  # the server asks the owner; a re-run skips what's done (no-ops)
        except ToolError as exc:
            rest = [x.change.restore_summary for x in plan.writes[i + 1 :]]
            return RestoreOutcomeOut(
                plan_id=plan_id,
                dry_run=mgr.dry_run,
                auto_snapshot=auto_id,
                done=done,
                failed=RestoreStepOut(summary=summary, message=str(exc)),
                not_attempted=rest,
                message=f"Stopped at {summary}: {exc}. {len(done)} restored, "
                f"{len(rest)} not attempted.",
            )
        done.append(
            RestoreStepOut(
                summary=summary,
                sent=out.sent,
                noop=out.noop,
                dry_run=out.dry_run,
                verified=out.verified,
                message=out.message,
            )
        )
    verb = "would be restored (dry-run, nothing sent)" if mgr.dry_run else "restored"
    return RestoreOutcomeOut(
        plan_id=plan_id,
        dry_run=mgr.dry_run,
        auto_snapshot=auto_id,
        done=done,
        failed=None,
        not_attempted=[],
        message=f"{len(done)} setting(s) {verb}. Settings listed by hand in the plan still "
        "need changing on the console.",
    )
```

If `WriteOutcome` names its fields differently (`verified`, `message`, `noop`, `sent`, `dry_run`), read `schemas.WriteOutcome` and match it.

- [ ] **Step 6: Register the tools** in `src/rodecaster_mcp/server.py`:
  - `build_server`: create `plans = snap_handlers.PlanRegistry()` and `auto = AutoSnapshots(store)` once; pass `plans` to `_register_snapshot_tools(mcp, mgr, store, plans)`; when not read-only set `mgr.before_write = auto_hook(auto)` and call `_register_mutating_tools(mcp, settings, mgr, plans, auto)`.
  - In `_register_snapshot_tools`, add:

```python
    @mcp.tool(annotations=_READ)
    def plan_restore(
        snapshot_id: Annotated[
            str | None, Field(description="From list_snapshots; default: the newest")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=1000, description="Max items per list")] = 100,
    ) -> RestorePlanOut:
        """Plan putting the console back to a snapshot. Read-only.

        Lists the settings restore_snapshot would write (live -> snapshot value, and
        which will ask the owner's approval), linked mix sends that follow a strip
        mute, and what must be changed by hand (not allowlisted, wrong tier...).
        Refused for a snapshot from other firmware, or if pads or other items were
        added or removed since. Show the user the whole plan before restoring.
        """
        return snap_handlers.plan_restore(mgr, store, plans, snapshot_id, limit)
```

  - In `_register_mutating_tools`, add:

```python
    @mcp.tool(annotations=_RAW_WRITE)
    async def restore_snapshot(
        plan_id: Annotated[str, Field(description="From plan_restore, after the user said yes")],
        ctx: Context,
    ) -> RestoreOutcomeOut | InputRequiredResult:
        """Write a plan_restore plan back to the console, one setting at a time.

        Each write goes through the normal safety path (gate, dry-run, owner
        approval for first-time properties, verify). Takes an automatic snapshot
        first, stops at the first failure, and refuses a plan the console has moved
        away from. Dry-run by default. If a setting needs approval, call again after
        approving to continue; settings already restored are skipped.
        """
        return await _write_with_approval(
            ctx, settings, mgr, pending, lambda: snap_handlers.restore_snapshot(mgr, plans, auto, plan_id)
        )
```

  `_write_with_approval` is typed for `Callable[[], WriteOutcome]`; widen its `fn` parameter (and `_resume_approval` / `_grant_and_run`) to a `TypeVar` bound to `BaseModel`, or to `Callable[[], WriteOutcome | RestoreOutcomeOut]`. In `_grant_and_run`, only append the "Sent with the owner's approval" note when the outcome is a `WriteOutcome`.
  - Add to `INSTRUCTIONS` after the take_snapshot sentence: `To undo changes, call plan_restore, show the user the whole plan (including what must be changed by hand), and call restore_snapshot with its plan_id only after they say yes.`
  - In `tests/test_mcp_server.py`: add `"plan_restore"` to `READ` and `"restore_snapshot"` to `MUTATING`.

- [ ] **Step 7: Run the tests**

Run: `uv run pytest tests/test_snapshot_restore.py tests/test_snapshot_auto.py tests/test_mcp_server.py -q` → all pass. Then `uv run pytest -q`.

- [ ] **Step 8: Docs**
  - `README.md` tool table, after the `diff_snapshot` row:
    - `| plan_restore | read | What restoring a snapshot would do: settings it can write back (and which ask for approval), linked sends that follow a mute, and what to change by hand. Never changes anything |`
    - `| restore_snapshot | write | Write a plan back through the normal safety checks, one setting at a time; automatic snapshot first; stops at the first failure. Dry-run by default |`
  - README env table `RCD_SNAPSHOT_DIR` row: append `Real writes save an automatic snapshot (label "auto: before <tool>") once per burst; the newest 20 are kept`.
  - `CLAUDE.md` layout line: `snapshot/      configuration snapshots (#102): capture, local store, diff, restore planning, auto snapshots`.
  - `src/rodecaster_mcp/snapshot/__init__.py` docstring: replace "Restoring a snapshot (a real write) is a later step and will go through the normal SafeWriter." with "Restoring writes through the normal SafeWriter (``restore.py`` plans it; ``handlers.restore_snapshot`` runs it), and real writes save an automatic snapshot first (``auto.py``)."
  - `STATUS.md` new top entry `## 2026-12-07: snapshot restore and automatic snapshots (#102)` with three bullets: the two tools and the plan buckets; auto snapshots (burst, 20 kept, failure blocks the write); limits (allowlisted properties only, same firmware, no structure change; the recovery exception is a separate rule-change PR).

- [ ] **Step 9: Full checks and commit**

```bash
uv run pytest -q && uv run ruff check && uv run ruff format --check && uv run mypy src
git add -A
git commit -m "plan_restore and restore_snapshot tools (#102)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Desk check (Scott, after merge; not part of the automated tasks)

1. `take_snapshot("restore test")`, mute Channel 1 by hand, `plan_restore` (expect 1 write + 13 follows), `restore_snapshot` with dry-run on (nothing sent).
2. With `RCD_DRY_RUN=0`: same, real (channelOutputMute is already verified); Channel 1 unmutes; an `auto: before restore_snapshot` snapshot exists.
3. Optional, rule 8: Channel 1 HPF 70 → 100 Hz by hand, `RCD_WRITE_TIER=3`, restore; approve the first real `hpfFrequency` write; screen shows 70 Hz.
