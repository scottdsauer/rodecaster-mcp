"""Our structural Duo FW 1.7.7 fixture: integrity, privacy, layout (H6), mute vectors (H3)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from rodecaster_duo_mcp.model import capabilities as caps
from rodecaster_duo_mcp.model import sanitize as sz
from rodecaster_duo_mcp.model.layout import discover_layout
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from tests import fixture_data as fx


def tree() -> StateTree:
    return StateTree.from_full_sync_body(fx.duo177_body())


def _size(node: Node) -> tuple[int, int]:
    nodes, props = 1, len(node.properties)
    for child in node.children:
        n, p = _size(child)
        nodes, props = nodes + n, props + p
    return nodes, props


# --- integrity --------------------------------------------------------------------------


def test_sha256_and_size_match_manifest() -> None:
    m = fx.duo177_manifest()
    assert hashlib.sha256(fx.duo177_raw()).hexdigest() == m["sha256"]
    assert len(fx.duo177_raw()) == m["fixture_bytes"]


def test_provenance() -> None:
    m = fx.duo177_manifest()
    assert (m["model"], m["firmware"], m["transport"]) == ("duo", "1.7.7", "usb-hid")
    assert m["capture_reports"] == 584 and m["capture_dropped_reports"] == 0


def test_counts_and_byte_exact_round_trip() -> None:
    m = fx.duo177_manifest()
    root = tree().root
    assert _size(root) == (m["expected_nodes"], m["expected_properties"]) == (847, 6663)
    assert len(root.children) == m["expected_root_children"] == 702
    assert hf.frame_message(ch.encode_change(ch.FullSync(root))) == fx.duo177_raw()


def test_model_detection_from_preserved_constants() -> None:
    ident = caps.detect_model(tree().root)
    assert ident.model is caps.DeviceModel.DUO
    assert (ident.board_type, ident.firmware, ident.source) == (1, "1.7.7", "boardType")


# --- privacy: structural checks only (no hashes of private values in the repo) ---------


def test_every_value_is_neutral_except_model_and_firmware() -> None:
    root = tree().root
    assert sz.leftover_values(root) == []
    assert sz.sanitize_structure(root) == root
    system = root.children[13]
    assert system.type == "SYSTEM"
    assert system.properties["boardType"] == jv.VInt(1)
    assert system.properties["systemFirmwareVersion"] == jv.VString("1.7.7")
    assert system.properties["systemSerialNumber"] == jv.VString("")
    assert system.properties["systemName"] == jv.VString("")


def _names(node: Node) -> set[str]:
    out = {node.type, *node.properties}
    for child in node.children:
        out |= _names(child)
    return out


def test_every_string_in_the_file_is_a_type_or_property_name() -> None:
    # Strings are NUL-terminated in the stream; every non-empty one must be a name.
    names = _names(tree().root) | {"Rodecaster", "1.7.7"}
    data = fx.duo177_raw()
    printable = [s for s in _ascii_runs(data, 6)]
    stray = [s for s in printable if not any(s in n or n in s for n in names)]
    assert stray == []


def _ascii_runs(data: bytes, min_len: int) -> list[str]:
    runs, cur = [], bytearray()
    for b in data:
        if 0x20 <= b < 0x7F:
            cur.append(b)
            continue
        if len(cur) >= min_len:
            runs.append(cur.decode())
        cur = bytearray()
    if len(cur) >= min_len:
        runs.append(cur.decode())
    return runs


_PRIVATE = os.environ.get("RCD_PRIVATE_CAPTURE")


def _private_values(root: Node) -> tuple[set[bytes], set[bytes]]:
    """Every distinctive string and number in the private capture, as bytes."""
    strings: set[bytes] = set()
    numbers: set[bytes] = set()

    def add(value: jv.Var) -> None:
        match value:
            case jv.VString(value=s) if len(s) >= 4:
                strings.add(s.encode())
            case jv.VInt(value=n) | jv.VInt64(value=n) if abs(n) >= 1 << 16:
                width = 4 if isinstance(value, jv.VInt) else 8
                numbers.add(n.to_bytes(width, "little", signed=True))
            case jv.VDouble(bits=b) if b not in (0, 1 << 63):
                numbers.add(b.to_bytes(8, "little"))
            case jv.VBinary(data=d) if len(d) >= 4:
                numbers.add(d)
            case jv.VArray(items=items):
                for item in items:
                    add(item)
            case _:
                pass

    def walk(node: Node) -> None:
        for name, value in node.properties.items():
            if (node.type, name) not in sz.PRESERVED:
                add(value)
        for child in node.children:
            walk(child)

    walk(root)
    return strings, numbers


@pytest.mark.skipif(not _PRIVATE, reason="set RCD_PRIVATE_CAPTURE to the raw report capture")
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
    data = fx.duo177_raw()
    names = "\x00".join(sorted(_names(frame.root)))
    leaked = [s for s in strings if s in data and s.decode() not in names]
    assert leaked == [], f"{len(leaked)} captured strings appear in the fixture"
    leaked_n = [n for n in numbers if n in data]
    assert leaked_n == [], f"{len(leaked_n)} captured numbers appear in the fixture"


# --- layout (H6) --------------------------------------------------------------------------

# Checklist H6, read from Scott's Duo: (type, first, last) of every root run.
H6_ROOT_RUNS = [
    ("PHYSICALINTERFACE", 0, 0), ("RECBUTTON", 1, 1), ("RECORDER", 2, 2), ("PLAYER", 3, 3),
    ("ENCODER", 4, 4), ("GUI", 5, 5), ("APP", 6, 6), ("HEADPHONE", 7, 10), ("OUTPUT", 11, 11),
    ("MASTERCHANNEL", 12, 12), ("SYSTEM", 13, 13), ("NETWORK", 14, 14), ("AUDIO", 15, 15),
    ("STREAMERXMIXPRESET", 16, 25), ("CHANNEL", 26, 34), ("EFFECTS_PARAMETERS", 35, 44),
    ("MIXMINUSES", 45, 54), ("MIX", 55, 210), ("STREAMERXSTREAMMIX", 211, 220),
    ("MIX", 221, 223), ("STREAMERXSTREAMMIX", 224, 225), ("INPUTSOURCE", 226, 233),
    ("MIX", 234, 236), ("INPUTSOURCE", 237, 240), ("SHOWS", 241, 241),
    ("CURRENTSHOW", 242, 242), ("SHOWCONTROL", 243, 243), ("RECORDINGS", 244, 244),
    ("TEST", 245, 245), ("BUILD", 246, 246), ("MIX", 247, 249), ("THEME", 250, 250),
    ("RADIO", 251, 251), ("RADIORX", 252, 252), ("SOUNDPADS", 253, 253),
    ("PADRECORDER", 254, 254), ("PADEFFECTS", 255, 255), ("FXPRESETS", 256, 256),
    ("EMERGENCYMUTE", 257, 257), ("DUCKER", 258, 258), ("CHANNEL", 259, 259),
    ("MIX", 260, 262), ("EFFECTS_PARAMETERS", 263, 263), ("MIX", 264, 303),
    ("STREAMERXSTREAMMIX", 304, 307), ("INPUTSOURCE", 308, 311), ("MIXMINUSES", 312, 314),
    ("MIX", 315, 353), ("STREAMERXSTREAMMIX", 354, 356), ("INPUTSOURCE", 357, 359),
    ("SIPCALLSLOTS", 360, 362), ("SIPCALLING", 363, 363), ("SIPADVANCED", 364, 364),
    ("SIPPHONEBOOKARRAY", 365, 365), ("RCSYNCMIXMINUES", 366, 379), ("MIX", 380, 522),
    ("RCSYNCMIX", 523, 648), ("STREAMERXSTREAMMIX", 649, 659), ("INPUTSOURCE", 660, 670),
    ("RCSYNCMIXMINUES", 671, 673), ("RCSYNCMIX", 674, 700), ("OAUTH", 701, 701),
]  # fmt: skip


def _root_runs(root: Node) -> list[tuple[str, int, int]]:
    runs: list[tuple[str, int, int]] = []
    for i, child in enumerate(root.children):
        if runs and runs[-1][0] == child.type:
            runs[-1] = (child.type, runs[-1][1], i)
        else:
            runs.append((child.type, i, i))
    return runs


def test_root_runs_match_h6() -> None:
    runs = _root_runs(tree().root)
    assert runs == H6_ROOT_RUNS
    assert len(runs) == fx.duo177_manifest()["expected_root_runs"]


def test_layout_matches_manifest_and_h3() -> None:
    m = fx.duo177_manifest()
    lay = discover_layout(tree())
    assert lay.faders == m["expected_faders"] == 9
    assert lay.channels == m["expected_channels"] == 9
    assert lay.first_channel == m["expected_first_channel"] == 26
    assert lay.sources == m["expected_sources"] == 12
    assert lay.first_mix == m["expected_first_mix"] == 55
    assert lay.mixes_per_source == m["expected_mixes_per_source"] == 13
    assert lay.input_sources == m["expected_input_sources"] == 8
    assert lay.headphones == m["expected_headphones"] == 4
    assert lay.effects == m["expected_effects"] == 10
    assert lay.pads == m["expected_pads"] == 16
    assert lay.sip_call_slots == m["expected_sip_call_slots"] == 3
    assert lay.sip_registrations == m["expected_sip_registrations"] == 2
    # H3: muting source 0 cascaded to exactly MIX[55..67].
    assert [lay.mix_cell(0, b) for b in range(13)] == [(i,) for i in range(55, 68)]
    assert lay.mix_cell(11, 12) == (210,)
    assert lay.channel_runs == ((26, 9), (259, 1))
    assert lay.mix_runs[0] == (55, 156)


def test_split_run_totals_equal_the_174_first_runs() -> None:
    # Fact, not semantics: on 1.7.7 the runs of each family (before the RCSYNC block
    # at 366) add up to the 1.7.4 first-run counts. H8 decides what they mean.
    t174 = StateTree.from_full_sync_body(fx.full_sync_body())
    t177 = tree()
    for node_type in ("CHANNEL", "EFFECTS_PARAMETERS", "MIXMINUSES", "MIX", "INPUTSOURCE",
                      "STREAMERXSTREAMMIX"):  # fmt: skip
        total = sum(n for start, n in t177.runs(node_type) if start < 366)
        assert total == t174.runs(node_type)[0][1], node_type


# --- mute vectors (H3) --------------------------------------------------------------------


def test_mute_vectors_reencode_to_the_logged_bytes() -> None:
    events = fx.duo177_mute_events()
    assert len(events) == 32
    for e in events:
        frame = ch.PropertyChanged(tuple(e["path"]), e["name"], jv.VBool(e["value"]))
        body = ch.encode_change(frame)
        assert body.hex() == e["body"]
        assert e["body"].endswith(e["logged_tail"])
        assert ch.decode_change(bytes.fromhex(e["body"])) == frame


def test_mute_vectors_show_true_is_muted_and_the_13_cell_cascade() -> None:
    for press, value, marker in (("mute", True, "02"), ("unmute", False, "03")):
        events = [e for e in fx.duo177_mute_events() if e["press"] == press]
        assert [(e["name"], e["value"]) for e in events[:2]] == [
            ("mutePressed", True),
            ("channelOutputMute", value),
        ]
        assert events[1]["path"] == [26] and events[1]["body"].endswith("01" + marker)
        cascade = events[2:15]
        assert [e["path"] for e in cascade] == [[i] for i in range(55, 68)]
        assert all(e["name"] == "mixMute" and e["value"] is value for e in cascade)
        assert cascade[-1]["t_ms"] - events[1]["t_ms"] <= 25
        assert (events[-1]["name"], events[-1]["value"]) == ("mutePressed", False)
        assert len(events) == 16
