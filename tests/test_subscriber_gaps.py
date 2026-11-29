"""Issue #52: changes made while released or after a reconnect reach subscribers.

The subscription baseline used to be reset on every (re)connect, so whatever
changed while the console was released (or while the session was dead) was
never published. Mock only; no hardware.
"""

from __future__ import annotations

import pytest

from rodecaster_mcp.device import (
    CHANNEL_URI_PREFIX,
    PROTOCOL_URI,
    STATE_URI,
    DeviceManager,
)
from rodecaster_mcp.protocol import juce_var as jv
from tests.test_mcp_server import Rig
from tests.test_reconnect import _kill_reader

CH1 = CHANNEL_URI_PREFIX + "channel-1"


@pytest.fixture
def rig() -> Rig:
    return Rig()


def _mgr(rig: Rig) -> DeviceManager:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    assert mgr.poll_changes() == []  # baseline
    return mgr


def _mute_ch1_on_the_console(rig: Rig) -> None:
    """Someone mutes Mic 1 on the console (or in the RØDE app) while we're away."""
    rig.root.children[26].properties["channelOutputMute"] = jv.VBool(True)


def test_change_made_while_released_is_published_after_reconnect(rig: Rig) -> None:
    mgr = _mgr(rig)
    assert mgr.release()
    _mute_ch1_on_the_console(rig)
    mgr.tree()  # the next call reconnects
    uris = mgr.poll_changes()
    assert STATE_URI in uris and CH1 in uris
    assert mgr.poll_changes() == []  # published once


def test_change_made_while_the_session_was_dead_is_published(rig: Rig) -> None:
    mgr = _mgr(rig)
    _kill_reader(rig)
    _mute_ch1_on_the_console(rig)
    mgr.tree()  # #34 auto-reconnect
    assert mgr.reconnects == 1
    uris = mgr.poll_changes()
    assert STATE_URI in uris and CH1 in uris


def test_reconnect_with_nothing_changed_publishes_nothing(rig: Rig) -> None:
    mgr = _mgr(rig)
    mgr.release()
    mgr.poll_changes()  # the release notice
    mgr.tree()
    assert mgr.poll_changes() == []


def test_release_publishes_state(rig: Rig) -> None:
    mgr = _mgr(rig)
    mgr.release()
    assert mgr.poll_changes() == [STATE_URI]
    assert mgr.poll_changes() == []


def test_stale_flip_publishes_protocol(rig: Rig) -> None:
    """_protocol includes ``stale``, so a stale flip changes that resource too."""
    mgr = _mgr(rig)
    session = mgr._session
    assert session is not None and session.tree is not None
    session.tree.mark_stale("test")
    uris = mgr.poll_changes()
    assert STATE_URI in uris and PROTOCOL_URI in uris


def test_reconnect_after_deltas_with_nothing_changed_publishes_nothing(rig: Rig) -> None:
    """The fresh tree starts at a new generation; that alone is not a change."""
    from rodecaster_mcp.protocol import change as ch

    mgr = _mgr(rig)
    rig.transport.queue_message(
        ch.encode_change(ch.PropertyChanged((26,), "hpfOn", jv.VBool(True)))
    )
    rig.root.children[26].properties["hpfOn"] = jv.VBool(True)  # the console agrees
    assert CH1 in mgr.poll_changes()
    mgr.release()
    mgr.poll_changes()
    mgr.tree()
    assert mgr.poll_changes() == []


def test_mix_cell_change_while_released_publishes_state(rig: Rig) -> None:
    """Not every change is on a channel strip; the state resource still updates."""
    mgr = _mgr(rig)
    mgr.release()
    mgr.poll_changes()
    rig.root.children[60].properties["mixMute"] = jv.VBool(True)
    mgr.tree()
    assert mgr.poll_changes() == [STATE_URI]
