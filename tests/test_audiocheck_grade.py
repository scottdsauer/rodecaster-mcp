"""Per-category grades for the voice check (#95)."""

from __future__ import annotations

import dataclasses

import pytest

from rodecaster_mcp.audiocheck.analyze import Measurements, analyze
from rodecaster_mcp.audiocheck.grade import (
    CategoryGrade,
    ChannelSettings,
    Check,
    grade,
)
from tests import audio_fixtures as af

RATE = af.RATE


def _base() -> Measurements:
    """Hand-built measurements that pass everything; tests vary one field."""
    return Measurements(
        duration_s=8.0,
        rate=RATE,
        integrated_lufs=-16.0,
        true_peak_dbtp=-3.0,
        clipped_fraction=0.0,
        speech_level_dbfs=-14.0,
        noise_floor_dbfs=-70.0,
        hum_db=2.0,
        hum_hz=60,
        low_ratio_db=-8.0,
        high_ratio_db=-13.0,
        echo_score=0.0,
        decay_ms=20.0,
    )


def _check(grades: tuple[CategoryGrade, ...], check_id: str) -> Check:
    return next(c for cat in grades for c in cat.checks if c.id == check_id)


def _by_cat(grades: tuple[CategoryGrade, ...]) -> dict[str, str]:
    return {cat.category: cat.grade for cat in grades}


def test_base_passes_everything() -> None:
    grades = grade(
        _base(),
        ChannelSettings(
            voice_fx=dict.fromkeys(
                ("reverb", "echo", "pitch_shift", "distortion", "robot", "voice_disguise"), False
            )
        ),
    )
    assert _by_cat(grades) == {"level": "pass", "noise": "pass", "tone": "pass", "effects": "pass"}
    assert all(not c.blame for cat in grades for c in cat.checks)


@pytest.mark.parametrize(
    ("lufs", "expected"),
    [
        (-16.0, "pass"),
        (-19.0, "pass"),
        (-13.0, "pass"),
        (-20.0, "warn"),
        (-24.0, "warn"),
        (-24.5, "fail"),
        (-12.0, "warn"),
        (-10.0, "warn"),
        (-9.0, "fail"),
    ],
)
def test_loudness_bands(lufs: float, expected: str) -> None:
    c = _check(grade(dataclasses.replace(_base(), integrated_lufs=lufs)), "loudness")
    assert c.grade == expected


def test_quiet_blames_gain_and_makeup() -> None:
    c = _check(grade(dataclasses.replace(_base(), integrated_lufs=-22.0)), "loudness")
    assert c.blame == ("manual:input gain", "CHANNEL.compressorGain")
    assert "quiet" in c.message


def test_clipping_fails_true_peak_even_with_low_peak_value() -> None:
    m = dataclasses.replace(_base(), clipped_fraction=0.01)
    c = _check(grade(m), "true-peak")
    assert c.grade == "fail"
    assert "CHANNEL.compressorOn" in c.blame
    c_on = _check(grade(m, ChannelSettings(processing={"compressor": True})), "true-peak")
    assert "CHANNEL.compressorOn" not in c_on.blame


@pytest.mark.parametrize(("floor", "expected"), [(-60.0, "pass"), (-55.0, "warn"), (-45.0, "fail")])
def test_noise_floor_bands(floor: float, expected: str) -> None:
    c = _check(grade(dataclasses.replace(_base(), noise_floor_dbfs=floor)), "noise-floor")
    assert c.grade == expected


def test_noise_blames_gate_on_or_threshold() -> None:
    m = dataclasses.replace(_base(), noise_floor_dbfs=-45.0)
    assert _check(grade(m), "noise-floor").blame[0] == "CHANNEL.noiseGateOn"
    gate_on = ChannelSettings(processing={"noise_gate": True})
    assert _check(grade(m, gate_on), "noise-floor").blame[0] == "CHANNEL.noiseGateThreshold"


def test_hum_names_the_frequency() -> None:
    c = _check(grade(dataclasses.replace(_base(), hum_db=25.0, hum_hz=50)), "hum")
    assert c.grade == "fail"
    assert c.message.startswith("50 Hz")
    assert c.blame[0] == "manual:cables and ground loop"


def test_low_end_blames_hpf_switch_or_frequency() -> None:
    m = dataclasses.replace(_base(), low_ratio_db=4.0)
    assert _check(grade(m), "low-end").blame[0] == "CHANNEL.hpfOn"
    hpf_on = ChannelSettings(processing={"hpf": True})
    assert _check(grade(m, hpf_on), "low-end").blame[0] == "CHANNEL.hpfFrequency"


def test_high_end_blames_aphex_only_when_on() -> None:
    m = dataclasses.replace(_base(), high_ratio_db=-4.0)
    assert _check(grade(m), "high-end").blame == ("CHANNEL.eqHighGain",)
    aphex = ChannelSettings(processing={"aphex": True})
    assert _check(grade(m, aphex), "high-end").blame == ("CHANNEL.aphexOn", "CHANNEL.eqHighGain")


