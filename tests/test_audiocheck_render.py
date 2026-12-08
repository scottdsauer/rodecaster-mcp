"""Preview rendering (voice check phase 3)."""

from __future__ import annotations

import numpy as np
import pytest

from rodecaster_mcp.audiocheck.analyze import analyze, speech_tone
from rodecaster_mcp.audiocheck.render import (
    PEAK_LIMIT_DBTP,
    Gain,
    HighPass,
    HighShelf,
    LowShelf,
    render,
    true_peak_dbtp,
)
from tests import audio_fixtures as af

RATE = af.RATE


def test_speech_tone_matches_analyze() -> None:
    clip = af.speech_like(low_boost_db=6.0)
    m = analyze(clip, RATE)
    assert speech_tone(clip, RATE) == (m.low_ratio_db, m.high_ratio_db)
    assert speech_tone(af.silent(), RATE) == (None, None)


def test_gain_moves_loudness_by_its_amount() -> None:
    clip = af.speech_like(level_dbfs=-30.0)
    before = analyze(clip, RATE).integrated_lufs
    out = render(clip, RATE, [Gain(6.0)])
    after = analyze(out.samples, RATE).integrated_lufs
    assert before is not None and after is not None
    assert after - before == pytest.approx(6.0, abs=0.1)
    assert out.gain_db == pytest.approx(6.0) and not out.capped


def test_gain_is_capped_at_the_peak_limit() -> None:
    clip = af.speech_like(level_dbfs=-15.0)
    out = render(clip, RATE, [Gain(20.0)])
    assert out.capped and out.gain_db < 20.0
    assert true_peak_dbtp(out.samples) <= PEAK_LIMIT_DBTP + 0.05


def test_highpass_lowers_the_low_end() -> None:
    clip = af.speech_like(low_boost_db=8.0)
    low_before, high_before = speech_tone(clip, RATE)
    low_after, high_after = speech_tone(render(clip, RATE, [HighPass(120.0)]).samples, RATE)
    assert low_before is not None and low_after is not None
    assert high_before is not None and high_after is not None
    assert low_after < low_before - 2.0
    assert abs(high_after - high_before) < 0.5


def test_each_shelf_moves_only_its_band() -> None:
    clip = af.speech_like()
    low0, high0 = speech_tone(clip, RATE)
    low1, high1 = speech_tone(render(clip, RATE, [LowShelf(200.0, -4.0)]).samples, RATE)
    low2, high2 = speech_tone(render(clip, RATE, [HighShelf(5000.0, -4.0)]).samples, RATE)
    assert None not in (low0, high0, low1, high1, low2, high2)
    assert low1 < low0 - 2.0 and abs(high1 - high0) < 1.0  # type: ignore[operator]
    assert high2 < high0 - 2.0 and abs(low2 - low0) < 1.0  # type: ignore[operator]


def test_render_is_deterministic_and_leaves_the_input_alone() -> None:
    clip = af.speech_like()
    copy = clip.copy()
    steps = [HighPass(100.0), LowShelf(200.0, -2.0), Gain(3.0)]
    a = render(clip, RATE, steps).samples
    b = render(clip, RATE, steps).samples
    assert np.array_equal(a, b) and np.array_equal(clip, copy)


def test_no_steps_is_the_input() -> None:
    clip = af.speech_like()
    out = render(clip, RATE, [])
    assert np.array_equal(out.samples, clip) and out.gain_db == 0.0 and not out.capped


def test_boosting_shelf_alone_respects_the_peak_limit() -> None:
    clip = af.speech_like(level_dbfs=-14.0)
    assert -3.0 < true_peak_dbtp(clip) < -1.0
    out = render(clip, RATE, [LowShelf(200.0, 6.0)])
    assert out.capped
    assert true_peak_dbtp(out.samples) <= PEAK_LIMIT_DBTP + 0.05


def test_hot_input_is_trimmed() -> None:
    clip = af.speech_like(level_dbfs=-12.0)
    assert true_peak_dbtp(clip) > PEAK_LIMIT_DBTP
    for steps in ([], [Gain(3.0)]):
        out = render(clip, RATE, steps)
        assert out.capped and out.gain_db < 0
        assert true_peak_dbtp(out.samples) <= PEAK_LIMIT_DBTP + 0.05


def test_gain_below_the_cap_is_exact() -> None:
    clip = af.speech_like(level_dbfs=-30.0)
    cut = render(clip, RATE, [Gain(-6.0)])
    assert cut.gain_db == pytest.approx(-6.0) and not cut.capped
    stacked = render(clip, RATE, [Gain(3.0), Gain(3.0)])
    assert stacked.gain_db == pytest.approx(6.0) and not stacked.capped


def test_the_cap_and_the_grader_measure_the_same_true_peak() -> None:
    """One true-peak implementation: a capped preview reads exactly -1 dBTP to analyze."""
    clip = af.speech_like(level_dbfs=-15.0)
    out = render(clip, RATE, [HighShelf(5000.0, 2.0), Gain(20.0)])
    assert out.capped
    assert analyze(out.samples, RATE).true_peak_dbtp == pytest.approx(PEAK_LIMIT_DBTP, abs=1e-6)
    assert true_peak_dbtp(out.samples) == analyze(out.samples, RATE).true_peak_dbtp
