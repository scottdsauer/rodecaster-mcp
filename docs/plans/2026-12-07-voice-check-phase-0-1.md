# Voice check, phases 0–1: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Phase 0: a desk-check runbook and probe script that find the facts phases 2–4 depend on. Phase 1: a pure-Python analyzer that measures a voice clip and grades it per category, usable today on any WAV file.

**Architecture:** A new optional package `rodecaster_mcp.audiocheck` (spec: `docs/specs/2026-12-07-voice-check-design.md`). `analyze.py` turns a mono clip into `Measurements` (numpy + pyloudnorm), `grade.py` turns `Measurements` plus optional console settings into four `CategoryGrade`s, `report.py` prints a table and `__main__.py` is a CLI. Nothing outside the package imports it, so the base install never loads numpy.

**Tech stack:** Python 3.12, numpy ≥ 2.0, pyloudnorm ≥ 0.2 (BS.1770 loudness), stdlib `wave`; pytest; `sounddevice` only in the phase 0 script, run with `uv run --with`.

**Scope:** Phases 2–4 (capture, options and previews, apply) are planned separately once the desk check (Task 1) is done, because their details depend on its results (USB channel map, raw track, unit map).

**Deferred from the spec's analyze list:** sibilance energy (and with it the de-esser blame) and crest factor. Synthetic noise can't model sibilance honestly, so both wait for real takes (runbook step 5). Harsh highs are still caught by `high_ratio_db`. Pitch-shift and robot detection from audio were never in v1; those effects are reported from settings only.

## Global constraints

- Tests never touch hardware. Test audio is synthetic and generated in code (`tests/audio_fixtures.py`). **No voice recordings are committed.**
- numpy and pyloudnorm live only in the optional `audio` extra. `rodecaster_mcp.server` must not import them (guard test in Task 2).
- `mypy --strict` on `src`. Ruff line length 100. Every module has a docstring.
- Grade thresholds are **provisional**. They're calibrated against the synthetic fixtures here, and recalibrated on real takes in runbook step 5.
- Two-signal rule: an "effect left on" finding needs a sign in the audio **and** the effect on in settings. When the audio can't be measured, report "skipped", never "no effect".
- Branch `scott/voice-check-phase-1`. Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. One PR for the whole plan: `Refs #95`, plus a STATUS.md entry.
- CLAUDE.md safety rules: nothing in this plan writes to the console. The probe script uses Core Audio only, never HID.

## Verified while planning (2026-12-07)

All the code below was run in a scratch worktree before it went into this plan: full suite 1,004 passed with 2 skipped, and ruff, format and mypy were clean. On the live Duo, `voice_check_probe.py list` found **RODECaster Duo Main Multitrack** (20 in / 2 out, 48 kHz) and **RODECaster Duo Chat** (2 in / 2 out). Prototyping caught a real bug, which Task 4 handles: a long reverb fills the pauses, so the decay can't be measured. The first version then reported "no reverb".

## File map

