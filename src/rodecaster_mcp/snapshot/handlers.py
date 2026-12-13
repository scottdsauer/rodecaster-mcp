"""MCP tool logic for configuration snapshots (#102).

All three tools only read the console. ``take_snapshot`` writes a local file.
A stale tree is resynced first (session-open only; changes no console state).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime

from mcp.server.mcpserver.exceptions import ToolError

from rodecaster_mcp import handlers
from rodecaster_mcp.device import DeviceManager, DeviceUnavailableError
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.gate import WriteGate
from rodecaster_mcp.schemas import (
    NodeChangeOut,
    PropertyChangeOut,
    RestoreItemOut,
    RestoreOutcomeOut,
    RestorePlanOut,
    RestoreStepOut,
    SnapshotDiffOut,
    SnapshotInfo,
    SnapshotList,
    WriteOutcome,
)
from rodecaster_mcp.snapshot.auto import AutoSnapshotError, AutoSnapshots
from rodecaster_mcp.snapshot.capture import Snapshot, capture, check_label
from rodecaster_mcp.snapshot.compare import PropertyChange, compare, same_value
from rodecaster_mcp.snapshot.restore import RestorePlan, make_plan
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
        simulated=s.simulated,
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
        check_label(label, user=True)  # before any device I/O
    except ValueError as exc:
        raise ToolError(f"refused [bad_label]: {exc}") from exc
    snap, _ = _fresh(
        mgr, lambda tree: capture(tree, label=label, now=clock(), simulated=mgr.simulated)
    )
    path = store.save(snap)
    return info(store.load(path.stem))


def list_snapshots(store: SnapshotStore) -> SnapshotList:
    return SnapshotList(directory=str(store.directory), snapshots=[info(s) for s in store.list()])


def _load(store: SnapshotStore, snapshot_id: str | None) -> Snapshot:
    if snapshot_id is None:
        # Default to the user's own newest snapshot: an automatic one is taken
        # before every write burst, so the newest overall is usually that.
        snap = store.latest_user() or store.latest()
        if snap is None:
            raise ToolError("refused [no_snapshot]: no snapshots yet; call take_snapshot first")
        return snap
    try:
        return store.load(snapshot_id)
    except SnapshotNotFoundError as exc:
        raise ToolError(f"refused [unknown_snapshot]: {exc}") from exc
    except SnapshotUnreadableError as exc:
        raise ToolError(f"refused [unreadable_snapshot]: {exc}") from exc


def diff_snapshot(
    mgr: DeviceManager, store: SnapshotStore, snapshot_id: str | None, limit: int
) -> SnapshotDiffOut:
    snap = _load(store, snapshot_id)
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
        float_jitter_count=len(diff.jitter),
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


PLAN_TTL_S = 900.0


class PlanRegistry:
    """Plans issued by plan_restore, by id, for 15 minutes (in memory only).

    Also remembers each plan's forced pre-restore snapshot, so a re-run (after
    an approval) doesn't take another and still reports its id (#110).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._plans: dict[str, tuple[RestorePlan, float]] = {}
        self._snapshotted: dict[str, str | None] = {}

    def issue(self, plan: RestorePlan) -> None:
        # Plan ids hash only snapshot id + write targets, so a fresh plan_restore can
        # re-issue an id already used: it must take its own forced snapshot again.
        self._snapshotted.pop(plan.plan_id, None)
        self._plans[plan.plan_id] = (plan, self._clock())

    def get(self, plan_id: str) -> RestorePlan | None:
        entry = self._plans.get(plan_id)
        if entry is None or self._clock() - entry[1] > PLAN_TTL_S:
            self._plans.pop(plan_id, None)
            self._snapshotted.pop(plan_id, None)
            return None
        return entry[0]

    def snapshotted(self, plan_id: str) -> bool:
        return plan_id in self._snapshotted

    def snapshot_id(self, plan_id: str) -> str | None:
        """The id of the plan's forced pre-restore snapshot, if it took one."""
        return self._snapshotted.get(plan_id)

    def mark_snapshotted(self, plan_id: str, snapshot_id: str | None) -> None:
        self._snapshotted[plan_id] = snapshot_id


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
    *,
    read_only: bool = False,
    recovery: bool = False,
) -> RestorePlanOut:
    snap = _load(store, snapshot_id)
    gate = WriteGate(max_tier=mgr.write_tier)
    plan, resynced = _fresh(
        mgr,
        lambda tree: make_plan(snap, tree, gate, recovery=recovery, live_simulated=mgr.simulated),
    )
    plan_id = plan.plan_id if plan.refused is None and plan.writes else None
    if plan_id is not None:
        plans.issue(plan)
    needs = sum(1 for w in plan.writes if not w.hardware_verified)
    recovered = sum(1 for w in plan.writes if w.recovery is not None)
    if plan.refused is not None:
        message = f"Can't restore this snapshot: {plan.refused}. Nothing will be written."
    elif not plan.writes and not plan.by_hand:
        message = "The console already matches the snapshot." + (
            " Only screen state (the selected channel or meter) differs." if plan.screen else ""
        )
    elif read_only:
        message = (
            f"{len(plan.writes)} setting(s) differ that restore could write and "
            f"{len(plan.by_hand)} must be changed by hand, but restore_snapshot isn't "
            "available: the server is read-only (RCD_READ_ONLY). Show the user this plan so "
            "they can change the settings on the console."
        )
    else:
        message = (
            f"{len(plan.writes)} setting(s) can be restored"
            + (f" ({needs} will ask for the owner's approval)" if needs else "")
            + (
                f"; {recovered} of them only under the recovery exception (the owner types "
                "a confirmation code for each)"
                if recovered
                else ""
            )
            + f"; {len(plan.by_hand)} must be changed by hand. Show the user this plan and "
            "call restore_snapshot with plan_id only after they say yes."
            + (" Dry-run is on: nothing will be sent." if mgr.dry_run else "")
        )
    return RestorePlanOut(
        snapshot=info(snap),
        plan_id=plan_id,
        refused=plan.refused,
        simulated=mgr.simulated,
        dry_run=mgr.dry_run,
        resynced=resynced,
        write_count=len(plan.writes),
        writes=[
            _item(
                w.change,
                tier=w.tier,
                hardware_verified=w.hardware_verified,
                recovery=w.recovery is not None,
                allowlisted=w.allowlisted,
            )
            for w in plan.writes  # never cut: a plan_id covers every write
        ],
        needs_approval=needs,
        follow_count=len(plan.follows),
        follows=[_item(c) for c in plan.follows[:limit]],
        by_hand_count=len(plan.by_hand),
        by_hand=[_item(h.change, reason=h.reason) for h in plan.by_hand[:limit]],
        screen_count=len(plan.screen),
        screen=[_item(c) for c in plan.screen[:limit]],
        truncated=max(len(plan.follows), len(plan.by_hand), len(plan.screen)) > limit,
        message=message,
    )


