"""Setting options with rendered previews (voice check phase 3, #95).

Each warn or fail maps to a recipe (spec, phase 3 addendum): loudness -> gain,
heavy low end -> raise the high-pass (10 Hz steps, up to 120 Hz) then a low
shelf, harsh highs -> a high shelf. Noise, hum, reverb and echo can't be
previewed from a processed clip, so they are by-hand advice only. Each preview
is re-graded with the same analyzer and grader, so an option reports measured
grades. The gain advice is sized after the render, from the gain the preview
actually applied: when the -1 dBTP cap holds a boost back, the option says so and
advises only what it previewed. Nothing here writes to the console; changes to
mapped properties carry console values, everything else is a by-hand instruction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray

from rodecaster_mcp.audiocheck.analyze import Measurements, analyze, speech_tone
from rodecaster_mcp.audiocheck.grade import (
    CLIP_FAIL_FRACTION,
    GRADE_ORDER,
    HIGH_PASS_MAX,
    LOW_PASS_MAX,
    LUFS_PASS,
    TARGET_LUFS,
    CategoryGrade,
    ChannelSettings,
    grade,
)
from rodecaster_mcp.audiocheck.render import (
    Gain,
    HighPass,
    HighShelf,
    LowShelf,
    Step,
    render,
)
from rodecaster_mcp.audiocheck.units import MapStatus, unit_map
from rodecaster_mcp.model.capabilities import DeviceModel

Samples = NDArray[np.float64]
Kind = Literal["smallest", "fuller", "style"]


OPTION1_MARGIN_DB: Final = 0.5
"""How far inside each pass band option 1 aims. The preview is slightly
optimistic (a stacked high-pass cuts a little more than moving the console's one
filter; a compressor holds back part of an input gain boost), so aiming exactly
at the edge could land just outside it on the console."""


@dataclass(frozen=True)
class Targets:
    lufs: float
    """Aim for a level change; the smallest fix aims inside the nearer edge."""
    low_db: float
    """Aim for the low end."""
    high_db: float
    """Aim for the highs."""
    low_above: float
    """Act on the low end when it is above this."""
    high_above: float
    """Act on the highs when they are above this."""


SMALLEST: Final = Targets(  # act at the band edge (-2, -6), aim 0.5 dB inside
    LUFS_PASS[0] + OPTION1_MARGIN_DB,
    LOW_PASS_MAX - OPTION1_MARGIN_DB,
    HIGH_PASS_MAX - OPTION1_MARGIN_DB,
    LOW_PASS_MAX,
    HIGH_PASS_MAX,
)
FULLER: Final = Targets(  # -16, -4, -9
    TARGET_LUFS,
    LOW_PASS_MAX - 2.0,
    HIGH_PASS_MAX - 3.0,
    LOW_PASS_MAX - 2.0,
    HIGH_PASS_MAX - 3.0,
)

HPF_STEP_HZ: Final = 10.0
HPF_MAX_HZ: Final = 120.0
HPF_START_HZ: Final = 80.0
"""First corner tried when the console's HPF is off or its value is unmapped."""
LOW_SHELF_HZ: Final = 200.0
HIGH_SHELF_HZ: Final = 5000.0
SHELF_MAX_CUT_DB: Final = -9.0
STYLE_SHELF_DB: Final = 2.0
WARMER_ABOVE_DB: Final = -12.0
_BY_HAND_ONLY_CHECKS: Final = ("noise-floor", "hum", "reverb", "echo")


@dataclass(frozen=True)
class ConsoleChange:
    property: str
    unit: str
    from_screen: float | None
    to_screen: float
    to_stored: float
    status: MapStatus
    turn_on: str | None = None
    """A processing switch that must be on first (``hpfOn``)."""
    screen: str | None = None
    """Where it is on the console screen, e.g. ``COMPELLOR > Gain``."""


@dataclass(frozen=True)
class Option:
    id: str
    kind: Kind
    summary: str
    steps: tuple[Step, ...]
    console_changes: tuple[ConsoleChange, ...]
    by_hand: tuple[str, ...]
    grades_after: dict[str, str]
    capped: bool
    samples: Samples


@dataclass(frozen=True)
class OptionSet:
    options: tuple[Option, ...]
    by_hand_only: tuple[str, ...]
    no_options_reason: str | None = None


PEAK_CONTROL_NOTE: Final = (
    "More level needs peak control first: the loudest peaks would pass -1 dBTP. Move back "
    "slightly from loud moments or let the compressor (COMPELLOR) work harder"
)
PEAK_NOTE_MIN_SHORTFALL_DB: Final = 1.0
"""A capped level that stops short by less than this needs no peak-control note."""
CLIPPED_PEAKS_NOTE: Final = (
    "Some peaks hit the top; lower the input gain a little before adding level"
)
COMPRESSOR_CAVEAT: Final = (
    "The compressor (COMPELLOR on the console screen) holds back part of an input "
    "gain boost, so the level can come up a few dB short of this; record again to "
    "confirm"
)
GATE_NOTE: Final = (
    "Noise gate (NOISE GATE > Threshold): raise it by about {db:+.1f} dB too. More "
    "input gain also lifts room noise, which can open the gate between words"
)


