"""Strip mute side effects (H3): channelOutputMute cascades to its source's 13 MIX cells.

Replays the notifications captured from a physical Mic 1 mute press on Scott's
Duo (fw 1.7.7, ``fixtures/duo-fw1.7.7/mic1-mute-press.toml``) through the
SimulatedDevice, so write verification sees exactly what the firmware does.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from rodecaster_mcp.model.diff import DiffKind
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety import ALLOWLIST, SafeWriter, VerifyPolicy, WriteVerificationError
from rodecaster_mcp.safety import allowlist as allowlist_module
from rodecaster_mcp.safety.allowlist import find_entry
from rodecaster_mcp.session import DeviceSession
from rodecaster_mcp.transport import MockTransport, SimulatedDevice
from tests import fixture_data as fx

MIC1 = (26,)
CELLS = [(i,) for i in range(55, 68)]


def mute_entry() -> Any:
    entry = find_entry("CHANNEL", "channelOutputMute")
    assert entry is not None
    return entry


def link_first_mix_run(tree: StateTree) -> StateTree:
    """Set mixLink true on the first MIX run, as on Scott's Duo. The sanitized
    1.7.7 fixture zeroes every bool, so it says unlinked (rule 4, #33)."""
    start, count = tree.runs("MIX")[0]
    for i in range(start, start + count):
        tree.root.children[i].properties["mixLink"] = jv.VBool(True)
    return tree


def tree177() -> StateTree:
    return link_first_mix_run(StateTree.from_full_sync_body(fx.duo177_body()))


# --- the policy -------------------------------------------------------------------------


def test_mute_entry_declares_the_cascade_on_177() -> None:
    expected = mute_entry().verification.expected(tree177(), MIC1, jv.VBool(True))
    assert expected == tuple((cell, "mixMute", jv.VBool(True)) for cell in CELLS)


def test_cascade_follows_the_layout_on_174() -> None:
    tree = link_first_mix_run(StateTree.from_full_sync_body(fx.full_sync_body()))
    tree.root.children[28].properties["channelInputSource"] = jv.VInt(0)
    expected = mute_entry().verification.expected(tree, (28,), jv.VBool(False))
    assert [p for p, _n, _v in expected] == [(i,) for i in range(62, 75)]
    assert {v for _p, _n, v in expected} == {jv.VBool(False)}


def test_cascade_uses_the_strips_source_row() -> None:
    tree = tree177()
    tree.root.children[27].properties["channelInputSource"] = jv.VInt(3)
    expected = mute_entry().verification.expected(tree, (27,), jv.VBool(True))
    assert [p for p, _n, _v in expected] == [(55 + 13 * 3 + b,) for b in range(13)]


@pytest.mark.parametrize("source", [-1, 12, 40])
def test_no_cascade_declared_outside_the_first_mix_run(source: int) -> None:
    # Sources whose row is not in the first MIX run (or no source) declare nothing,
    # so any cascade there fails verification: safe until H8 maps the later runs.
    tree = tree177()
    tree.root.children[26].properties["channelInputSource"] = jv.VInt(source)
    assert mute_entry().verification.expected(tree, MIC1, jv.VBool(True)) == ()


def test_hpf_declares_no_side_effects() -> None:
    entry = find_entry("CHANNEL", "hpfOn")
    assert entry is not None and entry.verification == VerifyPolicy()
    assert entry.verification.expected(tree177(), MIC1, jv.VBool(True)) == ()


def test_mute_press_button_is_not_treated_as_volatile() -> None:
    # Our write never presses SOLOMUTEBUTTON, and a press sets mutePressed back to
    # false before the cascade settles, so it is not ignored: a button still held
    # during verification means a human is touching the desk, and must fail.
    from rodecaster_mcp.safety.verify import VOLATILE

    assert not [p for p in VOLATILE if p[0] in ("SOLOMUTEBUTTON", "*") and p[1] == "mutePressed"]
    assert ("SOLOMUTEBUTTON", "mutePressed") not in mute_entry().verification.side_effects


# --- replaying the captured press through a real (simulated) write ----------------------


def _events(press: str) -> list[dict[str, Any]]:
    return [e for e in fx.duo177_mute_events() if e["press"] == press]


def _replayer(events: list[dict[str, Any]]) -> Any:
    def side_effect(frame: ch.PropertyChanged, root: Node) -> None:
        if frame.name != "channelOutputMute":
            return
        for e in events:
            node = root
            for i in e["path"]:
                node = node.children[i]
            assert node.type == e["node"]
            node.properties[e["name"]] = jv.VBool(e["value"])

    return side_effect


def _writer(
    events: list[dict[str, Any]],
    *,
    muted: bool = False,
    preset: dict[tuple[int, ...], tuple[str, bool]] | None = None,
    late: bool = False,
) -> tuple[SafeWriter, Any]:
    dev = SimulatedDevice.from_full_sync_body(fx.duo177_body())
    link_first_mix_run(StateTree(dev.root))  # Mic 1's 13 cells are linked on hardware
    if muted:
        for path in [MIC1, *CELLS]:
            name = "channelOutputMute" if path == MIC1 else "mixMute"
            dev.root.children[path[0]].properties[name] = jv.VBool(True)
    for (index,), (name, value) in (preset or {}).items():
        dev.root.children[index].properties[name] = jv.VBool(value)
    dev.side_effect = _replayer(events)
    dev.late_side_effects = late
    session = DeviceSession(MockTransport(dev), sync_timeout_s=1.0, dry_run=False)
    session.open()
    return SafeWriter(session, dry_run=False, approval=lambda _a, _i: True), dev


@pytest.mark.parametrize(
    ("press", "value", "muted"), [("mute", True, False), ("unmute", False, True)]
)
def test_replayed_press_verifies_with_the_policy(press: str, value: bool, muted: bool) -> None:
    w, dev = _writer(_events(press), muted=muted)
    result = w.write(MIC1, "channelOutputMute", jv.VBool(value))
    v = result.verification
    assert v is not None and v.ok and v.target_changed and v.value_matches
    assert v.unexpected == []
    assert [(d.path, d.name, d.after) for d in v.expected] == [
        (cell, "mixMute", jv.VBool(value)) for cell in CELLS
    ]
    assert dev.received == [ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(value))]


