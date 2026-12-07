"""Measurements on synthetic voice-like clips (#95).

Expected values were measured on these exact seeded fixtures; the tolerances
leave room for numpy/pyloudnorm version drift, not for a different algorithm.
"""

from __future__ import annotations

import numpy as np
import pyloudnorm
import pytest

from rodecaster_mcp.audiocheck.analyze import (
    FLOOR_DB,
    ClipTooShortError,
    Measurements,
    analyze,
)
from tests import audio_fixtures as af

RATE = af.RATE


@pytest.fixture(scope="module")
def neutral() -> Measurements:
    return analyze(af.speech_like(), RATE)


def test_rejects_short_and_stereo_clips() -> None:
    with pytest.raises(ClipTooShortError):
        analyze(np.zeros(RATE // 2), RATE)
    with pytest.raises(ValueError, match="mono"):
        analyze(np.zeros((RATE * 2, 2)), RATE)


def test_loudness_matches_pyloudnorm(neutral: Measurements) -> None:
    x = af.speech_like()
    assert neutral.integrated_lufs == pytest.approx(
        pyloudnorm.Meter(RATE).integrated_loudness(x), abs=1e-9
    )
    assert neutral.integrated_lufs == pytest.approx(-21.8, abs=0.5)


def test_level_follows_gain() -> None:
    quiet = analyze(af.speech_like(level_dbfs=-34.0), RATE)
    assert quiet.integrated_lufs == pytest.approx(-35.8, abs=0.5)
    assert quiet.true_peak_dbtp == pytest.approx(-21.6, abs=0.5)


def test_neutral_clip_is_clean(neutral: Measurements) -> None:
    assert neutral.has_signal
    assert neutral.true_peak_dbtp == pytest.approx(-7.6, abs=0.5)
    assert neutral.clipped_fraction == 0.0
    assert neutral.noise_floor_dbfs == pytest.approx(-75.0, abs=1.0)
    assert neutral.speech_level_dbfs == pytest.approx(-19.6, abs=0.5)
    assert neutral.hum_db < 5.0
    assert neutral.low_ratio_db == pytest.approx(-8.1, abs=1.0)
    assert neutral.high_ratio_db == pytest.approx(-13.0, abs=1.0)
    assert neutral.echo_score < 0.05
    assert neutral.decay_ms is not None and neutral.decay_ms < 50.0


def test_clipping_is_counted() -> None:
    m = analyze(np.clip(af.speech_like(level_dbfs=-6.0), -1.0, 1.0), RATE)
    assert m.clipped_fraction > 0.0001
    assert m.true_peak_dbtp > 0.0


def test_noise_floor() -> None:
    m = analyze(af.speech_like(floor_dbfs=-48.0), RATE)
    assert m.noise_floor_dbfs == pytest.approx(-48.0, abs=1.0)


@pytest.mark.parametrize("base", [50, 60])
def test_hum_is_found_in_the_pauses(base: int) -> None:
    m = analyze(af.add_hum(af.speech_like(), base=base), RATE)
    assert m.hum_hz == base
    assert m.hum_db > 20.0


def test_low_and_high_boosts_move_the_band_ratios(neutral: Measurements) -> None:
    boomy = analyze(af.speech_like(low_boost_db=12.0), RATE)
    harsh = analyze(af.speech_like(high_boost_db=12.0), RATE)
    assert neutral.low_ratio_db is not None and neutral.high_ratio_db is not None
    assert boomy.low_ratio_db == pytest.approx(neutral.low_ratio_db + 12.0, abs=1.0)
    assert harsh.high_ratio_db == pytest.approx(neutral.high_ratio_db + 12.0, abs=1.0)


def test_reverb_lengthens_the_decay() -> None:
    m = analyze(af.add_reverb(af.speech_like()), RATE)
    assert m.decay_ms is not None and m.decay_ms >= 500.0
    assert m.echo_score < 0.2


def test_decay_is_gated_when_speech_barely_clears_the_floor() -> None:
    m = analyze(af.speech_like(floor_dbfs=-38.0), RATE)
    assert m.has_signal
    assert m.decay_ms is None


def test_echo_shows_in_the_autocorrelation() -> None:
    m = analyze(af.add_echo(af.speech_like()), RATE)
    assert m.echo_score == pytest.approx(0.4, abs=0.05)  # gain / (1 + gain^2)


def test_silence_has_no_signal() -> None:
    m = analyze(af.silent(), RATE)
    assert not m.has_signal
    assert m.integrated_lufs is None
    assert m.low_ratio_db is None and m.high_ratio_db is None
    assert m.decay_ms is None
    assert m.echo_score == 0.0


def test_digital_zero_does_not_crash() -> None:
    m = analyze(np.zeros(2 * RATE), RATE)
    assert m.true_peak_dbtp == FLOOR_DB
    assert not m.has_signal


def test_analysis_is_deterministic() -> None:
    x = af.add_hum(af.speech_like())
    assert analyze(x, RATE) == analyze(x.copy(), RATE)
