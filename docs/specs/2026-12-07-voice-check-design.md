# Voice check ("Check my audio"): design

Status: proposed (2026-12-07). Issue #95. Owner: Scott; Pro II desk checks
with Yash.

## Goal

Start from the console checkup as a baseline. Then record the user's voice
through the console, measure the recording, grade it, and offer a few setting
options. The user hears each option next to the baseline and either keeps the
baseline or applies one option on the console and confirms it with a second
recording.

It is the measured counterpart to `run_checkup`. The checkup audits settings
against a show profile; the voice check audits settings against what the
audio actually sounds like.

## Decisions (brainstorm, 2026-12-07)

1. **Preview in software, then confirm on the console.** Options are
   previewed by processing the recorded clip in software. The console is
   touched only when the user applies the option they picked, followed by one
   confirmation recording. This keeps writes to a single approved change and
   lets the Pro II use everything up to the preview.
2. **Listen through the console.** Clips play back over USB into the
   RØDECaster, so the user hears them on their own headphones and monitoring.
   The assistant runs the comparison by voice ("baseline… now option 2").
   There is no web page in v1; the baseline view is a short readout in chat.
3. **A grade per category.** Level, noise, tone and effects each get
   pass/warn/fail with the measured value and the target, for example
   "Level: warn, −24 LUFS, target −16". There is no overall score.
4. **Three kinds of option.** Option 1 is the smallest change that clears the
   warns and fails. Option 2 is a fuller fix that also polishes passing
   categories. Option 3 is one style alternative. Each option says which
   grades it should change. "Keep the baseline" is always offered. If
   everything passes, only the style option is offered, or "you're good".
5. **A fixed engine in code.** Code measures, grades, builds the options and
   renders the previews. The assistant asks for consent, explains, plays clips
   and takes the user's choice. The same clip always gives the same options,
   and every option uses only allowlisted properties. Letting the user tweak
   an option ("less bass") is a later phase.

## Architecture

A new package, `src/rodecaster_mcp/audiocheck/`, next to `checkup/`:

| Module | Job | Hardware |
|---|---|---|
| `capture.py` | Find the RØDECaster's Core Audio device by name; record N seconds of the chosen USB channels (raw mic and processed); play clips back to the console | Yes, audio only (no HID) |
| `analyze.py` | Clip → `Measurements`: integrated LUFS, true peak, crest factor, noise floor, 50/60 Hz hum and harmonics, energy per band, sibilance energy, reverb/echo signs (decay tail, autocorrelation) | No; pure numpy/scipy |
| `grade.py` | `Measurements` + channel settings snapshot → `CategoryGrade`s (level, noise, tone, effects): grade, value, target, likely setting | No |
| `options.py` | Grades + settings → up to three `Option`s. Each is a list of allowlisted `(objID, property, value)` changes plus the expected grade changes | No |
| `render.py` | Raw clip + `Option` → preview clip, using simple DSP models (HPF, shelf/peak EQ, compressor, gate, gain) | No |
| `session.py` | One session's clips in a private temp directory; deleted on end, on server exit, or after 30 minutes idle | No |

- **Optional extra.** `pip install rodecaster-mcp[audio]` adds `sounddevice`,
  `numpy`, `scipy` and `pyloudnorm`. Without it the voice-check tools are not
  registered and `get_status` gives the install command.
- **Settings come from the live tree.** `grade` and `options` read the channel
  through the same read path as `run_checkup`. The baseline is that channel's
  `run_checkup` findings plus the measured grades.
- **Hardware boundary.** `capture.py` is the only module that touches
  hardware, like `transport/`. `tests/test_no_hardware.py` adds `sounddevice`
  to its guard.
- **Rule 7.** Audio goes through Core Audio, not the vendor HID interface, so
  it does not count as opening the device. Reading settings still needs the
  RØDECaster App closed, as today.

### Capture source

Previews need the mic signal **before** the console's processing, because
compression and reverb can't be removed from a processed clip. Where the
console offers it, `record_voice_check` records two tracks at once:

- **raw** (unprocessed mic): the source for previews;
- **processed** (the channel as listeners hear it): what gets graded as the
  baseline.

If no unprocessed track exists, record processed only and limit options to
changes that only add or cut (lower lows, softer highs, less level). Say so
in the result.

## MCP surface

