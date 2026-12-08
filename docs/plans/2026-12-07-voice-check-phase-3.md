# Voice check phase 3: options and previews, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `record_voice_check` also returns up to three setting options, each with a rendered preview clip that `play_clip` can play, built from the processed clip with add/cut DSP and re-graded on the preview.

**Architecture:** Three new pure modules in `src/rodecaster_mcp/audiocheck/`: `units.py` (stored 0–1 ↔ screen units, Duo 1.7.7), `render.py` (gain, high-pass, shelves with `scipy.signal` biquads, −1 dBTP cap), and `options.py` (recipes per finding → `OptionSet`, each preview re-run through `analyze` + `grade`). `service.record_voice_check` builds the options and stores every clip in the session; the handler and schemas expose them; `play_clip` accepts option ids.

**Tech Stack:** Python 3.12, numpy, scipy (`signal.sosfilt`, `resample_poly`), pyloudnorm, pytest, the existing MCP server (mcp 2.x).

**Spec:** `docs/specs/2026-12-07-voice-check-design.md`, section "Phase 3 addendum".

## Global Constraints

- Previews come from the processed strip track only, and only add or cut: gain, high-pass, low shelf, high shelf. Gate, compressor, de-esser and APHEX changes are never previewed or suggested.
- Nothing is written to the console in phase 3. No new mutating tool; options carry console values and by-hand instructions only.
- Unit maps: Duo 1.7.7 only. `hpfFrequency` skew 0.5, 20–200 Hz, `verified`; `compressorGain` linear 0–9 dB, `fit`. Everything else is unmapped → by hand.
- Makeup gain is suggested only when the compressor is already on (`processing["compressor"] is True`) and `compressorGain` is mapped; otherwise all gain is "by hand: input gain about ±N dB".
- Low end: raise the HPF in 10 Hz steps up to 120 Hz, then a low shelf at 200 Hz for what's left. Highs: high shelf at 5 kHz.
- Option 1 targets the edge of each pass band (−19 LUFS, low end −2 dB, highs −6 dB); option 2 the middle (−16 LUFS, low end −4 dB, highs −9 dB), offered only if it differs from option 1; option 3 style: "warmer" (high shelf −2 dB) if highs are above −12 dB vs mids, else "brighter" (+2 dB), on top of option 2 (or option 1, or the baseline).
- No options for a clip with no signal or a clipped clip (`clipped_fraction >= CLIP_FAIL_FRACTION`); say why. A clipped clip is never boosted.
- Previews are never louder than −1 dBTP; a reduced gain reports `capped`.
- Every preview is re-graded once with `analyze` + `grade`; the option reports those measured grades.
- Clips stay in memory only (existing session rules). Tools never return audio bytes.
- `numpy`, `scipy`, `pyloudnorm`, `sounddevice` are never imported by the server at import time or in `build_server` (`tests/test_no_hardware.py`). `audiocheck` modules may import them at module level; only `voicecheck_handlers.py` must import `audiocheck` lazily.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Checks before every commit: `uv run ruff format src tests && uv run ruff check src tests && uv run mypy src && uv run pytest -q`.

## File structure

| File | Change |
|---|---|
| `src/rodecaster_mcp/audiocheck/units.py` | Create: `UnitMap`, `unit_map()` |
| `src/rodecaster_mcp/audiocheck/render.py` | Create: steps, `render()`, `Rendered` |
| `src/rodecaster_mcp/audiocheck/analyze.py` | Add public `speech_tone()` (refactor of the existing tone code) |
| `src/rodecaster_mcp/audiocheck/grade.py` | `ChannelSettings.values` |
| `src/rodecaster_mcp/audiocheck/options.py` | Create: recipes, `Option`, `OptionSet`, `build_options()` |
| `src/rodecaster_mcp/audiocheck/session.py` | `create()` takes a dict of clips; drop `CLIPS` |
| `src/rodecaster_mcp/audiocheck/service.py` | Build options; store all clips; `VoiceCheck.options` |
| `src/rodecaster_mcp/voicecheck_handlers.py` | Read firmware + values; map options to schemas |
| `src/rodecaster_mcp/schemas.py` | `ConsoleChangeOut`, `VoiceCheckOptionOut`; new `VoiceCheckOut` fields |
| `src/rodecaster_mcp/server.py` | `play_clip(clip: str)`; prompt steps 4–5 |
| `pyproject.toml` | `scipy>=1.11` in the `audio` extra; mypy override for `scipy.*` |
| `tests/test_audiocheck_units.py`, `tests/test_audiocheck_render.py`, `tests/test_audiocheck_options.py` | Create |
| `tests/test_voice_check_tools.py` | Options in the tool output; play an option; `keep` saves all |
| `STATUS.md` | Entry |

