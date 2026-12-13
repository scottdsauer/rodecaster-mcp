# STATUS: rodecaster-mcp progress log

Newest first. See PLAN.md §4 for phase definitions and exit criteria.

## 2026-12-13: release 0.4.3

- Version 0.4.3 in `__init__.py` and both `server.json` fields; README pin example updated; website preview exports regenerated.
- Voice check: compressor gain is shown the way the console shows it (0.1 steps, a tie rounds down: 4.0 dB, not 4.1) and is now a verified map; DUO-PROTOCOL §9.3 corrects compressor ratio to 1.5-4.5 and verifies threshold, from SirColeslaw's readings (#134, #138).
- Snapshots: float jitter (the same screen value stored as a slightly different double) is no longer a change in `diff_snapshot`, `plan_restore` or the restore staleness check; `diff_snapshot` reports `float_jitter_count` (#139, #140).
- CI also runs the tests without extras, as the release workflow does (#137), after the first 0.4.2 tag run failed on that (#136).

## 2026-12-13: release 0.4.2

- Version 0.4.2 in `__init__.py` and both `server.json` fields; README pin example updated; website preview exports regenerated (they embed the version).
- Ships everything merged since 0.4.1: the RODECaster App check on Windows (#130), voice check on Windows picking the full multitrack entry, rescanning and naming a busy input (#132, #133, tested by SirColeslaw), and the panel's activity feed in its own scrolling pane (#129).
- Known: the compressor gain unit map reads about 0.1 dB high at some values (#134); waiting on exact readings.

## 2026-12-10: voice check on Windows (#131)

- Reported by SirColeslaw (Duo fw 1.7.7, Windows 11 Pro), who found all three causes. **Device choice:** PortAudio lists the console once per host API, and the first name match was DirectSound, which claims 20 inputs at 44.1 kHz but carries audio only on inputs 1-2, so the check graded silence. `capture.pick_input` now takes the entry with the most inputs, then 48 kHz, then Core Audio > WDM-KS > WASAPI > DirectSound > MME. macOS has one entry, so nothing changes there.
- **Stale device list:** PortAudio reads devices once. When the console isn't found, `find_input` rescans (sounddevice's private `_terminate`/`_initialize`) and looks again, so switching Multitrack USB on no longer needs a server restart.
- **Multitrack USB off:** `OUTPUT.outputMultiMode = 0` (Settings > Outputs > Multitrack > USB 1 Output: Off). `record_voice_check` refuses with `[multitrack_off]` and says what to change; `get_status` reports `voice_check: "unavailable: ..."` instead of `"available"`.
- Messages name the current OS's settings (sound input, microphone privacy) instead of always macOS; "the Mac's default output" only on macOS.
- Channel 6's track (inputs 13-14) is confirmed (`DUO_CONFIRMED` = 1, 3, 6). `docs/DUO-PROTOCOL.md` §9.1 and new §9.4 (Windows host APIs).
- Tests: the Windows device list from the issue, tie-breaks, rescan when missing (and not when found), per-OS hints, multitrack-off refusal and status.
- **SirColeslaw's test on Windows** (same setup, read-only and dry-run): multitrack-off refusal and status, reconnect after switching to Post-fader and a full recording (WDM-KS, −23.1 LUFS) all worked. **Catch:** WDM-KS needs the device to itself, and an idle NVIDIA Broadcast session on the multitrack input made opening fail with `PaErrorCode -9996`, with a hint that pointed at microphone privacy.
- **Follow-up:** on −9996, `record` rescans once and retries if the console comes back with the same inputs and rate (a stale index after re-enumeration, the case the find-time rescan misses). If it still fails, the refusal says another program is probably using the console's input, names Discord, NVIDIA Broadcast, OBS and Teams, and says to change the default input; the privacy hint comes last. Other PortAudio errors keep the privacy hint. Tests: stale index retried, busy input on Windows, no retry on a differently shaped entry, other errors unchanged.

## 2026-12-10: check for the RODECaster App on Windows (rule 7)

- `app_guard` looked for the app only with `pgrep -x`. Windows has no `pgrep`, so the check logged "rule 7 is unguarded" once and then always answered "not running": on Windows the server would open the console while the RODECaster App holds it.
- On Windows the check now asks `tasklist /FI "IMAGENAME eq RODECaster App.exe" /FO CSV /NH` (RODECaster App 2.0.116, Windows 11). `tasklist` exits 0 with or without a match and prints a localized message when there is none, so a match is a CSV row that starts with the quoted image name. If `tasklist` is missing or fails, the check reports nothing and logs that it could not check, as before. The `pgrep` path is unchanged.
- Whether Windows lets two programs open the control interface at once (the Windows counterpart of H15) is **not tested**; this only makes the rule 7 check work there as it does on macOS.
- Tests (subprocess faked): a matching row in either case, the English and German "no tasks" messages, empty output, rows for other images, a non-zero exit and a missing `tasklist`.

## 2026-12-09: the activity feed scrolls on its own

- Requested by Yash: on wide screens (900px and up) the Activity column is now its own pane. It stays in view, its list scrolls by itself (`overscroll-behavior: contain`), and scrolling it no longer moves the desk. CSS only, in `panel.css`; the website preview sizes the pane to its column with a container query in `web/chat.css`.
- Narrow screens are unchanged (desk above, feed below, one page scroll).

## 2026-12-09: release 0.4.1

- Version 0.4.1 in `__init__.py` and both `server.json` fields; README pin example updated; website preview exports regenerated (they embed the version).
- A patch release for Windows: the console is now found when hidapi reports a generic product string (#125, contributed by parnic and checked on a Duo on Windows 11). Matching docs updated in #127.

## 2026-12-09: find the console on Windows when hidapi reports a generic product name

- On Windows 11 (Duo, fw 1.7.7, hidapi via `hid`), the control interface enumerates with `product_string = 'HID Interface'` (the USB interface string) and `manufacturer_string = 'RØDE'`, so the "product name contains rodecaster" check rejected it and every tool reported "No RØDECaster HID control interface found".
- `select_device` now also accepts an entry whose product string doesn't name the console when its manufacturer folds to `rode` **and** the OS reports interface 9. VID, usage page `0xFF00`, the interface-9 rule and the tie-breakers are unchanged; the PID is still never looked at.
- Tests: the Windows case, and that the fallback rejects any other manufacturer, a missing one, interface 3, an unreported interface number, another usage page or another VID.

## 2026-12-09: release 0.4.0

- Version 0.4.0 in `__init__.py` and both `server.json` fields; README pin example updated; website preview exports regenerated (they embed the version). A minor bump: new tool and env flags since 0.3.0.
- **Ships:** the virtual console (#117): `RCD_SIMULATOR=duo|pro2` runs the real server against a simulated console with a demo show (phase 1, #118); the live panel (`open_panel`, `reason` arguments, `RCD_RECORD` recorder; phase 2, #119); the playable virtual desk laid out like a real Duo (#120, #121). The GitHub release also carries `try-rodecaster.zip`, the static website preview (phase 3, #123).
- README: the website preview link says "coming soon" until the blog page is live.

## 2026-12-09: website preview with a scripted chat (#117 phase 3)

- **Spec and plan:** `docs/specs/2026-12-09-website-preview-design.md`, `docs/plans/2026-12-09-website-preview.md`. A static page where a visitor chats with a scripted assistant that drives a virtual Duo through the real tool names; no AI, no console, no network after load.
- **Engine** (`web/engine.js`): the console as the panel's view model, emitting panel events (schema v1). Mirrors the real server's tools, refusal texts (master, unmapped Wireless, unassigned strip, tier 2, unknown channel), noops, `_panel_args` for activity args, automatic snapshots (`auto: before <tool>`, first real write of a burst; no panel event), snapshot choice (the user's newest, else the newest automatic), restore plans whose lines read live → snapshot value, `snapshot restored` only when something was sent, and the four console checkup rules. All-or-nothing on a thrown error. DOM-free; runs under Node.
- **Scripted assistant** (`web/intents.js`): phrasings → real tool calls with a `You asked: "…"` reason; honest replies for each refusal; checkup fix chips only for fixes the engine wouldn't refuse. **Chat** (`web/chat.js`): messages, tool cards, chips, Reset (late replies after a Reset are dropped); designed by Fable.
- **Panel `?demo` mode:** events from the in-page engine, desk clicks go to it; demo labels credit the preview assistant, not Claude.
- **Fidelity:** `scripts/web_golden.py` drives the real simulator through `SCENARIO` and exports `web/data/demo.json` (values and texts, never hand-typed), `web/test/golden.jsonl` and `web/test/scenario.json`; `web/test/fidelity.test.mjs` replays it through the engine and must match (activity args, outcomes, refusal texts, changes, snapshot events, diff snapshot and fields, plan writes and directions, findings). A pytest fails if the exports are stale.
- **Refactor:** `domain.mute.MUTE_PROPERTY` names the mute property in one place (checkup rules, handlers, export).
- **Build/CI/release:** `scripts/build_web.py` assembles `dist/try-rodecaster/` (static files from `web/` plus the panel's `panel.js`, `panel.css`, `desk.js`, and `demo-data.js`); `--zip` writes `dist/try-rodecaster.zip`; it refuses a stale export (`--skip-check` for quick local rebuilds). The page has a CSP (`default-src 'self'`). CI runs `node --test web/test/*.test.mjs` (Node 22, no npm dependencies); a `web` job in the release workflow attaches the zip to the GitHub release. README links the preview, marked as coming with 0.4.0.
- **Found while building:** the real checkup suggests `mute_channel` for a strip with no input assigned, which the safety layer refuses (`channelInputSource < 0`); the preview shows that finding without a fix chip. Filed as #122.

## 2026-12-08: virtual desk laid out like a real Duo (#117)

- Scott sent a photo of his Duo: the desk now follows its top panel. Touchscreen top left (the mixer page: vertical meters per strip, mute badge, and the selected channel's processing chips); phones knobs with LED rings and the dial top right; four outlined strips bottom left (coloured channel button, fader, listen + mute at the bottom); six SMART pads in a 3x2 box with bank buttons bottom right. Built by Fable.
- The coloured channel button picks which channel the screen shows, as on the Duo (page-local, never sent). Listen and bank buttons are display only.
- Fix found in real Chrome: a `:active` translate on the channel button moved its hit box inside the tilted 3D desk, so real clicks landed on the strip (scripted clicks worked). Press feedback is brightness now.
- Verified with real clicks against a live simulator: channel select, EQ tap, mute press, fader drag, meter tap.

## 2026-12-08: virtual console phase 2b: the virtual desk (#117)

- Scott: "when i said simulator i was thinking virtual 3d rodecaster that you can click on slide faders etc." Spec addendum in `docs/specs/2026-12-08-virtual-console-design.md`. Decisions: controls are the simulator's physical controls; a faithful Duo look (text label and "unofficial · virtual" tag, no logo artwork); 2.5D, no three.js.
- `simulator/desk.py`: mute button, fader and touchscreen toggles, as a hand does them on a Duo (DUO-PROTOCOL §8: `mutePressed`, strip mute and linked cascade, release; `faderLevel` 0-127 and `mixLevelWithAnchor`). It acts on the `SimulatedDevice`, which notifies the server like firmware, never through Claude's tools.
- `POST /desk` on the panel host: simulator (Duo) only, 404 for a real console; token header, Origin, Host and JSON required.
- The simulated Duo uses the real strip-to-source wiring (H7). Claude can't mute the Wireless strip (source 19's row is unmapped, #45/H8), as on hardware; a hand on the desk can. Demo show rewritten for that layout.
- Contract: `fader`, `level`, `label` per channel; `hello.desk` = `interactive` / `mirror` / null; change field `level`. Shows get `fader_level`.
- Panel: `desk.js` + panel/CSS changes, designed and built by Fable: a tilted 2.5D Duo (touchscreen, 6 SMART pads, phones knobs, dial, 4 faders with lit mutes), draggable faders (pointer, touch, keyboard), lit state only from the stream, Claude/console flashes, mirror and replay modes, an enlarged touchscreen on phones.
- Verified in real Chrome against a live simulator: a fader drag, a mute press and an EQ tap each came back as "by hand"; a Claude call landed in violet beside them.

## 2026-12-08: virtual console phase 2: event stream, recorder, live panel (#117)

- **Plan:** `docs/plans/2026-12-08-virtual-console-phase-2.md`. Event contract: `docs/panel-events.md`.
- **View model** (`panel/viewmodel.py`): names, mute (domain layer), processing on/off, HPF Hz where verified; nothing else exists, so secrets can't reach the panel (canary test). Simulator views hide source hints (its source codes are a convention).
- **Event hub** (`panel/hub.py`): thread-safe, never blocks a producer; a slow subscriber is dropped. Activity start/end for every tool call (an `MCPServer` subclass), new optional `reason` argument on mutating tools and `take_snapshot`, snapshot and approval events, view changes from the poll loop (only while someone watches, only when the tree changed) with `cause` = the activity id inside its window, else null ("at the console"). `DeviceManager.peek` reads without connecting. MCP's "Error executing tool" prefix is stripped from refusal details.
- **Recorder** (`RCD_RECORD`, simulator only, refused otherwise; also refuses a non-simulated `hello`). `scripts/record_sample_session.py` writes `docs/examples/simulator-session/session.jsonl`.
- **Local host + `open_panel`** (`panel/host.py`): stdlib HTTP + chunked SSE on 127.0.0.1, random port, 32-byte token, Host check, GET only, CSP `default-src 'self'`, no-referrer; disconnects stay out of stderr.
- **Panel** (`panel/static/`), designed and built by Fable: activity feed first (Claude's reason as the hero text, refusals as the safety layer at work), channel strips, violet/teal/amber attribution for Claude/console/safety, session tally, live and replay modes (play, pause, scrub, speed), light and dark, 375 px. Checked in real Chrome against the live host: three tool calls streamed with reasons and causes, no console errors.
- Found while testing: headless Chrome can't screenshot a page with an open event stream (it waits for the network to go idle), which first looked like a server bug; the stream now uses chunked encoding anyway.

## 2026-12-08: virtual console phase 1: shipped simulator (#117)

- **Spec and plan:** `docs/specs/2026-12-08-virtual-console-design.md`, `docs/plans/2026-12-08-virtual-console-phase-1.md`. Why: see and trust what an AI does to a console before letting it touch one; try the server with no hardware.
- **New `simulator/` package**, shipped in the wheel: `SimulatedDevice` (moved from `transport/mock.py`, re-exported), the two public structure fixtures as package data (a test checks they match `fixtures/`), the first MIX run linked and the strip-mute cascade derived from the layout, one input source per strip (a simulator convention; H7 is unverified).
- **Demo show:** `simulator/shows/duo-meeting.toml`, hand-written (mic with processing on Channel 1, computer audio on Channel 2, phone muted on Channel 3). Mute polarity and Hz go through the domain layer; errors name the setting. The Pro II starts from neutral values.
- **`RCD_SIMULATOR=duo|pro2`:** the server uses the simulator's transport factory and never builds the USB transport (a fresh-process test checks `hid` is never imported); no fallback to the simulator without it. Dry-run defaults off in simulator mode. `simulated` on `get_status`, `server_info` and every write outcome; the instructions tell Claude to say so; approval prompts start with `[SIMULATOR]`. The RØDECaster App guard is skipped for a virtual console. The voice check says "not available in the simulator yet".
- **Snapshots stay on their side:** `simulated: true` tag, `<snapshot dir>/simulated/` folder, and `plan_restore` refuses a mismatch both ways (the simulator reports the same model and firmware, so the same-device check alone can't tell). Untagged snapshots count as real.
- **Pins:** `verified_on` is pinned to today's two Duo 1.7.7 entries, and the simulator package never mentions it.
- **CI:** a new step runs `scripts/sim_smoke.py`: the real server over stdio with `RCD_SIMULATOR=duo`, `get_status` and `list_channels` through an MCP client.
- No CLAUDE.md safety rule changes and no edits under `safety/`.

## 2026-12-07: release 0.3.0

- Version 0.3.0 in `__init__.py` and both `server.json` fields; README pin example updated. A minor bump: new tools since 0.2.1.
- **Ships:** configuration snapshots (#102: `take_snapshot`, `list_snapshots`, `diff_snapshot`, `plan_restore`, `restore_snapshot`, automatic snapshots before writes, recovery mode; #103-#110, #113), voice check phases 0-3 (#95: `record_voice_check`, `play_clip`, `end_voice_check`, the `check-my-audio` prompt and the optional `audio` extra; #98-#101, #112, #115), and the strip-mute verify fix (#111).
- README: voice check tools added to the tool table, with how to install the `audio` extra.

## 2026-12-07: voice check phase 3: options and previews (#95)

- `record_voice_check` returns up to three options (smallest fix, fuller fix, style), each with a preview rendered from the processed clip (gain, high-pass, shelves; never louder than -1 dBTP) and re-graded with the same analyzer and grader, so `grades_after` is measured. `play_clip` plays `baseline` or an option id; `keep` saves every clip.
- Console values only for mapped properties (Duo 1.7.7: `hpfFrequency` verified, `compressorGain` one-point fit; makeup gain only with the compressor on); everything else is a by-hand step (input gain, EQ gains). Noise, hum and room are by-hand advice only. Nothing is written; applying is phase 4.
- New modules: `audiocheck/units.py`, `render.py`, `options.py`. `scipy` is now declared in the `audio` extra.
- Final review: gain advice is sized from the gain the preview actually applied when the -1 dBTP cap holds a boost back (with a peak-control note and no duplicate fuller option); option 1 aims 0.5 dB inside each band; an HPF that is on with an unknown corner gets "raise it to at least about X Hz"; the style option merges into one High EQ instruction; the prompt relays `turn_on` and `map_status`; no boost when any samples clipped; the renderer's cap and the grader share one true-peak function.
- **Desk test (Duo 1.7.7, Scott):** Scott applied option 1 by hand, and the readback confirmed the unit maps: 110 Hz stored as 0.70705, Compellor Gain 9.0 dB stored as 1.0. Tone landed as previewed. Level came up about 3 dB short, because the Compellor holds gain back. The noise floor rose 20 dB, because the extra input gain opened the noise gate on room noise, which a preview can't show. Fixes from this test:
  - a "raise the noise gate threshold by as much" step whenever input gain is advised with the gate on;
  - a stronger compressor caveat, using the console's names (`screen_label`: COMPELLOR > Gain, HIGH-PASS FILTER > Frequency);
  - "fuller" is dropped when it grades worse than "smallest" on level or tone.

## 2026-12-07: restore_snapshot reports its automatic snapshot after an approval (#110)

- **Cause:** when a restore's first write needs the owner's approval and nothing has been sent yet, the handler raises, the server asks for the code, and the call runs again. The first run had already taken the forced pre-restore snapshot and marked the plan, so the re-run skipped it and reported `auto_snapshot: null` (desk, recovery restore).
- `PlanRegistry` now keeps the snapshot's id per plan, and every call for that plan reports it. Tests that pinned `null` on a re-run now expect the same id; the recovery restore test checks the id against the saved snapshot.

## 2026-12-07: voice check phase 2: record, grade and play back a channel (#95)

- **Three new tools**, registered only when the `audio` extra is installed (`get_status.voice_check` says which). They stay in read-only mode, because recording changes no console state.
  - `record_voice_check(channel, consent, seconds=10)`: refused unless `consent=true`. Records 3-30 s from the channel's own multitrack USB track (Duo: Channel N = USB inputs 2N+1/2N+2; confirmed for 1 and 3 at H21), then measures and grades it with the phase 0-1 analyzer, using the strip's processing state read from the console.
  - `play_clip(session_id)`: plays the clip on the Mac's default output, on both channels, and names that output. If it is a RØDECaster device, `into_console` is true and the message warns that the clip went into the console's mix.
  - `end_voice_check(session_id, keep=false, folder=None)`: deletes the clip, optionally saving it as WAV to a folder the user named first.
- Clips are held in memory only and dropped after 30 minutes idle or when the server exits. `sounddevice` joins the `audio` extra; numpy, pyloudnorm and sounddevice are imported only inside the calls (guarded by `test_no_hardware.py`).
- New `check-my-audio` prompt: baseline checkup, consent, record, listen, suggest only, clean up.
- Voice FX per channel aren't mapped yet, so the result says so, and heard reverb or echo never claims the effect is off unless the setting reads off.
- **Desk test (Duo 1.7.7, Scott, Channel 1, two takes):**
  - Grades came back for both takes (-34.5 and -31.3 LUFS, level FAIL; noise PASS; low end WARN).
  - The desk test found three bugs, all fixed here:
    - the mono clip played on the left speaker only;
    - the Mac's default output was RODECaster Duo Chat, so playback went into the console's mix (now flagged with `into_console`);
    - a reverb message claimed the reverb effect was off although it can't be read.

## 2026-12-07: mute writes verify again: wait for the late cascade (#107)

- **Cause, measured at the desk** (Duo 1.7.7, Channel 1, 4/4 trials): the verification resync's full sync arrives about 420 ms after the write and holds the new strip mute but not the cascade. The 13 `mixMute` notifications come 3-13 ms after it. Nothing else changes.
- **Fix (`safety/writer.py`):** when verification fails **only** because declared cascade cells don't hold their value yet (target changed and holds the value, nothing unexpected), the writer pumps notifications until the cascade has arrived (at most `CASCADE_SETTLE_S` = 0.25 s, about 20 times the slowest), then resyncs once more and verifies again. Any other failure still fails at once. A cascade that never comes still fails, after the wait.
- **Desk check with the fix:** 4/4 mute and unmute writes verified. A mute write now takes about 0.9 s (two resyncs).
- The simulated console has a `late_side_effects` mode that reproduces this; new tests cover a late cascade, one that never comes, and wrong cells early and late.

## 2026-12-07: plan_restore no longer crashes on a changed binary property; recovery desk-tested

- **Bug (from #106):** snapshots store binary values as `{"binary": hex}`. The plan's "does this follow a strip mute" check used the old value as a set key and raised `TypeError`, so `plan_restore` failed with a bare "Error executing tool". Turning any Duo knob changes `ENCODER.encoderSignal` (binary), so any restore after a knob turn failed. Binary and list values now never "follow"; they stay by-hand. Regression test added.
- **Desk test, recovery exception (Duo 1.7.7, Scott):** set Channel 1 `eqMidBell` and `eqMidGain` to 0 by hand, then `plan_restore(recovery=true)` and `restore_snapshot`.
  - `eqMidBell` (not allowlisted) and `eqMidGain` (allowlisted, tier 3, write tier 1) were both written under recovery.
  - Each asked for its own 4-digit code; the restore paused between them (`awaiting_approval`) and resumed on the second call.
  - Both verified by resync + diff. Afterwards the diff against the snapshot shows only `encoderSignal` (the knob counter, by hand).
- Seen, not fixed here: the restore result reported `auto_snapshot: null` although the automatic snapshot was saved.

## 2026-12-07: recovery exception to rule 2 (#102, spec §5), merged by Scott as repo owner (Yash reviews after)

- **A safety rule change.** Merged by Scott as repo owner; Yash reviews after. CLAUDE.md rule 2 carries the exception.
- With `plan_restore(recovery=true)`, `restore_snapshot` may put back a property that is not allowlisted. It must be:
  - the exact value a snapshot of the same model and firmware recorded at that path, on a node of that type;
  - a bool or number of the live type;
  - on a settings node (CHANNEL, MASTERCHANNEL, EFFECTS_PARAMETERS, OUTPUT, HEADPHONE, INPUTSOURCE, GUI, MIX), with a name that doesn't look like a link, request, state, status, ID, position, serial or meter;
  - able to pass every earlier gate check (denylist, faders, never creating a property, stale tree).
- `safety/recovery.py` holds the rules and `RecoveryEvidence`.
  - `WriteGate.check(..., recovery=evidence)` is the single entry point. It shares steps 0–6 with a normal write, then checks the evidence first, for every recovery write (an unknown firmware never matches).
  - After that, it either uses the allowlist entry without its tier step (validators still apply), or issues a synthetic tier-3 entry with the first-run check.
  - Every recovery approval carries the evidence. So `SafeWriter` asks for the owner's 4-digit code on every recovery write (even an allowlisted, verified one), and the form says "RECOVERY of a setting NOT on the allowlist" or "above the write tier". Verification is strict.
- `DeviceSession.send_approved` re-checks the same way.
  - It arms the transport's outbound guard with a single-use pass for that exact frame body, and clears it after the send, even a failed one. The guard still applies the deny patterns and the recovery name rules.
  - A test pins the session as the only caller.
- The pre-PR `/code-review high` found 10 issues. The serious one: an allowlisted above-tier recovery write would have been refused at send time after the owner had typed the code. All are fixed, with regression tests, except updating CLAUDE.md (left for when both owners approve).
- Plan output:
  - writes carry `recovery` and `allowlisted`;
  - items refused by both gates give both reasons;
  - sends that follow a by-hand strip mute still fold, even when recovery would make them writable (Channel 2, source 19).

## 2026-12-07: snapshot restore and automatic snapshots (#102)

- New tools `plan_restore` (read-only) and `restore_snapshot` (write). The plan buckets settings into writes (allowlisted, within the write tier), follows (linked `mixMute` cells that a strip mute moves by itself) and by-hand items (with the reason). `restore_snapshot` takes a `plan_id`, refuses an unknown or stale plan, writes one setting at a time through the normal safety path (gate, dry-run, owner approval, verify) and stops at the first failure. At restore time it re-checks the device, the tree structure and each planned node's type (`stale_plan`, nothing sent). If a setting needs approval after others were already sent, it returns the outcome with `awaiting_approval` instead of an error claiming nothing was sent; call again with the same `plan_id`. A write SENT but not verified is reported as `sent=true, verified=false` (`handlers.SentNotVerifiedError`). Steps sent with the owner's approval say `owner_approved`. The plan never truncates its writes list (`limit` applies to follows and by-hand only).
- Automatic snapshots: every real write first saves "auto: before <tool>" once per burst; the newest 20 are kept; if saving fails the write is refused. A real restore always takes one first, once per plan (not again on a re-run). `take_snapshot` refuses user labels starting with "auto: " (any case) so pruning never deletes them.
- After the desk test (Duo 1.7.7, 2026-12-07):
  - `plan_restore` and `diff_snapshot` default to the newest snapshot the user took (`SnapshotStore.latest_user`); automatic ones only when there are no others.
  - A strip mute that must be changed by hand (e.g. Channel 2, the wireless source in an unmapped mix row, H8) now carries its linked sends in `follows`, and its by-hand reason says how many follow. Before, its 12 sends were listed as 12 more by-hand chores. Unmapped cells follow only when the diff ties them to that strip (`PropertyChange.with_strip`).
  - Touchscreen state (`SYSTEM.systemChannelSelected`, `SYSTEM.assignableMeterSource`; both moved when Scott opened Channel 1 on the screen) is listed under `screen`, not `by_hand`, and never written.
  - Desk results: the HPF restore (Channel 1, off -> on) was sent and verified. The mute restore worked but reported "SENT but not verified": the linked sends land after the verification resync. That affects every real mute write since private #60, not just restore; tracked in #107 (a separate `safety/` PR).
- Limits: allowlisted properties only, same model and firmware, no added or removed nodes. The recovery exception (writing outside the allowlist) is a separate rule-change PR.

## 2026-12-07: readable snapshot diff labels (#102)

- First live run through the real MCP server: pressing Channel 2's mute gave 13 changes, the strip mute plus 12 linked `mixMute` cells in the unmapped MIX run at 380 (bus 4 unlinked, as in rule 4). They read as `MIX[380] mixMute: False -> True`.
- Now: mute properties read `unmuted -> muted` through `domain.mute` (rule 4: no raw polarity; raw `before`/`after` stay in the output for restore), or say "polarity unverified" on other firmware. First-run MIX cells are named by strip and bus (`Channel 1 send to bus 7 (USB 1?)`, bus names unverified, H8). Unmapped cells are `Mix send [380]`, tagged `(with Channel 2 mute)` only when exactly one strip mute changed the same way.
- `domain.mute.MUTE_PROPERTIES` is pinned to the allowlist's polarity-sensitive entries by a test.

## 2026-12-07: configuration snapshots, read-only part (#102)

- New `snapshot/` package and three tools: `take_snapshot(label)` (local file only), `list_snapshots`, `diff_snapshot(id, limit)`. Secrets (`model.redaction`) and volatile properties are never stored; files are 0600 in a 0700 dir (`RCD_SNAPSHOT_DIR`, else XDG state). Diff names channel strips ("Channel 1") and shows HPF in Hz via the new `domain/units.py` (only hardware-verified mappings: HPF 20–200 Hz, skew 0.5, H21).
- Live on Scott's Duo 1.7.7: 848 nodes / 5,854 properties captured; 0 changes after 20 s idle and after a resync (no unmarked self-changing properties). The multitrack Bypass switches (`outputMultiBypass`, `recordingProcessingBypass`) are in the tree, so hand changes there show up in a diff.
- Server instructions now say: take_snapshot before any settings change. Restore (a real write) is the next step on #102.

## 2026-12-07: H21 desk check on the Duo (#95)

- New `docs/DUO-PROTOCOL.md` §9: the 20-channel USB multitrack layout (mix + one stereo pair per strip), raw tracks via Pre-fader + Bypass processing (confirmed by the analyzer: gate floor −86 vs −72 dBFS), playback paths (Main output goes nowhere; Chat reaches speakers but not headphones, so there is no private preview path yet), and the processing unit map: JUCE skew-0.5 ranges, with HPF 20–200 Hz verified by prediction, ratios, compressor threshold and makeup gain fitted; EQ gain and gate/de-esser thresholds still open.
- First real-voice measurements recorded. Phase 2 plan must revisit the "play previews through the console" decision.

## 2026-12-07: voice check phases 0–1 (#95)

- **Phase 0:** `docs/runbooks/voice-check-desk-check.md` (H21; Pro II P-H) and `scripts/voice_check_probe.py` (device list, per-channel levels, test tone; saves no audio). The Duo shows up as "Main Multitrack" (20 in / 2 out) and "Chat" (2 in / 2 out).
- **Phase 1:** new optional `audiocheck` package (`pip install rodecaster-mcp[audio]`: numpy, pyloudnorm). `analyze` measures loudness, true peak, clipping, noise floor, 50/60 Hz hum in pauses, low/high tone balance, echo and reverb decay. `grade` gives pass/warn/fail per category (level, noise, tone, effects) with blamed settings; effects need two signals (audio and setting). `python -m rodecaster_mcp.audiocheck file.wav` grades any WAV.
- Thresholds are provisional, set on synthetic fixtures; real takes in runbook step 5 recalibrate them. No voice recordings in the repo. CI now installs extras; the server never imports numpy (guard test).
- Multichannel WAVs need `--channel N` (more than 2 channels are refused rather than averaged); numpy/pyloudnorm are also in the dev group so plain `uv sync` works.

## 2026-12-07: voice check phases 0–1 plan (#95)

- New `docs/plans/2026-12-07-voice-check-phase-0-1.md`: the H21 desk-check runbook and probe script, then the optional `audiocheck` package (analyzer, per-category grader, WAV CLI). All the code in it was run before it was written up. Phases 2–4 are planned after H21.

## 2026-12-07: voice check design spec (#95)

- New `docs/specs/2026-12-07-voice-check-design.md`: record the user's voice, grade level/noise/tone/effects per category, offer three options previewed in software and played back through the console, then apply one (Duo only) and confirm with a second recording. Design only; nothing built.
- Phase 0 is a desk check on each model: USB channel map, whether an unprocessed track exists, playback routing, and the 0–1 unit map for processing amounts.

## 2026-12-07: release 0.2.1

- Version 0.2.1 in `__init__.py` and both `server.json` fields; README pin example updated. A patch bump: no new tools since 0.2.0.
- **Ships:** Pro II fw 1.8.0 support work from #92–#94 (P-H1 structural fixture, P-H3 mute polarity, `MUTE_POLARITY_VERIFIED` gains Pro II 1.8.0). Real Pro II writes stay refused.
- First release through the automated MCP Registry job (#91). If the `registry` job fails, publish by hand per RELEASING.md §3; PyPI is unaffected.

## 2026-11-30: rule 4 and mute polarity cover the Pro II 1.8.0

- CLAUDE.md rule 4 now records P-H3: on Yash's Pro II (fw 1.8.0), `true` = muted with a 13-cell linked cascade, as on the Duo. Evidence: `fixtures/pro2-fw1.8.0/mic1-mute-press.toml` (#93). A safety rule change, approved by both Scott and Yash (#94).
- `domain/mute.py`: `MUTE_POLARITY_VERIFIED` gains `(PRO2, "1.8.0")`, so polarity-sensitive entries (`channelOutputMute`, `outputMonMute`) no longer fail the polarity check on that device. Real Pro II writes are still refused (`REAL_WRITE_MODELS` is the Duo only), and a first real write still needs Yash at the desk (rule 8).
- Tests: the polarity map, its summary string, and that other firmware (Pro II 1.7.7, Duo 1.8.0, unknown) stays unverified.

## 2026-11-30: Pro II P-H3: true = muted, 13-cell cascade (fw 1.8.0)

- On Yash's Pro II, pressing channel 1 mute sent `CHANNEL[28].channelOutputMute = true` and `mixMute = true` on `MIX[76..88]`, the 13 linked cells of source 0's row. Unmuting sent false on the same 14 paths. Same polarity as the Duo. `scripts/desk_watch.py` only; a resync afterwards showed 0 differences.
- Differences from the Duo: the mute button is at `(0, 99)`, and the unmute applied after the button release, not before.
- New `fixtures/pro2-fw1.8.0/mic1-mute-press.toml` (32 events, re-encoded with our codec) and three tests in `tests/test_fixture_pro2_180.py`. `docs/PRO2-PROTOCOL.md` §5.
- Not in this PR: `MUTE_POLARITY_VERIFIED` and CLAUDE.md rule 4 (both-approve PR).

## 2026-11-30: Pro II P-H1 passes; structural fixture and docs/PRO2-PROTOCOL.md

- **P-H1 (Yash's Pro II, fw 1.8.0):** session-open alone produced a full sync; no report 1 was sent (the outbound guard refuses it). The Pro II does not need rodey's `0x4E`, so CLAUDE.md rule 1 needs no Pro II exception.
- New `docs/PRO2-PROTOCOL.md`: transport from a hidapi enumerate (PID `0x0092`, interface 9, only one `0xFF00` interface on the main port), identity (`boardType` 0), the 702-child root layout (every family before RCSYNC in one run), and the layout `discover_layout` found (CHANNEL 28 × 10, MIX 76, 30 sources × 13 buses), which matches rodey's 1.7.3 map.
- New `scripts/capture_full_sync.py`: opens the console, sends only session-open, saves the full sync's raw report-4s to a private file (never committed) and prints the P-H1 numbers. Pro II 1.8.0: 0.40 s, 614 reports, 156,506-byte body, 0 drops, no report-2 ACK.
- New structural fixture `fixtures/pro2-fw1.8.0/` (865 nodes, 7,007 properties; every value zeroed except `boardType` and `systemFirmwareVersion`) and `tests/test_fixture_pro2_180.py`: sha256, byte-exact round trip, model detection, privacy (plus a local-only leak scan, `RCD_PRIVATE_CAPTURE_PRO2`, run and passing against the raw capture), the 44 root runs and the `discover_layout` result.

## 2026-11-29: release workflow also publishes to the MCP Registry

- A new `registry` job in `.github/workflows/release.yml` runs after the PyPI job. It waits for PyPI to show the version, then downloads `mcp-publisher` v1.8.21 (pinned; the version that published 0.2.0 by hand) and verifies its cosign/sigstore signature. It checks both `server.json` versions against the tag, runs `validate`, then `login github-oidc` and `publish`. No secret: GitHub OIDC proves ownership of `io.github.scottdsauer/*`. The pattern follows the registry's GitHub Actions guide.
- RELEASING.md: pushing the tag now publishes to both places. The manual `mcp-publisher` steps stay as a fallback.
- Not exercised yet: OIDC login only works inside a tag-triggered run, so the first real test is the next release. If it fails, the manual fallback publishes, and PyPI isn't affected (the registry job runs last).

## 2026-11-29: release 0.2.0

- Version 0.2.0 in `__init__.py` and both `server.json` fields. It's a minor bump: new tools since 0.1.0 alongside the fixes.
- **New:**
  - `run_checkup` (#25, #26) and the `console-checkup` prompt (#27);
  - the RØDE best-practice knowledge base and `rodecaster://best-practices/{model}` (#73 step 1);
  - read-only `list_pads` (#87);
  - `podcast-preflight` now runs the checkup.
- **Fixed:** every finding from the deep code review (#51-#53, #56, #57, #64-#66) and review L5 (volatile updates flooding subscribers, #89).
- README pin example uses `uvx rodecaster-mcp@0.2.0`. RELEASING.md's tag command is generic.
- **Release workflow:** `.github/workflows/release.yml` publishes to PyPI on a `v*` tag through Trusted Publishing (OIDC, environment `pypi`). No API token is used.

## 2026-11-29: volatile updates no longer flood resource subscribers (review L5)

- Every applied notification bumped `StateTree.generation`, and the poller published `rodecaster://state` whenever the generation moved. So a playing pad (`padProgress`, about 20 Hz, H18) or a recording (`recordTimeMs`, `storageVolumeState`) sent a stream of `resources/updated` events. A slow client could hit the SDK's 1024-event listen backlog and be cut off.
- `StateTree.content_generation` moves with every change except a `PropertyChanged` of a volatile property. The poller returns nothing when only volatile properties moved. Channel fingerprints skip volatile properties too, so a strip meter doesn't publish its channel. `generation` is unchanged: write approvals still go stale on every update.
- The volatile list moved from `safety/verify.py` to `model/volatile.py`, so verification and subscriptions share one list. `verify.VOLATILE` is re-exported as the same object, and the patterns themselves are unchanged. That move touches `safety/`.
- Tests: `tests/test_volatile_subscriptions.py` (11). The 4 poller tests fail without the fix.
## 2026-11-29: repo cleanup (docs and config only)

- README Setup: install from PyPI with `uvx rodecaster-mcp` (published since 0.1.0); "from source" stays for running `main`. "Not yet" no longer lists `list_pads`, which shipped in #87.
- CLAUDE.md layout lists `checkup/` and the read-only pads module. The safety rules are untouched.
- pyproject: `asyncio_default_fixture_loop_scope = "function"` silences pytest-asyncio's deprecation warning on every run.

## 2026-11-29: SMART pad templates concept, and a read-only list_pads (#85, refs)

- Design spec `docs/specs/2026-11-29-smart-pad-templates-design.md`: the pad state model from our fixtures (SOUNDPADS holds one PAD per *configured* pad: 16 on Duo 1.7.7, 21 on 1.7.4, against 48 PADBUTTONs; 47 properties each, same set on both firmwares), the Transfer Mode upload flow and macOS volume handling, tool surface, manifest format, a CC0-only licence policy, failure modes, a desk-check list (D1-D10, folds in H13) and a three-phase plan.
- **Proposals only, not applied:** a rule-2a amendment for appending PAD child nodes, and a narrow denylist exception for `transferModeType` / `remountPadStorage`. Both need a PR that Scott and Yash approve, plus desk sessions.
- Five example manifests in `docs/specs/pad-templates/` (talk show, gaming, news, comedy, snapshot). The 12 sounds are CC0, each Freesound page checked 2026-11-29; the rest are placeholders. No audio in the repo; `sha256` is null until a real download.
- New read-only tool `list_pads` (`domain/pads.py`): slot hints from `padIdx`, prior-art type labels, name, colour, file, envelope, duplicate/out-of-range `padIdx`. `mapping_verified: false` until H13. Present with `RCD_READ_ONLY`; sends only session-open.
- Tests: `tests/test_pads.py` (fixtures + hand-set values, Pro II and unknown model, pads stay denylisted, the tool sends nothing) and `tests/test_pad_template_examples.py` (CC0-or-placeholder). THIRD_PARTY_NOTICES: rcp2-cli facts, AccessCaster as facts-only (GPL-3.0). No `safety/` change.
## 2026-11-29: console-checkup prompt and MCP integration tests (#27)

- New prompt `console-checkup` (`show_type`, `channels`, both optional). It asks for the setup profile if it isn't given (unlisted channels are unknown, not unused), calls `run_checkup`, and presents findings by severity with why, source (kb_id + guide page) and `fix.status`, then the report's `advice`, the rules run and the rules skipped. It labels the assistant's own suggestions as opinion. It applies each fix only after an explicit yes to that fix, never batched, by calling exactly `fix.tool` / `fix.args`, and offers a re-run at the end. A read-only server gets a variant with manual steps only; the text names dry-run or live mode.
- `podcast-preflight` now calls `run_checkup` with a profile built from the session plan instead of walking the tree by hand (spec addendum, MCP surface table). Routing and recorder steps stay, because the checkup doesn't cover the recording mix yet (#24).
- Not included: relaying write-time `advisories`, which don't exist yet (#73 step 3).
- README: `run_checkup`, `rodecaster://best-practices/{model}` and `console-checkup` added to the reference tables.
- Tests: `tests/test_checkup_prompt.py` (11). They run the production rules through the MCP client and call the fix each finding names. A `live` fix (unmute Channel 1) is sent and verified and clears on re-run. A `needs_owner_approval` fix (processing bypass off) is refused with `not_hardware_verified` and nothing is sent. `dry_run_only` sends nothing. A read-only server reports `unavailable` and doesn't register the tool. Not in `safety/`; one reviewer.

## 2026-11-29: legacy-protocol approval form shows the code and target on the field (#57)

- Only the 2026-07-28 path (`InputRequiredResult`) put the confirmation code and `NODE[..].prop old -> new` on the form field. The legacy path called `ctx.elicit(message, ApprovalForm)` with the bare field, so a client that renders only fields (as Claude Code did at the desk, 2026-11-28) showed no code and no target. That failed closed, but the first write couldn't be approved, or would be approved blind.
- New `safety.approval.approval_form(approved, code)` builds a per-request `ApprovalForm` subclass with the same field title and description as `approval_schema`, and the legacy path uses it.
- Tests: the field test now runs on both `auto` and `legacy`, and `test_both_paths_render_the_same_approval_field` guards against drift. `safety/`: needs both.

## 2026-11-29: a reader thread that fails to start no longer leaves the handle open (#56)

- If `threading.Thread.start()` raised in `HidTransport.open()` (for example "can't start new thread"), the handle stayed open with nothing draining reports 2/4 (rule 3). The cleanup `close()` then raised on `join()` of the unstarted thread before closing the handle, and the next `open()` orphaned it and opened a second one.
- `open()` now closes the handle itself when the reader can't start, and raises `TransportError` (the server reports the console as unavailable). `close()` never joins a never-started thread and treats it as done, so the handle is closed, not orphaned. `open()` re-checks for an orphan after its recovery `close()`, so it can't open a second handle next to a held one.
- Tests: four in `tests/test_hid_reader.py`, against the fake `hid` module. Rule 3 (safety label): needs both.

## 2026-11-29: send_approved enforces its own checks; sends need a single-use clearance (#51)

- `DeviceSession.send_approved`, the only method that writes property frames, accepted any gate-issued `ApprovedWrite`, including one from a DRY-RUN write or an `ApprovalRequiredError`, and re-checked it with a caller-supplied gate. `DeviceSession.dry_run` was never read.
- Now `send_approved(clearance)` takes a `SendClearance` (`safety/gate.py`), issued by `clear_for_send()`, which only `SafeWriter` calls, after its dry-run, model and owner-approval checks. A source-scan test pins that caller. The clearance carries the writer's gate, so the re-check runs at the writer's tier. It's single-use and can't be constructed, copied or pickled.
- `send_approved` also refuses on its own when the session is dry-run (`[dry_run]`) or the model isn't in `REAL_WRITE_MODELS` (`[model]`). So real sends need **both** switches off: the writer's and the session's. `REAL_WRITE_MODELS` moved to `safety/gate.py`, and `writer.py` re-exports it.
- Tests: `tests/test_send_clearance.py` (10). Tests that do real writes now build their session with `dry_run=False`. **Safety change: needs both Scott and Yash.**

## 2026-11-29: subscribers hear about changes made while released or after a reconnect (#52)

- `_ensure` used to reset the subscription baseline on every (re)connect, so a change made while the console was released (for example Mic 1 muted in the RØDE app), or while the session was dead (#34), was never published. Resource subscribers kept showing the old state.
- `_drop` now keeps the last snapshot (layout, per-channel fingerprints, `stale`, and a hash of the whole tree), taken before `close()`. The next connect diffs the fresh tree against it and queues the changed URIs, and `poll_changes()` returns them on its next call.
- `release()` and every drop queue `rodecaster://state`. A stale flip now also publishes `rodecaster://protocol`, which shows `stale`. A reconnect where nothing changed publishes nothing.
- The whole-tree hash is computed only at drop and connect time, from the unredacted export (redaction costs about 100 ms a tree). It's held in memory, never published or logged.
- Tests: `tests/test_subscriber_gaps.py` (7). `test_poller_skips_a_dropped_session_quietly` now drains the release notice first. Not in `safety/`; one reviewer. Stacked on #72.

## 2026-11-29: bus and monitor mute refusals no longer point at mute_channel (#65)

- `set_property` still refuses every raw mute (the domain layer owns polarity), but only `CHANNEL.channelOutputMute` now says "use mute_channel / unmute_channel" (`[use_task_tool]`). `MIX.mixMute` and `OUTPUT.outputMonMute` have no task tool, so they're refused as `[no_task_tool]`, with an explicit "do not substitute mute_channel: it mutes the whole strip on every bus" so an AI asked to mute one headphone send doesn't silence the recording mix.
- Every mute refusal now names the entry's tier, which was hidden because this check runs before the gate.
- Tests: the refusal table covers both bus mutes, plus a regression test that the hint is gone. Not in `safety/`; one reviewer.

## 2026-11-29: reconnect-once survives the poller race; reconnects are always counted (#53)

- `DeviceManager._fail` returned False both for a session that `release()` dropped and for one the 100 ms poller had already dropped after a failure. So in the common race a read on the dead session failed ("this device session was closed") instead of reconnecting, and when the poller won outright, `get_status` showed `reconnects=0` after exactly the #34 incident.
- The manager now remembers the session dropped by a failure. `_fail` returns True for it even when another caller dropped it first. `release()` and the app guard clear that memory, so a handed-back console is never reopened automatically.
- `reconnects` / `last_reconnect_reason` are counted in `_ensure`, when a reconnect after a failure starts, however the failure was noticed: by this call, another call or the poller.
- `write_txn` retries its **pre-send** pump once on a fresh session, because nothing has been sent at that point. A failure inside the write body is still never retried (#47). The old `test_write_does_not_auto_retry` asserted the opposite for the pre-send case and is replaced.
- Tests: the poller-first race, poller-wins counting, release-after-failure, pre-send write retry, and no retry after the pump. Not in `safety/`; one reviewer.

## 2026-11-29: framing round-trip property no longer fails at random (#66)

- `test_property_fragment_and_reassemble_are_inverses` claimed any body round-trips, but a body whose continuation report is itself a valid one-report message (exact length, decodable change frame, zero padding), such as `bytes(251) + 0300000004`, trips the deliberate lost-continuation check (`_looks_like_head`). The reassembler is right to treat it as a drop, the safe direction.
- The property now `assume`s that case away, with the reason in a comment, and pins the found body as an `@example`. The new `test_continuation_that_looks_like_a_head_fails_safe` asserts the exact behaviour: the message is abandoned, the tail is delivered as its own frame, and an integrity error is counted, so the tree goes stale and writes are refused until a full sync.
- Tests only; no code change.

## 2026-11-29: an intact full sync is no longer discarded after a timed-out partial (#64)

- `DeviceSession._handle` took the integrity baseline for a new message only when nothing was in progress. When a stale partial was still pending, `push()` abandoned it and started the new message from the same report, and that drop was blamed on the new message. So an intact full sync, the one `resync()` waits for, was discarded and resync timed out (about 10 s in the server, then a reconnect).
- Fix: when `push()` abandons a partial **because it timed out** (new `Reassembler.timed_out_on_push`), the baseline is taken again after the drop. A head-lookalike abandon keeps the old behaviour (the recovered frame is discarded), because it can be a false positive whose "message" is really the old message's tail (#66). A drop *inside* a message is still caught (`test_full_sync_spanning_a_drop_is_not_trusted` unchanged).
- Test: `test_resync_after_a_timed_out_partial_keeps_the_full_sync` for single- and multi-report full syncs. It raised `SyncTimeoutError` before the fix. Not in `safety/`; one reviewer.

## 2026-11-29: checkup console-state rules, first set (#26)

- `checkup/console_rules.py`, registered through the new `checkup/catalog.py`:
  - `in-use-channel-muted` (blocker, profile, L1) → `unmute_channel`
  - `unused-channel-live` (warning, profile, R1) → `mute_channel`
  - `strip-live-without-source` (warning; `channelInputSource = -1` and unmuted, DUO-PROTOCOL §8.1) → `mute_channel`
  - `processing-bypassed` (warning, P1; bypass on while HPF/gate/comp/de-esser/Aphex/EQ are on) → `set_processing(bypass_processing, false)`
  - `firmware-untested` (warning, F2; also flags an unidentified console) → manual steps
  - `tree-stale` (warning; still stale after the checkup's resync, H5) → `resync`
- Rules that read mutes or strip processing run on the **Duo only**. Pro II mute polarity is unverified (rule 4, P-H3), so the report lists those rules as `skipped: wrong_model` there. The master strip is never flagged.
- A profile only narrows a rule: a channel the user calls in use is never told to mute, and one they call unused isn't flagged for bypassed processing.
- Tests: each rule fires on a hand-built tree and stays quiet on its counterparts. There are snapshots on the Duo 1.7.7 and 1.7.4 fixtures, a Pro II skip test, and a test that advice drops the entries a rule covered.
- No `safety/` change; the rules never call the writer.

## 2026-11-29: checkup engine and run_checkup tool (#25)

- `checkup/profile.py`: `CheckupProfile` (show type) and `ChannelUse` (in use, who, mic type). A channel the profile doesn't list is unknown, not unused. Profile channel names resolve like `list_channels` names; an unknown or repeated channel is refused (`bad_profile`).
- `checkup/rules.py`: the `Rule` type. A rule cites a knowledge-base entry (`kb_id`; why and citation come from the entry) or a console-behaviour `source` with its own `why`. Also `ToolFix` / `ManualFix`, `CheckContext`, and the `RULES` registry. The registry is **empty**: the rules come in #26 and #23.
- `checkup/engine.py`: runs the rules and skips each one with a reason (`wrong_model`, `pending`, `no_profile`, `error`; a rule that raises never aborts the checkup). Findings are numbered F1… in order blocker, warning, tip. Evidence values are redacted, and mute bools read `muted`/`unmuted`, never the wire bool (rule 4). `fix_status` follows the writer's checks in the writer's order: `live`, `dry_run_only`, `needs_owner_approval`, or `unavailable` (read-only server, not allowlisted, tier too high, or a model that refuses real writes). A test checks that a `live` fix is accepted by the real writer with the default hook and a `needs_owner_approval` fix is refused.
- The report carries `advice`: knowledge-base entries for the model and show type whose rule didn't run (#73, step 2). An unidentified console gets only advice that holds on every model, and only rules that opt in to `UNKNOWN` run on it.
- Read-only tool `run_checkup(profile?)`, also present when `RCD_READ_ONLY` is set. It resyncs once if the tree is stale (`resynced` in the report) and never writes. The server instructions point at it.
- No `safety/` change; tests use test-only rules on the 1.7.7 fixture.

## 2026-11-29: RØDE best-practice knowledge base, step 1 (#73)

- `src/rodecaster_mcp/checkup/best_practices.yaml`: the 58 research-doc entries (G1…F5) as data. Each has our paraphrase, a severity, the models it applies to, an optional show-type scope, a guide citation (page and heading), the checkup rule that will cite it, and `pending` for rules blocked by an unmapped property (L2 listen state, H4 monitor auto-mute).
- `checkup/kb.py` loads it once at import into frozen pydantic models (unknown keys, bad severities, non-`rode.com` URLs, duplicate IDs and `pending` without a rule all fail at startup). `kb_version` is a content hash, so it changes whenever an entry does. Entries with no page URL cite the front page of the guide for the model being asked about.
- New resource `rodecaster://best-practices/{model}` (`duo` / `pro2`): the entries for that model, most severe first. It is static and never opens the console. The server instructions, `podcast-preflight` and `troubleshoot-audio` now tell the assistant to read it for the detected model and cite entries.
- Tests keep the YAML and the research doc in sync (same IDs and severities; every `rule:` matches the doc's mapping table, and every mapped rule has an entry).
- New runtime dependency: PyYAML (dev: `types-PyYAML`).
- No device access and no `safety/` change. The checkup engine (#25), finding citations, the report's `advice` list and write-time advisories come later.

## 2026-11-29: RØDE manual best practices and checkup knowledge-base addendum (#73)

- `docs/research/RODE-MANUAL-BEST-PRACTICES.md`: recommendations from the RØDECaster Pro II and Duo user guides (read 2026-11-29), paraphrased, in 10 areas with IDs (G1, M1, R2…), citations (page › heading), severities and property-mapping status. Includes a model-differences table and a mapping to the first checkup rule set; gives #23 its RØDE citation for `voice-mic-hpf-off` (P3, kept a tip).
- Five open questions for desk checks: the pads strip shows processing enabled although the guide says pads can't be processed (Q1, affects finding 1 of the Duo health-check example), strip vs fader numbering, Duo multitrack channel count, Duo bypass-processing scope, unity on the 0–127 fader scale.
- Spec addendum in `docs/specs/2026-11-27-console-checkup-design.md`: ship the guide findings as `checkup/best_practices.yaml`, cite entries from findings, add an `advice` list to the report, and return write-time `advisories` (rules on the projected tree minus the current tree) from mutating tools. Advisories never refuse a write.
- Docs only; no code or safety changes.

## 2026-11-29: rename to rodecaster-mcp, and registry metadata for 0.1.0

- Redoes private PR #30 on the public repo: distribution and console script `rodecaster-duo-mcp` → `rodecaster-mcp`, import package `rodecaster_duo_mcp` → `rodecaster_mcp`, MCP server name `rodecaster-duo` → `rodecaster`. No behaviour change; the `RCD_*` env flags keep their names. Historical STATUS entries and review docs keep the old names, as written at the time.
- Version 0.1.0. `server.json` (`io.github.scottdsauer/rodecaster-mcp`, PyPI package, stdio, `RCD_DRY_RUN`/`RCD_READ_ONLY`) validates against the 2025-12-11 registry schema. The README carries the hidden `mcp-name` ownership marker. `tests/test_registry_metadata.py` keeps the versions, marker and description length in line.
- `docs/RELEASING.md` has the PyPI → registry → directories steps. **Nothing is published yet**: `uv publish` and `mcp-publisher publish` wait for Scott.
- Local clients need re-registering: `claude mcp remove rodecaster-duo`, then `claude mcp add rodecaster -- uv run --directory ~/Projects/rodecaster-mcp rodecaster-mcp`.

## 2026-11-29: Duo health-check example (docs/examples/duo-health-check)

- Adds a worked example: a read-only health check of Scott's Duo (fw 1.7.7) through the MCP tools, 26 read calls and 0 writes, with six findings (pads and Bluetooth through the voice chain, 48V on Mic 1, Mic 2 not on a strip, stacked processing, USB chat echo test).
- GitHub-safe visuals: `health-check-summary.svg` (light/dark aware) and `signal-board.svg` (chalkboard signal-flow sketch), both with subset fonts embedded; HTML versions in `html/`.
- Records the four prompts used and the full ordered tool-call trail so others can reproduce it. README links the example under "See it in action".
- Docs only; no code or safety changes.

## 2026-11-28: deep code review of `src/` (docs/reviews/2026-11-28-deep-code-review.md)

- A whole-codebase `/code-review max` of `src/`: about 10 finder angles, then verification and a gap sweep. Mock-only repros, no hardware.
- 15 findings (12 confirmed, 3 plausible), filed as #45–#57, with #32 and #33 updated. Six confirmed findings are on the real-write path: a write that was already sent can be reported as refused, mainly #45, #46 and #47. Keep `RCD_DRY_RUN=1` on the everyday server until they're fixed.
- No code changed. The fixes come as separate PRs, and the `safety/` ones need both owners.

## 2026-11-28: first real writes from Claude on the Duo; mute and HPF verified on 1.7.7 (#14)

- Desk session: Scott approved each write through the Claude Code elicitation form (#38). All four were sent and verified by resync + diff:
  - mute, then unmute, of Mic 1 (`CHANNEL[26].channelOutputMute`, with the 13-cell cascade): frames end `…010102` / `…010103`;
  - HPF off, then on, of Mic 1 (`CHANNEL[26].hpfOn`, no side effects). HPF was already on, so the console ended as it started.
- The first attempt was refused safely: Claude Code didn't show the elicitation message, so the code wasn't visible. Fixed in #41. Full results are in #14.
- `channelOutputMute` and `hpfOn` now have `verified_on = {(DUO, "1.7.7")}`. Real writes of those two on this console and firmware no longer ask for approval. Every other entry, and every other model or firmware (including Duo 1.7.4 and the Pro II), still does.
- Tests: the approval tests run against a simulated Duo 1.7.4 (tested, nothing verified); "nothing is verified" tests now pin "only the Tier 1 pair on Duo 1.7.7". 716 pass.

## Next

Upcoming work is tracked in [GitHub Issues](https://github.com/scottdsauer/rodecaster-mcp/issues) from 2026-11-27, labeled `duo`, `pro-ii` or `software`. This file keeps one dated entry per merged PR.

## 2026-11-27: two devices, two people (branch `two-devices-collab`)

- **Yash Khemani joins** (GitHub `ykhemani`) with a RØDECaster **Pro II**. The goal is now a server hardware-verified on both the Duo and the Pro II.
- **CLAUDE.md:** safety rules now change only through a PR both approve. Rule 1 notes the Pro II report-1 question (P-H1 first). Rule 4 is marked Duo-only. Rule 8 is per device: the owner approves first writes on their model (Duo: Scott, Pro II: Yash), and verification is per model and firmware. New "Working together" section. Fixture folders are named `<model>-fw<version>`.
- **PLAN.md:** new Phase 1b (Pro II discovery) and Phase 2d (multi-device model: per-model verification, cascade size from layout, device-neutral wording). Phases 1, 3 and 5 run once per device. Autonomy model has two orchestrators. Decisions 4–7 added.
- **Repo:** shared `.claude/settings.json` (dry-run on by default, common dev commands allowed), PR template, `.gitignore` covers worktrees and local Claude settings.
- **Moved to issues:** the former "Next" list below (Duo H-checks, Duo Phase 3, Phase 4 follow-ups), plus the new Pro II and multi-device work.

### Former "Next" list (2026-11-26, now in issues)
1. **The remaining interactive Phase 1 checks**, with Scott at the desk (read-only; session-open only):
   - H7: `channelInputSource` per strip against the on-screen labels. This also settles whether the mute cascade row is the source code or the strip index.
   - H8: the meaning of the split and second MIX / INPUTSOURCE / CHANNEL runs on 1.7.7. One approach: mute each strip in turn and watch which MIX cells change.
   - H9 (TRRS headset), H12 (value mappings), H13 (pads; PADBUTTON is split at 43 on 1.7.7), H14 (recorder), H15 (macOS exclusivity), H18 (meter streaming and volatility).
   - Also still open: H4 (late first read on macOS), H5 (structural frames on show change), H11 (pollution baseline), H16a (freeze when reading stops), H19 (secondary USB port).
2. **Phase 3, the first real writes**, with Scott approving each one at the desk:
   - mute and unmute Mic 1 (`CHANNEL[26]`), verified by resync and diff with the 13-cell cascade; also H10 (does a write echo?);
   - `hpfOn` on, then back off.
   - After each approved first write, add `(DeviceModel.DUO, "1.7.7")` to that entry's `verified_on` (issue #10, PR #19). There is no `hardware_verified` flag any more.
3. **Phase 4 follow-ups** (see the Phase 4 and 4b entries): the deferred tools, the deferred review items (L3, L4 remainder, L5, N3), legacy `resources/subscribe`, and a manual MCP Inspector pass.

## 2026-11-28: owner approval of first writes through MCP elicitation (#14 prep)

- New `RCD_APPROVAL=elicit` (default `off`). A real write that rule 8 refuses is put to the
  human as an elicitation form showing the exact target, change, reasons and report bytes,
  plus a random 4-digit code to type back. On approval, a one-shot, 2-minute grant bound to
  that exact write (path, property, value, model, firmware) lets the retry through. The gate,
  denylist, dry-run, model check and write verification are unchanged and still run first.
- Claude Code negotiates MCP 2026-07-28 (seen in its MCP log), where servers can't send
  requests mid-call. The question goes out as an `InputRequiredResult`, and the retry carries
  the answer plus an opaque single-use token; the bound write and expected code stay
  server-side. Older protocols use `ctx.elicit`. Both paths are tested.
- `server_info` reports `approval`. The desk runbook is `docs/runbooks/first-write-duo.md`.
- Approval does not mark a property verified; that remains a follow-up PR after the
  verified write.

## 2026-11-27: first dry-run writes through the installed MCP server (no hardware writes)

First end-to-end use of the server from a Claude Code session on Scott's Duo (fw 1.7.7, show "Scott"). Nothing was sent to the console: every write was dry-run, and `release_device` was called after each test.

**Config change**
- `~/.claude.json` `rodecaster-duo` env: `RCD_READ_ONLY` changed from `1` to `0`, and `RCD_DRY_RUN` stays `1`. The mutating tools (`mute_channel`, `unmute_channel`, `set_processing`, `set_property`) now register.
- Before the reconnect, the first mute dry-run went through a temporary server instance (`RCD_READ_ONLY=0 RCD_DRY_RUN=1`) driven by a scratchpad stdio client. Gotcha: mcp 2.x `CallToolResult` uses `structured_content` (snake_case), not `structuredContent`.

**Read tools on hardware (all fine)**
- `get_status`: connected, `firmware_tested=true`, tree generation 1, not stale. Layout: 9 channels (first 26), 12 MIX sources × 13 buses (first 55), 4 headphones, 16 pads.
- `list_channels`: strip → `channelInputSource`:
  - 1 → 0, 2 → **19**, 3 → 11, 4 → 8 (bypass), 5 → 9 (bypass), 6 → -1, 7 → 10, 8 → -1, 9 → -1 (master, bypass)
  - Nothing is muted or cued.
- `get_routing`: no mix cell is muted or disabled. The only `linked=false` cell is source 9 ("USB 2") → bus 9 ("USB 2"). Mute cascades only reach `mixLink:true` cells, so a mute of that source would leave this one cell alone (#33). Bus hints are still unverified.
- `list_properties [27]`: allowlist and denylist annotations show correctly.

**Dry-run writes**
| Tool | Target | before → after | `frame_hex` | Side effects |
|---|---|---|---|---|
| `mute_channel("Channel 7")` | `CHANNEL[32].channelOutputMute` | false → true | `01010101 20 6368616e6e656c4f75747075744d757465 00 010102` | 13 × `mixMute`, paths 185–197 |
| `unmute_channel("Channel 7")` | same | false → false | none (`noop`, "Already unmuted") | none |
| `set_processing("Channel 2", hpf, false)` | `CHANNEL[27].hpfOn` | true → false | `01010101 1b 6870664f6e 00 010103` | none |

- The full dry-run log line shows report ID `03` with length `0x1a`. Report 1 is never used.
- **Frame structure from comparing the two writes:** after `01 01 01 01` comes the node index (`0x20` = 32, `0x1b` = 27), then a null-terminated property name, then `01 01` and the value. True is `02` and false is `03`, which matches the H3 mute polarity.
- Both writes report `hardware_verified=false`, tier 1. The server says a real write would be refused until Scott approves the first one at the desk (rule 8), as designed.
- Dry-run doesn't change the cached tree, so unmuting after a dry-run mute is a noop. That is correct, but worth knowing when testing.

**Small findings**
- `channelCurrentFxPreset` is denylisted only because its name contains "reset" ("P*reset*"). This is harmless, but the danger-word match could use word boundaries.
- Channel 2's source code 19 is **Wireless**, not Mic 2: H7 at the desk earlier on 2026-11-27 showed fader 2 = Wireless (PR #35). `list_channels` still reports `source_hint: null` for it, so the hint table on `main` hasn't picked up the H7 results yet. Sources 19+ live in MIX run 380 (#33), which explains why `get_routing` has no row for it.
- APHEX Depth/Sparkle/Punch, `hpfSlope` and pan aren't on the allowlist (expected; no unit mapping yet).

## 2026-11-27: per-model hardware verification, issue #10 (PR #19)

- `AllowEntry.hardware_verified: bool` is replaced by `verified_on: frozenset[(DeviceModel, firmware)]`; `verified_for(ident)` checks the exact model and firmware.
- **Mute polarity:** `MUTE_POLARITY_VERIFIED` maps each verified `(model, firmware)` to the date it was checked (Duo 1.7.7: 2026-11-25), and `polarity_verified_summary()` formats it. `MUTE_POLARITY_HARDWARE_VERIFIED` and `MUTE_POLARITY_VERIFIED_ON` are gone; older entries below that mention them are history.
- **Real writes** are limited to `REAL_WRITE_MODELS = {DUO}`. A Pro II is refused even with approval, and the dry-run message says so.
- **The approval hook** now receives the device identity, `hook(approved, ident)`, so an approval can't carry over to another model or firmware.
- `TESTED_FIRMWARE` is read-only (`MappingProxyType`), per model.
- Review fixes: PR #19 review comments 1 and 3–8. Comment 2 (who approves) follows CLAUDE.md rule 8 as changed in PR #18.
- Tests: 679 (+1 local-only).

## 2026-11-25: Phase 4c, PR #5 re-review fix R-H1 (branch `phase-4-mcp-server`)

The re-review is the "PR #5 re-review" section of `docs/research/REVIEW-PR1.md`. Every first-pass HIGH and MEDIUM was confirmed closed. One new HIGH came from the L8 shared-transport change.

**R-H1, a zombie session.**
- **The bug:** a call held (S1, W1); `release_device` dropped S1, and a later call reopened the *same* transport for S2. S1 then pumped and wrote through its pre-release cache, which was not stale. In the reviewer's repro the console layout had shifted, so the write created `channelOutputMute` on a STREAMERXMIXPRESET (rule 2 pollution).
- **Fix in `session.py` (safety-relevant):**
  - `close()` is final. Under the session lock it sets `_closed` and marks the tree stale.
  - `_check_alive()` makes `pump`, `resync`, `send_approved` and `require_tree` raise `TransportClosedError` on a closed session, and `open()` refuses to reuse one. `SafeWriter.write` pumps first, so it is refused too; the stale tree would also make the gate refuse.
- **Belt and braces:** `Transport.open_epoch` is bumped by every real open (`MockTransport`, `HidTransport`). A session records it at open and refuses I/O once it moves, even if it was never closed.
- **The poller** skips closed sessions quietly, so it never pumps a dropped session and never steals S2's reports.
- **Tests:** 4 regression tests in `tests/test_phase4b.py`, from the reviewer's `zombie_write_shifted.py` and `zombie_session.py` plus the epoch check and the poller case. All 4 fail with the fix monkeypatched out.
- **R-L1** (release waits for an in-flight write while holding the manager lock): kept on purpose. Releasing outside the lock would let a successor reopen the shared transport under a write that is still verifying. Documented in `release_device`'s description and in `device.py`.
- **R-L2** (deferred): the M2 generation pin can starve under streaming deltas, three misses in a row. Revisit after H18. The likely fix is a `resolve` callback that runs inside `SafeWriter.write` after its own pump.
- Tests: 664 (+1 local-only).

## 2026-11-25: Phase 4b, PR #5 review fixes (branch `phase-4-mcp-server`)

The review is the "PR #5 review" section of `docs/research/REVIEW-PR1.md`. It found no safety bypass. No hardware was touched. New tests are in `tests/test_phase4b.py`.

**Fixed**
- **P5-H1 (latent HIGH): secrets in write-verification errors.**
  - `Difference.describe(node_type)` redacts secret values (`model/diff.py`). `str(Difference)` does the same conservatively when the node type is unknown (`redaction.is_secret_on_any_node`).
  - **`safety/writer.py`:** `WriteVerificationError` takes the post-write root and renders each unexpected diff with `describe(node_type_at(root, path))`. The raw diffs stay on `.result`. This is the only `safety/` change.
  - Test: an SSID and an IP change during a real (verified-entry) write. Neither appears in the tool error or the captured logs.
- **M1: torn reads.** `DeviceManager.read(fn)` pumps and runs the reader under the session lock. Every read tool, every resource and the poller's change detection go through it. The reviewer's `torn_read.py` is now a test, which fails if the lock is removed.
- **M2: TOCTOU between resolve and write.** `DeviceManager.write_txn()` yields the tree and that session's `SafeWriter` under the session lock. Handlers resolve and write inside it, and the write is pinned to the generation it resolved against. A delta in between gives `stale_generation`, which is re-resolved and retried (at most `WRITE_ATTEMPTS = 3`). Tests:
  - a shift plus a full sync between resolve and write → `Channel 1` lands at the new `[27]`, not the stale `[26]`;
  - constant churn → a bounded refusal.
- **M3.1:** new tool `release_device` (always registered, including in read-only mode). Annotations: not read-only (it ends the connection and its notifications), not destructive, idempotent. Chosen over an idle timeout: a timeout would silently end subscriptions mid-show and resync at unpredictable times.
- **M3.2:** any exception during open closes the half-open session. An `ImportError` (hidapi missing) becomes a clear `DeviceUnavailableError`.
- **M3.3:** the lifespan closes the device in `finally` under a shielded cancel scope. `lifespan_cancel.py` is now a test.
- **L1:** `_fail(exc, session)` drops only the session that failed.
- **L2:** the session and its writer come from one lock hold (`_ensure`). There is no assert.
- **L4 (part):** the subscription baseline is taken at connect, so the subscription tests no longer sleep.
- **L6 (docs):** the channel resource description and the README say to subscribe to the canonical `channel-N`.
- **L7:** no change needed, now pinned by a test. `resources.subscribe` is false for legacy-era clients, because `resources/subscribe` is not served. It is true on 2026-07-28, where it is served by `subscriptions/listen`. The reviewer's `True` came from the modern handshake.
- **L8:**
  - The manager reuses one transport for its lifetime, so the HID orphan guard survives reconnects.
  - Unavailable messages match the cause: busy names the RØDE apps and another Claude session (`release_device`); a hung handle no longer blames the app; hidapi missing says to run `uv sync`.
- **L9:** an empty or blank `RCD_DRY_RUN` / `RCD_READ_ONLY` means unset, so the default applies (dry-run on, read-only off). This is in `config.env_flag`, documented in the README and tested.
- **L10:** every `Rig` transport asserts that each outbound report is report 3 and 256 bytes, and that each message is session-open or a single `PropertyChanged`. A whole-session test checks that only session-open reaches the wire in dry-run.
- **N1:** `set_property.value` is `StrictBool | StrictInt | StrictFloat`, so strings are rejected by the schema.
- **N2:** an int outside int32, or a number that overflows a double, is refused with `invalid_value`.
- **N4:** the preflight prompt doesn't mention mute tools in read-only mode.
- **N5:** the busy message no longer includes the HID path.
- **N6:** `get_status`, `resync` and `release_device` descriptions say they open or close the console.
- **Flaky test:** `test_reader_finishing_just_before_close_check_still_closes_handle` is now the reviewer's event-driven version. Phase 4b tests passed 4/4 under `taskpolicy -c background`.
- **Tooling:** `ruff format` now excludes `*.md`. Ruff formats Python snippets inside Markdown, so the review's quoted test made `ruff format --check` fail. Docs are left as their authors wrote them.
- Tests: 660 (+1 local-only).

**Deferred**
- **L3:** a write that was sent but whose verification resync then failed is reported as unavailable, not "SENT but NOT verified". This needs a distinct `SafeWriter` error, which is a `safety/` change, so it is left for its own PR before Phase 3.
- **L4 (rest):** publish every URI after a reconnect.
- **L5:** exclude volatile (meter) properties from change fingerprints and coalesce `state`. Waits on H18.
- **N3:** `frame_hex` encodes the raw mute bool. Kept, because it is the point of dry-run; Scott to decide.
- **L6 (rest):** canonicalising or rejecting alias subscriptions.

## 2026-11-25: Phase 4, MCP server (branch `phase-4-mcp-server`)

No hardware was touched. Everything is tested through the SDK's in-memory `Client` against a `SimulatedDevice` built from the sanitized 1.7.7 structural fixture; `tests/conftest.py` makes any attempt to build the real HID transport fail the test.

**Shipped**
- **Tools (read, always registered):** `server_info`, `get_status`, `list_channels`, `get_routing`, `list_properties`, `get_property`, `resync`.
- **Tools (mutating, only in `_register_mutating_tools`, skipped under `RCD_READ_ONLY`):** `mute_channel`, `unmute_channel`, `set_processing` (on/off toggles only), `set_property` (raw, allowlist-only).
  - All writes go through `DeviceManager.writer()`, the session's `SafeWriter`. Tools never see the transport or `send_approved`.
  - Dry-run (default) returns path, property, before → after, the encoded `frame_hex`, report count and the declared side effects (13 `mixMute` cells for a strip mute), and sends nothing. The Mic 1 mute frame equals the H3 capture byte for byte.
  - Dry-run off: an entry that is not `hardware_verified` is refused (`not_hardware_verified`, rule 8) by the existing `SafeWriter` default approval hook (`refuse_unverified`). **No change to `safety/` was needed**, and there is no MCP-side approval path. Tested through the MCP layer, plus the post-Phase-3 path (entry monkeypatched to verified: sent, resync + diff verified, cascade checked) and a verification failure.
  - `set_property` refuses polarity-sensitive entries (`channelOutputMute`, `mixMute`, `outputMonMute`) with `use_task_tool`, so raw mute polarity never appears in a tool call.
  - Refusal paths tested: denylisted (`systemChannelSelected`, `updateRebootRequested`, `updateResetDeviceRequested`, `channelInputSource`), not allowlisted, fader, tier, type mismatch, invalid value, not on node, unknown path, root, master strip, unknown channel, source label, stale tree (structural notification → refused → `resync` → allowed).
- **Friendly names:** `Channel N` by position in the first CHANNEL run (`domain/channels.py`). `source_hint` / `bus_hint` come from prior art with `mapping_verified: false`; channels are **not** resolvable by source label ("Mic 1") until `SOURCE_MAPPING_VERIFIED` is flipped after H7.
- **Resources:** `rodecaster://state` (redacted tree), `rodecaster://channels/{name}`, `rodecaster://protocol` (layout, root runs, hints, allowlist). A redaction test plants sentinel secrets (PSK, SSID, IPs, serial, BT address, show UUID, OAuth user/code) and checks no tool output or resource leaks them.
- **Subscriptions:** a lifespan poller (100 ms, in a worker thread) applies inbound notifications and publishes `ResourceUpdated` on the server's `InMemorySubscriptionBus`, served by the SDK's `subscriptions/listen` (protocol 2026-07-28). Per-channel URIs fire only for strips whose properties changed; `protocol` fires when the layout changes. Tested by replaying the H3 Mic 1 mute notifications from the mock device.
- **Prompts:** `podcast-preflight` (`guests`), `troubleshoot-audio` (`symptom`).
- **Lifecycle:** one long-lived `DeviceSession` in `device.DeviceManager`, **opened lazily** on the first call that needs the device: starting a Claude session must not seize the exclusive HID handle (rule 7) or lock out the RØDE app, and the server starts and lists tools with no console attached. Absent / busy / sync-timeout errors are reported clearly and are not sticky; a dead transport is dropped and the next call reconnects; the session is closed when the server exits.
- **Config:** `RCD_WRITE_TIER` (default 1) sets the gate's max tier. It never bypasses dry-run, the denylist or the hardware-verified check.
- README: setup (Claude Code, Claude Desktop, Inspector), tool / resource / prompt reference.
- Tests: 634 (+1 local-only). New modules: `device.py`, `handlers.py`, `schemas.py`, `domain/channels.py`.

**Deferred, and why**
- `set_routing`: `MIX.mixMute` is allowlisted (tier 3), but which bus is which output is unverified (H8) and only the first MIX run is addressable. Read-only `get_routing` ships instead.
- `set_channel_level`: no level property is allowlisted except `OUTPUT.outputMonLevel`, fader positions are refused (rule 6), and strip ↔ fader mapping and value → dB mapping are unverified (H12).
- `set_processing` amounts: normalized 0–1 values with no verified unit mapping (H12). Toggles only.
- `list_pads` / `trigger_pad`: `PADBUTTON.padButtonPressed` was removed from the allowlist (review M-3/M-4); the 1.7.7 PADBUTTON split at 43 breaks the prior-art slot formula (H13).
- `recorder`: `RECORDER.requestRecordState` was removed from the allowlist; `recordState` codes are unmapped (H14). `get_status` reports the raw code only.
- Output monitor mute (`OUTPUT.outputMonMute`): allowlisted at tier 2 but polarity-sensitive, so it needs its own task tool.
- Legacy `resources/subscribe` (pre-2026-07-28 clients): `MCPServer` only exposes the modern `subscriptions/listen` path cleanly; the legacy handler would need the SDK's private low-level server.
- A manual MCP Inspector pass (PLAN §4 exit criterion). A stdio smoke test listed every tool, resource and prompt without opening the device.

## 2026-11-25: Phase 1 hardware discovery, PARTLY DONE (branch `phase-1-hw-findings`)

Scott approved read-only access. The agent opened the Duo (firmware 1.7.7), sent **only** session-open, drained the full sync, watched two Mic 1 mute presses, and closed cleanly. Nothing else was written. Details are in `docs/DUO-PROTOCOL.md`.

**Results**
- **H1:** session-open alone produced the full sync in 0.43 s (584 report-4s, 0 drops). **Report 1 is not needed.**
- **H2:** no report-2 ACK ever arrived.
- **H3: mute polarity verified, true = muted.**
  - Mic 1 mute sent `SOLOMUTEBUTTON(0,43).mutePressed=true`, then `CHANNEL[26].channelOutputMute=02`, then `mixMute=true` on MIX[55..67] (13 cells, about 20 ms), then `mutePressed=false`.
  - Unmute was the same with `03`.
  - Scott updated CLAUDE.md rule 4.
- **H4:** every inbound report was 256 bytes. The last report of the sync was zero-padded (158 bytes), which is what the head-lookalike check assumes. Not tested: whether a late first read drops the head.
- **H6:** identity is `boardType=1`, `systemName="RØDECaster Duo"`, `systemFirmwareVersion="1.7.7"`.
  - Same 702 root children and type counts as 1.7.4. Children 0–365 are reordered, and several families are split into runs (CHANNEL 26-34 + 259; MIX first run 55-210 = 12 × 13; MIXMINUSES 10 + 3).
  - The old `discover_layout` returned `sources=0, first_mix=None` on this tree.
- **H16 (part b):** after a clean close, the controls worked normally.
- **H17:** no input reports arrived before session-open.
- **H20:** the sync holds the Wi-Fi password, SSID, IP addressing, serials, Bluetooth data, usernames and UUIDs. The redaction list was widened to match.

**Code**
- **Report 1 removed.** `send_mode_app`, `RCD_SEND_MODE_APP` and `mode_app_report` are gone. The outbound guard refuses every report-1 write, `0x4E` included. The constants and forbidden bytes stay as documentation. The old env flag only logs a warning.
- **`discover_layout`:**
  - MIXMINUSES must total 13 over all runs;
  - `sources` = first MIX run / 13, and that run must follow the first CHANNEL;
  - all CHANNEL and MIX runs are recorded (`channel_runs`, `mix_runs`), but only the first is addressable.
  - Results: 1.7.7 gives first_channel 26, first_mix 55, 12 sources; 1.7.4 still gives 28 / 62 / 19.
- **Mute cascade:** `VerifyPolicy.cascade` declares exact `(path, property, value)` side effects. `channelOutputMute` declares `mixMute = value` on its source row's 13 first-run cells.
  - `SOLOMUTEBUTTON.mutePressed` is deliberately not volatile: a held button during verification fails.
  - Tested by replaying the captured presses through `SimulatedDevice`.
- **Polarity:**
  - `MUTE_POLARITY_HARDWARE_VERIFIED = True` (fw 1.7.7, 2026-11-25).
  - `RCD_MUTE_POLARITY` and the per-call override were removed.
  - `channelOutputMute` stays `hardware_verified=False` until the Phase 3 write.
- **Redaction:** SSIDs, IP addressing, serials and radio IDs, Bluetooth, usernames and account codes, UUIDs, `recordingContent`, and SIP call details.
- **Fixture:** `fixtures/duo-fw1.7.7/full-sync-structure.frame` is the full sync with every value zeroed, except `boardType` and the firmware version.
  - It comes with a manifest and NOTICE, and the 32 H3 notification vectors.
  - It is built by `model/sanitize.py` and `scripts/make_structure_fixture.py`.
  - Privacy tests check that every value is neutral, and add a local-only scan against the whole private capture (`RCD_PRIVATE_CAPTURE`).
  - The raw capture is not committed, and is now in `.gitignore`.
- Tests: 572 (+1 local-only). Coverage is 98%.

## 2026-11-25: Phase 2b, re-review follow-ups (branch `phase-2b-review-followups`)

No hardware was touched. Each item has a failing test written first (`tests/test_phase2b.py`).
- **N-1:** `WriteGate(allowlist=...)` accepts only a subset of the built-in `ALLOWLIST` (each entry identical or exactly equal); anything else raises `ValueError`. Tests that need custom entries now monkeypatch `safety.allowlist.ALLOWLIST` explicitly.
- **N-2:**
  - The outbound guard applies every deny rule's property pattern regardless of node type, plus the danger words (`deny_property_reason`), and refuses any name not on the allowlist. Session-open is the only other message allowed.
  - `DeviceSession.transport` is now private (`_transport`).
- **H-1 follow-up:**
  - The gate refuses with `partial_inbound` while the reassembler holds a partial message.
  - `SafeWriter` first pumps up to 10 times (50 ms each) to let a healthy message finish.
  - The reviewer's case (a lost continuation followed by a plausible length) has a regression test.
- **N-3:** if the reader doesn't stop within `close_timeout_s`, the transport is marked failed and closed to callers. The handle is closed by the reader itself once its blocked read returns, and `open()` refuses while that orphan exists.
- **N-4:**
  - Reports are stamped on arrival: in the HID reader thread, and when queued in the mock, which has an injectable clock.
  - The reassembler times out using arrival gaps, and `poll()` runs only once the input queue is drained.
- **N-5:** a multi-report send that fails after its first report marks the transport failed (`is_open` turns false).
- Tests: 433. Coverage is 98% overall.
- **Phase 2c (PR #2 review):**
  - **P2-1:** `close()` decides orphaning by a `_reader_done` flag that the reader sets under `_write_lock`, instead of `thread.is_alive()`, so the handle can't be orphaned forever.
  - **P2-2:** the session and the transport share one clock (`transport.clock`), and a mismatched clock raises.
  - Tests: 439.

## 2026-11-25: Phase 2 merged (PR #1, squash 1162942)

The independent review found 2 HIGH and 7 MEDIUM. All were fixed except H-1 and M-1, which are partial by design. The re-review recommends merging with no new HIGH.

## 2026-11-25: Phase 2 review fixes (PR #1)

An independent review found 2 HIGH, 7 MEDIUM and 11 LOW issues. All HIGH and MEDIUM issues are fixed, each with a failing test written first. Most LOW issues are fixed too. No hardware was touched.

These fixes supersede parts of the Phase 2 entry below:

**Report 1 and staleness**
- `RCD_SEND_MODE_APP` now defaults to **off**, and report 1 is never sent in dry-run.
- The tree goes **stale** (and writes are refused) on any of the following:
  - a dropped report;
  - a reassembly desync or timeout;
  - a lost-continuation "head lookalike";
  - a decode error;
  - a transport failure.
- A message that spans one of those events is discarded rather than applied.
- Every delta bumps the generation.

**Reader thread and approvals**
- The HID reader thread survives transient errors.
- If the reader dies, it closes the handle and the transport stops being writable.
- `ApprovedWrite` can only be issued by the gate.
- The session re-runs the gate at send time.
- Transports refuse any report-3 message that is not session-open or a non-denylisted propertyChanged frame.

**Allowlist**
- Ancestor types are checked: `PADEFFECTS`, `FXPRESET*` and other denied subtrees are blocked.
- `PADBUTTON.padButtonPressed` and `RECORDER.requestRecordState` were removed from the allowlist. They return in Phase 4.
- Entries carry a `VerifyPolicy` (declared side effects) and `polarity_sensitive`.

**SafeWriter**
- Real writes require a detected Duo, and warn on firmware other than 1.7.4 or 1.7.7.
- Real mute writes need approval while polarity is unverified.
- No-op writes are not sent.

**Tests:** 414; coverage protocol 99%, safety 98%, model 99%, transport 96%, domain 100%. HidTransport's reader, drain, death and close order are now exercised with a fake `hid` module.

**New hardware dependencies**
- The head-lookalike check assumes the device zero-pads the last report of each message (H4/H5). If it doesn't, the tree goes stale often and writes are refused (fail-safe).
- The 0.5 s partial-message timeout needs a sanity check against real full-sync pacing (H4).

## 2026-11-25: Phase 2, core library + safety layer — IN REVIEW (PR from `phase-2-core-library`)

No hardware was touched. Every test uses `MockTransport` / `SimulatedDevice`; `hid` is never imported in tests (a guard cold-imports every module in its own process to check this).

**Built**
- `fixtures/third_party/yeradon/duo-fw1.7.4/`: Yeradon's Duo full sync and manifest, copied unmodified (sha256 verified, MIT `NOTICE.md`). Sanitized; TCP-bridge capture, not USB.
- `protocol/`: `juce_var` (compressed ints, all var markers, JUCE bools `02` = true and `03` = false), `valuetree`, `change` (all 6 change types), `hid_framing` (report-3 fragmentation, report-4 reassembly with desync drop, session-open builder, `MODE_APP_REPORT` constant, outbound report guard), `tcp_frame` (fixture container). Decoding is lossless: a malformed known type is kept raw as `VUnknown`, and doubles are stored as bits.
- `model/`: `StateTree` (built from a full sync; applies deltas; stale flag and generation counter; lookup by type/run/index; JSON export with secret redaction), `diff`, `layout` (counts per family), `capabilities` (model from `SYSTEM.boardType`, then `systemName`).
- `transport/`: `Transport` ABC (its `write()` always runs the outbound guard), `MockTransport` + `SimulatedDevice` (no echo; creates missing properties like the firmware), `HidTransport` (VID + usage page + product name, never PID; tie-break by usage 1, then interface 9; reader thread started inside `open()`; drop-oldest queue; clean close; `DeviceBusyError` naming the RØDE apps; `hid` imported lazily).
- `session.py`: `DeviceSession`. Handshake is: optional report 1 (`RCD_SEND_MODE_APP`; default changed to **off** in review fixes) + 200 ms pause, then session-open and a wait for the full sync. Pumps deltas; `resync()`; sends property frames only for a gate-issued `ApprovedWrite` of the current generation.
- `safety/`:
  - permanent denylist: notes §7.1 + CLAUDE.md rule 5 + case-insensitive danger words;
  - tiered allowlist: notes §7.2 tiers A/B/C become tiers 1/2/3. Tier 1 = `CHANNEL.channelOutputMute`, `CHANNEL.hpfOn`. All entries `hardware_verified=False`;
  - `WriteGate`: refuses unless the tree is not stale, the generation matches, the path exists, the property already exists on the node, it is allowlisted at the enabled tier (default 1) and not denylisted, the var type matches and the validator passes. Fader writes are refused;
  - `SafeWriter`: dry-run by default (logs report hex, never sends); approval hook that by default refuses unverified properties; real writes are verified by resync + diff.
- `domain/mute.py`: polarity in one function (`_apply_polarity`), configurable via `RCD_MUTE_POLARITY` or per call; default JUCE true = muted; `MUTE_POLARITY_HARDWARE_VERIFIED = False`.
- Tests: 344, including hypothesis tests for codec round-trip, report 1 is only ever `0x4E`, the fragmenter never emits report 1, fragment/reassemble are inverses, and the gate never permits unknown, denylisted or un-allowlisted paths. The fixture decodes to 870 nodes / 6,923 properties and matches every manifest count. It round-trips byte for byte, and re-chunked as 613 report-4s it reassembles to the same body. Coverage: protocol 99%, safety 98%, model 99%, domain 100%, transport 83% (`hid_transport` 69%: the hardware-only reader/write/close paths are untested by design).

**Unverified (needs hardware)**
- H1: whether report 1 is needed at all, and the 64-byte padding (rodey uses 24).
- H2: the report-2 ACK format (the mock's `"ARODECaster Duo"` is synthetic).
- H3: mute polarity.
- H4/H16: the drain/freeze behaviour on macOS, including the drop-oldest queue and the close order (stop reader, then close).
- H6: the 1.7.7 layout vs the 1.7.4 fixture.
- H7: `channelInputSource` meaning; the strip-mute validator only requires ≥ 0.
- H8: the second MIX/INPUTSOURCE runs; tier-3 `mixMute` is limited to the first run.
- H10: no echo, so verification is by resync.
- H11: the pollution baseline.
- H13: pad press/release sequencing (not implemented).
- H14: `recordState == 3`.
- H15: the busy-device error path and whether the Python `hid` binding seizes. The 0.15.0 wheel exposes no `hid_darwin_set_open_exclusive`.
- H18: the volatile-property list used by the verification diff.
- H20: the secret-redaction list.
- Also: whether macOS hidapi reports `interface_number` (it is only used as a tie-break).

**Deviations from PLAN / notes**
- `session.py` and `config.py` are new top-level modules. Env parsing moved from `server.py` to `config.py`, and the server behaves the same.
- Mute polarity lives in `domain/` (per CLAUDE.md rule 4), not `safety/`.
- Model detection returns `UNKNOWN` instead of Yeradon's default of Pro II.
- New env flags: `RCD_SEND_MODE_APP`, `RCD_MUTE_POLARITY`.
- The denylist is broader than §7.1: danger words, INPUTSOURCE gains, physical buttons/encoder, `mixLevelWithAnchor`, and secret-looking names.
- A duplicate property name in a node is treated as corrupt input, because JUCE cannot produce one.
- No MCP tools were added (Phase 4). `domain/` is minimal; friendly names and source codes are not guessed.

## 2026-11-25: Phase 1, prior-art research — DONE

Notes: `docs/research/PRIOR-ART-NOTES.md` (11 sections, file:line citations, H1–H20 hardware checklist in §11.2).

Key findings:
- The protocol is standard JUCE ValueTreeSynchroniser. Yeradon/rodecaster-protocol (Rust, MIT) is the reference implementation; gcdkgrnvle is a port of it; jnbr/rcp2-cli doesn't exist (x1h0 is canonical).
- **Mute "inversion" is probably a rodey bool-tag bug.** CLAUDE.md rule 4 is pending Scott's review. Verify with H3.
- "objID" is a JUCE compressed-int child index. Indexes of 256 or more need `02 lo hi`.
- There's an MIT Duo full-sync fixture (firmware 1.7.4, sanitized, TCP-bridge capture) at Yeradon `tests/fixtures/duo/fw-1.7.4/` (870 nodes, 10 channels, 9 faders, 13 mixes per source, 4 headphones, 21 pads). It shows the Duo tree is Pro II-shaped.
- The device doesn't echo writes, so verification is re-sync + diff.
- Model detection should use `SYSTEM.boardType` / `systemName`, not the ACK string.

## 2026-11-25: Phase 0, bootstrap — DONE

No hardware was touched.

Created:
- `uv` project, Python 3.12 (`.python-version`), hatchling build, MIT, PyPI name
  `rodecaster-duo-mcp` 0.0.1, console script `rodecaster-duo-mcp`.
  Runtime deps: `mcp` (2.x), `hidapi`, `pydantic`. Dev deps: pytest,
  pytest-asyncio, hypothesis, ruff, mypy, pytest-cov. `uv.lock` committed.
- Package skeleton `src/rodecaster_duo_mcp/` with `transport/`, `protocol/`,
  `model/`, `safety/`, `domain/` (docstrings only, no protocol implementation)
  and `server.py`.
- `server.py`: MCP server "rodecaster-duo" over stdio with one tool,
  `server_info` (version, `dry_run`, `read_only` from `RCD_DRY_RUN` /
  `RCD_READ_ONLY`; dry_run defaults true). Mutating tools have their own
  registration function that is skipped in read-only mode.
- `protocol/constants.py`: VID/usage page/usage/interface, report IDs,
  `MODE_APP = 0x4E`, `FORBIDDEN_MODE_BYTES = {0x4D, 0x55}`, `SESSION_OPEN`,
  documentation-only Duo PIDs.
- Tests: constants (incl. hypothesis sweep of all byte values), server via the
  SDK in-memory `Client`, env-flag parsing, and a guard that importing the
  package never loads `hid`.
- CI: `.github/workflows/ci.yml` on ubuntu-latest + macos-latest (ruff check,
  ruff format --check, mypy, pytest).
- `CLAUDE.md` (safety rules), `README.md` (unofficial disclaimer, credits),
  `LICENSE`, `.gitignore`, `fixtures/README.md` (redact serials).
- Private GitHub repo `scottdsauer/rodecaster-duo-mcp`.

Notes / deviations:
- The current `mcp` SDK is 2.x, where `FastMCP` was renamed to
  `mcp.server.mcpserver.MCPServer` (same decorator API). We use `MCPServer` and
  pin `mcp>=2.3,<3`. PLAN.md references to FastMCP mean this class.
- PLAN.md §3's diagram shows an `mcp/` subpackage; Phase 0 uses a single
  `server.py` instead. It can grow into a `server/` package in Phase 4.

## 2026-11-25: paused after Phase 4 and PR #6
- **State of main:** `dcf84af`, 662 tests pass. PRs #1–#6 are merged.
- **Open decisions for Scott.** None of them block anything; my recommendation is in brackets:
  - look up channels by source label once H7 confirms the mapping [yes]
  - keep `RCD_WRITE_TIER` as an env flag [yes]
  - approve first writes inside Claude, or at the desk only [desk only]
  - keep the raw bool in the dry-run `frame_hex` (N3) [keep]
  - add an idle timeout on top of `release_device` [no]
  - support legacy `resources/subscribe` [only if Claude Desktop needs it]
- **Next, with Scott at the desk:** read-only checks H7, H8, H9, H12, H13, H14, H15 and H18, using the scratchpad script `hw/discover.py` (already updated for the current session API). Then Phase 3: the first real writes (Mic 1 mute/unmute, HPF on/off), each one approved by Scott.
- **Before Phase 5 / the first live show:** L3 (a distinct "sent but not verified" error) and L5 (meter-notification filter, after H18).
- **Before going public (Phase 6):** rewrite or squash git history. 15 older commits still contain the salted hashes from the removed privacy test.
