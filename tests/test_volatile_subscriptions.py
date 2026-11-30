"""Review L5: volatile updates don't flood resource subscribers.

The console streams some properties on its own, e.g. ``PAD.padProgress`` at
about 20 Hz while a pad plays and ``RECORDER.recordTimeMs`` while recording
(H18). Each one used to publish ``rodecaster://state``. Mock only; no hardware.
"""

from __future__ import annotations

import pytest

from rodecaster_mcp.device import CHANNEL_URI_PREFIX, STATE_URI, DeviceManager
from rodecaster_mcp.model import volatile
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety import verify
from tests.test_mcp_server import Rig, rig_root

PAD = (253, 0)  # SOUNDPADS[253] child 0 on the Duo fw 1.7.7 fixture
RECORDER = (2,)
MIC1 = (26,)
CH1 = CHANNEL_URI_PREFIX + "channel-1"


@pytest.fixture
def rig() -> Rig:
    return Rig()


def _mgr(rig: Rig) -> DeviceManager:
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    mgr.tree()
    assert mgr.poll_changes() == []  # baseline
    return mgr


def _push(rig: Rig, path: tuple[int, ...], name: str, value: jv.Var) -> None:
    rig.transport.queue_message(ch.encode_change(ch.PropertyChanged(path, name, value)))


# --- the tree's two counters --------------------------------------------------------------------


def test_volatile_change_moves_generation_but_not_content() -> None:
    t = StateTree(rig_root())
    gen, content = t.generation, t.content_generation
    t.apply(ch.PropertyChanged(PAD, "padProgress", jv.VDouble.of(0.5)))
    assert t.generation == gen + 1  # approvals are still invalidated
    assert t.content_generation == content


@pytest.mark.parametrize(
    "frame",
    [
        ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(True)),
        ch.PropertyChanged(PAD, "padName", jv.VString("Applause")),
        ch.PropertyRemoved(RECORDER, "recordState"),
        ch.ChildRemoved((), 30),
    ],
)
def test_other_changes_move_both_counters(frame: ch.ChangeFrame) -> None:
    t = StateTree(rig_root())
    gen, content = t.generation, t.content_generation
    t.apply(frame)
    assert t.generation > gen and t.content_generation > content


def test_copy_keeps_content_generation() -> None:
    t = StateTree(rig_root())
    t.apply(ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(True)))
    t.apply(ch.PropertyChanged(PAD, "padProgress", jv.VDouble.of(0.5)))
    c = t.copy()
    assert (c.generation, c.content_generation) == (t.generation, t.content_generation)


def test_verify_and_subscriptions_share_one_volatile_list() -> None:
    assert verify.VOLATILE is volatile.VOLATILE
    assert volatile.is_volatile("PAD", "padProgress")
    assert not volatile.is_volatile("GUI", "metering")  # a setting, not a meter (L-4)


# --- the poller ---------------------------------------------------------------------------------


def test_pad_progress_stream_publishes_nothing(rig: Rig) -> None:
    mgr = _mgr(rig)
    for i in range(40):  # two seconds of a playing pad
        _push(rig, PAD, "padProgress", jv.VDouble.of(i / 40))
        assert mgr.poll_changes() == []
    assert mgr.tree().get(PAD, "padProgress") == jv.VDouble.of(39 / 40)  # every update applied


def test_recorder_timing_stream_publishes_nothing(rig: Rig) -> None:
    mgr = _mgr(rig)
    for ms in (100, 200, 300):
        _push(rig, RECORDER, "recordTimeMs", jv.VInt(ms))
        _push(rig, RECORDER, "recordBytesPerSecond", jv.VInt(288_000))
    assert mgr.poll_changes() == []


def test_real_change_during_a_stream_is_still_published(rig: Rig) -> None:
    mgr = _mgr(rig)
    _push(rig, PAD, "padProgress", jv.VDouble.of(0.1))
    assert mgr.poll_changes() == []
    _push(rig, PAD, "padProgress", jv.VDouble.of(0.2))
    _push(rig, MIC1, "channelOutputMute", jv.VBool(True))
    uris = mgr.poll_changes()
    assert uris[0] == STATE_URI and CH1 in uris
    _push(rig, PAD, "padProgress", jv.VDouble.of(0.3))
    assert mgr.poll_changes() == []  # quiet again afterwards


def test_meter_on_a_strip_does_not_publish_the_channel(rig: Rig) -> None:
    mgr = _mgr(rig)
    _push(rig, MIC1, "meterLevelLeft", jv.VDouble.of(-12.0))
    assert mgr.poll_changes() == []