---

### Task 1: Unit map

**Files:**
- Create: `src/rodecaster_mcp/audiocheck/units.py`
- Test: `tests/test_audiocheck_units.py`

**Interfaces:**
- Produces: `MapStatus = Literal["verified", "fit"]`; `UnitMap(name, unit, lo, hi, skew, status)` with `to_screen(stored) -> float`, `to_stored(screen) -> float`; `unit_map(model: DeviceModel, firmware: str | None, prop: str) -> UnitMap | None`.

- [ ] **Step 1: Write the failing test**

```python
"""Unit maps for processing amounts (voice check phase 3, DUO-PROTOCOL §9.3)."""

from __future__ import annotations

import pytest

from rodecaster_mcp.audiocheck.units import unit_map
from rodecaster_mcp.model.capabilities import DeviceModel

DUO = DeviceModel.DUO


@pytest.mark.parametrize(
    ("prop", "screen", "stored"),
    [
        ("hpfFrequency", 70.0, 0.527046),
        ("hpfFrequency", 100.0, 0.666667),
        ("compressorGain", 2.1, 0.233333),
        ("compressorGain", 9.0, 1.0),
    ],
)
def test_h21_points_round_trip(prop: str, screen: float, stored: float) -> None:
    m = unit_map(DUO, "1.7.7", prop)
    assert m is not None
    assert m.to_stored(screen) == pytest.approx(stored, abs=1e-5)
    assert m.to_screen(stored) == pytest.approx(screen, abs=0.01)


def test_status_and_clamping() -> None:
    hpf = unit_map(DUO, "1.7.7", "hpfFrequency")
    gain = unit_map(DUO, "1.7.7", "compressorGain")
    assert hpf is not None and gain is not None
    assert (hpf.status, hpf.unit, gain.status, gain.unit) == ("verified", "Hz", "fit", "dB")
    assert hpf.to_stored(500.0) == 1.0 and hpf.to_screen(-1.0) == 20.0


@pytest.mark.parametrize(
    ("model", "firmware", "prop"),
    [
        (DUO, "1.7.7", "eqLowGain"),
        (DUO, "1.7.4", "hpfFrequency"),
        (DUO, None, "hpfFrequency"),
        (DeviceModel.PRO2, "1.8.0", "hpfFrequency"),
    ],
)
def test_unmapped_is_none(model: DeviceModel, firmware: str | None, prop: str) -> None:
    assert unit_map(model, firmware, prop) is None
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_audiocheck_units.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rodecaster_mcp.audiocheck.units'`

- [ ] **Step 3: Write the implementation**

```python
"""Stored 0-1 values <-> screen units for processing amounts (voice check, #95).

From the H21 desk session (``docs/DUO-PROTOCOL.md`` §9.3). Most ranges are JUCE
``NormalisableRange`` with skew 0.5: ``stored = ((value - lo) / (hi - lo)) ** skew``.
Only properties whose map fits the desk points are here; anything else is
unmapped, and the voice check turns a change to it into a by-hand instruction.
Pure data; no numpy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from rodecaster_mcp.model.capabilities import DeviceModel

MapStatus = Literal["verified", "fit"]
"""verified: a prediction was checked on the console; fit: exact fit to one desk point."""


@dataclass(frozen=True)
class UnitMap:
    name: str
    unit: str
    lo: float
    hi: float
    skew: float
    status: MapStatus

    def to_screen(self, stored: float) -> float:
        s = min(max(stored, 0.0), 1.0)
        return self.lo + (self.hi - self.lo) * s ** (1.0 / self.skew)

    def to_stored(self, screen: float) -> float:
        v = min(max(screen, self.lo), self.hi)
        return float(((v - self.lo) / (self.hi - self.lo)) ** self.skew)


_DUO_177: Final = {
    m.name: m
    for m in (
        UnitMap("hpfFrequency", "Hz", 20.0, 200.0, 0.5, "verified"),
        UnitMap("compressorGain", "dB", 0.0, 9.0, 1.0, "fit"),
    )
}
_MAPS: Final[dict[tuple[DeviceModel, str], dict[str, UnitMap]]] = {
    (DeviceModel.DUO, "1.7.7"): _DUO_177,
}


def unit_map(model: DeviceModel, firmware: str | None, prop: str) -> UnitMap | None:
    if firmware is None:
        return None
    return _MAPS.get((model, firmware), {}).get(prop)
```

