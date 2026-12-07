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