@dataclass(frozen=True)
class _Plan:
    """What an option asks for, before its preview is rendered. The gain advice is
    only sized after the render, from the gain the preview actually applied."""

    hpf_hz: float | None = None
    low_shelf_db: float | None = None
    high_shelf_db: float | None = None
    """The fix's high shelf, without the style part."""
    style: tuple[str, float] | None = None
    """``(name, dB)`` of the style shelf, merged into the one high shelf."""
    gain_db: float = 0.0
    """The level change asked for."""
    boost_withheld: bool = False
    """A boost was wanted, but the clip has clipped samples."""

    @property
    def wants_change(self) -> bool:
        return bool(self.tone_steps() or self.gain_db or self.boost_withheld)

    def tone_steps(self) -> tuple[Step, ...]:
        steps: list[Step] = []
        if self.hpf_hz is not None:
            steps.append(HighPass(self.hpf_hz))
        if self.low_shelf_db is not None:
            steps.append(LowShelf(LOW_SHELF_HZ, self.low_shelf_db))
        high = (self.high_shelf_db or 0.0) + (self.style[1] if self.style else 0.0)
        if self.high_shelf_db is not None or self.style is not None:
            steps.append(HighShelf(HIGH_SHELF_HZ, high))
        return tuple(steps)


def build_options(
    clip: Samples,
    rate: int,
    m: Measurements,
    grades: tuple[CategoryGrade, ...],
    settings: ChannelSettings,
    model: DeviceModel,
    firmware: str | None,
) -> OptionSet:
    by_hand_only = tuple(
        c.message
        for cat in grades
        for c in cat.checks
        if c.id in _BY_HAND_ONLY_CHECKS and c.grade in ("warn", "fail")
    )
    if not m.has_signal or m.integrated_lufs is None:
        return OptionSet((), by_hand_only, "no measurable speech, so there is nothing to tune")
    if m.clipped_fraction > CLIP_FAIL_FRACTION:  # the grader's definition
        return OptionSet(
            (),
            by_hand_only,
            "the recording clipped: lower the input gain and record again before tuning",
        )

    options: list[Option] = []

    def make(kind: Kind, plan: _Plan) -> Option:
        return _option(
            clip, rate, settings, model, firmware, f"option-{len(options) + 1}", kind, plan
        )

    smallest = _plan(clip, rate, m, settings, model, firmware, SMALLEST)
    base: _Plan | None = None
    if smallest.wants_change:
        one = make("smallest", smallest)
        options.append(one)
        base = smallest
        fuller = _plan(clip, rate, m, settings, model, firmware, FULLER)
        if fuller != smallest:
            two = make("fuller", fuller)
            # After capping, a fuller fix can preview exactly what option 1 does, or
            # worse (desk test: both capped, the extra low cut made it quieter).
            if (two.steps, two.by_hand) != (one.steps, one.by_hand) and not _grades_worse(
                two.grades_after, one.grades_after
            ):
                options.append(two)
                base = fuller
    options.append(make("style", _style(m, base)))
    return OptionSet(tuple(options), by_hand_only)


_TARGETED: Final = ("level", "tone")
"""Categories the recipes aim at; noise and effects only change as side effects."""


def _grades_worse(a: dict[str, str], b: dict[str, str]) -> bool:
    """Whether ``a`` grades worse than ``b`` on a category the recipes target."""
    return any(GRADE_ORDER[a[c]] > GRADE_ORDER[b[c]] for c in _TARGETED if c in a and c in b)