- [ ] **Step 4: Run it to verify it passes**

Run: `uv run pytest tests/test_audiocheck_units.py -q`
Expected: 9 passed

- [ ] **Step 5: Commit**

```bash
git add src/rodecaster_mcp/audiocheck/units.py tests/test_audiocheck_units.py
git commit -m "voice check: unit map for hpfFrequency and compressorGain (Duo 1.7.7)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Renderer

**Files:**
- Create: `src/rodecaster_mcp/audiocheck/render.py`
- Modify: `src/rodecaster_mcp/audiocheck/analyze.py` (public `speech_tone`)
- Modify: `pyproject.toml` (`scipy>=1.11` in `audio`; mypy override module list gains `"scipy.*"`)
- Test: `tests/test_audiocheck_render.py`

**Interfaces:**
- Produces: `Gain(db)`, `HighPass(hz)`, `LowShelf(hz, db)`, `HighShelf(hz, db)` (frozen dataclasses), `Step = Gain | HighPass | LowShelf | HighShelf`, `PEAK_LIMIT_DBTP = -1.0`, `Rendered(samples, gain_db, capped)`, `render(samples, rate, steps) -> Rendered`, `true_peak_dbtp(samples) -> float`.
- Produces in `analyze.py`: `speech_tone(samples, rate) -> tuple[float | None, float | None]`: the same `(low_ratio_db, high_ratio_db)` `analyze` reports, on speech frames; `(None, None)` without signal.

- [ ] **Step 1: Write the failing test**

```python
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
    clip = af.speech_like(level_dbfs=-12.0)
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
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_audiocheck_render.py -q`
Expected: FAIL, `ImportError: cannot import name 'speech_tone'`

- [ ] **Step 3: Add `speech_tone` to `analyze.py`**

In `analyze()`, replace:

```python
    low: float | None = None
    high: float | None = None
    if has_signal:
        loud = blocks[rms >= np.percentile(rms, 90) / 10 ** (_SPEECH_BELOW_P90_DB / 20)]
        low, high = _tone(loud.ravel(), rate)
```

with:

```python
    low, high = _speech_tone(blocks, rms, rate) if has_signal else (None, None)
```

and add, after `analyze()`:

```python
def speech_tone(samples: Samples, rate: int) -> tuple[float | None, float | None]:
    """``(low_ratio_db, high_ratio_db)`` exactly as :func:`analyze` measures them,
    without the rest; ``(None, None)`` when there is no signal."""
    x = np.asarray(samples, dtype=np.float64)
    blocks = _blocks(x, rate, _FRAME_MS)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    if _amp_db(float(np.percentile(rms, 90))) <= SILENCE_DBFS:
        return None, None
    return _speech_tone(blocks, rms, rate)


def _speech_tone(blocks: Samples, rms: Samples, rate: int) -> tuple[float, float]:
    loud = blocks[rms >= np.percentile(rms, 90) / 10 ** (_SPEECH_BELOW_P90_DB / 20)]
    return _tone(loud.ravel(), rate)
