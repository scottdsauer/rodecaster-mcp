"""Thread-safe event hub for the panel and the recorder (#117 phase 2).

Producers: the server's poll loop (:meth:`EventHub.update_view`), the tool-call
hook (:meth:`activity_start` / :meth:`activity_end`), snapshot and approval
events. Consumers: the SSE host and the recorder, each through a bounded
:class:`Subscription`. **Publishing never blocks** (the panel's version of
CLAUDE.md rule 3): a subscriber whose queue is full is dropped, and the
others carry on.

Every event has ``v`` (schema version), ``t`` (seconds since the hub started)
and ``type``. Contract: ``docs/panel-events.md``.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from collections.abc import Callable
from typing import Any, Final

from rodecaster_mcp.panel.viewmodel import ConsoleView, diff_views

SCHEMA_VERSION: Final = 1
QUEUE_SIZE: Final = 1000
CAUSE_WINDOW_S: Final = 1.0
"""A change within this long after a tool call ends is attributed to it
(write verification and the late mute cascade land just after the call)."""

CAUSAL_OUTCOMES: Final = frozenset({"sent", "partial"})
"""Outcomes after which a tool call may have changed the console."""

Event = dict[str, Any]


class Subscription:
    def __init__(self, size: int) -> None:
        self.queue: queue.Queue[Event] = queue.Queue(maxsize=size)
        self.dropped = threading.Event()
        """Set when the hub dropped this subscriber for falling behind."""

    def get(self, timeout: float | None = None) -> Event | None:
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            return None


class EventHub:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        queue_size: int = QUEUE_SIZE,
        cause_window_s: float = CAUSE_WINDOW_S,
    ) -> None:
        self._clock = clock
        self._t0 = clock()
        self._queue_size = queue_size
        self._window = cause_window_s
        self._lock = threading.Lock()
        self._subs: list[Subscription] = []
        self._ids = itertools.count(1)
        self._activities: list[tuple[str, float, float | None]] = []
        """Activities that may change the console: (id, start, end or None)."""
        self._view: ConsoleView | None = None
        self._connected = False
        self._hello: Event | None = None
        self.show: str | None = None
        self.server_version: str | None = None

    # --- subscribers ------------------------------------------------------------

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._subs)

    def subscribe(self) -> Subscription:
        """A new subscriber; it first gets the latest ``hello`` and ``state``."""
        sub = Subscription(self._queue_size)
        with self._lock:
            if self._hello is not None:
                sub.queue.put_nowait(self._hello)
                state = self._state_event()
                if state is not None:
                    sub.queue.put_nowait(state)
            self._subs.append(sub)
        return sub

    def _state_event(self) -> Event | None:
        """The current picture, built when needed (not on every change)."""
        if not self._connected:
            if self._hello is None:
                return None
            return self._stamp("state", {"connected": False, "channels": []})
        assert self._view is not None
        return self._stamp(
            "state", {"connected": True, "channels": [c.to_json() for c in self._view.channels]}
        )

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    def publish(self, type_: str, **fields: Any) -> Event:
        with self._lock:
            event = self._stamp(type_, fields)
            self._fan_out(event)
        return event

    def _stamp(self, type_: str, fields: dict[str, Any]) -> Event:
        return {
            "v": SCHEMA_VERSION,
            "t": round(self._clock() - self._t0, 3),
            "type": type_,
            **fields,
        }

    def _fan_out(self, event: Event) -> None:
        for sub in list(self._subs):
            try:
                sub.queue.put_nowait(event)
            except queue.Full:
                sub.dropped.set()
                self._subs.remove(sub)

    # --- activity -----------------------------------------------------------------

    def activity_start(
        self, tool: str, args: dict[str, Any], reason: str | None, *, causal: bool = False
    ) -> str:
        """``causal``: the call can change the console (a real write). Only causal
        activities are ever blamed for a change; reads, dry runs and refusals never are."""
        with self._lock:
            aid = f"a{next(self._ids)}"
            if causal:
                self._activities.append((aid, self._clock(), None))
                del self._activities[:-50]
            fields: dict[str, Any] = {"id": aid, "phase": "start", "tool": tool, "args": args}
            if reason:
                fields["reason"] = reason
            self._fan_out(self._stamp("activity", fields))
        return aid

    def activity_end(self, aid: str, tool: str, outcome: str, detail: str | None = None) -> None:
        with self._lock:
            now = self._clock()
            if outcome in CAUSAL_OUTCOMES:
                self._activities = [(i, s, now if i == aid else e) for i, s, e in self._activities]
            else:  # nothing reached the console: never blame this call for a change
                self._activities = [a for a in self._activities if a[0] != aid]
            fields: dict[str, Any] = {"id": aid, "phase": "end", "tool": tool, "outcome": outcome}
            if detail:
                fields["detail"] = detail
            self._fan_out(self._stamp("activity", fields))

    def _cause(self, now: float) -> str | None:
        for aid, start, end in reversed(self._activities):
            if start <= now and (end is None or now <= end + self._window):
                return aid
        return None

    # --- console view ---------------------------------------------------------------

    def update_view(self, view: ConsoleView | None) -> None:
        """Publish what changed since the last view (``None`` = not connected)."""
        with self._lock:
            if view is None:
                if self._connected:
                    self._connected = False
                    self._fan_out(self._stamp("state", {"connected": False, "channels": []}))
                return
            prev = self._view
            same_shape = (
                prev is not None
                and self._connected
                and (prev.model, prev.firmware) == (view.model, view.firmware)
                and [c.name for c in prev.channels] == [c.name for c in view.channels]
            )
            self._view, self._connected = view, True
            if not same_shape:
                self._hello = self._stamp(
                    "hello",
                    {
                        "model": view.model,
                        "firmware": view.firmware,
                        "simulated": view.simulated,
                        "desk": view.desk,
                        "show": self.show,
                        "server_version": self.server_version,
                    },
                )
                self._fan_out(self._hello)
                state = self._state_event()
                assert state is not None
                self._fan_out(state)
                return
            assert prev is not None
            changes = diff_views(prev, view)
            if not changes:
                return
            cause = self._cause(self._clock())
            for c in changes:
                self._fan_out(
                    self._stamp(
                        "change",
                        {
                            "channel": c.channel,
                            "field": c.field,
                            "from": c.before,
                            "to": c.after,
                            "cause": cause,
                        },
                    )
                )

    @property
    def view(self) -> ConsoleView | None:
        with self._lock:
            return self._view