def _option(
    clip: Samples,
    rate: int,
    s: ChannelSettings,
    model: DeviceModel,
    firmware: str | None,
    option_id: str,
    kind: Kind,
    plan: _Plan,
) -> Option:
    tone = plan.tone_steps()
    asked = plan.gain_db
    out = render(clip, rate, (*tone, Gain(asked)) if asked else tone)
    capped = out.capped
    applied = asked
    short = asked > 0 and capped
    if short:
        # The cap applies to the total gain after the filters. Size the advice from
        # what the preview applied (rounded down, so it stays under the limit) and
        # render that exactly, so the steps, the audio and the advice agree.
        applied = max(math.floor(out.gain_db * 10) / 10, 0.0)
        out = render(clip, rate, (*tone, Gain(applied)) if applied else tone)
    steps = (*tone, Gain(applied)) if applied else tone

    console: list[ConsoleChange] = []
    by_hand: list[str] = []
    words: list[str] = []
    if plan.hpf_hz is not None:
        hz = plan.hpf_hz
        words.append(f"high-pass at {hz:.0f} Hz")
        change, line = _hpf_advice(s, model, firmware, hz)
        if change is not None:
            console.append(change)
        if line is not None:
            by_hand.append(line)
    if plan.low_shelf_db is not None:
        words.append(f"low end {plan.low_shelf_db:+.1f} dB")
        by_hand.append(f"Low EQ: about {plan.low_shelf_db:+.1f} dB")
    shelf = next((st for st in tone if isinstance(st, HighShelf)), None)
    if shelf is not None:
        # One High EQ instruction: the fix and the style add up on the one knob.
        if plan.style is None:
            words.append(f"highs {shelf.db:+.1f} dB")
            by_hand.append(f"High EQ: about {shelf.db:+.1f} dB")
        elif plan.high_shelf_db is None:
            words.append(f"{plan.style[0]} (highs {shelf.db:+.1f} dB)")
            by_hand.append(f"High EQ: about {shelf.db:+.1f} dB ({plan.style[0]})")
        else:
            note = f"(includes {plan.style[1]:+.1f} dB {plan.style[0]})"
            words.append(f"highs {shelf.db:+.1f} dB {note}")
            by_hand.append(f"High EQ: about {shelf.db:+.1f} dB {note}")

    if applied:
        words.append(f"level {applied:+.1f} dB")
        change, rest = _makeup(s, model, firmware, applied)
        if change is not None:
            console.append(change)
        if rest:
            by_hand.append(f"Input gain: about {rest:+.1f} dB")
            if rest > 0 and s.processing.get("compressor") is True:
                by_hand.append(COMPRESSOR_CAVEAT)
            if rest > 0 and s.processing.get("noise_gate") is True:
                # Desk test 2026-12-08: +3 dB input opened the gate on room noise
                # (floor -73 -> -53 dBFS), which no processed-clip preview can show.
                by_hand.append(GATE_NOTE.format(db=rest))
    elif short:
        words.append("level unchanged")
    if short and asked - applied >= PEAK_NOTE_MIN_SHORTFALL_DB:
        by_hand.append(PEAK_CONTROL_NOTE)
    if plan.boost_withheld:
        words.append("no level boost: some peaks hit the top")
        by_hand.append(CLIPPED_PEAKS_NOTE)

    summary = "; ".join(words) if words else "no change"
    if short:
        summary += (
            f" (gain held short of the {asked:+.1f} dB asked for: the level stops short "
            "because the loudest peaks would pass -1 dBTP)"
        )
    elif capped:
        summary += " (trimmed to keep peaks under -1 dBTP)"
    after = grade(analyze(out.samples, rate), s)
    return Option(
        id=option_id,
        kind=kind,
        summary=summary,
        steps=steps,
        console_changes=tuple(console),
        by_hand=tuple(by_hand),
        grades_after={cat.category: cat.grade for cat in after},
        capped=capped,
        samples=out.samples,
    )


def _plan(
    clip: Samples,
    rate: int,
    m: Measurements,
    s: ChannelSettings,
    model: DeviceModel,
    firmware: str | None,
    t: Targets,
) -> _Plan:
    hpf: float | None = None
    low_shelf: float | None = None
    high_shelf: float | None = None

    # Tone first: the gain is measured after the EQ changes the loudness.
    low = m.low_ratio_db
    if low is not None and low > t.low_above:
        hpf, low_after = _highpass_for(clip, rate, s, model, firmware, t.low_db)
        if hpf is not None:
            low = low_after
        if low is not None and low > t.low_db:
            low_shelf = _shelf_cut(t.low_db - low)

    high = m.high_ratio_db
    if high is not None and high > t.high_above:
        high_shelf = _shelf_cut(t.high_db - high)

    tone = _Plan(hpf, low_shelf, high_shelf).tone_steps()
    # Decide and size the gain on the loudness after the tone steps: cutting
    # lows lowers it, and can push a near-edge take out of the band.
    lufs = m.integrated_lufs
    if lufs is not None and tone:
        lufs = analyze(render(clip, rate, tone).samples, rate).integrated_lufs
    need = _gain_need(lufs, t) if lufs is not None else 0.0
    withheld = need > 0 and m.clipped_fraction > 0
    if withheld:  # never boost a clip with clipped samples, even below the fail line
        need = 0.0
    return _Plan(hpf, low_shelf, high_shelf, None, need, withheld)