def _check_plan(plan: RestorePlan) -> Callable[[StateTree], list[str]]:
    """Why the plan no longer fits the console (empty: it still does).

    The device and the tree's structure must match the snapshot as at planning
    time, each planned node must keep its type, and each planned property must
    still hold its planned-from or its target value.
    """

    def check(tree: StateTree) -> list[str]:
        diff = compare(plan.snapshot, tree)
        if not diff.same_device:
            return [f"the console is now {diff.live_model} {diff.live_firmware}"]
        if diff.structure_changed:
            return ["pads, recordings or other items were added or removed"]
        stale: list[str] = []
        for w in plan.writes:
            node = tree.node_at(w.path)
            if node is None or node.type != w.change.node_type:
                stale.append(f"{w.change.restore_summary} (the item there changed)")
                continue
            live = node.properties.get(w.name)
            now = jv.to_python(live) if live is not None else None
            if not any(same_value(now, v) for v in (w.target, w.current)):
                stale.append(w.change.restore_summary)
        return stale

    return check


def _step(summary: str, out: WriteOutcome) -> RestoreStepOut:
    return RestoreStepOut(
        summary=summary,
        sent=out.sent,
        noop=out.noop,
        dry_run=out.dry_run,
        verified=out.verified,
        # A real write of an unverified property is sent only with the owner's approval.
        owner_approved=out.sent and not out.dry_run and not out.hardware_verified,
        message=out.message,
    )


def restore_snapshot(
    mgr: DeviceManager, plans: PlanRegistry, auto: AutoSnapshots | None, plan_id: str
) -> RestoreOutcomeOut:
    plan = plans.get(plan_id)
    if plan is None:
        raise ToolError(
            f"refused [unknown_plan]: no plan {plan_id!r} (plans last 15 minutes); "
            "call plan_restore first. Nothing was sent."
        )
    stale, _ = _fresh(mgr, _check_plan(plan))
    if stale:
        raise ToolError(
            "refused [stale_plan]: the console changed since plan_restore ("
            + "; ".join(stale[:5])
            + "). Call plan_restore again. Nothing was sent."
        )
    if not mgr.dry_run and auto is not None and not plans.snapshotted(plan_id):
        try:
            snap = mgr.read(lambda tree: auto.before_write(tree, "restore_snapshot", force=True))
        except AutoSnapshotError as exc:
            raise ToolError(f"refused [auto_snapshot_failed]: {exc}. Nothing was sent.") from exc
        plans.mark_snapshotted(plan_id, snap.id if snap is not None else None)
    # A re-run after an approval reports the same snapshot (#110).
    auto_id = plans.snapshot_id(plan_id)

    def stopped(i: int) -> list[str]:
        return [x.change.restore_summary for x in plan.writes[i + 1 :]]

    done: list[RestoreStepOut] = []
    for i, w in enumerate(plan.writes):
        summary = w.change.restore_summary
        try:
            out = handlers.restore_property(mgr, w.path, w.name, w.target, w.recovery)
        except handlers.ApprovalNeededError as exc:
            if not any(s.sent for s in done):
                raise  # nothing sent yet: the server asks the owner, then re-runs
            rest = stopped(i)
            sent = sum(1 for s in done if s.sent)
            return RestoreOutcomeOut(
                plan_id=plan_id,
                dry_run=mgr.dry_run,
                auto_snapshot=auto_id,
                done=done,
                failed=None,
                awaiting_approval=RestoreStepOut(summary=summary, message=str(exc)),
                not_attempted=rest,
                message=f"{sent} restored; {summary} needs the owner's approval: call "
                "restore_snapshot again with the same plan_id (restored items are skipped). "
                f"{len(rest)} not attempted yet.",
            )
        except handlers.SentNotVerifiedError as exc:
            rest = stopped(i)
            return RestoreOutcomeOut(
                plan_id=plan_id,
                dry_run=mgr.dry_run,
                auto_snapshot=auto_id,
                done=done,
                failed=RestoreStepOut(summary=summary, sent=True, verified=False, message=str(exc)),
                not_attempted=rest,
                message=f"Stopped at {summary}: it was SENT but not verified: {exc}. "
                f"{sum(1 for s in done if s.sent)} restored before it, {len(rest)} not attempted.",
            )
        except ToolError as exc:
            rest = stopped(i)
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
        done.append(_step(summary, out))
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
