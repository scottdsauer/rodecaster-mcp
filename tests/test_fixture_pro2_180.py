"""Our structural Pro II FW 1.8.0 fixture: integrity, privacy, layout (P-H1), mute (P-H3)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from rodecaster_mcp.model import capabilities as caps
from rodecaster_mcp.model import sanitize as sz
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol import juce_var as jv
from tests import fixture_data as fx
from tests.test_fixture_duo177 import _ascii_runs, _names, _private_values, _root_runs, _size


def tree() -> StateTree:
    return StateTree.from_full_sync_body(fx.pro2_180_body())


# --- integrity --------------------------------------------------------------------------


def test_sha256_and_size_match_manifest() -> None:
    m = fx.pro2_180_manifest()
    assert hashlib.sha256(fx.pro2_180_raw()).hexdigest() == m["sha256"]
    assert len(fx.pro2_180_raw()) == m["fixture_bytes"]


def test_provenance() -> None:
    m = fx.pro2_180_manifest()
    assert (m["model"], m["firmware"], m["transport"]) == ("pro2", "1.8.0", "usb-hid")
    assert m["capture_reports"] == 614 and m["capture_dropped_reports"] == 0


def test_counts_and_byte_exact_round_trip() -> None:
    m = fx.pro2_180_manifest()
    root = tree().root
    assert _size(root) == (m["expected_nodes"], m["expected_properties"]) == (865, 7007)
    assert len(root.children) == m["expected_root_children"] == 702
    assert hf.frame_message(ch.encode_change(ch.FullSync(root))) == fx.pro2_180_raw()


def test_model_detection_from_preserved_constants() -> None:
    ident = caps.detect_model(tree().root)
    assert ident.model is caps.DeviceModel.PRO2
    assert (ident.board_type, ident.firmware, ident.source) == (0, "1.8.0", "boardType")


# --- privacy: structural checks only (no hashes of private values in the repo) ---------


def test_every_value_is_neutral_except_model_and_firmware() -> None:
    root = tree().root
    assert sz.leftover_values(root) == []
    assert sz.sanitize_structure(root) == root
    system = root.children[15]
    assert system.type == "SYSTEM"
    assert system.properties["boardType"] == jv.VInt(0)
    assert system.properties["systemFirmwareVersion"] == jv.VString("1.8.0")
    assert system.properties["systemSerialNumber"] == jv.VString("")
    assert system.properties["systemName"] == jv.VString("")


def test_every_string_in_the_file_is_a_type_or_property_name() -> None:
    names = _names(tree().root) | {"Rodecaster", "1.8.0"}
    stray = [
        s for s in _ascii_runs(fx.pro2_180_raw(), 6) if not any(s in n or n in s for n in names)
    ]
    assert stray == []


_PRIVATE = os.environ.get("RCD_PRIVATE_CAPTURE_PRO2")


@pytest.mark.skipif(not _PRIVATE, reason="set RCD_PRIVATE_CAPTURE_PRO2 to the raw capture")
def test_local_only_no_captured_value_appears_in_the_fixture() -> None:
    raw = Path(str(_PRIVATE)).read_bytes()
    r = hf.Reassembler()
    msgs: list[hf.Inbound] = []
    for i in range(0, len(raw), 256):
        msgs += r.push(raw[i : i + 256])
    (body,) = [m.body for m in msgs if isinstance(m, hf.Message)]
    frame = ch.decode_change(body)
    assert isinstance(frame, ch.FullSync)
    strings, numbers = _private_values(frame.root)
    data = fx.pro2_180_raw()
    names = "\x00".join(sorted(_names(frame.root)))
    leaked = [s for s in strings if s in data and s.decode() not in names]
    assert leaked == [], f"{len(leaked)} captured strings appear in the fixture"
    leaked_n = [n for n in numbers if n in data]
    assert leaked_n == [], f"{len(leaked_n)} captured numbers appear in the fixture"


# --- layout (P-H1) ------------------------------------------------------------------------

# Read from Yash's Pro II, fw 1.8.0: (type, first, last) of every root run.
PH1_ROOT_RUNS = [
    ("PHYSICALINTERFACE", 0, 0), ("DUCKER", 1, 1), ("RECBUTTON", 2, 2), ("RECORDER", 3, 3),
    ("PLAYER", 4, 4), ("EMERGENCYMUTE", 5, 5), ("ENCODER", 6, 6), ("GUI", 7, 7), ("APP", 8, 8),
    ("HEADPHONE", 9, 12), ("OUTPUT", 13, 13), ("MASTERCHANNEL", 14, 14), ("SYSTEM", 15, 15),
    ("NETWORK", 16, 16), ("AUDIO", 17, 17), ("STREAMERXMIXPRESET", 18, 27),
    ("CHANNEL", 28, 37), ("EFFECTS_PARAMETERS", 38, 48), ("MIXMINUSES", 49, 61),
    ("RCSYNCMIXMINUES", 62, 75), ("MIX", 76, 465), ("RCSYNCMIX", 466, 591),
    ("STREAMERXSTREAMMIX", 592, 621), ("INPUTSOURCE", 622, 651), ("SHOWS", 652, 652),
    ("CURRENTSHOW", 653, 653), ("SHOWCONTROL", 654, 654), ("RECORDINGS", 655, 655),
    ("TEST", 656, 656), ("BUILD", 657, 657), ("THEME", 658, 658), ("SIPCALLSLOTS", 659, 661),
    ("RADIO", 662, 662), ("RADIORX", 663, 663), ("SIPCALLING", 664, 664),
    ("SIPADVANCED", 665, 665), ("SOUNDPADS", 666, 666), ("PADRECORDER", 667, 667),
    ("SIPPHONEBOOKARRAY", 668, 668), ("PADEFFECTS", 669, 669), ("FXPRESETS", 670, 670),
    ("RCSYNCMIXMINUES", 671, 673), ("RCSYNCMIX", 674, 700), ("OAUTH", 701, 701),
]  # fmt: skip


def test_root_runs_match_ph1() -> None:
    runs = _root_runs(tree().root)
    assert runs == PH1_ROOT_RUNS
    assert len(runs) == fx.pro2_180_manifest()["expected_root_runs"]


def test_layout_matches_manifest() -> None:
    m = fx.pro2_180_manifest()
    lay = discover_layout(tree())
    assert lay.faders == m["expected_faders"] == 9
    assert lay.channels == m["expected_channels"] == 10
    assert lay.first_channel == m["expected_first_channel"] == 28
    assert lay.sources == m["expected_sources"] == 30
    assert lay.first_mix == m["expected_first_mix"] == 76
    assert lay.mixes_per_source == m["expected_mixes_per_source"] == 13
    assert lay.input_sources == m["expected_input_sources"] == 30
    assert lay.headphones == m["expected_headphones"] == 4
    assert lay.effects == m["expected_effects"] == 11
    assert lay.pads == m["expected_pads"] == 24
    assert lay.sip_call_slots == m["expected_sip_call_slots"] == 3
    assert lay.sip_registrations == m["expected_sip_registrations"] == 2
    # One contiguous run each, at rodey's Pro II 1.7.3 bases (0x1C / 0x4C).
    assert lay.channel_runs == ((28, 10),)
    assert lay.mix_runs == ((76, 390),)
    assert [lay.mix_cell(0, b) for b in range(13)] == [(i,) for i in range(76, 89)]
    assert lay.mix_cell(29, 12) == (465,)


# --- mute vectors (P-H3) ------------------------------------------------------------------


def test_mute_vectors_reencode_and_decode() -> None:
    events = fx.pro2_180_mute_events()
    assert len(events) == 32
    for e in events:
        frame = ch.PropertyChanged(tuple(e["path"]), e["name"], jv.VBool(e["value"]))
        body = ch.encode_change(frame)
        assert body.hex() == e["body"]
        assert ch.decode_change(bytes.fromhex(e["body"])) == frame


def test_mute_vectors_show_true_is_muted_and_the_13_cell_cascade() -> None:
    lay = discover_layout(tree())
    row = [lay.mix_cell(0, b)[0] for b in range(lay.mixes_per_source)]
    assert row == list(range(76, 89))
    for press, value, marker in (("mute", True, "02"), ("unmute", False, "03")):
        events = [e for e in fx.pro2_180_mute_events() if e["press"] == press]
        assert len(events) == 16
        strip = [e for e in events if e["name"] == "channelOutputMute"]
        assert len(strip) == 1 and strip[0]["path"] == [28] and strip[0]["value"] is value
        assert strip[0]["body"].endswith("01" + marker)  # JUCE 0x02 = true = muted
        cascade = [e for e in events if e["name"] == "mixMute"]
        assert [e["path"] for e in cascade] == [[i] for i in row]
        assert all(e["node"] == "MIX" and e["value"] is value for e in cascade)
        assert cascade[-1]["t_ms"] - strip[0]["t_ms"] <= 25
        buttons = [(e["path"], e["value"]) for e in events if e["name"] == "mutePressed"]
        assert buttons == [([0, 99], True), ([0, 99], False)]


def test_unmute_settles_after_the_button_release() -> None:
    # Unlike the Duo 1.7.7 capture, the Pro II's unmute applied on release.
    mute = [e["name"] for e in fx.pro2_180_mute_events() if e["press"] == "mute"]
    unmute = [e["name"] for e in fx.pro2_180_mute_events() if e["press"] == "unmute"]
    assert mute[:2] == ["mutePressed", "channelOutputMute"] and mute[-1] == "mutePressed"
    assert unmute[:3] == ["mutePressed", "mutePressed", "channelOutputMute"]
