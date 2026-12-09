"""The panel's event hub (#117 phase 2)."""

from __future__ import annotations

import threading
from dataclasses import replace

from rodecaster_mcp.panel.hub import EventHub
from rodecaster_mcp.panel.viewmodel import ChannelView, ConsoleView


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _view(muted: bool = False) -> ConsoleView:
    ch = ChannelView("Channel 1", 1, False, muted, "Mic 1", {"hpf": True}, 80.0)
    return ConsoleView("RØDECaster Duo", "1.7.7", True, (ch,))


def _drain(sub: object) -> list[dict]:
    out = []
    while (e := sub.get(timeout=0)) is not None:  # type: ignore[attr-defined]
        out.append(e)
    return out


def test_publish_stamps_and_orders() -> None:
    clock = Clock()
    hub = EventHub(clock=clock)
    sub = hub.subscribe()
    clock.now += 1.5
    hub.publish("snapshot", action="taken", id="x")
    [e] = _drain(sub)
    assert e == {"v": 1, "t": 1.5, "type": "snapshot", "action": "taken", "id": "x"}


def test_full_subscriber_is_dropped_others_continue() -> None:
    hub = EventHub(queue_size=2)
    slow, fast = hub.subscribe(), hub.subscribe()
    for i in range(3):
        hub.publish("snapshot", n=i)
        _drain(fast)
    assert slow.dropped.is_set() and not fast.dropped.is_set()
    hub.publish("snapshot", n=9)
    assert [e["n"] for e in _drain(fast)] == [9]


def test_view_state_then_changes_with_cause() -> None:
    clock = Clock()
    hub = EventHub(clock=clock)
    sub = hub.subscribe()
    hub.update_view(_view())
    assert [e["type"] for e in _drain(sub)] == ["hello", "state"]
    aid = hub.activity_start("mute_channel", {"channel": "Channel 1"}, "cut the mic", causal=True)
    clock.now += 0.2
    hub.activity_end(aid, "mute_channel", "sent")
    clock.now += 0.5  # inside the window
    hub.update_view(_view(muted=True))
    events = _drain(sub)
    assert events[0]["reason"] == "cut the mic" and events[1]["outcome"] == "sent"
    change = events[2]
    assert change["type"] == "change" and change["field"] == "muted"
    assert (change["from"], change["to"], change["cause"]) == (False, True, aid)
    clock.now += 5  # outside the window: a human at the console
    hub.update_view(_view(muted=False))
    assert _drain(sub)[0]["cause"] is None


def test_late_subscriber_gets_current_state() -> None:
    hub = EventHub()
    hub.update_view(_view())
    hub.update_view(_view(muted=True))
    events = _drain(hub.subscribe())
    assert [e["type"] for e in events] == ["hello", "state"]
    assert events[1]["channels"][0]["muted"] is True


def test_disconnect_publishes_once() -> None:
    hub = EventHub()
    sub = hub.subscribe()
    hub.update_view(_view())
    _drain(sub)
    hub.update_view(None)
    hub.update_view(None)
    events = _drain(sub)
    assert len(events) == 1 and events[0]["connected"] is False
    hub.update_view(_view())
    assert [e["type"] for e in _drain(sub)] == ["hello", "state"]


def test_structure_change_sends_fresh_state() -> None:
    hub = EventHub()
    sub = hub.subscribe()
    hub.update_view(_view())
    _drain(sub)
    v = _view()
    hub.update_view(replace(v, channels=(*v.channels, replace(v.channels[0], name="Channel 2"))))
    assert [e["type"] for e in _drain(sub)] == ["hello", "state"]


def test_threads() -> None:
    hub = EventHub(queue_size=10_000)
    sub = hub.subscribe()
    threads = [
        threading.Thread(target=lambda: [hub.publish("snapshot") for _ in range(500)])
        for _ in range(4)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    events = _drain(sub)
    assert len(events) == 2000
    assert [e["t"] for e in events] == sorted(e["t"] for e in events)


def test_only_real_writes_are_blamed() -> None:
    clock = Clock()
    hub = EventHub(clock=clock)
    sub = hub.subscribe()
    hub.update_view(_view())
    _drain(sub)
    hub.activity_start("get_status", {}, None)  # a read, still running
    clock.now += 0.1
    hub.update_view(_view(muted=True))
    assert next(e for e in _drain(sub) if e["type"] == "change")["cause"] is None
    aid = hub.activity_start("mute_channel", {}, None, causal=True)
    hub.activity_end(aid, "mute_channel", "refused")
    clock.now += 0.2
    hub.update_view(_view(muted=False))
    assert next(e for e in _drain(sub) if e["type"] == "change")["cause"] is None
