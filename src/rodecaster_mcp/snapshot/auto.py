"""Automatic snapshots before real writes (#102).

Before the first real (not dry-run) write of a burst, save a snapshot labelled
``auto: before <tool>``. A burst ends after ``idle_s`` (600 s) with no real
write, so a session of tweaks gets one snapshot. ``force`` (restore) always
saves. Only the newest ``keep`` (20) automatic snapshots are kept; snapshots
the user labelled are never pruned. If saving fails, the caller must refuse
the write: the point is that a "before" always exists.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Final

from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.snapshot.capture import AUTO_PREFIX, Snapshot, capture
from rodecaster_mcp.snapshot.store import SnapshotStore

IDLE_S: Final = 600.0
KEEP: Final = 20

_log = logging.getLogger("rodecaster_mcp.snapshot")
__all__ = ["AUTO_PREFIX", "AutoSnapshotError", "AutoSnapshots"]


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
        simulated: bool = False,
    ) -> None:
        self.store = store
        self.simulated = simulated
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
            snap = capture(
                tree,
                label=f"{AUTO_PREFIX}before {tool}",
                now=self._now(),
                simulated=self.simulated,
            )
            self.store.save(snap)
        except (OSError, ValueError) as exc:
            raise AutoSnapshotError(f"could not save the automatic snapshot: {exc}") from exc
        self._last = t
        try:
            self.store.prune_auto(self.keep)
        except OSError as exc:  # best effort: the new snapshot is already saved
            _log.warning("could not prune old automatic snapshots: %s", exc)
        return snap