def _gain_need(lufs: float, t: Targets) -> float:
    """The level change in 0.5 dB steps. Outside the band, the smallest fix aims
    :data:`OPTION1_MARGIN_DB` inside the nearer edge (-18.5 or -13.5 LUFS),
    rounded toward the band; the fuller fix goes to the middle (nearest step)
    when it is more than 1 dB off."""
    if t is FULLER:
        return round((t.lufs - lufs) * 2) / 2 if abs(lufs - t.lufs) > 1.0 else 0.0
    if lufs < LUFS_PASS[0]:
        return math.ceil((LUFS_PASS[0] + OPTION1_MARGIN_DB - lufs) * 2) / 2
    if lufs > LUFS_PASS[1]:
        return math.floor((LUFS_PASS[1] - OPTION1_MARGIN_DB - lufs) * 2) / 2
    return 0.0


def _shelf_cut(excess_db: float) -> float:
    """A cut in 0.5 dB steps, rounded toward more cut so a small excess never
    rounds to a 0 dB no-op, and no deeper than :data:`SHELF_MAX_CUT_DB`."""
    return max(math.floor(excess_db * 2) / 2, SHELF_MAX_CUT_DB)


def _highpass_for(
    clip: Samples,
    rate: int,
    s: ChannelSettings,
    model: DeviceModel,
    firmware: str | None,
    target_db: float,
) -> tuple[float | None, float | None]:
    """The lowest 10 Hz step (up to 120 Hz) that brings the low end to the target,
    or 120 Hz if none does; with the low ratio measured on that render.

    The search starts at the first step strictly above the console's corner
    (rounded to 1 Hz first: a stored 70 Hz reads back as 69.99995 Hz), or at
    80 Hz when the HPF is off or its corner is unmapped or unknown; at 120 Hz
    or above there is no step left. The preview stacks a second high-pass on
    the already-filtered clip, an approximation steeper than moving the
    console's one filter."""
    current = _screen(s, model, firmware, "hpfFrequency") if s.processing.get("hpf") else None
    start = HPF_START_HZ if current is None else (round(current) // HPF_STEP_HZ + 1) * HPF_STEP_HZ
    best: tuple[float | None, float | None] = (None, None)
    hz = start
    while hz <= HPF_MAX_HZ:
        low, _ = speech_tone(render(clip, rate, [HighPass(hz)]).samples, rate)
        best = (hz, low)
        if low is not None and low <= target_db:
            break
        hz += HPF_STEP_HZ
    return best


def _screen(
    s: ChannelSettings, model: DeviceModel, firmware: str | None, prop: str
) -> float | None:
    um = unit_map(model, firmware, prop)
    stored = s.values.get(prop)
    return None if um is None or stored is None else um.to_screen(stored)


def _hpf_advice(
    s: ChannelSettings, model: DeviceModel, firmware: str | None, hz: float
) -> tuple[ConsoleChange | None, str | None]:
    """A console value for the HPF corner when it is mapped and the current one is
    known (or the HPF is off); otherwise a by-hand line. With the HPF on and its
    corner unknown, the line only raises it: the search started at 80 Hz, which
    could be below a corner already set higher."""
    on = s.processing.get("hpf") is True
    current = _screen(s, model, firmware, "hpfFrequency")
    if on and current is None:
        return None, f"High-pass filter: raise it to at least about {hz:.0f} Hz if it's set lower"
    um = unit_map(model, firmware, "hpfFrequency")
    if um is None:
        return None, f"High-pass filter: on, at about {hz:.0f} Hz"
    change = ConsoleChange(
        "hpfFrequency",
        um.unit,
        current,
        hz,
        round(um.to_stored(hz), 6),
        um.status,
        None if on else "hpfOn",
        um.screen,
    )
    return change, None


def _makeup(
    s: ChannelSettings, model: DeviceModel, firmware: str | None, need: float
) -> tuple[ConsoleChange | None, float]:
    """Split a gain change into makeup gain (only with the compressor on and a
    mapped value) and the rest, by hand at the input gain."""
    um = unit_map(model, firmware, "compressorGain")
    now = _screen(s, model, firmware, "compressorGain")
    if um is None or now is None or s.processing.get("compressor") is not True:
        return None, need
    # One move feeds both halves, so makeup + input gain add up to the need.
    moved = round(min(max(now + need, um.lo), um.hi) - now, 1)
    if not moved:
        return None, need
    to = now + moved
    change = ConsoleChange(
        "compressorGain",
        um.unit,
        round(now, 1),
        round(to, 1),
        round(um.to_stored(to), 6),
        um.status,
        screen=um.screen,
    )
    return change, round(need - moved, 1)


def _style(m: Measurements, base: _Plan | None) -> _Plan:
    warmer = m.high_ratio_db is not None and m.high_ratio_db > WARMER_ABOVE_DB
    db = -STYLE_SHELF_DB if warmer else STYLE_SHELF_DB
    name = "warmer" if warmer else "brighter"
    return replace(base or _Plan(), style=(name, db))
