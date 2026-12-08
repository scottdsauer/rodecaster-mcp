"""Setting options with rendered previews (voice check phase 3, #95).

Each warn or fail maps to a recipe (spec, phase 3 addendum): loudness -> gain,
heavy low end -> raise the high-pass (10 Hz steps, up to 120 Hz) then a low
shelf, harsh highs -> a high shelf. Noise, hum, reverb and echo can't be
previewed from a processed clip, so they are by-hand advice only. Each preview
is re-graded with the same analyzer and grader, so an option reports measured
grades. Nothing here writes to the console; changes to mapped properties carry
console values, everything else is a by-hand instruction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray

from rodecaster_mcp.audiocheck.analyze import Measurements, analyze, speech_tone
from rodecaster_mcp.audiocheck.grade import (
    CLIP_FAIL_FRACTION,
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


@dataclass(frozen=True)
class Targets:
    lufs: float
    low_db: float
    high_db: float


SMALLEST: Final = Targets(LUFS_PASS[0], LOW_PASS_MAX, HIGH_PASS_MAX)  # -19, -2, -6
FULLER: Final = Targets(TARGET_LUFS, LOW_PASS_MAX - 2.0, HIGH_PASS_MAX - 3.0)  # -16, -4, -9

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


@dataclass(frozen=True)
class _Fix:
    steps: tuple[Step, ...]
    console: tuple[ConsoleChange, ...]
    by_hand: tuple[str, ...]
    words: tuple[str, ...]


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

    def add(kind: Kind, fix: _Fix) -> None:
        options.append(_option(clip, rate, settings, f"option-{len(options) + 1}", kind, fix))

    smallest = _fix(clip, rate, m, settings, model, firmware, SMALLEST)
    base_fix = None
    if smallest.steps:
        add("smallest", smallest)
        base_fix = smallest
        fuller = _fix(clip, rate, m, settings, model, firmware, FULLER)
        if fuller.steps != smallest.steps:
            add("fuller", fuller)
            base_fix = fuller
    add("style", _style(m, base_fix))
    return OptionSet(tuple(options), by_hand_only)


def _option(
    clip: Samples, rate: int, settings: ChannelSettings, option_id: str, kind: Kind, fix: _Fix
) -> Option:
    out = render(clip, rate, fix.steps)
    after = grade(analyze(out.samples, rate), settings)
    summary = "; ".join(fix.words) if fix.words else "no change"
    if out.capped:
        summary += f" (gain held to {out.gain_db:+.1f} dB so peaks stay under -1 dBTP)"
    return Option(
        id=option_id,
        kind=kind,
        summary=summary,
        steps=fix.steps,
        console_changes=fix.console,
        by_hand=fix.by_hand,
        grades_after={cat.category: cat.grade for cat in after},
        capped=out.capped,
        samples=out.samples,
    )


def _fix(
    clip: Samples,
    rate: int,
    m: Measurements,
    s: ChannelSettings,
    model: DeviceModel,
    firmware: str | None,
    t: Targets,
) -> _Fix:
    steps: list[Step] = []
    console: list[ConsoleChange] = []
    by_hand: list[str] = []
    words: list[str] = []

    # Tone first: the gain is measured after the EQ changes the loudness.
    low = m.low_ratio_db
    if low is not None and low > t.low_db:
        hp, low_after = _highpass_for(clip, rate, s, model, firmware, t.low_db)
        if hp is not None:
            steps.append(HighPass(hp))
            words.append(f"high-pass at {hp:.0f} Hz")
            change = _hpf_change(s, model, firmware, hp)
            if change is not None:
                console.append(change)
            else:
                by_hand.append(f"High-pass filter: on, at about {hp:.0f} Hz")
            low = low_after
        if low is not None and low > t.low_db:
            cut = _shelf_cut(t.low_db - low)
            steps.append(LowShelf(LOW_SHELF_HZ, cut))
            words.append(f"low end {cut:+.1f} dB")
            by_hand.append(f"Low EQ: about {cut:+.1f} dB")

    high = m.high_ratio_db
    if high is not None and high > t.high_db:
        cut = _shelf_cut(t.high_db - high)
        steps.append(HighShelf(HIGH_SHELF_HZ, cut))
        words.append(f"highs {cut:+.1f} dB")
        by_hand.append(f"High EQ: about {cut:+.1f} dB")

    # Decide and size the gain on the loudness after the tone steps: cutting
    # lows lowers it, and can push a near-edge take out of the band.
    lufs = m.integrated_lufs
    if lufs is not None and steps:
        lufs = analyze(render(clip, rate, steps).samples, rate).integrated_lufs
    if lufs is not None:
        need = _gain_need(lufs, t)
        if need:
            steps.append(Gain(need))
            words.append(f"level {need:+.1f} dB")
            change, rest = _makeup(s, model, firmware, need)
            if change is not None:
                console.append(change)
            if rest:
                by_hand.append(f"Input gain: about {rest:+.1f} dB")

    return _Fix(tuple(steps), tuple(console), tuple(by_hand), tuple(words))


def _gain_need(lufs: float, t: Targets) -> float:
    """The level change in 0.5 dB steps. Outside the band, the smallest fix goes
    to the nearer edge, rounded toward the band so it lands inside; the fuller
    fix goes to the middle (nearest step) when it is more than 1 dB off."""
    if t is FULLER:
        return round((t.lufs - lufs) * 2) / 2 if abs(lufs - t.lufs) > 1.0 else 0.0
    if lufs < LUFS_PASS[0]:
        return math.ceil((LUFS_PASS[0] - lufs) * 2) / 2
    if lufs > LUFS_PASS[1]:
        return math.floor((LUFS_PASS[1] - lufs) * 2) / 2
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


def _hpf_change(
    s: ChannelSettings, model: DeviceModel, firmware: str | None, hz: float
) -> ConsoleChange | None:
    um = unit_map(model, firmware, "hpfFrequency")
    if um is None:
        return None
    on = s.processing.get("hpf") is True
    return ConsoleChange(
        "hpfFrequency",
        um.unit,
        _screen(s, model, firmware, "hpfFrequency"),
        hz,
        round(um.to_stored(hz), 6),
        um.status,
        None if on else "hpfOn",
    )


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
    )
    return change, round(need - moved, 1)


def _style(m: Measurements, base: _Fix | None) -> _Fix:
    warmer = m.high_ratio_db is not None and m.high_ratio_db > WARMER_ABOVE_DB
    db = -STYLE_SHELF_DB if warmer else STYLE_SHELF_DB
    name = "warmer" if warmer else "brighter"
    steps = (*(base.steps if base else ()), HighShelf(HIGH_SHELF_HZ, db))
    return _Fix(
        steps,
        base.console if base else (),
        (*(base.by_hand if base else ()), f"High EQ: about {db:+.1f} dB ({name})"),
        (*(base.words if base else ()), f"{name} (highs {db:+.1f} dB)"),
    )
