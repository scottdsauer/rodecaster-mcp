"""The simulated console (#117): a fake RØDECaster that answers like the firmware.

Moved from ``transport/mock.py`` so it ships in the package and the server can
run against it (``RCD_SIMULATOR``). Session-open triggers a full sync of the
simulated tree; property writes change the tree **without echoing** (the real
device does not echo writes to the writing handle). Like the real device, a
write to a missing property creates it.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, MutableSequence
from typing import Protocol

from rodecaster_mcp.model.diff import DiffKind, diff_trees
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.constants import REPORT_PROPERTY_OUT, SESSION_OPEN_BODY
from rodecaster_mcp.protocol.errors import DecodeError
from rodecaster_mcp.protocol.valuetree import Node


class Outlet(Protocol):
    @property
    def is_open(self) -> bool: ...

    def queue_report(self, report: bytes) -> None: ...


SideEffect = Callable[[ch.PropertyChanged, Node], None]


class SimulatedDevice:
    """A fake console that holds a tree and answers like the firmware is reported to."""

    def __init__(
        self, root: Node, *, side_effect: SideEffect | None = None, keep: int | None = None
    ) -> None:
        self.root = root
        self.side_effect = side_effect
        self.ignore_writes = False
        self.late_side_effects = False
        """Like a Duo on fw 1.7.7 (#107): a write's side effects (a strip mute's
        mixMute cascade) are not in the next full sync; they arrive as
        notifications just after it."""
        self._pending: list[ch.PropertyChanged] = []
        self.received: MutableSequence[ch.ChangeFrame] = [] if keep is None else deque(maxlen=keep)
        """Frames the device received. ``keep`` bounds it for a long-running simulator
        server; tests leave it unbounded."""
        self.session_opens = 0
        self._reassembler = hf.Reassembler(accept_ids=frozenset({REPORT_PROPERTY_OUT}))
        self.lock = threading.RLock()
        """Guards the tree: a desk action (panel thread) and a host write can overlap."""
        self._outlets: list[Outlet] = []

    def attach(self, outlet: Outlet) -> None:
        """A transport that receives this device's notifications while it is open."""
        with self.lock:
            self._outlets = [*[o for o in self._outlets if o.is_open][-3:], outlet]

    def human(self, changes: list[tuple[tuple[int, ...], str, jv.Var]]) -> None:
        """A person at the console (#117 desk): apply each change and notify the host,
        in order, exactly like the firmware reports a press. Never through a write path."""
        with self.lock:
            nodes = [self._node(path) for path, _name, _value in changes]
            missing = [c[0] for c, n in zip(changes, nodes, strict=True) if n is None]
            if missing:  # all or nothing: never a stuck button or half a cascade
                raise ValueError(f"no node at {missing[0]}")
            for (path, name, value), node in zip(changes, nodes, strict=True):
                assert node is not None
                node.properties[name] = value
                body = ch.encode_change(ch.PropertyChanged(path, name, value))
                for outlet in self._outlets:
                    if outlet.is_open:
                        for report in hf.fragment_as_device(body):
                            outlet.queue_report(report)

    @classmethod
    def from_full_sync_body(cls, body: bytes) -> SimulatedDevice:
        frame = ch.decode_change(body)
        if not isinstance(frame, ch.FullSync):
            raise DecodeError("not a full sync")
        return cls(frame.root)

    def handle_report(self, report: bytes) -> list[bytes]:
        with self.lock:
            return self._handle_report(report)

    def _handle_report(self, report: bytes) -> list[bytes]:
        replies: list[bytes] = []
        for item in self._reassembler.push(report):
            if isinstance(item, hf.Message):
                replies += self.handle_message(item.body)
        return replies

    def handle_message(self, body: bytes) -> list[bytes]:
        if body == SESSION_OPEN_BODY:
            self.session_opens += 1
            replies = hf.fragment_as_device(ch.encode_change(ch.FullSync(self.root)))
            return replies + self._late_notifications()
        try:
            frame = ch.decode_change(body)
        except DecodeError:
            return []
        self.received.append(frame)
        if isinstance(frame, ch.PropertyChanged) and not self.ignore_writes:
            node = self._node(frame.path)
            if node is not None:
                node.properties[frame.name] = frame.value
                if self.side_effect is not None:
                    if self.late_side_effects:
                        self._pending.append(frame)
                    else:
                        self.side_effect(frame, self.root)
        return []

    def _late_notifications(self) -> list[bytes]:
        """Apply deferred side effects; one notification per changed property."""
        out: list[bytes] = []
        pending, self._pending = self._pending, []
        for frame in pending:
            assert self.side_effect is not None
            before = self.root.copy()
            self.side_effect(frame, self.root)
            for d in diff_trees(before, self.root):
                node = self._node(d.path)
                if d.kind is DiffKind.PROPERTY_CHANGED and d.name and node is not None:
                    note = ch.PropertyChanged(d.path, d.name, node.properties[d.name])
                    out += hf.fragment_as_device(ch.encode_change(note))
        return out

    def _node(self, path: tuple[int, ...]) -> Node | None:
        node = self.root
        for idx in path:
            if not 0 <= idx < len(node.children):
                return None
            node = node.children[idx]
        return node