def test_replayed_press_fails_without_the_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    # TEST-ONLY: the same entry with no declared side effects.
    bare = replace(mute_entry(), verification=VerifyPolicy())
    monkeypatch.setattr(
        allowlist_module,
        "ALLOWLIST",
        tuple(bare if e is mute_entry() else e for e in ALLOWLIST),
    )
    from rodecaster_mcp.safety.gate import WriteGate

    w, _ = _writer(_events("mute"))
    w.gate = WriteGate()
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    r = info.value.result
    assert r.target_changed and not r.ok
    assert [(d.path, d.name) for d in r.unexpected] == [(cell, "mixMute") for cell in CELLS]


def test_a_change_outside_the_row_fails() -> None:
    events = [*_events("mute"), {"path": [68], "node": "MIX", "name": "mixMute", "value": True}]
    w, _ = _writer(events)
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert [(d.path, d.name) for d in info.value.result.unexpected] == [((68,), "mixMute")]


def test_a_row_cell_changing_to_the_other_value_fails() -> None:
    # MIX[61] starts muted; the "cascade" unmutes it while we mute the strip.
    events = [*_events("mute"), {"path": [61], "node": "MIX", "name": "mixMute", "value": False}]
    w, _ = _writer(events, preset={(61,): ("mixMute", True)})
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    # It changed to the wrong value, and (#49) the declared mute is missing.
    assert [(d.kind, d.path, d.name, d.after) for d in info.value.result.unexpected] == [
        (DiffKind.PROPERTY_CHANGED, (61,), "mixMute", jv.VBool(False)),
        (DiffKind.EXPECTED_CHANGE_MISSING, (61,), "mixMute", jv.VBool(True)),
    ]


def test_a_held_mute_button_fails_verification() -> None:
    held = [e for e in _events("mute") if not (e["name"] == "mutePressed" and not e["value"])]
    w, _ = _writer(held)
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert [(d.path, d.name) for d in info.value.result.unexpected] == [((0, 43), "mutePressed")]


