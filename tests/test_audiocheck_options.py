"""Options engine (voice check phase 3)."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from rodecaster_mcp.audiocheck.analyze import analyze
from rodecaster_mcp.audiocheck.grade import CLIP_FAIL_FRACTION, ChannelSettings, grade
from rodecaster_mcp.audiocheck.options import Option, OptionSet, build_options
from rodecaster_mcp.audiocheck.render import Gain, HighPass, HighShelf, LowShelf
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
    assert props["compressorGain"].status == "verified"
    assert props["hpfFrequency"].to_screen > 70.0 and props["hpfFrequency"].status == "verified"
    assert any(h.startswith("Input gain: about +") for h in one.by_hand)
    assert one.capped or one.grades_after["level"] == "pass"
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
    assert "High EQ: about -1.0 dB" in one.by_hand  # aims 0.5 dB inside the edge


def test_clip_threshold_matches_the_grader() -> None:
    from rodecaster_mcp.audiocheck.grade import CLIP_FAIL_FRACTION

    clip = af.good()
    s = ChannelSettings(processing={"hpf": True, "compressor": True}, values={})
    m = dataclasses.replace(analyze(clip, RATE), clipped_fraction=CLIP_FAIL_FRACTION)
    assert build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.7").options


def _by_hand_gain(o: Option) -> float:
    [h] = [h for h in o.by_hand if h.startswith("Input gain: about ")] or ["Input gain: about 0"]
    return float(h.removeprefix("Input gain: about ").removesuffix(" dB"))


def test_hpf_search_starts_strictly_above_the_current_corner() -> None:
    """A stored 70 Hz reads back as 69.99995 Hz; the search must not offer 70 Hz."""
    clip = af.speech_like(level_dbfs=-15.0, low_boost_db=6.2)
    m = analyze(clip, RATE)
    assert m.low_ratio_db is not None and m.low_ratio_db > -2.0  # the low-end recipe runs
    one = _opts(clip).options[0]
    assert one.kind == "smallest"
    for c in one.console_changes:
        if c.property == "hpfFrequency":
            assert c.from_screen is not None and c.to_screen >= c.from_screen + 9.5


def test_hpf_already_at_120_leaves_the_cut_to_the_low_shelf() -> None:
    hpf_120 = unit_map(DUO, "1.7.7", "hpfFrequency")
    assert hpf_120 is not None
    clip = af.speech_like(level_dbfs=-15.0, low_boost_db=8.0)
    m = analyze(clip, RATE)
    assert m.low_ratio_db is not None and m.low_ratio_db > -2.0
    one = _opts(
        clip, values={"hpfFrequency": hpf_120.to_stored(120.0), "compressorGain": GAIN_2_1}
    ).options[0]
    assert "hpfFrequency" not in {c.property for c in one.console_changes}
    assert not any(isinstance(st, HighPass) for st in one.steps)
    [shelf] = [st for st in one.steps if isinstance(st, LowShelf)]
    assert shelf.db <= -2.0 - m.low_ratio_db


def test_too_loud_take_comes_down_to_the_top_edge() -> None:
    """Soft-limited so it measures above -13 LUFS without clipping."""
    clip = 0.9 * np.tanh(af.speech_like(level_dbfs=-8.0) / 0.9)
    m = analyze(clip, RATE)
    assert m.integrated_lufs is not None and m.integrated_lufs > -13.0
    assert m.clipped_fraction == 0.0
    one = _opts(clip).options[0]
    assert one.kind == "smallest"
    after = analyze(one.samples, RATE)
    assert after.integrated_lufs is not None and after.integrated_lufs <= -13.0
    assert one.grades_after["level"] == "pass"
    [makeup] = [c for c in one.console_changes if c.property == "compressorGain"]
    assert makeup.from_screen is not None and makeup.to_screen < makeup.from_screen
    assert makeup.to_screen >= 0.0
    [gain] = [st for st in one.steps if isinstance(st, Gain)]
    assert gain.db < 0
    assert makeup.to_screen - makeup.from_screen + _by_hand_gain(one) == pytest.approx(
        gain.db, abs=0.05
    )


def test_makeup_and_input_gain_add_up_to_the_level_change() -> None:
    for o in _opts(_desk_take()).options:
        gains = [st.db for st in o.steps if isinstance(st, Gain)]
        makeup = [c for c in o.console_changes if c.property == "compressorGain"]
        moved = sum(c.to_screen - (c.from_screen or 0.0) for c in makeup)
        assert moved + _by_hand_gain(o) == pytest.approx(sum(gains), abs=0.05)


def test_eq_that_pushes_a_near_edge_take_below_the_band_gets_a_gain_step() -> None:
    clip = af.speech_like(level_dbfs=-16.2, low_boost_db=8.0)
    m = analyze(clip, RATE)
    assert m.integrated_lufs is not None and -19.0 <= m.integrated_lufs <= -18.0
    one = _opts(clip).options[0]
    assert any(isinstance(st, HighPass) for st in one.steps)
    assert any(isinstance(st, Gain) and st.db > 0 for st in one.steps)
    assert one.capped or one.grades_after["level"] == "pass"


# --- final review fixes ------------------------------------------------------------------


def _peaky_quiet() -> np.ndarray:
    """About -31.7 LUFS with sparse transients at -8 dBFS: a full boost would clip."""
    q = af.speech_like(level_dbfs=-30.0).copy()
    q[np.arange(1000, len(q), RATE // 2)] = 10 ** (-8 / 20)
    return q


def _total_advised_gain(o: Option) -> float:
    makeup = [c for c in o.console_changes if c.property == "compressorGain"]
    return sum(c.to_screen - (c.from_screen or 0.0) for c in makeup) + _by_hand_gain(o)


def test_capped_preview_sizes_the_advice_from_the_gain_it_previewed() -> None:
    clip = _peaky_quiet()
    m = analyze(clip, RATE)
    assert m.integrated_lufs is not None and m.integrated_lufs < -30.0
    out = _opts(clip)
    one = out.options[0]
    assert one.kind == "smallest" and one.capped
    [gain] = [st for st in one.steps if isinstance(st, Gain)]
    after = analyze(one.samples, RATE)
    before = m.integrated_lufs
    assert after.integrated_lufs is not None
    # The advice adds up to the gain the preview applied, not the uncapped request.
    assert _total_advised_gain(one) == pytest.approx(gain.db, abs=0.05)
    assert after.integrated_lufs - before == pytest.approx(gain.db, abs=0.2)
    assert gain.db < 8.0
    assert any("peak control" in h for h in one.by_hand)
    assert "peaks" in one.summary and "short" in one.summary
    # Option 2 would be the same capped preview: not offered twice.
    assert [o.kind for o in out.options] == ["smallest", "style"]


def test_option_one_aims_a_margin_inside_each_band() -> None:
    desk = _opts(_desk_take()).options[0]
    after = analyze(desk.samples, RATE)
    assert after.low_ratio_db is not None and after.low_ratio_db <= -2.5
    assert after.integrated_lufs is not None and after.integrated_lufs >= -18.5
    # The highs aim at -6.5 dB. (A 5 kHz shelf moves the 5-20 kHz ratio by less
    # than its gain, so the measured result can fall short; grades_after shows it.)
    harsh_clip = af.speech_like(level_dbfs=-15.0, high_boost_db=10)
    high = analyze(harsh_clip, RATE).high_ratio_db
    assert high is not None and high > -6.0
    harsh = _opts(harsh_clip).options[0]
    [shelf] = [st for st in harsh.steps if isinstance(st, HighShelf)]
    assert shelf.db == math.floor((-6.5 - high) * 2) / 2
    loud = _opts(0.9 * np.tanh(af.speech_like(level_dbfs=-8.0) / 0.9)).options[0]
    l_after = analyze(loud.samples, RATE)
    assert l_after.integrated_lufs is not None and l_after.integrated_lufs <= -13.5


def test_input_gain_boost_through_the_compressor_carries_a_caveat() -> None:
    on = _opts(_desk_take()).options[0]
    assert _by_hand_gain(on) > 0
    assert any("holds back part of an input gain boost" in h for h in on.by_hand)
    off = _opts(_desk_take(), compressor=False).options[0]
    assert _by_hand_gain(off) > 0
    assert not any("holds back part of an input gain boost" in h for h in off.by_hand)


def test_hpf_on_with_an_unknown_corner_says_raise_it() -> None:
    clip = af.speech_like(level_dbfs=-15.0, low_boost_db=8.0)
    for kw in ({"firmware": "1.7.4"}, {"values": {"compressorGain": GAIN_2_1}}):
        one = _opts(clip, **kw).options[0]  # type: ignore[arg-type]
        assert "hpfFrequency" not in {c.property for c in one.console_changes}
        assert any(
            h.startswith("High-pass filter: raise it to at least about ")
            and h.endswith(" Hz if it's set lower")
            for h in one.by_hand
        ), one.by_hand
        assert any(isinstance(st, HighPass) for st in one.steps)
    s = ChannelSettings(processing={"hpf": False, "compressor": True}, values={})
    m = analyze(clip, RATE)
    off = build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.4").options[0]
    assert any(h.startswith("High-pass filter: on, at about ") for h in off.by_hand)


def test_style_merges_into_one_high_eq_instruction() -> None:
    out = _opts(af.speech_like(level_dbfs=-15.0, high_boost_db=10))
    fuller, style = out.options[-2], out.options[-1]
    assert style.kind == "style"
    [base_shelf] = [st for st in fuller.steps if isinstance(st, HighShelf)]
    [shelf] = [st for st in style.steps if isinstance(st, HighShelf)]
    assert shelf.db == pytest.approx(base_shelf.db - 2.0)
    [eq] = [h for h in style.by_hand if h.startswith("High EQ")]
    assert eq == f"High EQ: about {shelf.db:+.1f} dB (includes -2.0 dB warmer)"
    assert style.summary.count("highs") == 1


def test_trimmed_style_preview_says_trimmed_not_gain_held() -> None:
    clip = af.good() * 10 ** (1.8 / 20)
    m = analyze(clip, RATE)
    assert -1.0 < m.true_peak_dbtp < 0.0 and m.clipped_fraction == 0.0
    out = _opts(clip)
    [style] = [o for o in out.options if o.kind == "style"]
    assert style.capped
    assert "trimmed to keep peaks under -1 dBTP" in style.summary
    assert "gain held" not in style.summary


def test_some_clipped_samples_block_any_boost() -> None:
    clip = _desk_take()
    s = ChannelSettings(
        processing={"hpf": True, "compressor": True},
        values={"hpfFrequency": HPF70, "compressorGain": GAIN_2_1},
    )
    m = dataclasses.replace(analyze(clip, RATE), clipped_fraction=CLIP_FAIL_FRACTION / 2)
    out = build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.7")
    assert out.options
    for o in out.options:
        assert not any(isinstance(st, Gain) and st.db > 0 for st in o.steps)
        assert not any(c.property == "compressorGain" for c in o.console_changes)
        assert _by_hand_gain(o) <= 0
    assert any(
        "Some peaks hit the top; lower the input gain a little before adding level" in h
        for h in out.options[0].by_hand
    )


def test_tiny_capped_shortfall_has_no_peak_control_note() -> None:
    """Final review: +17.5 dB asked, +17.3 previewed is not a peak problem worth a step."""
    from rodecaster_mcp.audiocheck.options import PEAK_CONTROL_NOTE

    style = _opts(_desk_take()).options[-1]
    assert style.kind == "style" and style.capped
    assert PEAK_CONTROL_NOTE not in style.by_hand
    assert "stops short" in style.summary


def _with(clip: np.ndarray, **processing: bool) -> OptionSet:
    s = ChannelSettings(
        processing={"hpf": True, "compressor": True, **processing},
        values={"hpfFrequency": HPF70, "compressorGain": GAIN_2_1},
    )
    m = analyze(clip, RATE)
    return build_options(clip, RATE, m, grade(m, s), s, DUO, "1.7.7")


def test_input_gain_with_the_gate_on_says_to_raise_the_gate() -> None:
    """Desk test 2026-12-08: +3 dB input opened the gate on room noise (-73 -> -53 dBFS)."""
    from rodecaster_mcp.audiocheck.options import GATE_NOTE

    gated = _with(_desk_take(), noise_gate=True).options[0]
    [inp] = [h for h in gated.by_hand if h.startswith("Input gain: about +")]
    rest = float(inp.split("about ")[1].split(" dB")[0])
    assert GATE_NOTE.format(db=rest) in gated.by_hand
    open_gate = _with(_desk_take(), noise_gate=False).options[0]
    assert not any(h.startswith("Noise gate") for h in open_gate.by_hand)


def test_console_changes_name_the_screen_controls() -> None:
    one = _opts(_desk_take()).options[0]
    screens = {c.property: c.screen for c in one.console_changes}
    assert screens["compressorGain"] == "COMPELLOR > Gain"
    assert screens["hpfFrequency"] == "HIGH-PASS FILTER > Frequency"
    assert any("COMPELLOR" in h for h in one.by_hand)  # the caveat uses the screen name


def test_grades_worse() -> None:
    from rodecaster_mcp.audiocheck.options import _grades_worse

    one = {"level": "warn", "noise": "pass", "tone": "pass", "effects": "pass"}
    assert _grades_worse({**one, "level": "fail"}, one)
    assert _grades_worse({**one, "tone": "warn"}, one)
    assert not _grades_worse(dict(one), one)
    assert not _grades_worse({**one, "level": "pass"}, one)
    # Only what the recipes target: louder makes a room tail audible, which is honest
    # but no reason to drop the fuller fix.
    assert not _grades_worse({**one, "effects": "warn", "noise": "warn"}, one)


@pytest.mark.parametrize("level", [-34.0, -30.0, -26.0])
@pytest.mark.parametrize("low", [0.0, 6.0, 10.0])
def test_fuller_never_grades_worse_than_smallest(level: float, low: float) -> None:
    """Desk test 2026-12-08: both capped, the fuller option's extra cut made it quieter."""
    from rodecaster_mcp.audiocheck.options import _grades_worse

    opts = {o.kind: o for o in _opts(af.speech_like(level_dbfs=level, low_boost_db=low)).options}
    if "fuller" in opts:
        assert not _grades_worse(opts["fuller"].grades_after, opts["smallest"].grades_after)


def test_makeup_starts_from_what_the_screen_shows() -> None:
    """#134: stored 0.4500000775 is 4.0500007 dB by the formula; the screen shows 4.0."""
    clip = 0.9 * np.tanh(af.speech_like(level_dbfs=-8.0) / 0.9)
    values: dict[str, float | None] = {"hpfFrequency": HPF70, "compressorGain": 0.4500000774860382}
    one = _opts(clip, values=values).options[0]
    [makeup] = [c for c in one.console_changes if c.property == "compressorGain"]
    assert makeup.from_screen == 4.0
