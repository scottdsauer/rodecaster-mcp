"""Options engine (voice check phase 3)."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from rodecaster_mcp.audiocheck.analyze import analyze
from rodecaster_mcp.audiocheck.grade import ChannelSettings, grade
from rodecaster_mcp.audiocheck.options import OptionSet, build_options
from rodecaster_mcp.audiocheck.units import unit_map
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.safety.allowlist import find_entry
from tests import audio_fixtures as af

RATE = af.RATE
DUO = DeviceModel.DUO
HPF70 = 0.527046
GAIN_2_1 = 0.233333


def _opts(
    clip: np.ndarray,
    *,
    compressor: bool | None = True,
    values: dict[str, float | None] | None = None,
    model: DeviceModel = DUO,
    firmware: str | None = "1.7.7",
) -> OptionSet:
    s = ChannelSettings(
        processing={"hpf": True, "compressor": compressor},
        values={"hpfFrequency": HPF70, "compressorGain": GAIN_2_1} if values is None else values,
    )
    m = analyze(clip, RATE)
    return build_options(clip, RATE, m, grade(m, s), s, model, firmware)


def _desk_take() -> np.ndarray:
    """Like the desk's second take: about -31 LUFS, a heavy low end."""
    return af.speech_like(level_dbfs=-30.0, low_boost_db=8.0)


def test_quiet_boomy_take_gives_three_options() -> None:
    out = _opts(_desk_take())
    assert [o.id for o in out.options] == ["option-1", "option-2", "option-3"]
    assert [o.kind for o in out.options] == ["smallest", "fuller", "style"]
    one = out.options[0]
    props = {c.property: c for c in one.console_changes}
    assert props["compressorGain"].to_screen == pytest.approx(9.0)
    assert props["compressorGain"].status == "fit"
    assert props["hpfFrequency"].to_screen > 70.0 and props["hpfFrequency"].status == "verified"
    assert any(h.startswith("Input gain: about +") for h in one.by_hand)
    assert one.grades_after["level"] in ("pass", "warn")
    assert out.no_options_reason is None


def test_option_two_reaches_the_middle_of_the_targets() -> None:
    out = _opts(_desk_take())
    two = out.options[1]
    m = analyze(two.samples, RATE)
    assert m.integrated_lufs is not None and -17.0 <= m.integrated_lufs <= -15.0
    assert two.grades_after["level"] == "pass"


def test_compressor_off_puts_all_gain_by_hand() -> None:
    out = _opts(_desk_take(), compressor=False)
    for o in out.options[:2]:
        assert "compressorGain" not in {c.property for c in o.console_changes}
        assert any(h.startswith("Input gain: about +") for h in o.by_hand)


def test_unmapped_firmware_makes_every_change_by_hand_but_still_renders() -> None:
    out = _opts(_desk_take(), firmware="1.7.4")
    assert out.options and all(not o.console_changes for o in out.options)
    assert any("High-pass filter" in h for h in out.options[0].by_hand)
    assert len(out.options[0].samples) == len(_desk_take())


def test_hpf_off_suggests_turning_it_on() -> None:
    clip = af.speech_like(level_dbfs=-15.0, low_boost_db=8.0)
    s = ChannelSettings(
        processing={"hpf": False, "compressor": True},
        values={"hpfFrequency": HPF70, "compressorGain": GAIN_2_1},
    )
    m = analyze(clip, RATE)
    out = build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.7")
    [hpf] = [c for c in out.options[0].console_changes if c.property == "hpfFrequency"]
    assert hpf.turn_on == "hpfOn" and 80.0 <= hpf.to_screen <= 120.0


def test_all_pass_offers_only_the_style_option() -> None:
    out = _opts(af.good())
    assert [o.kind for o in out.options] == ["style"]
    assert out.options[0].console_changes == ()


def test_no_signal_and_clipping_give_no_options() -> None:
    silent = _opts(af.silent())
    assert silent.options == () and "no measurable speech" in (silent.no_options_reason or "")
    loud = np.clip(af.speech_like(level_dbfs=0.0), -1.0, 1.0)
    clipped = _opts(loud)
    assert clipped.options == () and "clipped" in (clipped.no_options_reason or "")


def test_noise_and_hum_are_by_hand_only() -> None:
    clip = af.add_hum(af.speech_like(level_dbfs=-15.0, floor_dbfs=-45.0), level_dbfs=-30.0)
    out = _opts(clip)
    assert out.by_hand_only
    for o in out.options:
        assert not any(c.property.startswith("noiseGate") for c in o.console_changes)


def test_same_clip_same_options() -> None:
    a, b = _opts(_desk_take()), _opts(_desk_take())
    assert [dataclasses.replace(o, samples=None) for o in a.options] == [  # type: ignore[arg-type]
        dataclasses.replace(o, samples=None)  # type: ignore[arg-type]
        for o in b.options
    ]


def test_every_console_change_is_allowlisted_and_mapped() -> None:
    for clip in (_desk_take(), af.speech_like(level_dbfs=-8.0), af.speech_like(high_boost_db=10)):
        for o in _opts(clip).options:
            for c in o.console_changes:
                assert find_entry("CHANNEL", c.property) is not None
                assert unit_map(DUO, "1.7.7", c.property) is not None
                if c.turn_on:
                    assert find_entry("CHANNEL", c.turn_on) is not None


def test_a_highs_excess_just_over_the_edge_still_gets_a_real_cut() -> None:
    clip = af.good()
    s = ChannelSettings(processing={"hpf": True, "compressor": True}, values={})
    m = dataclasses.replace(analyze(clip, RATE), high_ratio_db=-5.9)
    one = build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.7").options[0]
    assert one.kind == "smallest"
    assert "High EQ: about -0.5 dB" in one.by_hand


def test_clip_threshold_matches_the_grader() -> None:
    from rodecaster_mcp.audiocheck.grade import CLIP_FAIL_FRACTION

    clip = af.good()
    s = ChannelSettings(processing={"hpf": True, "compressor": True}, values={})
    m = dataclasses.replace(analyze(clip, RATE), clipped_fraction=CLIP_FAIL_FRACTION)
    assert build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.7").options
