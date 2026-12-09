"""Demo shows: a hand-written starting state for the simulated console (#117)."""

from __future__ import annotations

import pytest

from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import mute, units
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.simulator import SimModel
from rodecaster_mcp.simulator.console import base_root
from rodecaster_mcp.simulator.show import ShowError, apply_show, builtin_show, load_show

HEAD = '[show]\nname = "t"\nmodel = "duo"\nfirmware = "1.7.7"\n'


def _applied(text: str) -> StateTree:
    root = base_root(SimModel.DUO)
    apply_show(root, load_show(text))
    return StateTree(root)


def test_builtin_duo_show_applies() -> None:
    show = builtin_show(SimModel.DUO)
    assert show is not None and show.name == "meeting"
    root = base_root(SimModel.DUO)
    apply_show(root, show)
    tree = StateTree(root)
    ch1 = chans.resolve_channel(tree, "Channel 1")
    assert chans.is_muted(tree, ch1.path) is False
    proc = chans.processing_state(tree, ch1.path)
    assert proc["hpf"] is True and proc["compressor"] is True and proc["noise_gate"] is True
    hz = tree.get(ch1.path, "hpfFrequency")
    assert isinstance(hz, jv.VDouble)
    assert units.hpf_hz(hz.value) == pytest.approx(80.0)
    ch2 = chans.resolve_channel(tree, "Channel 2")
    assert chans.is_muted(tree, ch2.path) is True  # the wireless mic, not in use


def test_builtin_pro2_show_is_none() -> None:
    assert builtin_show(SimModel.PRO2) is None


def test_muted_uses_domain_polarity_and_cascades() -> None:
    tree = _applied(HEAD + '[[channel]]\nchannel = "Channel 3"\nmuted = true\n')
    ch2 = chans.resolve_channel(tree, "Channel 3")  # USB 1, source 7 (H7)
    assert tree.get(ch2.path, "channelOutputMute") == mute.mute_to_wire(True)
    lay = discover_layout(tree)
    src = tree.get(ch2.path, "channelInputSource")
    assert isinstance(src, jv.VInt)
    cell = lay.mix_cell(src.value, 0)
    assert tree.get(cell, "mixMute") == mute.mute_to_wire(True)


@pytest.mark.parametrize(
    ("text", "where"),
    [
        (HEAD + "colour = 1\n", "colour"),
        (HEAD + '[[channel]]\nchannel = "Channel 1"\nvolume = 3\n', "channel[0].volume"),
        (
            HEAD + '[[channel]]\nchannel = "Channel 1"\n[channel.processing]\nreverb = true\n',
            "channel[0].processing.reverb",
        ),
        (HEAD + '[[channel]]\nchannel = "Channel 1"\nhpf_hz = 500\n', "channel[0].hpf_hz"),
        (HEAD + '[[channel]]\nchannel = "Channel 1"\nmuted = "yes"\n', "channel[0].muted"),
        (HEAD + '[[channel]]\nchannel = "Channel 99"\n', "channel[0].channel"),
        ('[show]\nname = "t"\nmodel = "pro2"\nfirmware = "1.8.0"\n', "show.model"),
        ('[show]\nname = "t"\nmodel = "duo"\nfirmware = "9.9.9"\n', "show.firmware"),
        ("[[channel]]\n", "show"),
        (
            '[show]\nname = "t"\nmodel = "duo"\nfirmware = "1.7.7"\ndescription = 42\n',
            "show.description",
        ),
        (
            HEAD + '[[channel]]\nchannel = "Channel 1"\n[[channel]]\nchannel = "1"\n',
            "channel[1].channel",
        ),
        ("not toml [", "toml"),
    ],
)
def test_errors_name_the_setting(text: str, where: str) -> None:
    with pytest.raises(ShowError, match=where.replace("[", r"\[").replace(".", r"\.")):
        _applied(text)


def test_hpf_hz_only_where_the_map_is_verified() -> None:
    root = base_root(SimModel.PRO2)
    show = load_show(
        '[show]\nname = "t"\nmodel = "pro2"\nfirmware = "1.8.0"\n'
        '[[channel]]\nchannel = "Channel 1"\nhpf_hz = 80\n'
    )
    with pytest.raises(ShowError, match=r"channel\[0\]\.hpf_hz: the Hz map is not"):
        apply_show(root, show)


def test_fader_level_only_where_faders_are_mapped() -> None:
    show = load_show(
        '[show]\nname = "t"\nmodel = "pro2"\nfirmware = "1.8.0"\n'
        '[[channel]]\nchannel = "Channel 1"\nfader_level = 0.5\n'
    )
    with pytest.raises(ShowError, match=r"fader_level: the faders are not mapped"):
        apply_show(base_root(SimModel.PRO2), show)


def test_fader_level_moves_the_mix_row_too() -> None:
    tree = _applied(HEAD + '[[channel]]\nchannel = "Channel 3"\nfader_level = 0.5\n')
    cell = discover_layout(tree).mix_cell(7, 0)  # USB 1's row (H7)
    assert tree.get(cell, "mixLevelWithAnchor") == jv.VString("0.503937|0.503937")
