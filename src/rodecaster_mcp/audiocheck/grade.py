"""Grade a voice clip's :class:`Measurements` per category (voice check, #95).

Four categories, each a list of checks graded pass/warn/fail: level, noise,
tone, effects. A non-pass check names the settings most likely to blame:
``CHANNEL.<prop>`` / ``EFFECTS_PARAMETERS.<prop>`` for console properties,
``manual:<what>`` for things only the user can change (input gain knob, room,
cables, mic distance).

**Thresholds are provisional.** They were set against synthetic test signals
and get recalibrated on real recordings from the desk checks (spec, phase 0).

An "effect left on" finding needs **two signals**: a sign in the audio *and*
the effect switched on in the console. A sign in the audio alone is reported as
room sound or a monitoring loop, never as an effect.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from rodecaster_mcp.audiocheck.analyze import Measurements

Grade = Literal["pass", "warn", "fail", "skipped"]
Category = Literal["level", "noise", "tone", "effects"]

GRADE_ORDER: Final[dict[str, int]] = {"skipped": -1, "pass": 0, "warn": 1, "fail": 2}

TARGET_LUFS: Final = -16.0
LUFS_PASS: Final = (-19.0, -13.0)
LUFS_WARN: Final = (-24.0, -10.0)
PEAK_PASS_MAX: Final = -1.0
PEAK_WARN_MAX: Final = 0.0
CLIP_FAIL_FRACTION: Final = 0.0001
NOISE_PASS_MAX: Final = -60.0
NOISE_WARN_MAX: Final = -50.0
HUM_PASS_BELOW: Final = 10.0
HUM_WARN_BELOW: Final = 20.0
LOW_PASS_MAX: Final = -2.0
LOW_WARN_MAX: Final = 2.0
HIGH_PASS_MAX: Final = -6.0
HIGH_WARN_MAX: Final = -2.0
REVERB_DECAY_MS: Final = 250.0
# 0.2 was set on unvoiced synthetic noise. Voiced speech with long vowels scored up
# to about 0.18 with no echo in a review probe, so recalibrate on real takes
# (runbook step 5) before trusting echo warnings.
ECHO_SCORE: Final = 0.2

VOICE_FX: Final[dict[str, str]] = {
    "reverb": "reverbOn",
    "echo": "echoOn",
    "pitch_shift": "pitchShiftOn",
    "distortion": "distortionOn",
    "robot": "robotOn",
    "voice_disguise": "voiceDisguiseOn",
}
"""Voice effect -> EFFECTS_PARAMETERS property (allowlist tier 3)."""

_UNHEARD_FX: Final = ("pitch_shift", "distortion", "robot", "voice_disguise")
"""Effects with no audio detector yet: reported from settings only."""


@dataclass(frozen=True)
class ChannelSettings:
    """The channel's console settings the grader looks at.

    Keys are ``domain.channels.PROCESSORS`` names (``hpf``, ``noise_gate``,
    ``compressor``, ``deesser``, ``aphex``, ``eq``, ``bypass_processing``) and
    :data:`VOICE_FX` names. A missing key or None means unknown.
    """

    processing: Mapping[str, bool | None] = field(default_factory=dict)
    voice_fx: Mapping[str, bool | None] = field(default_factory=dict)
    values: Mapping[str, float | None] = field(default_factory=dict)
    """Stored 0-1 values of mapped amounts (``hpfFrequency``, ``compressorGain``);
    used by the options engine (phase 3), not by grading."""


@dataclass(frozen=True)
class Check:
    id: str
    grade: Grade
    value: float | None
    unit: str
    target: str
    message: str
    blame: tuple[str, ...] = ()


@dataclass(frozen=True)
class CategoryGrade:
    category: Category
    checks: tuple[Check, ...]

    @property
    def grade(self) -> Grade:
        return max((c.grade for c in self.checks), key=GRADE_ORDER.__getitem__, default="skipped")


def grade(m: Measurements, settings: ChannelSettings | None = None) -> tuple[CategoryGrade, ...]:
    s = settings or ChannelSettings()
    return (
        CategoryGrade("level", (_loudness(m), _peak(m, s))),
        CategoryGrade("noise", (_noise_floor(m, s), _hum(m, s))),
        CategoryGrade("tone", (_low(m, s), _high(m, s)) if m.has_signal else (_no_signal("tone"),)),
        CategoryGrade("effects", _effects(m, s) if m.has_signal else (_no_signal("effects"),)),
    )


def _band(value: float, pass_max: float, warn_max: float) -> Grade:
    if value <= pass_max:
        return "pass"
    return "warn" if value <= warn_max else "fail"


def _no_signal(check_id: str) -> Check:
    return Check(check_id, "skipped", None, "", "", "Skipped: no speech in the clip.")


def _loudness(m: Measurements) -> Check:
    target = f"{LUFS_PASS[0]:.0f} to {LUFS_PASS[1]:.0f} LUFS"
    v = m.integrated_lufs
    if v is None or not m.has_signal:
        return Check(
            "loudness",
            "fail",
            v,
            "LUFS",
            target,
            "No measurable speech. Check the channel isn't muted in the USB mix, "
            "and that you're on the right mic.",
            ("CHANNEL.channelOutputMute", "manual:mic and channel choice"),
        )
    if LUFS_PASS[0] <= v <= LUFS_PASS[1]:
        return Check("loudness", "pass", v, "LUFS", target, "Loudness is on target.")
    g: Grade = "warn" if LUFS_WARN[0] <= v <= LUFS_WARN[1] else "fail"
    if v < TARGET_LUFS:
        return Check(
            "loudness",
            g,
            v,
            "LUFS",
            target,
            "Too quiet. Raise the input gain, or the compressor's makeup gain.",
            ("manual:input gain", "CHANNEL.compressorGain"),
        )
    return Check(
        "loudness",
        g,
        v,
        "LUFS",
        target,
        "Too loud. Lower the input gain, or the compressor's makeup gain.",
        ("manual:input gain", "CHANNEL.compressorGain"),
    )


def _peak(m: Measurements, s: ChannelSettings) -> Check:
    target = f"at most {PEAK_PASS_MAX:.0f} dBTP"
    v = m.true_peak_dbtp
    g = _band(v, PEAK_PASS_MAX, PEAK_WARN_MAX)
    if m.clipped_fraction > CLIP_FAIL_FRACTION:
        g = "fail"
    if g == "pass":
        return Check("true-peak", g, v, "dBTP", target, "Peaks have headroom.")
    blame: tuple[str, ...] = ("manual:input gain",)
    if s.processing.get("compressor") is not True:
        blame += ("CHANNEL.compressorOn",)
    clipped = " The audio is clipping." if m.clipped_fraction > CLIP_FAIL_FRACTION else ""
    return Check(
        "true-peak",
        g,
        v,
        "dBTP",
        target,
        f"Peaks are too close to full scale.{clipped} Lower the input gain; a compressor "
        "also catches peaks.",
        blame,
    )


def _noise_floor(m: Measurements, s: ChannelSettings) -> Check:
    target = f"at most {NOISE_PASS_MAX:.0f} dBFS"
    v = m.noise_floor_dbfs
    if not m.has_signal:
        return Check("noise-floor", "skipped", v, "dBFS", target, "Skipped: no speech in the clip.")
    g = _band(v, NOISE_PASS_MAX, NOISE_WARN_MAX)
    if g == "pass":
        return Check("noise-floor", g, v, "dBFS", target, "Quiet between words.")
    gate = (
        "CHANNEL.noiseGateThreshold"
        if s.processing.get("noise_gate") is True
        else "CHANNEL.noiseGateOn"
    )
    return Check(
        "noise-floor",
        g,
        v,
        "dBFS",
        target,
        "Noisy between words. Reduce room noise (fans, computers) or use the noise gate.",
        (gate, "manual:room noise"),
    )


def _hum(m: Measurements, s: ChannelSettings) -> Check:
    target = f"below {HUM_PASS_BELOW:.0f} dB"
    v = m.hum_db
    if v < HUM_PASS_BELOW:
        return Check("hum", "pass", v, "dB", target, "No mains hum.")
    g: Grade = "warn" if v < HUM_WARN_BELOW else "fail"
    blame: tuple[str, ...] = ("manual:cables and ground loop",)
    if s.processing.get("hpf") is not True:
        blame += ("CHANNEL.hpfOn",)
    return Check(
        "hum",
        g,
        v,
        "dB",
        target,
        f"{m.hum_hz} Hz mains hum. Check cables, power and ground loops first; "
        "the high-pass filter only removes part of it.",
        blame,
    )


def _low(m: Measurements, s: ChannelSettings) -> Check:
    target = f"at most {LOW_PASS_MAX:.0f} dB vs mids"
    v = m.low_ratio_db
    assert v is not None  # only called with signal
    g = _band(v, LOW_PASS_MAX, LOW_WARN_MAX)
    if g == "pass":
        return Check("low-end", g, v, "dB", target, "Low end is balanced.")
    hpf = "CHANNEL.hpfFrequency" if s.processing.get("hpf") is True else "CHANNEL.hpfOn"
    return Check(
        "low-end",
        g,
        v,
        "dB",
        target,
        "Muddy or boomy. Use the high-pass filter, cut the low EQ, or move back a "
        "little from the mic.",
        (hpf, "CHANNEL.eqLowGain", "manual:mic distance"),
    )


def _high(m: Measurements, s: ChannelSettings) -> Check:
    target = f"at most {HIGH_PASS_MAX:.0f} dB vs mids"
    v = m.high_ratio_db
    assert v is not None  # only called with signal
    g = _band(v, HIGH_PASS_MAX, HIGH_WARN_MAX)
    if g == "pass":
        return Check("high-end", g, v, "dB", target, "Highs are balanced.")
    blame: tuple[str, ...] = ("CHANNEL.eqHighGain",)
    if s.processing.get("aphex") is True:
        blame = ("CHANNEL.aphexOn", *blame)
    return Check(
        "high-end",
        g,
        v,
        "dB",
        target,
        "Harsh or bright. Cut the high EQ, or turn down the APHEX enhancer if it's on.",
        blame,
    )


def _heard_fx(
    check_id: str,
    fx: str,
    heard: bool,
    value: float | None,
    unit: str,
    target: str,
    s: ChannelSettings,
    sound: str,
    advice: str,
) -> Check:
    """``sound`` names what was heard; ``advice`` says what to do if it's the room.

    Only a setting read as off lets the message rule the effect out; when it
    can't be read (voice FX aren't mapped per channel yet), say so.
    """
    on = s.voice_fx.get(fx)
    prop = f"EFFECTS_PARAMETERS.{VOICE_FX[fx]}"
    name = fx.replace("_", " ")
    if heard and on is True:
        return Check(
            check_id,
            "fail",
            value,
            unit,
            target,
            f"The {name} effect is on and you can hear it. Turn it off unless you meant it.",
            (prop,),
        )
    if heard and on is False:
        return Check(
            check_id,
            "warn",
            value,
            unit,
            target,
            f"{sound}, but the {name} effect is off. {advice}",
            ("manual:room",),
        )
    if heard:
        return Check(
            check_id,
            "warn",
            value,
            unit,
            target,
            f"{sound}. The {name} effect setting can't be read yet, so check it's off; "
            f"if it is, {advice[0].lower()}{advice[1:]}",
            ("manual:room", prop),
        )
    if on is True:
        return Check(
            check_id,
            "warn",
            value,
            unit,
            target,
            f"The {name} effect is switched on but barely audible. Is it meant to be on?",
            (prop,),
        )
    return Check(check_id, "pass", value, unit, target, f"No {name}.")


def _effects(m: Measurements, s: ChannelSettings) -> tuple[Check, ...]:
    target = f"tail under {REVERB_DECAY_MS:.0f} ms"
    if m.decay_ms is None:
        reverb = _unmeasured_reverb(s, target)
    else:
        reverb = _heard_fx(
            "reverb",
            "reverb",
            m.decay_ms >= REVERB_DECAY_MS,
            m.decay_ms,
            "ms",
            target,
            s,
            "A reverb-like tail",
            "It's probably the room: soft furnishings or moving closer to the mic help.",
        )
    echo = _heard_fx(
        "echo",
        "echo",
        m.echo_score >= ECHO_SCORE,
        m.echo_score,
        "",
        f"score under {ECHO_SCORE}",
        s,
        "A repeat like an echo",
        "Check for a speaker or call feeding back into the mic (mix-minus).",
    )
    return (reverb, echo, _unheard_fx(s))


def _unmeasured_reverb(s: ChannelSettings, target: str) -> Check:
    # The tail can't be measured when the pauses are within 20 dB of the speech.
    # A long reverb causes exactly that (it fills the pauses), so never say "no
    # reverb" here.
    if s.voice_fx.get("reverb") is True:
        return Check(
            "reverb",
            "warn",
            None,
            "ms",
            target,
            "The reverb effect is switched on. Its tail couldn't be measured over the "
            "sound between words. Is it meant to be on?",
            ("EFFECTS_PARAMETERS.reverbOn",),
        )
    return Check(
        "reverb",
        "skipped",
        None,
        "ms",
        target,
        "Couldn't measure a reverb tail: too much sound between words (noise or reverb).",
    )


def _unheard_fx(s: ChannelSettings) -> Check:
    states = {fx: s.voice_fx.get(fx) for fx in _UNHEARD_FX}
    on = [fx for fx, v in states.items() if v is True]
    if on:
        names = ", ".join(fx.replace("_", " ") for fx in on)
        return Check(
            "voice-fx",
            "warn",
            None,
            "",
            "all off",
            f"Switched on in the console: {names}. Not checked in the audio; is it meant to be on?",
            tuple(f"EFFECTS_PARAMETERS.{VOICE_FX[fx]}" for fx in on),
        )
    if all(v is None for v in states.values()):
        return Check("voice-fx", "skipped", None, "", "all off", "Settings unknown.")
    return Check("voice-fx", "pass", None, "", "all off", "No voice effects on.")