| File | Task | Responsibility |
|---|---|---|
| `scripts/voice_check_probe.py` | 1 | Desk-check helper: list devices, per-channel input levels, test tone per output |
| `docs/runbooks/voice-check-desk-check.md` | 1 | H21 / P-H runbook |
| `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `CLAUDE.md` | 2 | `audio` extra, mypy override, CI installs extras |
| `src/rodecaster_mcp/audiocheck/__init__.py` | 2 | Package docstring |
| `src/rodecaster_mcp/audiocheck/wavio.py` | 2 | PCM WAV ↔ mono float64 |
| `tests/test_audiocheck_wavio.py`, `tests/test_no_hardware.py` | 2 | WAV tests; server-doesn't-load-numpy guard |
| `tests/audio_fixtures.py` | 3 | Seeded synthetic voice-like signals and defects |
| `src/rodecaster_mcp/audiocheck/analyze.py` | 3 | Clip → `Measurements` |
| `tests/test_audiocheck_analyze.py` | 3 | Measurement tests |
| `src/rodecaster_mcp/audiocheck/grade.py` | 4 | `Measurements` + `ChannelSettings` → `CategoryGrade`s |
| `tests/test_audiocheck_grade.py` | 4 | Threshold, blame and fixture tests |
| `src/rodecaster_mcp/audiocheck/report.py`, `__main__.py` | 5 | Table and CLI |
| `tests/test_audiocheck_cli.py`, `STATUS.md` | 5 | CLI tests; history entry |

---

### Task 1: Phase 0 desk-check runbook and probe script

**Files:**
- Create: `scripts/voice_check_probe.py`
- Create: `docs/runbooks/voice-check-desk-check.md`

**Interfaces:**
- Consumes: nothing.
- Produces: the runbook that Scott (H21) and Yash (P-H) follow. Its results go into the protocol docs and unblock the phase 2–4 plans. No code depends on this script.

The script is a hardware tool, not package code, so it has no unit tests (like `scripts/desk_watch.py`). Its check is lint plus the live `list` run.

- [ ] **Step 1: Create the probe script**

```python
"""Phase 0 desk-check helper for the voice check (#95).

Finds the RØDECaster's Core Audio device and answers two questions:

* ``levels``: which USB input channels carry signal while you talk, and how
  loud each one is. Run it with processing on, then with processing bypassed
  on the console, to tell processed tracks from raw ones.
* ``tone``: which USB output channel you hear in your headphones. Plays a
  quiet 1 kHz tone (-30 dBFS, 2 s) to one output channel at a time.

Nothing is written to disk: levels are printed and the audio is discarded.
This is audio over Core Audio only; it never opens the HID control interface.

Usage (sounddevice and numpy are not project dependencies yet):

    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py list
    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py levels
    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py tone 1
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

import numpy as np
import sounddevice as sd

MATCH = ("rodecaster", "rødecaster", "rode caster")


def find_device(kind: str, name: str | None) -> tuple[int, dict[str, Any]]:
    """The RØDECaster device with the most ``kind`` channels.

    macOS shows the Duo as two devices, "Main Multitrack" (20 inputs) and
    "Chat" (2 in / 2 out); the most channels, then "Main", wins. ``name`` (a
    case-insensitive substring) overrides the choice, e.g. ``--device chat``.
    """
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    found = [
        (index, dev)
        for index, dev in enumerate(sd.query_devices())
        if any(m in dev["name"].lower() for m in MATCH)
        and dev[key] > 0
        and (name is None or name.lower() in dev["name"].lower())
    ]
    if not found:
        sys.exit(f"No RØDECaster {kind} device found. Is it connected over USB? Run 'list'.")
    return max(found, key=lambda item: (item[1][key], "main" in item[1]["name"].lower()))


def cmd_list(_: argparse.Namespace) -> None:
    for index, dev in enumerate(sd.query_devices()):
        print(
            f"{index:3d}  in={dev['max_input_channels']:2d} out={dev['max_output_channels']:2d}"
            f"  {dev['default_samplerate']:.0f} Hz  {dev['name']}"
        )


def cmd_levels(args: argparse.Namespace) -> None:
    index, dev = find_device("input", args.device)
    rate = int(dev["default_samplerate"])
    channels = dev["max_input_channels"]
    print(f"Recording {args.seconds} s from '{dev['name']}' ({channels} channels). Talk now.")
    data = sd.rec(int(args.seconds * rate), samplerate=rate, channels=channels, device=index)
    sd.wait()
    print("ch   rms dBFS   peak dBFS")
    for ch in range(channels):
        x = data[:, ch].astype(np.float64)
        rms = 20 * np.log10(max(float(np.sqrt(np.mean(x**2))), 1e-9))
        peak = 20 * np.log10(max(float(np.max(np.abs(x))), 1e-9))
        bar = "#" * max(0, int((rms + 80) / 2))
        print(f"{ch + 1:2d}   {rms:8.1f}   {peak:9.1f}   {bar}")
    del data  # discard the audio


def cmd_tone(args: argparse.Namespace) -> None:
    index, dev = find_device("output", args.device)
    rate = int(dev["default_samplerate"])
    channels = dev["max_output_channels"]
    if not 1 <= args.channel <= channels:
        sys.exit(f"'{dev['name']}' has output channels 1-{channels}")
    t = np.arange(int(2.0 * rate)) / rate
    out = np.zeros((len(t), channels), dtype=np.float32)
    out[:, args.channel - 1] = (10 ** (-30 / 20)) * np.sin(2 * np.pi * 1000 * t)
    print(f"Playing 1 kHz at -30 dBFS on output {args.channel} of '{dev['name']}' for 2 s.")
    sd.play(out, samplerate=rate, device=index)
    sd.wait()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--device", help="substring of the device name, e.g. 'chat'")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list audio devices").set_defaults(func=cmd_list)
    p = sub.add_parser("levels", help="per-channel input levels while you talk")
    p.add_argument("--seconds", type=float, default=5.0)
    p.set_defaults(func=cmd_levels)
    p = sub.add_parser("tone", help="play a quiet tone on one output channel")
    p.add_argument("channel", type=int, help="1-based output channel")
    p.set_defaults(func=cmd_tone)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Lint it and run `list`**

Run: `uv run ruff check scripts/voice_check_probe.py && uv run ruff format --check scripts/voice_check_probe.py`
Expected: `All checks passed!` and `1 file already formatted`.

Run (with the console connected): `uv run --with sounddevice --with numpy python scripts/voice_check_probe.py list`
Expected: lines including `RODECaster Duo Main Multitrack` (in=20) and `RODECaster Duo Chat`.

- [ ] **Step 3: Create the runbook**

```markdown
# Runbook: voice check desk check (issue #95, phase 0)

**Who:** the console's owner, at the desk. Duo: Scott (check **H21**). Pro II:
Yash (the next free P-H number).
**Time:** about 30 minutes.
**Result:** the facts phases 2–4 of the voice check need, written into
`docs/DUO-PROTOCOL.md` (or `docs/PRO2-PROTOCOL.md`) as a new section:

1. which USB input channels carry each strip, processed and raw;
2. which USB output you hear in your headphones;
3. how the 0–1 processing values map to Hz, dB and ratio.

**Nothing here writes to the console.** Audio goes through Core Audio. The
only HID use is read-only `get_property` through the rodecaster MCP server.
You change settings yourself, on the console's screen. Rule 7 still applies:
the RØDECaster App must be closed whenever the MCP server is connected.

**Privacy:** the probe never saves audio. If you record test takes for step 5,
keep them in `hw/out/` (gitignored) and never commit them.

## 1. Find the audio devices

```sh
uv run --with sounddevice --with numpy python scripts/voice_check_probe.py list
```

Duo, already seen 2026-12-07 (macOS 27.2): **RODECaster Duo Main Multitrack**,
20 in / 2 out at 48 kHz, and **RODECaster Duo Chat**, 2 in / 2 out. Note the
console's USB or multitrack setting (on the screen), and the firmware.

## 2. Map the input channels

For each strip you use (start with Mic 1):

1. Talk steadily into that mic and run:

   ```sh
   uv run --with sounddevice --with numpy python scripts/voice_check_probe.py levels
   ```

2. Note which channels light up and at what level. Usually that's one or two
   channels for the strip, plus the stereo mix.
3. On the console, switch that channel's processing to bypass (or turn the
   compressor, EQ and APHEX off), then run `levels` again. If a channel's level
   or peak changes, it carries the **processed** signal; if it doesn't, it's
   **raw**. If no channel changes, write down "no raw track".
4. Do the same with the channel muted. Does the channel drop out of the
   multitrack or only out of the mix?

Record a table: USB channel → strip → processed/raw → follows mute (yes/no).

## 3. Find the headphone playback path

```sh
uv run --with sounddevice --with numpy python scripts/voice_check_probe.py tone 1
uv run --with sounddevice --with numpy python scripts/voice_check_probe.py tone 2
uv run --with sounddevice --with numpy python scripts/voice_check_probe.py --device chat tone 1
```

For each one, note whether you hear the tone in your headphones, which strip or
fader controls its level, and whether it ends up in the recording mix. The
voice check must play previews to you **without** recording them into a show.

## 4. Measure the unit map

The allowlisted processing amounts are stored as doubles from 0 to 1. For each
property below, set three values on the console's screen (use the advanced
processing view so the screen shows numbers), then read the stored value with
the rodecaster MCP server:

```
get_property("CHANNEL", <strip path>, "hpfFrequency")
```

| Property | Set on screen (example values) | Stored value |
|---|---|---|
| `hpfFrequency` | lowest, 100 Hz, highest | |
| `eqLowGain` | −6 dB, 0 dB, +6 dB | |
| `eqMidGain` | −6 dB, 0 dB, +6 dB | |
| `eqHighGain` | −6 dB, 0 dB, +6 dB | |
| `compressorThreshold` | three values | |
| `compressorRatio` | three values | |
| `compressorGain` (makeup) | 0 dB, +6 dB, maximum | |
| `noiseGateThreshold` | three values | |
| `deesserThreshold` | three values | |

If the screen has no number for a property, write "no on-screen value" and
skip it. The engine will then only switch that processor on and off.

## 5. Calibration takes (after phase 1 merges)

Record about 10 s of each, through the console, as WAV files in `hw/out/`:
normal voice at your usual distance; very close to the mic (boomy); the reverb
voice effect on; and the room with a fan or computer running. Then run:

```sh
uv run python -m rodecaster_mcp.audiocheck hw/out/<take>.wav
```

Note where the grades disagree with your ears. Those notes recalibrate the
provisional thresholds in `audiocheck/grade.py`.

## 6. Write it up

Add a section to the protocol doc ("Audio interface and processing units,
H21"), with the tables from steps 2–4 and the firmware version. Comment on #95
with a summary. These results unblock the phase 2–4 plans.
```

- [ ] **Step 4: Commit**

```bash
git add scripts/voice_check_probe.py docs/runbooks/voice-check-desk-check.md
git commit -m "Voice check phase 0: desk-check runbook and probe script (#95)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Audio extra, CI and WAV I/O

**Files:**
- Modify: `pyproject.toml` (add `[project.optional-dependencies]` before `[project.scripts]`; add a mypy override after `[tool.mypy]`)
- Modify: `uv.lock` (regenerated)
- Modify: `.github/workflows/ci.yml` (install step)
- Modify: `CLAUDE.md` (dev commands)
- Modify: `tests/test_no_hardware.py` (append one test)
- Create: `src/rodecaster_mcp/audiocheck/__init__.py`, `src/rodecaster_mcp/audiocheck/wavio.py`
- Test: `tests/test_audiocheck_wavio.py`

**Interfaces:**
- Produces: `Samples = NDArray[np.float64]`; `read_wav(path: str | Path) -> tuple[Samples, int]` (mono, in [-1, 1]; `ValueError` on non-PCM); `write_wav(path: str | Path, samples: Samples, rate: int) -> None` (16-bit mono, clips).

- [ ] **Step 1: Add the extra and the mypy override to `pyproject.toml`**

Insert before `[project.scripts]`:

```toml
[project.optional-dependencies]
# Voice check (#95): audio analysis. Optional so the base install stays light.
audio = ["numpy>=2.0", "pyloudnorm>=0.2"]
```

Insert after the `[tool.mypy]` table (after `packages = ["rodecaster_mcp"]`):

```toml
[[tool.mypy.overrides]]
# pyloudnorm ships no type information.
module = ["pyloudnorm", "pyloudnorm.*"]
ignore_missing_imports = true
```

Run: `uv lock && uv sync --all-extras`
Expected: the lock gains numpy, scipy and pyloudnorm; sync succeeds.

- [ ] **Step 2: CI installs the extra; CLAUDE.md says so**

In `.github/workflows/ci.yml` change `run: uv sync --locked` to:

```yaml
        run: uv sync --locked --all-extras
```

In `CLAUDE.md` under "Dev commands", change the first line to:

```sh
uv sync --all-extras          # Python 3.12 (.python-version) + deps, incl. the audio extra
```

- [ ] **Step 3: Write the failing tests**

Append to `tests/test_no_hardware.py`:

```python
def test_server_does_not_load_audio_deps() -> None:
    # The voice check's numpy/pyloudnorm are an optional extra (#95): the server
    # must start on a base install that doesn't have them.
    code = (
        "import sys, rodecaster_mcp.server; "
        "assert not {'numpy', 'pyloudnorm'} & set(sys.modules), 'audio deps imported'"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
```

Create `tests/test_audiocheck_wavio.py`:

```python
"""WAV read/write for the voice check (#95)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from rodecaster_mcp.audiocheck.wavio import read_wav, write_wav


def _write_raw(path: Path, data: bytes, *, width: int, channels: int, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(data)


def test_round_trip_16_bit(tmp_path: Path) -> None:
    x = np.sin(np.linspace(0, 20, 4800)) * 0.5
    write_wav(tmp_path / "a.wav", x, 48000)
    y, rate = read_wav(tmp_path / "a.wav")
    assert rate == 48000
    assert np.max(np.abs(y - x)) < 1e-4


def test_write_clips_out_of_range(tmp_path: Path) -> None:
    write_wav(tmp_path / "a.wav", np.array([2.0, -2.0]), 8000)
    y, _ = read_wav(tmp_path / "a.wav")
    assert y[0] == pytest.approx(32767 / 32768)
    assert y[1] == pytest.approx(-32767 / 32768)


def test_24_bit_sign_extension(tmp_path: Path) -> None:
    # +half scale, -half scale, most negative
    data = bytes([0x00, 0x00, 0x40, 0x00, 0x00, 0xC0, 0x00, 0x00, 0x80])
    _write_raw(tmp_path / "a.wav", data, width=3, channels=1)
    y, _ = read_wav(tmp_path / "a.wav")
    assert list(y) == [0.5, -0.5, -1.0]


def test_8_bit_unsigned(tmp_path: Path) -> None:
    _write_raw(tmp_path / "a.wav", bytes([128, 192, 0]), width=1, channels=1)
    y, _ = read_wav(tmp_path / "a.wav")
    assert list(y) == [0.0, 0.5, -1.0]


def test_stereo_is_mixed_to_mono(tmp_path: Path) -> None:
    left_right = np.array([16384, 0, -16384, -16384], dtype="<i2").tobytes()
    _write_raw(tmp_path / "a.wav", left_right, width=2, channels=2)
    y, _ = read_wav(tmp_path / "a.wav")
    assert list(y) == [0.25, -0.5]


def test_non_pcm_is_a_value_error(tmp_path: Path) -> None:
    (tmp_path / "a.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEjunk")
    with pytest.raises(ValueError, match="PCM"):
        read_wav(tmp_path / "a.wav")
```

- [ ] **Step 4: Run them to see them fail**

Run: `uv run pytest tests/test_audiocheck_wavio.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'rodecaster_mcp.audiocheck'`.
(The guard test already passes; it protects against regressions in later tasks.)

- [ ] **Step 5: Implement the package and WAV I/O**

Create `src/rodecaster_mcp/audiocheck/__init__.py`:

```python
"""Voice check ("Check my audio", #95).

Record a voice clip through the console, measure it, grade it per category and
(later phases) offer setting options. Design:
``docs/specs/2026-12-07-voice-check-design.md``.

Needs the optional ``audio`` extra (``pip install rodecaster-mcp[audio]``).
Nothing outside this package imports it, so the base install never loads
numpy.
"""
```

Create `src/rodecaster_mcp/audiocheck/wavio.py`:

```python
"""Read and write PCM WAV files as mono float64 samples in [-1, 1].

Standard library ``wave`` only supports integer PCM, which is all we need:
8-bit (unsigned), 16-, 24- and 32-bit (signed). Multichannel files are mixed
down to mono by averaging.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

Samples = NDArray[np.float64]


def read_wav(path: str | Path) -> tuple[Samples, int]:
    """Return ``(mono samples, sample rate)``. Raises ``ValueError`` on non-PCM files."""
    try:
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate()
            channels = w.getnchannels()
            width = w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except wave.Error as exc:
        raise ValueError(f"{path}: only integer PCM WAV files are supported ({exc})") from exc
    data = _decode(raw, width)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def write_wav(path: str | Path, samples: Samples, rate: int) -> None:
    """Write mono 16-bit PCM. Samples outside [-1, 1] are clipped."""
    pcm = np.round(np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def _decode(raw: bytes, width: int) -> Samples:
    if width == 1:
        return (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    if width == 2:
        return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v >= 1 << 23, v - (1 << 24), v)
        return v.astype(np.float64) / float(1 << 23)
    if width == 4:
        return np.frombuffer(raw, dtype="<i4").astype(np.float64) / float(1 << 31)
    raise ValueError(f"unsupported sample width: {width} bytes")
```

- [ ] **Step 6: Run the tests and checks**

Run: `uv run pytest tests/test_audiocheck_wavio.py tests/test_no_hardware.py -q && uv run mypy src && uv run ruff check && uv run ruff format --check`
Expected: all pass. `test_every_module_imports_cold_on_its_own` now also imports the new modules.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml uv.lock .github/workflows/ci.yml CLAUDE.md tests/test_no_hardware.py \
  src/rodecaster_mcp/audiocheck/__init__.py src/rodecaster_mcp/audiocheck/wavio.py \
  tests/test_audiocheck_wavio.py
git commit -m "Voice check: optional audio extra and WAV I/O (#95)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Synthetic fixtures and the analyzer

**Files:**
- Create: `tests/audio_fixtures.py`
- Create: `src/rodecaster_mcp/audiocheck/analyze.py`
- Test: `tests/test_audiocheck_analyze.py`

**Interfaces:**
- Consumes: nothing from Task 2 except the package and the extra.
- Produces:
  - `analyze(samples: Samples, rate: int) -> Measurements`; raises `ClipTooShortError(ValueError)` under 1 s, and `ValueError` for non-1-D input.
  - frozen `Measurements` with fields `duration_s, rate, integrated_lufs (float|None), true_peak_dbtp, clipped_fraction, speech_level_dbfs, noise_floor_dbfs, hum_db, hum_hz (50|60), low_ratio_db (float|None), high_ratio_db (float|None), echo_score, decay_ms (float|None)`, and the property `has_signal`.
  - constants `FLOOR_DB = -120.0` and `SILENCE_DBFS = -60.0`.
  - fixtures (`tests.audio_fixtures`): `RATE`, `speech_like(seconds=8.0, *, seed, level_dbfs, floor_dbfs, low_boost_db, high_boost_db)`, `good()`, `silent()`, `add_hum(x, base, level_dbfs)`, `add_reverb(x, rt60, wet, seed)`, `add_echo(x, delay_s, gain)`.

How each measurement works (also in the module docstrings):
- **Loudness:** pyloudnorm's BS.1770 integrated LUFS. None if gating leaves nothing.
- **True peak:** peak of the 4×-oversampled signal (FFT resampling).
- **Speech level / noise floor:** the 90th and 10th percentiles of 50 ms frame RMS.
- **Hum:** looks only at the quietest 30% of frames (pauses), so voice harmonics don't count. It averages 1 s Hann spectra (1 Hz bins) and, for 50 Hz and 60 Hz, measures how far each of f, 2f and 3f stands above the median of the bins 5–15 Hz either side. It reports the stronger family.
- **Tone:** energy in speech frames at 20–200 Hz and at 5–20 kHz, each relative to 200–5000 Hz.
- **Echo:** the largest normalized waveform autocorrelation at lags of 50–500 ms. A repeat at gain g scores g / (1 + g²).
- **Decay:** in 10 ms frames, the median time after each speech offset for the level to fall 20 dB, capped at 1000 ms. It's **not measured** (None) when the speech is less than 20 dB above the noise floor.

- [ ] **Step 1: Create the fixtures**

```python
"""Synthetic voice-like test signals for the voice check (#95).

No real voice recordings go in this public repo. Instead, "speech" is noise
with a voice-like spectrum (flat 100-500 Hz, rolling off above), switched on
and off in random 0.25-0.6 s bursts with 0.15-0.4 s pauses, over a quiet noise
floor. Each problem fixture adds one defect to that base. Everything is seeded,
so measurements are repeatable.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

RATE = 48000
Samples = NDArray[np.float64]


def _shaped_noise(
    n: int, rng: np.random.Generator, low_boost_db: float, high_boost_db: float
) -> Samples:
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1.0 / RATE)
    mag = np.ones_like(f)
    below = f < 100
    mag[below] = (np.maximum(f[below], 1.0) / 100.0) ** 2
    above = f > 500
    mag[above] = 500.0 / f[above]
    mag[f < 200] *= 10 ** (low_boost_db / 20)
    mag[f > 5000] *= 10 ** (high_boost_db / 20)
    y = np.fft.irfft(spec * mag, n)
    return y / np.sqrt(np.mean(y**2))


def speech_like(
    seconds: float = 8.0,
    *,
    seed: int = 0,
    level_dbfs: float = -20.0,
    floor_dbfs: float = -75.0,
    low_boost_db: float = 0.0,
    high_boost_db: float = 0.0,
) -> Samples:
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    env = np.zeros(n)
    t = int(0.3 * RATE)
    while t < n:
        on = int(rng.uniform(0.25, 0.6) * RATE)
        off = int(rng.uniform(0.15, 0.4) * RATE)
        env[t : min(n, t + on)] = 1.0
        t += on + off
    ramp = int(0.01 * RATE)
    env = np.convolve(env, np.ones(ramp) / ramp, mode="same")
    voice = _shaped_noise(n, rng, low_boost_db, high_boost_db) * env * 10 ** (level_dbfs / 20)
    return voice + rng.standard_normal(n) * 10 ** (floor_dbfs / 20)


def good() -> Samples:
    """On-target level, clean, balanced: every check should pass."""
    return speech_like(level_dbfs=-15.0)


def silent() -> Samples:
    return np.random.default_rng(3).standard_normal(8 * RATE) * 10 ** (-80 / 20)


def add_hum(x: Samples, base: int = 60, level_dbfs: float = -45.0) -> Samples:
    t = np.arange(len(x)) / RATE
    a = 10 ** (level_dbfs / 20) * np.sqrt(2)
    hum = (
        np.sin(2 * np.pi * base * t)
        + 0.5 * np.sin(2 * np.pi * 2 * base * t)
        + 0.3 * np.sin(2 * np.pi * 3 * base * t)
    )
    return x + a * hum


def add_reverb(x: Samples, rt60: float = 0.8, wet: float = 0.5, seed: int = 1) -> Samples:
    rng = np.random.default_rng(seed)
    n = int(rt60 * 1.5 * RATE)
    t = np.arange(n) / RATE
    ir = rng.standard_normal(n) * 10 ** (-3 * t / rt60)
    ir /= np.sqrt(np.sum(ir**2))
    size = len(x) + n
    tail = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[: len(x)]
    return x + wet * tail


def add_echo(x: Samples, delay_s: float = 0.25, gain: float = 0.5) -> Samples:
    d = int(delay_s * RATE)
    y = x.copy()
    y[d:] += gain * x[:-d]
    return y
```

- [ ] **Step 2: Write the failing tests**

```python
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
```

- [ ] **Step 3: Run them to see them fail**

Run: `uv run pytest tests/test_audiocheck_analyze.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'rodecaster_mcp.audiocheck.analyze'`.

- [ ] **Step 4: Implement the analyzer**

```python
"""Measure a mono voice clip (voice check, #95).

Pure numpy, plus pyloudnorm for ITU-R BS.1770 loudness. No hardware, no
judgement: the pass/warn/fail thresholds live in ``grade.py``.

The clip is cut into short frames. Loud frames ("speech") give the level and
tone; the quietest frames ("pauses") give the noise floor and hum, so the
voice's own harmonics don't read as mains hum.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import numpy as np
import pyloudnorm
from numpy.typing import NDArray

Samples = NDArray[np.float64]

MIN_SECONDS: Final = 1.0
FLOOR_DB: Final = -120.0
"""Reported instead of -inf for digital silence."""
CLIP_LEVEL: Final = 0.999
SILENCE_DBFS: Final = -60.0
"""A speech level at or below this means there is no usable voice in the clip."""

_FRAME_MS: Final = 50
_DECAY_FRAME_MS: Final = 10
_SPEECH_BELOW_P90_DB: Final = 15.0
_DECAY_DROP_DB: Final = 20.0
_DECAY_CAP_MS: Final = 1000
_ECHO_LAG_S: Final = (0.05, 0.5)
_HUM_BASES: Final = (50, 60)
_HUM_HARMONICS: Final = (1, 2, 3)


class ClipTooShortError(ValueError):
    """The clip is shorter than :data:`MIN_SECONDS`."""


@dataclass(frozen=True)
class Measurements:
    duration_s: float
    rate: int
    integrated_lufs: float | None
    """BS.1770 integrated loudness; None when gating leaves nothing (near silence)."""
    true_peak_dbtp: float
    """Peak of the 4x-oversampled signal, dB relative to full scale."""
    clipped_fraction: float
    """Share of samples at or above :data:`CLIP_LEVEL`."""
    speech_level_dbfs: float
    """90th percentile of 50 ms frame RMS."""
    noise_floor_dbfs: float
    """10th percentile of 50 ms frame RMS."""
    hum_db: float
    """How far the mains family (f, 2f, 3f) stands above nearby spectrum, in pauses."""
    hum_hz: int
    """50 or 60: whichever family is stronger."""
    low_ratio_db: float | None
    """Energy 20-200 Hz relative to 200-5000 Hz, speech frames. None without signal."""
    high_ratio_db: float | None
    """Energy 5-20 kHz relative to 200-5000 Hz, speech frames. None without signal."""
    echo_score: float
    """Largest normalised autocorrelation at lags of 50-500 ms (0 = none, 1 = full repeat)."""
    decay_ms: float | None
    """Median time for the level to fall 20 dB after speech stops. None when the
    noise floor is within 20 dB of the speech (can't be measured) or no signal."""

    @property
    def has_signal(self) -> bool:
        return self.speech_level_dbfs > SILENCE_DBFS


def analyze(samples: Samples, rate: int) -> Measurements:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1:
        raise ValueError("analyze() takes a mono clip (1-D array)")
    if len(x) < MIN_SECONDS * rate:
        raise ClipTooShortError(f"clip is {len(x) / rate:.2f} s; need at least {MIN_SECONDS} s")

    blocks = _blocks(x, rate, _FRAME_MS)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    speech = _amp_db(float(np.percentile(rms, 90)))
    floor = _amp_db(float(np.percentile(rms, 10)))
    hum_db, hum_hz = _hum(blocks[rms <= np.percentile(rms, 30)].ravel(), rate)
    has_signal = speech > SILENCE_DBFS

    low: float | None = None
    high: float | None = None
    if has_signal:
        loud = blocks[rms >= np.percentile(rms, 90) / 10 ** (_SPEECH_BELOW_P90_DB / 20)]
        low, high = _tone(loud.ravel(), rate)

    decay: float | None = None
    if has_signal and speech - floor >= _DECAY_DROP_DB:
        decay = _decay(x, rate)

    return Measurements(
        duration_s=len(x) / rate,
        rate=rate,
        integrated_lufs=_lufs(x, rate),
        true_peak_dbtp=_true_peak(x),
        clipped_fraction=float(np.mean(np.abs(x) >= CLIP_LEVEL)),
        speech_level_dbfs=speech,
        noise_floor_dbfs=floor,
        hum_db=hum_db,
        hum_hz=hum_hz,
        low_ratio_db=low,
        high_ratio_db=high,
        echo_score=_echo(x, rate) if has_signal else 0.0,
        decay_ms=decay,
    )


def _amp_db(v: float) -> float:
    return max(FLOOR_DB, 20.0 * float(np.log10(max(v, 1e-12))))


def _power_ratio_db(a: float, b: float) -> float:
    return 10.0 * float(np.log10(max(a, 1e-30) / max(b, 1e-30)))


def _blocks(x: Samples, rate: int, ms: int) -> Samples:
    h = int(rate * ms / 1000)
    k = len(x) // h
    return x[: k * h].reshape(k, h)


def _lufs(x: Samples, rate: int) -> float | None:
    value = float(pyloudnorm.Meter(rate).integrated_loudness(x))
    return value if np.isfinite(value) else None


def _true_peak(x: Samples) -> float:
    up = np.fft.irfft(np.fft.rfft(x), 4 * len(x)) * 4.0
    return _amp_db(max(float(np.max(np.abs(up))), float(np.max(np.abs(x)))))


def _band_power(x: Samples, rate: int, lo: float, hi: float) -> float:
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1.0 / rate)
    return float(spec[(f >= lo) & (f < hi)].sum())


def _tone(x: Samples, rate: int) -> tuple[float, float]:
    low = _band_power(x, rate, 20.0, 200.0)
    mid = _band_power(x, rate, 200.0, 5000.0)
    high = _band_power(x, rate, 5000.0, 20000.0)
    return _power_ratio_db(low, mid), _power_ratio_db(high, mid)


def _hum(quiet: Samples, rate: int) -> tuple[float, int]:
    seg = rate  # one-second blocks: 1 Hz bins
    if len(quiet) < seg:
        quiet = np.pad(quiet, (0, seg - len(quiet)))
    window = np.hanning(seg)
    power = np.zeros(seg // 2 + 1)
    for b in range(len(quiet) // seg):
        power += np.abs(np.fft.rfft(quiet[b * seg : (b + 1) * seg] * window)) ** 2
    f = np.fft.rfftfreq(seg, 1.0 / rate)
    best_db, best_hz = 0.0, _HUM_BASES[-1]
    for base in _HUM_BASES:
        proms = []
        for n in _HUM_HARMONICS:
            fc = base * n
            peak = float(power[(f >= fc - 1) & (f <= fc + 1)].max())
            near = ((f >= fc - 15) & (f <= fc - 5)) | ((f >= fc + 5) & (f <= fc + 15))
            proms.append(_power_ratio_db(peak, float(np.median(power[near]))))
        score = float(np.mean(proms))
        if score > best_db:
            best_db, best_hz = score, base
    return best_db, best_hz


def _echo(x: Samples, rate: int) -> float:
    n = len(x)
    spec = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(np.abs(spec) ** 2)[:n]
    if ac[0] <= 0:
        return 0.0
    lo, hi = int(_ECHO_LAG_S[0] * rate), min(n, int(_ECHO_LAG_S[1] * rate))
    return float(np.max(ac[lo:hi] / ac[0])) if hi > lo else 0.0


def _decay(x: Samples, rate: int) -> float | None:
    blocks = _blocks(x, rate, _DECAY_FRAME_MS)
    level = 20.0 * np.log10(np.maximum(np.sqrt(np.mean(blocks**2, axis=1)), 1e-12))
    active = level >= np.percentile(level, 90) - _SPEECH_BELOW_P90_DB
    cap = _DECAY_CAP_MS // _DECAY_FRAME_MS
    decays: list[float] = []
    for i in range(1, len(level)):
        if not (active[i - 1] and not active[i]):
            continue
        ref = float(np.median(level[max(0, i - 10) : i]))
        j = i
        while j < len(level) and level[j] > ref - _DECAY_DROP_DB and j - i < cap:
            j += 1
        if j < len(level):
            decays.append(float((j - i) * _DECAY_FRAME_MS))
    return float(np.median(decays)) if decays else None
```

- [ ] **Step 5: Run the tests and checks**

Run: `uv run pytest tests/test_audiocheck_analyze.py -q && uv run mypy src && uv run ruff check && uv run ruff format --check`
Expected: 14 passed; mypy and ruff clean. The expected values in the tests were measured on these seeded fixtures, so a failure means the algorithm changed, not noise.

- [ ] **Step 6: Commit**

```bash
git add tests/audio_fixtures.py tests/test_audiocheck_analyze.py src/rodecaster_mcp/audiocheck/analyze.py
git commit -m "Voice check: measure loudness, peaks, noise, hum, tone, echo and decay (#95)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Per-category grading

**Files:**
- Create: `src/rodecaster_mcp/audiocheck/grade.py`
- Test: `tests/test_audiocheck_grade.py`

**Interfaces:**
- Consumes: `Measurements` and `analyze` (Task 3); fixtures (Task 3).
- Produces:
  - `grade(m: Measurements, settings: ChannelSettings | None = None) -> tuple[CategoryGrade, ...]`: always four categories, in the order level, noise, tone, effects.
  - `ChannelSettings(processing: Mapping[str, bool|None], voice_fx: Mapping[str, bool|None])`. The processing keys are `domain.channels.PROCESSORS` names; the voice-FX keys are `reverb, echo, pitch_shift, distortion, robot, voice_disguise`. Missing or None means unknown. Phase 2 builds this from the live tree.
  - `Check(id, grade, value, unit, target, message, blame)`, where `grade` is one of `"pass"`, `"warn"`, `"fail"` or `"skipped"`. Check ids: `loudness, true-peak, noise-floor, hum, low-end, high-end, reverb, echo, voice-fx`.
  - `CategoryGrade(category, checks)` with `.grade` = the worst non-skipped check (`"skipped"` if all are skipped).
  - `VOICE_FX` (effect name → property name), plus the threshold constants.
  - Blame strings: `CHANNEL.<prop>` and `EFFECTS_PARAMETERS.<prop>` for console properties, `manual:<what>` for things only the user can change. Phase 3 turns them into options.

Provisional thresholds:

| Check | pass | warn | fail |
|---|---|---|---|
| loudness | −19 to −13 LUFS | −24 to −10 | beyond, or no signal |
| true-peak | ≤ −1 dBTP | ≤ 0 | > 0 or > 0.01% samples clipped |
| noise-floor | ≤ −60 dBFS | ≤ −50 | > −50 |
| hum | < 10 dB | < 20 | ≥ 20 |
| low-end | ≤ −2 dB | ≤ +2 | > +2 |
| high-end | ≤ −6 dB | ≤ −2 | > −2 |
| reverb | the tail ≥ 250 ms counts as heard | | |
| echo | a score ≥ 0.2 counts as heard | | |

Effects matrix for reverb and echo: heard + on → fail (blame the effect); heard + off/unknown → warn (room or loop, `manual:room`); not heard + on → warn (blame the effect); otherwise pass. Reverb with an unmeasurable decay → skipped, or warn if the effect is on. Pitch shift, distortion, robot and voice disguise have no audio detector yet: on → warn "not checked in the audio"; all unknown → skipped.

- [ ] **Step 1: Write the failing tests**

```python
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
        (True, None, "warn", ("manual:room",)),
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
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_audiocheck_grade.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'rodecaster_mcp.audiocheck.grade'`.

- [ ] **Step 3: Implement the grader**

```python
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
    clipped = " The clip is clipping." if m.clipped_fraction > CLIP_FAIL_FRACTION else ""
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
    room_message: str,
) -> Check:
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
    if heard:
        return Check(check_id, "warn", value, unit, target, room_message, ("manual:room",))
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
            "A reverb-like tail, but the reverb effect isn't on: probably the room. "
            "Soft furnishings or moving closer to the mic help.",
        )
    echo = _heard_fx(
        "echo",
        "echo",
        m.echo_score >= ECHO_SCORE,
        m.echo_score,
        "",
        f"score under {ECHO_SCORE}",
        s,
        "A repeat like an echo, but the echo effect isn't on. Check for a speaker or "
        "call feeding back into the mic (mix-minus).",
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
```

- [ ] **Step 4: Run the tests and checks**

Run: `uv run pytest tests/test_audiocheck_grade.py -q && uv run mypy src && uv run ruff check && uv run ruff format --check`
Expected: 37 passed; mypy and ruff clean.

- [ ] **Step 5: Commit**

```bash
git add src/rodecaster_mcp/audiocheck/grade.py tests/test_audiocheck_grade.py
git commit -m "Voice check: per-category grades with blamed settings (#95)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Report table, CLI and docs

**Files:**
- Create: `src/rodecaster_mcp/audiocheck/report.py`
- Create: `src/rodecaster_mcp/audiocheck/__main__.py`
- Test: `tests/test_audiocheck_cli.py`
- Modify: `CLAUDE.md` (Layout block), `STATUS.md` (new top entry)

**Interfaces:**
- Consumes: `read_wav` (Task 2); `analyze` and `Measurements` (Task 3); `grade` and `CategoryGrade` (Task 4).
- Produces:
  - `format_report(m: Measurements, grades: Sequence[CategoryGrade]) -> str`: a Markdown table and summary line. Phase 2 reuses it for the chat readout.
  - `main(argv: list[str] | None = None) -> int`: 0 on success, 2 on any read or analysis error (the message goes to stderr).

- [ ] **Step 1: Write the failing tests**

```python
"""``python -m rodecaster_mcp.audiocheck`` and the report table (#95)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rodecaster_mcp.audiocheck.__main__ import main
from rodecaster_mcp.audiocheck.wavio import write_wav
from tests import audio_fixtures as af


def test_grades_a_wav_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "voice.wav"
    write_wav(path, af.add_hum(af.good()), af.RATE)
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Voice check: 8.0 s at 48000 Hz")
    assert "| noise | hum | FAIL |" in out
    assert "| level | loudness | PASS |" in out
    assert "Summary: level PASS, noise FAIL, tone PASS, effects PASS" in out


def test_short_file_is_a_clean_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "short.wav"
    write_wav(path, af.good()[: af.RATE // 4], af.RATE)
    assert main([str(path)]) == 2
    assert "need at least" in capsys.readouterr().err


def test_missing_file_is_a_clean_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "nope.wav")]) == 2
    assert "error:" in capsys.readouterr().err
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_audiocheck_cli.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'rodecaster_mcp.audiocheck.__main__'`.

- [ ] **Step 3: Implement the report and the CLI**

Create `src/rodecaster_mcp/audiocheck/report.py`:

```python
"""Plain-text grade table for a voice check (voice check, #95)."""

from __future__ import annotations

from collections.abc import Sequence

from rodecaster_mcp.audiocheck.analyze import Measurements
from rodecaster_mcp.audiocheck.grade import CategoryGrade

_MARK = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skipped": "----"}


def format_report(m: Measurements, grades: Sequence[CategoryGrade]) -> str:
    lines = [
        f"Voice check: {m.duration_s:.1f} s at {m.rate} Hz",
        "",
        "| Category | Check | Grade | Value | Target | Note |",
        "|---|---|---|---|---|---|",
    ]
    for cat in grades:
        for c in cat.checks:
            value = "" if c.value is None else f"{c.value:.1f} {c.unit}".strip()
            lines.append(
                f"| {cat.category} | {c.id} | {_MARK[c.grade]} | {value} | {c.target} "
                f"| {c.message} |"
            )
    lines.append("")
    summary = ", ".join(f"{cat.category} {_MARK[cat.grade]}" for cat in grades)
    lines.append(f"Summary: {summary}")
    return "\n".join(lines)
```

Create `src/rodecaster_mcp/audiocheck/__main__.py`:

```python
"""Grade a WAV file: ``python -m rodecaster_mcp.audiocheck voice.wav``.

Console settings are unknown here, so effect checks rely on the audio only.
"""

from __future__ import annotations

import argparse
import sys

from rodecaster_mcp.audiocheck.analyze import analyze
from rodecaster_mcp.audiocheck.grade import grade
from rodecaster_mcp.audiocheck.report import format_report
from rodecaster_mcp.audiocheck.wavio import read_wav


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rodecaster_mcp.audiocheck")
    ap.add_argument("wav", help="PCM WAV file with a voice recording")
    args = ap.parse_args(argv)
    try:
        samples, rate = read_wav(args.wav)
        m = analyze(samples, rate)
    except (OSError, ValueError) as exc:  # ClipTooShortError is a ValueError
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(format_report(m, grade(m)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run the whole suite and every check**

Run: `uv run pytest -q && uv run mypy src && uv run ruff check && uv run ruff format --check`
Expected: 1,004 passed, 2 skipped.

Sanity run on a synthetic clip with several problems at once:

```bash
uv run python -c "
from tests import audio_fixtures as af
from rodecaster_mcp.audiocheck.wavio import write_wav
write_wav('hw/out/demo.wav', af.add_reverb(af.add_hum(af.speech_like(level_dbfs=-26))), af.RATE)"
uv run python -m rodecaster_mcp.audiocheck hw/out/demo.wav
```

Expected: loudness FAIL (about −26.8 LUFS), noise-floor FAIL, hum FAIL (60 Hz), tone PASS, reverb `----` with "Couldn't measure a reverb tail", and the summary `level FAIL, noise FAIL, tone PASS, effects PASS`. (`hw/out/` is gitignored; create it with `mkdir -p hw/out` if needed.)

- [ ] **Step 5: Docs**

In `CLAUDE.md`, in the Layout block, add after the `checkup/` line:

```
  audiocheck/    voice check (#95): analyze a voice clip, grade it per category (optional `audio` extra)
```

In `STATUS.md`, add a new top entry (below the intro paragraph):

```markdown
## 2026-12-07: voice check phases 0–1 (#95)

- **Phase 0:** `docs/runbooks/voice-check-desk-check.md` (H21; Pro II P-H) and `scripts/voice_check_probe.py` (device list, per-channel levels, test tone; saves no audio). The Duo shows up as "Main Multitrack" (20 in / 2 out) and "Chat" (2 in / 2 out).
- **Phase 1:** new optional `audiocheck` package (`pip install rodecaster-mcp[audio]`: numpy, pyloudnorm). `analyze` measures loudness, true peak, clipping, noise floor, 50/60 Hz hum in pauses, low/high tone balance, echo and reverb decay. `grade` gives pass/warn/fail per category (level, noise, tone, effects) with blamed settings; effects need two signals (audio and setting). `python -m rodecaster_mcp.audiocheck file.wav` grades any WAV.
- Thresholds are provisional, set on synthetic fixtures; real takes in runbook step 5 recalibrate them. No voice recordings in the repo. CI now installs extras; the server never imports numpy (guard test).
```

- [ ] **Step 6: Commit and open the PR**

```bash
git add src/rodecaster_mcp/audiocheck/report.py src/rodecaster_mcp/audiocheck/__main__.py \
  tests/test_audiocheck_cli.py CLAUDE.md STATUS.md
git commit -m "Voice check: report table and WAV grading CLI (#95)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push -u origin scott/voice-check-phase-1
gh pr create --title "Voice check phases 0–1: desk-check runbook, analyzer and grader (#95)" \
  --body "Implements docs/plans/2026-12-07-voice-check-phase-0-1.md. Refs #95."
```

---

## After this plan

1. Scott runs the H21 desk check on the Duo; Yash runs the P-H check on the Pro II when he's ready.
2. The results go into the protocol docs, then the phase 2 plan (capture, `record_voice_check`, `play_clip`, building `ChannelSettings` from the live tree) is written against them.
3. Runbook step 5 (real takes) recalibrates the thresholds in `grade.py`.