# --- #33: only linked cells follow; #49: every declared cell must hold its value --------


def test_unlinked_cells_are_not_declared() -> None:
    tree = tree177()
    tree.root.children[59].properties["mixLink"] = jv.VBool(False)  # bus 4 of source 0
    expected = mute_entry().verification.expected(tree, MIC1, jv.VBool(True))
    assert [path for path, _p, _v in expected] == [c for c in CELLS if c != (59,)]


def test_an_unlinked_cell_that_changes_fails_verification() -> None:
    """Rule 4: the console changes only linked cells; if an unlinked one changes
    during verification, the write must fail."""
    w, _ = _writer(_events("mute"), preset={(59,): ("mixLink", False)})
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert [(d.path, d.name) for d in info.value.result.unexpected] == [((59,), "mixMute")]


def test_a_cascade_that_never_happened_fails_verification() -> None:
    """#49: the strip mute applies but none of the 13 cells follow."""
    only_strip = [e for e in _events("mute") if e["name"] != "mixMute"]
    w, _ = _writer(only_strip)
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    missing = [
        d for d in info.value.result.unexpected if d.kind is DiffKind.EXPECTED_CHANGE_MISSING
    ]
    assert [(d.path, d.after) for d in missing] == [(c, jv.VBool(True)) for c in CELLS]


def test_cells_already_holding_the_value_still_verify() -> None:
    """#49: a declared cell that already held the value (no diff) is fine."""
    w, _ = _writer(_events("mute"), preset={(60,): ("mixMute", True)})
    result = w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert result.verification is not None and result.verification.ok


# --- #107: on a Duo (fw 1.7.7) the cascade arrives just after the resync ------------
# Desk 2026-12-07, 4/4 trials: the 13 mixMute notifications came 3-13 ms after the
# verification resync's full sync, which did not include them.


@pytest.mark.parametrize(
    ("press", "value", "muted"), [("mute", True, False), ("unmute", False, True)]
)
def test_a_late_cascade_verifies_after_settling(press: str, value: bool, muted: bool) -> None:
    w, dev = _writer(_events(press), muted=muted, late=True)
    result = w.write(MIC1, "channelOutputMute", jv.VBool(value))
    v = result.verification
    assert v is not None and v.ok and v.unexpected == []
    assert [(d.path, d.after) for d in v.expected if d.name == "mixMute"] == [
        (cell, jv.VBool(value)) for cell in CELLS
    ]
    assert dev.session_opens == 3  # open, verification resync, one re-check resync
    assert dev.received == [ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(value))]


def test_an_immediate_cascade_needs_no_second_resync() -> None:
    w, dev = _writer(_events("mute"))
    w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert dev.session_opens == 2


def test_a_late_cascade_that_never_comes_still_fails() -> None:
    only_strip = [e for e in _events("mute") if e["name"] != "mixMute"]
    w, dev = _writer(only_strip, late=True)
    w.cascade_settle_s = 0.05
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    kinds = {d.kind for d in info.value.result.unexpected}
    assert kinds == {DiffKind.EXPECTED_CHANGE_MISSING}
    assert dev.session_opens == 3  # it did wait and look again


def test_a_wrong_cell_does_not_wait() -> None:
    """Anything besides a missing cascade fails at once: no settle, no re-check."""
    events = [*_events("mute"), {"path": [68], "node": "MIX", "name": "mixMute", "value": True}]
    w, dev = _writer(events)
    with pytest.raises(WriteVerificationError):
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert dev.session_opens == 2


def test_a_late_wrong_cell_fails_after_the_re_check() -> None:
    """The late notifications bring an extra change: the re-check catches it."""
    events = [*_events("mute"), {"path": [68], "node": "MIX", "name": "mixMute", "value": True}]
    w, dev = _writer(events, late=True)
    with pytest.raises(WriteVerificationError) as info:
        w.write(MIC1, "channelOutputMute", jv.VBool(True))
    assert [(d.path, d.name) for d in info.value.result.unexpected] == [((68,), "mixMute")]
    assert dev.session_opens == 3
