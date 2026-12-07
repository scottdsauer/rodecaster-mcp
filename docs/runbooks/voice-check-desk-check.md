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

macOS must allow microphone access for the terminal app that runs the probe.
Check System Settings → Privacy & Security → Microphone. Without it, macOS
records silence, and every channel reads as dead. That looks like "no channel
carries signal".

For each strip you use (start with Mic 1):

1. Talk steadily into that mic and run:

   ```sh
   uv run --with sounddevice --with numpy python scripts/voice_check_probe.py levels
   ```

2. Note which channels light up and at what level. Usually that's one or two
   channels for the strip, plus the stereo mix. Keep your talking level steady
   between runs and treat a change of 3 dB or more as real.
3. On the console, switch that channel's processing to bypass (or turn the
   compressor, EQ and APHEX off), then run `levels` again. If a channel's level
   or peak changes, it carries the **processed** signal; if it doesn't, it's
   **raw**. If no channel changes, write down "no raw track".
4. Do the same with the channel muted. Compare whether the strip's own
   multitrack channel drops out, versus only the stereo mix channels.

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
the rodecaster MCP server's `get_property(path, name)`:

```
get_property([26], "hpfFrequency")   # [26] = Mic 1's strip on Duo 1.7.7; other strips: list_channels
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
voice effect on; the echo voice effect deliberately on; drawn-out vowels or slow
speech with no effects (echo detection was set on synthetic noise and may
misfire on long vowels); and the room with a fan or computer running.

Record one strip's track as a mono or stereo file, or use `--channel N` to pick
the strip's track from a multitrack file (files with more than 2 channels are
refused without it). Then run:

```sh
uv run python -m rodecaster_mcp.audiocheck hw/out/<take>.wav
# multitrack file: add --channel N (1-based)
```

Note where the grades disagree with your ears. Those notes recalibrate the
provisional thresholds in `audiocheck/grade.py`.

## 6. Write it up

Add a section to the protocol doc ("Audio interface and processing units,
H21"), with the tables from steps 2–4 and the firmware version. Comment on #95
with a summary. These results unblock the phase 2–4 plans.