@pytest.mark.parametrize(
    ("heard", "on", "expected", "blame"),
    [
        (True, True, "fail", ("EFFECTS_PARAMETERS.reverbOn",)),
        (True, False, "warn", ("manual:room",)),
        (True, None, "warn", ("manual:room", "EFFECTS_PARAMETERS.reverbOn")),
        (False, True, "warn", ("EFFECTS_PARAMETERS.reverbOn",)),
        (False, False, "pass", ()),
    ],
)
def test_reverb_needs_two_signals(
    heard: bool, on: bool | None, expected: str, blame: tuple[str, ...]
) -> None:
    m = dataclasses.replace(_base(), decay_ms=600.0 if heard else 20.0)
    c = _check(grade(m, ChannelSettings(voice_fx={"reverb": on})), "reverb")
    assert (c.grade, c.blame) == (expected, blame)


def test_heard_reverb_never_claims_an_unread_effect_is_off() -> None:
    """Desk test 2026-12-07: a 330 ms tail said "the reverb effect isn't on"
    although voice FX settings can't be read."""
    m = dataclasses.replace(_base(), decay_ms=330.0)
    unknown = _check(grade(m), "reverb")
    assert "isn't on" not in unknown.message and "is off" not in unknown.message
    assert "can't be read" in unknown.message and "room" in unknown.message
    off = _check(grade(m, ChannelSettings(voice_fx={"reverb": False})), "reverb")
    assert "effect is off" in off.message and "room" in off.message


def test_unmeasurable_tail_never_claims_no_reverb() -> None:
    # A long reverb fills the pauses, so the decay can't be measured (decay_ms None).
    m = dataclasses.replace(_base(), decay_ms=None, noise_floor_dbfs=-30.0)
    assert _check(grade(m), "reverb").grade == "skipped"
    on = _check(grade(m, ChannelSettings(voice_fx={"reverb": True})), "reverb")
    assert (on.grade, on.blame) == ("warn", ("EFFECTS_PARAMETERS.reverbOn",))


def test_heavy_reverb_fixture_is_skipped_not_passed() -> None:
    clip = af.add_reverb(af.add_hum(af.speech_like(level_dbfs=-26.0)))
    assert _check(grade(analyze(clip, RATE)), "reverb").grade == "skipped"


def test_echo_without_effect_points_at_a_loop() -> None:
    c = _check(grade(dataclasses.replace(_base(), echo_score=0.4)), "echo")
    assert c.grade == "warn"
    assert "mix-minus" in c.message


def test_settings_only_voice_fx() -> None:
    on = ChannelSettings(voice_fx={"robot": True, "pitch_shift": False})
    c = _check(grade(_base(), on), "voice-fx")
    assert c.grade == "warn"
    assert c.blame == ("EFFECTS_PARAMETERS.robotOn",)
    assert _check(grade(_base()), "voice-fx").grade == "skipped"


def test_no_signal_fails_level_and_skips_tone_and_effects() -> None:
    grades = grade(analyze(af.silent(), RATE))
    assert _by_cat(grades)["level"] == "fail"
    assert _by_cat(grades)["tone"] == "skipped"
    assert _by_cat(grades)["effects"] == "skipped"
    assert "USB mix" in _check(grades, "loudness").message
    assert _check(grades, "noise-floor").grade == "skipped"
    assert _check(grades, "noise-floor").message == "Skipped: no speech in the clip."


def test_category_grade_is_the_worst_check() -> None:
    grades = grade(dataclasses.replace(_base(), true_peak_dbtp=-0.5, integrated_lufs=-30.0))
    assert _by_cat(grades)["level"] == "fail"


# End to end on the synthetic fixtures: each defect lands in its category.


def test_good_fixture_passes() -> None:
    off = ChannelSettings(
        voice_fx=dict.fromkeys(
            ("reverb", "echo", "pitch_shift", "distortion", "robot", "voice_disguise"), False
        )
    )
    grades = grade(analyze(af.good(), RATE), off)
    assert _by_cat(grades) == {"level": "pass", "noise": "pass", "tone": "pass", "effects": "pass"}


@pytest.mark.parametrize(
    ("clip", "check_id", "expected"),
    [
        (lambda: af.add_hum(af.good()), "hum", "fail"),
        (lambda: af.speech_like(level_dbfs=-15.0, low_boost_db=12.0), "low-end", "fail"),
        (lambda: af.speech_like(level_dbfs=-15.0, high_boost_db=12.0), "high-end", "fail"),
        (lambda: af.speech_like(level_dbfs=-15.0, floor_dbfs=-48.0), "noise-floor", "fail"),
        (lambda: af.add_reverb(af.good()), "reverb", "warn"),
        (lambda: af.add_echo(af.good()), "echo", "warn"),
    ],
)
def test_fixture_defects(clip: object, check_id: str, expected: str) -> None:
    assert callable(clip)
    c = _check(grade(analyze(clip(), RATE)), check_id)
    assert c.grade == expected