| Tool | Kind | Behavior |
|---|---|---|
| `record_voice_check(channel, seconds=10, consent, compare_to=None)` | read-only (records audio) | Refuses unless `consent=true`. Records, analyzes, grades, builds options and renders previews. Returns `session_id`, the baseline (checkup findings + grades) and the options with their changes and expected grade changes. With `compare_to`, also returns before/after grades against that session. |
| `play_clip(session_id, clip)` | read-only | Plays `baseline`, `raw`, `option-1`, `option-2` or `option-3` through the console; returns what played and for how long. |
| `apply_audio_option(session_id, option)` | **mutating** | Sends the option's changes through the existing SafeWriter (allowlist, dry-run default, per-property owner approval, Duo only). Registered in `server._register_mutating_tools`, so `RCD_READ_ONLY` hides it. |
| `end_voice_check(session_id, keep=false)` | read-only | Deletes the clips; `keep=true` saves them to a folder the user names. |

Tools never return audio bytes, only numbers and labels.

### Prompt `check-my-audio`

1. **Baseline.** Run `run_checkup` for the channel; show a short readout.
2. **Consent.** "I'll record about 10 s from Channel 1. Speak normally, at
   your usual distance. OK?" Ask again before every recording.
3. **Record and review.** `record_voice_check`; show the grade table
   (category, grade, value, target, likely cause). Offer `play_clip baseline`.
4. **Options.** One line per option; play each; flip on request.
5. **Choose.** Keep the baseline (done) or pick one: show the exact changes,
   then the dry-run frames, ask for a yes, then `apply_audio_option`.
6. **Confirm.** New consent; `record_voice_check(compare_to=…)`; show
   before/after grades and ask whether it matches the preview.
7. **Clean up.** `end_voice_check`.

On models without real writes (Pro II today) the flow stops after step 4 with
the settings to change by hand.

## Safety

- **No new write path.** `apply_audio_option` hands `(objID, property, value)`
  changes to SafeWriter. Each must be in the state dump **and** on the
  allowlist; denylisted items stay refused (rules 2 and 5).
- **Options use only allowlisted properties for that model.** Today that is
  `hpfOn` (Tier 1), the strip processing on/off booleans (Tier 2: gate,
  compressor, de-esser, APHEX, EQ, bypass) and the processing amounts and
  voice-FX booleans (Tier 3). A fix that needs anything else, such as input
  gain (not on the allowlist), becomes a "change this by hand" finding, not an
  option.
- **Tier gate.** The gate's default tier is 1. Options that need Tier 2 or 3
  are listed as manual unless the server is configured for that tier; the
  result says which tier would enable them.
- **Values are raw units.** Tier 3 processing amounts are stored as doubles in
  0–1, and the mapping to Hz, dB or ratio is not yet known. `options.py` and
  `render.py` need a measured unit map per model and firmware (phase 0)
  before they can propose or preview an amount. Until a property's map is
  measured, options may only switch it on or off.
- **Rule 8.** A property not hardware-verified on this model and firmware is
  refused until its owner approves at the desk. Dry-run needs no approval.
- **Rule 6.** No fader writes. Level fixes use `compressorGain` or are manual
  (input gain).
- **Partial apply.** Changes are applied in order and each is verified. On a
  failure, stop and report what changed and what didn't, with the baseline
  values for undoing. There is no automatic rollback; the assistant can undo
  on a yes.

## Privacy

- Clips stay in memory and a mode-0700 temp directory, are never sent
  anywhere, and are deleted by `end_voice_check`, on server exit, or after 30
  minutes idle. Nothing is kept unless `keep=true`.
- Consent is required for every recording, both in the prompt and through the
  `consent` argument.

## Errors