```

- [ ] **Step 4: Write `render.py`**

```python
"""Render a preview of a setting option from the processed clip (voice check, #95).

Phase 3 previews only add or cut (spec, phase 3 addendum): gain, a 12 dB/oct
high-pass, and low/high shelves, as RBJ-cookbook biquads. Compression, gate,
de-esser and APHEX can't be undone from a processed clip, so they are never
modelled. A stacked high-pass on a clip the console already high-passed is an
approximation (steeper below the old corner); good enough to hear the change.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray
from scipy import signal

Samples = NDArray[np.float64]

PEAK_LIMIT_DBTP: Final = -1.0
_Q_BUTTERWORTH: Final = 1.0 / math.sqrt(2.0)


@dataclass(frozen=True)
class Gain:
    db: float


@dataclass(frozen=True)
class HighPass:
    hz: float


@dataclass(frozen=True)
class LowShelf:
    hz: float
    db: float


@dataclass(frozen=True)
class HighShelf:
    hz: float
    db: float


Step = Gain | HighPass | LowShelf | HighShelf


@dataclass(frozen=True)
class Rendered:
    samples: Samples
    gain_db: float
    """The gain actually applied (after the peak cap)."""
    capped: bool


def true_peak_dbtp(samples: Samples) -> float:
    x = np.asarray(samples, dtype=np.float64)
    up = signal.resample_poly(x, 4, 1)
    peak = max(float(np.max(np.abs(up), initial=0.0)), float(np.max(np.abs(x), initial=0.0)))
    return 20.0 * math.log10(max(peak, 1e-12))


def render(samples: Samples, rate: int, steps: Sequence[Step]) -> Rendered:
    y = np.array(samples, dtype=np.float64)  # a copy: the input is never changed
    gain = sum(s.db for s in steps if isinstance(s, Gain))
    sos = [_biquad(s, rate) for s in steps if not isinstance(s, Gain)]
    if sos:
        y = signal.sosfilt(np.array(sos), y)
    capped = False
    if gain > 0:
        room = PEAK_LIMIT_DBTP - true_peak_dbtp(y)
        if gain > room:
            gain, capped = max(room, 0.0), True
    if gain:
        y = y * 10 ** (gain / 20)
    return Rendered(y, float(gain), capped)


def _biquad(step: HighPass | LowShelf | HighShelf, rate: int) -> list[float]:
    w0 = 2.0 * math.pi * step.hz / rate
    cos, sin = math.cos(w0), math.sin(w0)
    if isinstance(step, HighPass):
        alpha = sin / (2.0 * _Q_BUTTERWORTH)
        b = [(1 + cos) / 2, -(1 + cos), (1 + cos) / 2]
        a = [1 + alpha, -2 * cos, 1 - alpha]
    else:
        amp = 10 ** (step.db / 40)
        alpha = sin / 2 * math.sqrt(2.0)  # shelf slope S = 1
        k = 2 * math.sqrt(amp) * alpha
        if isinstance(step, LowShelf):
            b = [
                amp * ((amp + 1) - (amp - 1) * cos + k),
                2 * amp * ((amp - 1) - (amp + 1) * cos),
                amp * ((amp + 1) - (amp - 1) * cos - k),
            ]
            a = [
                (amp + 1) + (amp - 1) * cos + k,
                -2 * ((amp - 1) + (amp + 1) * cos),
                (amp + 1) + (amp - 1) * cos - k,
            ]
        else:
            b = [
                amp * ((amp + 1) + (amp - 1) * cos + k),
                -2 * amp * ((amp - 1) + (amp + 1) * cos),
                amp * ((amp + 1) + (amp - 1) * cos - k),
            ]
            a = [
                (amp + 1) - (amp - 1) * cos + k,
                2 * ((amp - 1) - (amp + 1) * cos),
                (amp + 1) - (amp - 1) * cos - k,
            ]
    return [*(v / a[0] for v in b), 1.0, a[1] / a[0], a[2] / a[0]]
```

- [ ] **Step 5: `pyproject.toml`**

Change the audio extra to:

```toml
audio = ["numpy>=2.0", "pyloudnorm>=0.2", "scipy>=1.11", "sounddevice>=0.5"]
```

and add `"scipy.*"` to the existing `[[tool.mypy.overrides]]` `module` list that already holds `"sounddevice"` (and pyloudnorm). Then run `uv sync --all-extras`.

- [ ] **Step 6: Run the tests**

Run: `uv run pytest tests/test_audiocheck_render.py tests/test_audiocheck_analyze.py -q`
Expected: all pass (the analyze tests prove the refactor kept the numbers).

- [ ] **Step 7: Full checks and commit**

```bash
uv run ruff format src tests && uv run ruff check src tests && uv run mypy src && uv run pytest -q
git add pyproject.toml uv.lock src/rodecaster_mcp/audiocheck/render.py src/rodecaster_mcp/audiocheck/analyze.py tests/test_audiocheck_render.py
git commit -m "voice check: render previews (gain, high-pass, shelves; -1 dBTP cap)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Current values in the channel settings

**Files:**
- Modify: `src/rodecaster_mcp/audiocheck/grade.py` (`ChannelSettings`)
- Modify: `src/rodecaster_mcp/voicecheck_handlers.py` (`_channel`, `record_voice_check`)
- Test: `tests/test_voice_check_tools.py`

**Interfaces:**
- Produces: `ChannelSettings.values: Mapping[str, float | None]` (stored 0–1 floats of `VALUE_PROPS`); `voicecheck_handlers.VALUE_PROPS = ("hpfFrequency", "compressorGain")`; `_channel(tree, channel)` returns `(DeviceIdentity, Channel, processing, values)`.

- [ ] **Step 1: Write the failing test** (append to `tests/test_voice_check_tools.py`)

```python
def test_channel_reads_firmware_and_mapped_values() -> None:
    from rodecaster_mcp.protocol import juce_var as jv

    rig = Rig()
    rig.root.children[26].properties["hpfFrequency"] = jv.VDouble.of(0.527046)
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    ident, strip, processing, values = mgr.read(
        lambda tree: voicecheck_handlers._channel(tree, "Channel 1")
    )
    assert (ident.model, ident.firmware, strip.number) == (DeviceModel.DUO, "1.7.7", 1)
    assert values["hpfFrequency"] == pytest.approx(0.527046)
    assert values["compressorGain"] == 0.0
    assert "compressor" in processing
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_voice_check_tools.py::test_channel_reads_firmware_and_mapped_values -q`
Expected: FAIL, `ValueError: not enough values to unpack (expected 4, got 3)`

- [ ] **Step 3: `ChannelSettings.values`** in `grade.py`, after `voice_fx`:

```python
    values: Mapping[str, float | None] = field(default_factory=dict)
    """Stored 0-1 values of mapped amounts (``hpfFrequency``, ``compressorGain``);
    used by the options engine (phase 3), not by grading."""
```

- [ ] **Step 4: Handler.** In `voicecheck_handlers.py`:

Add the import `from rodecaster_mcp.model.capabilities import DeviceIdentity, DeviceModel, detect_model` (replacing the existing import of `DeviceModel, detect_model`), `from rodecaster_mcp.protocol import juce_var as jv`, and after `OUTPUT_NAME`:

```python
VALUE_PROPS: Final = ("hpfFrequency", "compressorGain")
"""Amounts the options engine reads (stored 0-1 values)."""
```

Replace `_channel` with:

```python
def _channel(
    tree: StateTree, channel: str
) -> tuple[DeviceIdentity, chans.Channel, dict[str, bool | None], dict[str, float | None]]:
    try:
        strip = chans.resolve_channel(tree, channel)
    except chans.UnknownChannelError as exc:
        raise ToolError(f"refused [unknown_channel]: {exc}") from exc
    values: dict[str, float | None] = {}
    for prop in VALUE_PROPS:
        v = tree.get(strip.path, prop)
        values[prop] = v.value if isinstance(v, jv.VDouble) else None
    return (
        detect_model(tree.root),
        strip,
        chans.processing_state(tree, strip.path),
        values,
    )
```

In `record_voice_check`, change the read and the call:

```python
        ident, strip, processing, values = mgr.read(lambda tree: _channel(tree, channel))
```

```python
        vc = record(
            state.io,
            state.store,
            model=ident.model,
            channel=strip.number,
            settings=ChannelSettings(processing=processing, values=values),
            seconds=seconds,
        )
```

(`DeviceModel` stays imported only if still used; ruff will say.)

- [ ] **Step 5: Run checks and commit**

```bash
uv run ruff format src tests && uv run ruff check src tests && uv run mypy src && uv run pytest -q
git add src/rodecaster_mcp/audiocheck/grade.py src/rodecaster_mcp/voicecheck_handlers.py tests/test_voice_check_tools.py
git commit -m "voice check: read firmware and mapped processing amounts for options

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Options engine

**Files:**
- Create: `src/rodecaster_mcp/audiocheck/options.py`
- Test: `tests/test_audiocheck_options.py`

**Interfaces:**
- Consumes: `unit_map` (Task 1); `Step`, `Gain`, `HighPass`, `LowShelf`, `HighShelf`, `render`, `Rendered` (Task 2); `speech_tone` (Task 2); `ChannelSettings.values` (Task 3); `analyze`, `Measurements`; `grade`, `CategoryGrade`, `CLIP_FAIL_FRACTION`, `LUFS_PASS`, `TARGET_LUFS`, `LOW_PASS_MAX`, `HIGH_PASS_MAX`.
- Produces: `ConsoleChange(property, unit, from_screen, to_screen, to_stored, status, turn_on)`, `Option(id, kind, summary, steps, console_changes, by_hand, grades_after, capped, samples)`, `OptionSet(options, by_hand_only, no_options_reason)`, `build_options(clip, rate, m, grades, settings, model, firmware) -> OptionSet`.

- [ ] **Step 1: Write the failing test**

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_audiocheck_options.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'rodecaster_mcp.audiocheck.options'`

- [ ] **Step 3: Write `options.py`**

```python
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
    if m.clipped_fraction >= CLIP_FAIL_FRACTION:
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
            cut = round(max(t.low_db - low, SHELF_MAX_CUT_DB) * 2) / 2
            steps.append(LowShelf(LOW_SHELF_HZ, cut))
            words.append(f"low end {cut:+.1f} dB")
            by_hand.append(f"Low EQ: about {cut:+.1f} dB")

    high = m.high_ratio_db
    if high is not None and high > t.high_db:
        cut = round(max(t.high_db - high, SHELF_MAX_CUT_DB) * 2) / 2
        steps.append(HighShelf(HIGH_SHELF_HZ, cut))
        words.append(f"highs {cut:+.1f} dB")
        by_hand.append(f"High EQ: about {cut:+.1f} dB")

    lufs = m.integrated_lufs
    off_target = lufs is not None and not (LUFS_PASS[0] <= lufs <= LUFS_PASS[1])
    polish = lufs is not None and t is FULLER and abs(lufs - t.lufs) > 1.0
    if lufs is not None and (off_target or polish):
        # Measure after the tone steps: cutting lows lowers the loudness.
        eq_lufs = analyze(render(clip, rate, steps).samples, rate).integrated_lufs if steps else lufs
        if eq_lufs is not None:
            # Too quiet, or polishing: the target. Too loud with smallest: the top edge.
            target = t.lufs if lufs < LUFS_PASS[0] or t is FULLER else LUFS_PASS[1]
            need = round((target - eq_lufs) * 2) / 2
            if need:
                steps.append(Gain(need))
                words.append(f"level {need:+.1f} dB")
                change, rest = _makeup(s, model, firmware, need)
                if change is not None:
                    console.append(change)
                if rest:
                    by_hand.append(f"Input gain: about {rest:+.1f} dB")

    return _Fix(tuple(steps), tuple(console), tuple(by_hand), tuple(words))


def _highpass_for(
    clip: Samples,
    rate: int,
    s: ChannelSettings,
    model: DeviceModel,
    firmware: str | None,
    target_db: float,
) -> tuple[float | None, float | None]:
    """The lowest 10 Hz step (up to 120 Hz) that brings the low end to the target,
    or 120 Hz if none does; with the low ratio measured on that render."""
    current = _screen(s, model, firmware, "hpfFrequency") if s.processing.get("hpf") else None
    start = HPF_START_HZ if current is None else (current // HPF_STEP_HZ + 1) * HPF_STEP_HZ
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
    to = min(max(now + need, um.lo), um.hi)
    moved = round((to - now) * 2) / 2
    if not moved:
        return None, need
    change = ConsoleChange(
        "compressorGain", um.unit, round(now, 1), round(to, 1), round(um.to_stored(to), 6), um.status
    )
    return change, round((need - moved) * 2) / 2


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
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_audiocheck_options.py -q`
Expected: 10 passed. If `test_option_two_reaches_the_middle_of_the_targets` lands outside −17…−15 LUFS because the high-pass and shelf were rendered after the gain was measured, check that the gain is measured on `render(clip, rate, steps)` of the tone steps only (as above).

- [ ] **Step 5: Full checks and commit**

```bash
uv run ruff format src tests && uv run ruff check src tests && uv run mypy src && uv run pytest -q
git add src/rodecaster_mcp/audiocheck/options.py tests/test_audiocheck_options.py
git commit -m "voice check: options engine with re-graded previews

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Wire options into the tools and the prompt

**Files:**
- Modify: `src/rodecaster_mcp/audiocheck/session.py`, `src/rodecaster_mcp/audiocheck/service.py`, `src/rodecaster_mcp/voicecheck_handlers.py`, `src/rodecaster_mcp/schemas.py`, `src/rodecaster_mcp/server.py`
- Test: `tests/test_voice_check_tools.py`

**Interfaces:**
- Consumes: `build_options`, `OptionSet`, `Option`, `ConsoleChange` (Task 4); `_channel` → `(ident, strip, processing, values)` (Task 3).
- Produces: `SessionStore.create(channel, rate, clips: dict[str, Samples])`; `record_voice_check(..., firmware: str | None, ...)` in `service.py`; `VoiceCheck.options: OptionSet`; `VoiceCheckOut.options`, `.by_hand_only`, `.no_options_reason`; `play_clip(session_id, clip: str = "baseline")`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_voice_check_tools.py`; also change `test_sessions_expire_when_idle` to call `store.create(1, af.RATE, {"baseline": np.zeros(10)})`)

```python
async def test_record_returns_options_and_previews_play() -> None:
    quiet = af.speech_like(level_dbfs=-30.0, low_boost_db=8.0)
    audio = FakeAudio(voice=quiet)
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=8)
        ids = [o["id"] for o in out["options"]]
        played = await call(c, "play_clip", {"session_id": out["session_id"], "clip": ids[0]})
        err = await call_error(c, "play_clip", {"session_id": out["session_id"], "clip": "option-9"})
    assert ids[:2] == ["option-1", "option-2"] and out["options"][0]["kind"] == "smallest"
    one = out["options"][0]
    assert {"level", "noise", "tone", "effects"} <= set(one["grades_after"])
    assert any(h.startswith("Input gain") for h in one["by_hand"])
    assert out["no_options_reason"] is None
    assert played["clip"] == "option-1"
    samples, _ = audio.played[0]
    assert not np.array_equal(samples, np.resize(quiet, len(samples)))  # the preview, not the take
    assert "unknown_clip" in err and "baseline" in err and "option-1" in err


async def test_silence_gives_no_options() -> None:
    audio = FakeAudio(voice=np.zeros(8 * af.RATE))
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=5)
    assert out["options"] == [] and "no measurable speech" in out["no_options_reason"]


async def test_keep_saves_every_clip(tmp_path: Path) -> None:
    audio = FakeAudio(voice=af.speech_like(level_dbfs=-30.0, low_boost_db=8.0))
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=4)
        ended = await call(
            c,
            "end_voice_check",
            {"session_id": out["session_id"], "keep": True, "folder": str(tmp_path)},
        )
    names = sorted(Path(p).name.split("-channel1-")[1] for p in ended["saved"])
    assert names == sorted(["baseline.wav"] + [f"{o['id']}.wav" for o in out["options"]])
```

Also update `test_tools_and_prompt_are_listed_with_the_extra` to assert `"option" in text`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_voice_check_tools.py -q`
Expected: FAIL (`KeyError: 'options'`, and the session test with a `TypeError` on the dict).

- [ ] **Step 3: `session.py`.** Delete `CLIPS` and change `create`:

```python
    def create(
        self, channel: int, rate: int, clips: dict[str, NDArray[np.float64]]
    ) -> VoiceSession:
        with self._lock:
            self._expire()
            s = VoiceSession("vc-" + secrets.token_hex(4), channel, rate, dict(clips), self._clock())
            self._sessions[s.id] = s
            return s
```

- [ ] **Step 4: `service.py`.** Add `from rodecaster_mcp.audiocheck.options import OptionSet, build_options`, a `firmware: str | None` keyword parameter after `model`, an `options: OptionSet` field on `VoiceCheck` (after `notes`), and replace the end of `record_voice_check` from `session = store.create(...)`:

```python
    options = build_options(clip, device.rate, m, grades, settings, model, firmware)
    clips = {"baseline": clip, **{o.id: o.samples for o in options.options}}
    session = store.create(channel, device.rate, clips)
    return VoiceCheck(
        session, track, device.name, m, grades, format_report(m, grades), tuple(notes), options
    )
```

- [ ] **Step 5: `schemas.py`.** After `VoiceCheckCategoryOut`:

```python
class ConsoleChangeOut(BaseModel):
    property: str = Field(description="CHANNEL property, e.g. hpfFrequency")
    unit: str
    from_value: float | None = Field(description="Current screen value (None if unknown)")
    to_value: float = Field(description="Screen value to set")
    to_stored: float = Field(description="The stored 0-1 value for that screen value")
    map_status: Literal["verified", "fit"] = Field(
        description="verified: unit map checked on the console; fit: fits one desk point"
    )
    turn_on: str | None = Field(description="A switch that must be on first, e.g. hpfOn")


class VoiceCheckOptionOut(BaseModel):
    id: str = Field(description="option-1..option-3; pass to play_clip")
    kind: Literal["smallest", "fuller", "style"]
    summary: str
    console_changes: list[ConsoleChangeOut] = Field(
        description="Changes on the console with known values (nothing is applied)"
    )
    by_hand: list[str] = Field(description="Changes the user makes by hand")
    grades_after: dict[str, str] = Field(
        description="Grades measured on the rendered preview, per category"
    )
    capped: bool = Field(description="The preview's gain was held to keep peaks under -1 dBTP")
```

and add to `VoiceCheckOut`, before `message`:

```python
    options: list[VoiceCheckOptionOut] = Field(
        description="Up to three options, each with a preview play_clip can play"
    )
    by_hand_only: list[str] = Field(description="Advice no option can preview (noise, hum, room)")
    no_options_reason: str | None
```

- [ ] **Step 6: `voicecheck_handlers.py`.** Pass `firmware=ident.firmware` to `record(...)`; import `ConsoleChangeOut, VoiceCheckOptionOut`; add to the `VoiceCheckOut(...)` call:

```python
        options=[
            VoiceCheckOptionOut(
                id=o.id,
                kind=o.kind,
                summary=o.summary,
                console_changes=[
                    ConsoleChangeOut(
                        property=c.property,
                        unit=c.unit,
                        from_value=None if c.from_screen is None else round(c.from_screen, 1),
                        to_value=round(c.to_screen, 1),
                        to_stored=c.to_stored,
                        map_status=c.status,
                        turn_on=c.turn_on,
                    )
                    for c in o.console_changes
                ],
                by_hand=list(o.by_hand),
                grades_after=dict(o.grades_after),
                capped=o.capped,
            )
            for o in vc.options.options
        ],
        by_hand_only=list(vc.options.by_hand_only),
        no_options_reason=vc.options.no_options_reason,
```

and change the `message` to: `f"Recorded {m.duration_s:.0f} s from {strip.name} ({vc.track.label}) and built {len(vc.options.options)} option(s). The clips stay in memory on this machine. play_clip plays baseline or an option id on {OUTPUT_NAME}; end_voice_check deletes them."`

- [ ] **Step 7: `server.py`.** `play_clip`'s `clip` parameter becomes:

```python
        clip: Annotated[
            str,
            Field(description="baseline (the recording) or an option id from record_voice_check"),
        ] = "baseline",
```

In the prompt, replace steps 5 and 6 with:

```python
            "5. Options. record_voice_check returns up to three options. Give one line "
            "each: its summary and the grades measured on its preview (grades_after). "
            "Offer to play each one and the baseline with play_clip, and say which is "
            'playing ("baseline... now option 1"). Pass on by_hand_only and '
            "no_options_reason.\n"
            "6. Choose, don't change. The user keeps the baseline or picks an option. "
            "For a pick, list its console_changes (property, from -> to) and its by_hand "
            "steps for the user to do; nothing is applied by this tool. Offer another "
            "recording afterwards to compare (with consent again).\n"
            "7. Clean up. Call end_voice_check when done. Use keep=true only if the user "
            "asks to save the clips, with a folder they name."
```

and update the `play_clip` docstring first line to "Play a voice check clip (baseline or an option's preview) on the Mac's default output, on both channels."

- [ ] **Step 8: Run the tests**

Run: `uv run pytest tests/test_voice_check_tools.py -q`
Expected: all pass.

- [ ] **Step 9: STATUS entry** (newest first, at the top of `STATUS.md`):

```markdown
## 2026-12-07: voice check phase 3: options and previews (#95)

- `record_voice_check` returns up to three options (smallest fix, fuller fix, style), each with a preview rendered from the processed clip (gain, high-pass, shelves; never louder than -1 dBTP) and re-graded with the same analyzer and grader, so `grades_after` is measured. `play_clip` plays `baseline` or an option id; `keep` saves every clip.
- Console values only for mapped properties (Duo 1.7.7: `hpfFrequency` verified, `compressorGain` one-point fit; makeup gain only with the compressor on); everything else is a by-hand step (input gain, EQ gains). Noise, hum and room are by-hand advice only. Nothing is written; applying is phase 4.
- New modules: `audiocheck/units.py`, `render.py`, `options.py`. `scipy` is now declared in the `audio` extra.
```

- [ ] **Step 10: Full checks and commit**

```bash
uv run ruff format src tests && uv run ruff check src tests && uv run mypy src && uv run pytest -q
git add -A src tests STATUS.md
git commit -m "voice check phase 3: options and previews in the tools and prompt (#95)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
