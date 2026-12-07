"""MCP tool logic for configuration snapshots (#102).

All three tools only read the console. ``take_snapshot`` writes a local file.
A stale tree is resynced first (session-open only; changes no console state).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from mcp.server.mcpserver.exceptions import ToolError

from rodecaster_mcp.device import DeviceManager, DeviceUnavailableError
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.schemas import (
    NodeChangeOut,
    PropertyChangeOut,
    SnapshotDiffOut,
    SnapshotInfo,
    SnapshotList,
)
from rodecaster_mcp.snapshot.capture import Snapshot, capture, check_label
from rodecaster_mcp.snapshot.compare import compare
from rodecaster_mcp.snapshot.store import (
    SnapshotNotFoundError,
    SnapshotStore,
    SnapshotUnreadableError,
)

Clock = Callable[[], datetime]


def _now() -> datetime:
    return datetime.now().astimezone()


def info(s: Snapshot) -> SnapshotInfo:
    return SnapshotInfo(
        id=s.id,
        label=s.label,
        taken_at=s.taken_at.isoformat(),
        model=s.model,
        firmware=s.firmware,
        nodes=len(s.nodes),
        properties=s.property_count,
    )


def _fresh[T](mgr: DeviceManager, fn: Callable[[StateTree], T]) -> tuple[T, bool]:
    try:
        resynced = False
        if mgr.read(lambda tree: tree.stale):
            mgr.resync()
            resynced = True
        return mgr.read(fn), resynced
    except DeviceUnavailableError as exc:
        raise ToolError(str(exc)) from exc


def take_snapshot(
    mgr: DeviceManager, store: SnapshotStore, label: str | None, *, clock: Clock = _now
) -> SnapshotInfo:
    try:
        check_label(label)  # before any device I/O
    except ValueError as exc:
        raise ToolError(f"refused [bad_label]: {exc}") from exc
    snap, _ = _fresh(mgr, lambda tree: capture(tree, label=label, now=clock()))
    path = store.save(snap)
    return info(store.load(path.stem))


def list_snapshots(store: SnapshotStore) -> SnapshotList:
    return SnapshotList(directory=str(store.directory), snapshots=[info(s) for s in store.list()])


def diff_snapshot(
    mgr: DeviceManager, store: SnapshotStore, snapshot_id: str | None, limit: int
) -> SnapshotDiffOut:
    if snapshot_id is None:
        snap = store.latest()
        if snap is None:
            raise ToolError("refused [no_snapshot]: no snapshots yet; call take_snapshot first")
    else:
        try:
            snap = store.load(snapshot_id)
        except SnapshotNotFoundError as exc:
            raise ToolError(f"refused [unknown_snapshot]: {exc}") from exc
        except SnapshotUnreadableError as exc:
            raise ToolError(f"refused [unreadable_snapshot]: {exc}") from exc
    diff, resynced = _fresh(mgr, lambda tree: compare(snap, tree))
    return SnapshotDiffOut(
        snapshot=info(snap),
        live_model=diff.live_model,
        live_firmware=diff.live_firmware,
        same_device=diff.same_device,
        resynced=resynced,
        change_count=len(diff.changes),
        changes=[
            PropertyChangeOut(
                where=c.where,
                path=list(c.path),
                node_type=c.node_type,
                name=c.name,
                kind=c.kind,
                before=c.before,
                after=c.after,
                summary=c.summary,
            )
            for c in diff.changes[:limit]
        ],
        truncated=len(diff.changes) > limit
        or len(diff.added_nodes) > limit
        or len(diff.removed_nodes) > limit,
        structure_changed=diff.structure_changed,
        added_node_count=len(diff.added_nodes),
        removed_node_count=len(diff.removed_nodes),
        added_nodes=[
            NodeChangeOut(path=list(n.path), node_type=n.node_type)
            for n in diff.added_nodes[:limit]
        ],
        removed_nodes=[
            NodeChangeOut(path=list(n.path), node_type=n.node_type)
            for n in diff.removed_nodes[:limit]
        ],
    )