| Case | Response |
|---|---|
| Audio extra not installed | Tools not registered; `get_status` gives the install command |
| No RØDECaster audio device | Ask whether USB is connected and the console is selected in Sound settings |
| No unprocessed track | Record processed only; options limited to add/cut changes, with a note |
| Silent or very quiet clip | "Wrong source" finding: channel muted in the USB mix (#24) or the wrong mic |
| macOS microphone permission denied | Explain how to grant it to the host app (Claude Desktop or the terminal) |
| Clipped recording | Level = fail; suggest less gain; skip previews that would make it louder |

**Effects need two signals.** An "effect left on" finding needs both a sign
in the audio and the setting switched on. Reverb heard with the effect off is
reported as room sound, not as an effect.

## Testing

No hardware, as for the rest of the repo.

- **Synthetic audio fixtures, made in code:** speech-shaped noise, 60 Hz hum,
  clipping, quiet with a high noise floor, heavy low end, heavy sibilance,
  added reverb tail. No voice recordings in the public repo.
- **analyze:** each measurement is within tolerance on its fixture; LUFS is
  checked against `pyloudnorm`.
- **grade:** table tests for pass/warn/fail boundaries and for the two-signal
  effects rule.
- **options:** snapshot of the options for each fixture on the Duo and
  Pro II fixture trees; a test asserts that every proposed change is
  allowlisted for that model.
- **render:** each DSP step moves the measurement it should (HPF lowers
  energy below 100 Hz, and so on); rendering is deterministic.
- **Tools:** `capture` is mocked; `apply_audio_option` runs through the mock
  transport in dry-run, including the partial-failure report.

## Phases

Each phase is one PR with its own issue.

0. **Desk checks.** Scott (H-check, Duo) and Yash (P-H check, Pro II):
   - the USB channel map per strip, and whether an unprocessed track exists;
   - which USB output plays back into the headphones;
   - the unit map for the processing amounts (HPF frequency, EQ gains,
     compressor, gate, de-esser) at a few known values.
   These set what phases 2–4 can do.
1. **Analysis and grading.** Pure code and fixtures. Useful alone: it can
   grade a WAV file.
2. **Capture and review.** `record_voice_check` (grades only), `play_clip
   baseline`, `end_voice_check`, and the first half of the prompt.
3. **Options and previews.** `options`, `render`, and playback of options.
4. **Apply and confirm.** `apply_audio_option`, the before/after re-record,
   and the manual path for the Pro II.
5. **Later.** Tweaking an option ("less bass"); an optional HTML report page.

## Out of scope

- An overall quality score.
- Assistant-chosen settings outside the engine's options.
- Batch auto-tuning, saved voice profiles, scheduled checks.
- Writing to any property not on the allowlist, or to the Pro II, until
  existing rules allow it.

## Phase 3 addendum: options and previews (brainstorm, 2026-12-07 night)

Written after the phase 2 desk test. Where this section differs from the
sections above, this section wins.

### Decisions

1. **Previews come from the processed track, and only add or cut.** Scott's
   Duo records Post-fader with processing, and a raw track exists only with
   Multitrack Pre-fader + Bypass processing (DUO-PROTOCOL §9.1). Asking the
   user to switch that before every check is too fiddly, so phase 3 renders
   previews from the processed strip track (the graded clip). Only linear
   changes are previewed: gain, high-pass, low and high shelf. Gate,
   compressor, de-esser and APHEX changes are never previewed (they can't be
   undone from processed audio). This replaces "Capture source" above for
   phase 3.
2. **Playback stays on the Mac's default output, with the warning.** Same as
   phase 2: `play_clip` names the output and sets `into_console` when it is a
   RØDECaster device (on Scott's Mac, Duo Chat feeds the mix and the
   Recording bus). This replaces decision 2 ("listen through the console").
3. **A recipe per finding; the preview grades itself** (approach A, chosen
   over a parameter search and fixed presets). Every option's preview is run
   through `analyze` and `grade`, and the option reports those measured
   grades, not expected ones.
4. **Nothing is written in phase 3.** Options carry console values (for
   mapped properties) and by-hand instructions. Applying is phase 4.

### Modules

| Module | Job |
|---|---|
| `units.py` | Unit map per model and firmware, from DUO-PROTOCOL §9.3. Duo 1.7.7 only: `hpfFrequency` (skew 0.5, 20–200 Hz, `verified`) and `compressorGain` (linear 0–9 dB, `fit`: one exact point). Converts stored 0–1 values to and from Hz or dB. Any other property, model or firmware is unmapped. |
| `render.py` | Processed clip + a list of `Step`s (`gain(db)`, `highpass(hz)` at 12 dB/oct, `low_shelf(hz, db)`, `high_shelf(hz, db)`) → preview clip, with `scipy.signal` biquads (RBJ cookbook, second-order sections). Never louder than −1 dBTP: if the gain would pass it, the gain is reduced to fit and the step reports `capped`. Deterministic. |
| `options.py` | Measurements + grades + current settings → `OptionSet`: up to three `Option`s, by-hand-only advice, and whether the clip allowed options at all. |

The current values come from the live tree: `ChannelSettings` gains
`values`, the stored floats of the mapped properties (`hpfFrequency`,
`compressorGain`), read by the same `_channel` path as the processing
flags. A missing value means unmapped (by hand).

`scipy` is already installed through `pyloudnorm`; it is added to the `audio`
extra explicitly because `render.py` imports it.

### Recipes

| Finding (warn or fail) | Preview step | On the console |
|---|---|---|
| loudness too low or too high | `gain` to the target | makeup gain (`compressorGain`, between 0 and 9 dB) only if the compressor is already on; the rest (or all of it, with the compressor off) as "by hand: input gain about ±N dB". Switching the compressor on is never suggested here: it can't be previewed. |
| low end too heavy | `highpass` raised in 10 Hz steps up to 120 Hz, then `low_shelf` at 200 Hz for what's left | `hpfFrequency` new value (and "turn the HPF on" if it's off); the shelf as "by hand: Low EQ about −N dB" |
| highs too harsh | `high_shelf` at 5 kHz | "by hand: High EQ about −N dB" |
| noise, hum, reverb, echo | none | by-hand advice only (the grader's existing messages) |

Targets per option:

- **Option 1, smallest fix:** each failing or warning check to the edge of
  its pass band (−19 LUFS, low end −2 dB, highs −6 dB). *Final review:* it
  aims 0.5 dB inside the edge (−18.5 / −13.5 LUFS, −2.5 dB, −6.5 dB), since
  the preview is slightly optimistic (stacked high-pass; the compressor holds
  back part of an input gain boost).
- **Option 2, fuller fix:** to the middle (−16 LUFS, low end −4 dB, highs
  −9 dB). Offered only if it differs from option 1.
- **Option 3, style:** "warmer" (high shelf −2 dB) if the highs are above
  −12 dB vs mids, otherwise "brighter" (high shelf +2 dB), on top of option 2
  (or on the baseline if nothing needed fixing).
- Everything passes: only option 3, and "you're good" is the headline.
- **No options** when the clip has no signal, is digital silence, or is
  clipped (`clipped_fraction` at or above the fail line): the result says
  why. A clipped clip is never boosted.

The steps for a recipe are computed from the measurements, then the preview
is rendered and re-graded once; there is no iteration. If a fix falls short
(the cap, or the 120 Hz HPF limit), the measured `grades_after` shows it and
the option's summary says so.

### MCP surface (phase 3)

- `record_voice_check` adds:
  - `options`: each with `id` (`option-1`..`option-3`), `kind` (`smallest`,
    `fuller`, `style`), `summary`, `console_changes` (property, from and to as
    screen value and stored value, map status), `by_hand` (strings),
    `grades_after` (category → grade) and `capped`;
  - `by_hand_only`: advice no option can preview;
  - `no_options_reason` when options were withheld.
- Previews are rendered during `record_voice_check` and held in the same
  in-memory session (`CLIPS` grows to `baseline`, `option-1`..`option-3`).
- `play_clip(session_id, clip)` accepts `baseline` and the session's option
  ids; anything else is `unknown_clip` listing what the session has.
- `end_voice_check(keep=true)` saves every clip in the session.
- On a model or firmware without a unit map, every change is by hand;
  previews still render.

### Prompt steps

4. **Options.** One line per option (summary and measured grades). Offer to
   play each one and the baseline; say which is playing ("baseline… now
   option 1").
5. **Choose.** Keep the baseline, or pick one: give its console values and
   by-hand steps for the user to do. Phase 4 will offer to apply the console
   values. Suggest only.

### Testing

- `units`: round trips at the H21 points (70.0 Hz ↔ 0.527046,
  100 Hz ↔ 0.6667, 2.1 dB ↔ 0.233333); unmapped properties, models and
  firmware return None.
- `render`: the high-pass lowers `low_ratio_db`; each shelf moves only its
  band; gain moves LUFS by its amount; the −1 dBTP cap holds and reports
  `capped`; the same input gives the same output.
- `options`: table tests on fixtures. A take like the desk's second one
  (−31.3 LUFS, low end −0.5 dB, makeup at 2.1 dB) gives option 1 = makeup
  gain to 9 dB, input gain by hand, HPF about 100 Hz. All-pass gives only the
  style option; silence and clipping give no options; every
  `console_changes` property is on the allowlist for that model.
- Tools, with the fake audio: options are returned, `play_clip option-2`
  plays the rendered clip, `unknown_clip` lists the session's clips, `keep`
  saves every clip.
