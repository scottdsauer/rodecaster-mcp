# SMART pad sounds and pad templates: design (concept)

- **Issue:** #85 (idea, parked). This is an initial concept. It ships one
  read-only tool (`list_pads`), example manifests and this spec. Nothing here
  writes to a console.
- **Date:** 2026-11-29
- **Status:** proposal for review. The safety-rule and denylist changes in §8
  are **proposals only**: they need a separate PR that both Scott and Yash
  approve, plus a Duo desk session (rule 8). This PR changes neither.

Sources are tagged where they appear:

- **[fixture]** read from our own fixtures in this repo;
- **[desk]** seen on Scott's Duo (DUO-PROTOCOL.md §8.5, 2026-11-27);
- **[AC]** AccessCaster's `docs/SOUNDPADS.md` and `docs/RODECASTER_PROTOCOL.txt`
  (GPL-3.0, at commit `1f038b9`). Read for device *behaviour* only; no code
  or text copied;
- **[rcp2]** rcp2-cli `crates/rcp2-core/src/ops/{pad,transfer,upload}.rs`
  (MIT, at commit `80c579e`). Facts may be ported, with a THIRD_PARTY_NOTICES row;
- **[RØDE]** RØDE user guides, via our knowledge base (`best_practices.yaml` S1, S2).

Anything tagged only [AC] or [rcp2] is prior art and still needs a desk check
on our consoles before code relies on it (§8.4).

---

## 1. Goals and non-goals

Judged against [MISSION.md](../../MISSION.md).

**Goals**

1. **See the pads** (mission "Discover your setup"): a read-only list of what
   each configured pad is (slot, type, name, colour, file). Shipped here as
   `list_pads`.
2. **Back them up** (snapshot your own): export the pad layout to a manifest,
   optionally with the audio, so a user can restore or share it.
3. **Set up a show in one step** (mission "Adjust settings on the fly"): load a
   ready-made template (talk show, gaming, news, comedy) onto one bank, after
   the user approves the exact plan.
4. **Stay safe** (design goals 1, 2, 4): every step dry-run first, approved by
   the user, verified by reading back, and never during a live show (Transfer
   Mode stops audio, [RØDE] S1).

**Non-goals**

- Voice-FX pads (padType 2), MIDI, Quick Dial and system/video pads. FX pads
  own objects under `PADEFFECTS` and prior art documents orphaned objects that
  break other pads [AC SOUNDPADS §5]. Templates record these types but never
  apply them.
- Editing audio (trim, normalise, convert). The console plays WAV at any rate
  and depth tried, and MP3, as-is [AC]. We copy the file unchanged.
- Shipping or redistributing audio. We ship manifests (§6, §7).
- Pad recording (`PADRECORDER`). Recording to a pad from the touchscreen
  reboots the desk [AC SOUNDPADS §3.7]; it stays denylisted.
- Windows and Linux volume handling in the first cut. macOS first (PLAN §2),
  with the volume layer behind an interface so Linux can follow.

---

## 2. Pad state model

### 2.1 What our fixtures contain [fixture]

Both fixtures are sanitized (every value zeroed or emptied), so they prove
structure, not values. Counts below were read with `StateTree` from
`fixtures/duo-fw1.7.7/full-sync-structure.frame` (Scott's Duo) and
`fixtures/third_party/yeradon/duo-fw1.7.4/full-sync.frame` (Yeradon's Duo;
third-party, not ours).

| | Duo 1.7.7 | Duo 1.7.4 |
|---|---|---|
| `SOUNDPADS` (root) | `[253]`, no properties | `[361]`, no properties |
| `PAD` children | **16** | **21** |
| `PADRECORDER` / `PADEFFECTS` | `[254]` / `[255]` | `[362]` / `[364]` |
| `PADEFFECTS` children | 10 × `EFFECTS_PARAMETERS` | 7 × `EFFECTS_PARAMETERS` |
| `PADBUTTON` under `PHYSICALINTERFACE[0]` | 48, in runs 35–42 and 49–88 | 48, one run 35–82 |
| `SOLOMUTEBUTTON` | 43–48 (splits the PADBUTTON run) | 83–88 |
| PADBUTTON properties | `padButtonPressed`, `padButtonPreview` (bools) | same |

- **SOUNDPADS is sparse.** It holds one `PAD` per *configured* pad, not one per
  slot: 16 or 21 records against 48 buttons and 48 slots. A record names its
  slot with `padIdx`. Empty slots have no record. (So "what is `padType` for
  an empty pad", an open H13 item, likely has no answer: there is no record.
  The desk check confirms.)
- **Every PAD has the same 47 properties**, plus `padProgressRequestSignal`
  (binary) on two records in each fixture (children 0 and 3 on 1.7.7, 0 and 1
  on 1.7.4). The property set is identical across the two firmwares. Types:
  - ints: `padIdx`, `padType`, `padColourIndex`, `padPlayMode`, `padMixerMode`,
    `padMixerTriggerMode`, `padEffectInput`, `padEffectTriggerMode`,
    `padTriggerMode/Send/Type/Control/Channel/On/Off`, `padSIPPhoneBookEntry`,
    `padSIPCallSlot`, `padRCVSyncPadType`, `padSIPFlashState`;
  - doubles: `padGain`, `padProgress`, `padEnvStart/FadeIn/FadeOut/Stop`,
    `padMixerFadeIn/OutSeconds`;
  - strings: `padName`, `padFilePath`, `padMixerCensorFilePath`;
  - bools: `padActive`, `padLoop`, `padReplay`, `padIsInternal`,
    `padTriggerCustom`, `padMixerCensorCustom`, `padMixerFadeExcludeHost`,
    six `padMixerBackChannel*` and three `padMixerBackChannelCallMe*`, `padSIPQdLock`.
- **Related nodes:** `SYSTEM.transferModeType` (int), `SYSTEM.remountPadStorage`
  (bool), `SYSTEM.badPadDetected` (bool); `GUI.selectedBank` (int) and
  `GUI.padActiveEdit` (int); `PADRECORDER` has six properties, three of them
  binary triggers.
- The PAD-record counts equal `discover_layout().pads` (16 / 21), which the
  manifests already pin as `expected_pads`.

### 2.2 What the desk showed [desk] (DUO-PROTOCOL §8.5, fw 1.7.7)

- Pad 1 of the current bank is `PADBUTTON [0, 35]`; its record is
  `SOUNDPADS[253]` child 0 (`padName "Music_Bed"`, `padType 1`,
  `padReplay true`).
- A press gives `padButtonPressed` true → false (about 70 ms), then
  `padActive` true, then `padProgress` at about 20 Hz until `padActive` false.

### 2.3 Prior-art facts we rely on (need H13)

| Fact | Source |
|---|---|
| `padIdx` is the 0-based slot, bank-major: bank = `padIdx // per_bank + 1` | [AC] |
| Duo 6 × 8 = 48 slots, Pro II 8 × 8 = 64 | [AC], RØDE specs (PLAN §1.5) |
| Duo bank 8 (`padIdx` 42–47) holds factory system pads, `padType 6`, for RØDECaster Video switching; banks 1–7 are user-assignable | [AC 7.1] |
| `padType`: 1 Sound, 2 Voice-FX, 3 Mixer, 4 MIDI, 5 Quick Dial, 6 system | [AC] |
| `padMixerMode`: 0 Censor, 4 Ducking (from factory pads); 1 Trash Talk, 2 Fade In/Out, 3 Back Channel (from the manual's order) | [AC] |
| `padMixerTriggerMode` / `padTriggerMode`: 0 momentary, 1 latching | [AC, MIDI-monitor proven] |
| `padColourIndex` 0..11; `padGain` dB (factory sound pads −12.0) | [AC 7.11], [rcp2 default −12.0] |
| `padEnv*` are four *positions* along the file, 0..1, not seconds; default 0/0/1/1 plays it all | [AC 7.11, ear-proven] |
| `padReplay` true = re-press restarts | [AC 7.11] |
| Display order ≠ padIdx order on the Duo: `[0,3,1,4,2,5]` | PRIOR-ART-NOTES §5.2 (rcp2, CasterManager) |
| Audio lives at `/Application/emmc-data/pads/<padIdx + 1>/<Name>.<ext>`; `padFilePath` holds that path | [AC 7.2], [rcp2 `pad_dir_file_path`] |
| `padTriggerCustom = false` makes the desk *discard* the custom MIDI mapping | [AC 7.10] |
| The device ignores shortcuts: a bare `padType = 0` "clear", a bare `padFilePath` repoint, overwriting a file in place on an empty pad | [AC 7.8] |

`list_pads` reports bank/slot and type labels as **hints**
(`mapping_verified: false`), as `list_channels` does for sources.

---

## 3. The Transfer Mode upload flow

### 3.1 What prior art does

Both projects agree on the outline, and **disagree on the order**:

- **rcp2-cli** (Linux, `upload.rs`): `transferModeType = <mode>` → wait for the
  volume → copy to `pads/<padIdx + 1>/sound.<ext>` → unmount, then
  `transferModeType = 0` → wait 0.5 s → `remountPadStorage = true` → wait 1 s →
  **childAdded** `PAD` at the end of `SOUNDPADS` → ~40 property writes, 30 ms
  apart (defaults in `create_pad_node`) → `remountPadStorage` again → wait 1 s.
- **AccessCaster** (Windows, 7.5): `transferModeType = 2` + `remountPadStorage`
  → wait for a *readable* volume → pad handoff + blank-pad template →
  `padType = 1`, name, colour → copy the file, flush → `remountPadStorage`,
  `padFilePath`, `padName` → `transferModeType = 0`. Its notes say the create
  handle must equal the current record count (a gap is silently rejected, a
  lower handle overwrites a record).

Open: which order the Duo needs, and whether `transferModeType` is 2 for
internal storage (AccessCaster: "2, NOT 1") or a mode where 1 = SD card (issue
#85 text, rcp2 takes it as a parameter). **Desk check D4.**

### 3.2 Proposed flow (one approved operation, one held-open session)

1. **Preflight (read-only):** tree fresh; model and firmware allowlisted for
   this operation; recorder idle (`RECORDER.recordState`) and no stream; target
   bank 1–7 (never Duo bank 8 / system pads); target slots empty, or the user
   approved replacing them; each file is a regular file, not a symlink,
   `.wav`/`.mp3`, non-empty, under a size cap (rcp2 uses 100 MB), and its
   **content matches its extension** (RIFF/WAVE header vs MPEG frame / ID3);
   its sha256 matches the manifest.
2. **Plan + approval:** show the user the exact steps (slots, names, files,
   "audio will stop for about N seconds") and get one approval with a
   confirmation code, through the existing approval path (§5).
3. **Enter Transfer Mode:** write `SYSTEM.transferModeType`.
4. **Find the volume** (§3.3), wait until it is genuinely readable.
5. **Copy** each file to `pads/<padIdx + 1>/<SafeName>.<ext>` (FAT-safe name,
   extension kept as lowercase `.wav` / `.mp3`), `fsync`, read back and
   compare sha256.
6. **Eject** the volume cleanly (§3.3), then exit/remount per D4.
7. **Create the PAD record** (§8.1): childAdded + the property set, final
   `padType` in one go (never Sound-then-convert, [AC 1b]).
8. **Resync** (the childAdded makes our tree stale by design) and **verify**:
   exactly one new PAD per slot, the expected `padIdx`/`padType`/`padName`/
   `padFilePath`, no other node changed, `PADEFFECTS` child count unchanged.
9. **Exit Transfer Mode** if not already done; confirm `transferModeType = 0`
   and audio is back.

Any failure after step 3 runs the **recovery path**: eject if mounted, set
`transferModeType = 0`, resync, report what was and wasn't done (§8.3).

### 3.3 macOS volume handling

- **Tie the volume to the console.** Accept only a disk whose IOKit parent is
  the console's own USB device: VID `0x19F7` and the same USB location / serial
  as the HID interface we hold. Prior art says the mass-storage gadget is an
  interface of the console's composite device, enumerating as
  "Linux File-Stor Gadget" [AC 7.2, rcp2 `is_rodecaster_device`]. Never pick a
  disk by label, name or "the one that just appeared": a USB stick with a
  `pads` folder must never be touched [AC 1c]. Implementation: `diskutil list
  -plist external` + `diskutil info -plist <disk>`, cross-checked against
  `ioreg -r -c IOUSBHostDevice -l` for the parent device. No third-party deps.
- **Mount wait:** poll with a deadline (proposal: 20 s). "Mounted" means a
  directory listing *and* a real read succeed: AccessCaster saw a half-mounted
  volume pass existence and size checks, then fail the first read with EINVAL.
  rcp2 notes an inactive 0-byte LUN (eMMC in SD mode) whose mount blocks: skip
  zero-size media. On Windows the disk stays listed out of Transfer Mode with
  no media [AC 7.2]; expect the macOS equivalent and handle it.
- **Don't auto-mount.** If macOS doesn't mount it, report that rather than
  running `diskutil mount` on a guessed disk (D5 checks whether it mounts on
  its own).
- **Eject:** `diskutil eject <disk>` after `fsync`, then wait for the disk to
  go. A forced unmount is never automatic. Spotlight and Finder may create
  `.Spotlight-V100`, `.fseventsd`, `._*` files on a FAT volume: write
  `.metadata_never_index` is *not* proposed (it adds a file to the console);
  instead D6 checks whether these files appear and whether the console minds.
- **Other processes:** the RØDECaster App must not be running (rule 7, #32
  already detects it).

---

## 4. Tool surface

| Tool | Kind | Tier / approval | Phase |
|---|---|---|---|
| `list_pads` | read | none; present with `RCD_READ_ONLY` | **1, shipped here** |
| `export_pad_template(bank, include_audio=false)` | read (`include_audio=false`); Transfer Mode if `true` | `false`: none. `true`: same approval as an upload, because it stops audio | 1 (metadata), 3 (audio) |
| `apply_pad_template(template, bank, replace=false)` | write | Mixer-only templates: new tier **T3p** (pad create) behind `RCD_WRITE_TIER=3` + owner approval for the first create per model/firmware. Sound entries: also needs `RCD_PAD_UPLOAD=1` (new opt-in flag) | 2 (Mixer), 3 (sound) |
| `load_pad_sound(bank, pad, file, name, colour?)` | write, Transfer Mode | as above, one slot | 3 |

Common rules for the write tools:

- Dry-run by default: the result is the full plan (frames, file copies,
  Transfer Mode entry/exit) and nothing is sent.
- Registered only in `_register_mutating_tools`, so `RCD_READ_ONLY` removes them.
- Real runs need the elicitation approval (`RCD_APPROVAL=elicit`) with the
  plan in the approval text, one approval per operation (not per frame).
- Refused while recording/streaming, on a stale tree, on an untested model or
  firmware, and on the Pro II until Yash has done the same desk checks (rule 8).
- `replace=true` is needed to touch a slot that already has a record; replacing
  is clear-then-create and the clear's shape is itself a desk check (D9).
- No delete/clear tool in this design beyond what replace needs.

`list_pads` (shipped) returns per record: `position`, `path`, `pad_idx`,
`bank`/`slot` (hints), `pad_type` + `type_hint`, `name`, `colour_index`,
`file_path`, `active`, `loop`, `replay`, `gain_db`, `mixer_mode` +
`mixer_mode_hint` (Mixer pads only), `envelope`; plus `pads_per_bank`,
`slots`, `pad_buttons`, `selected_bank`, `duplicate_pad_idx`,
`out_of_range_pad_idx`, `mapping_verified: false`. Non-finite floats read as
null. Strings go through the existing redaction (`is_secret`).

---

## 5. Approval and verification

Reuse the write path that exists: `SafeWriter` → `WriteGate` →
`clear_for_send` → `send_approved`, with elicitation approval. What is new:

- **A compound operation**, not a single property write. Proposal: a
  `PadOperation` in `safety/` that holds the whole plan, is approved once, and
  is executed step by step by a dedicated sender. Each step still passes the
  outbound guard.
- **Verification after a structural change:** today any structural frame marks
  the tree stale and refuses writes until a full sync. That's right here: the
  operation resyncs after the create and verifies against the pre-operation
  snapshot with an explicit expected diff (new PAD records at the end of
  SOUNDPADS with the planned properties; nothing else).

---

## 6. Template manifest format

YAML (JSON-compatible). Examples: [pad-templates/](pad-templates/). Version 0.

```yaml
format: rodecaster-pad-template
format_version: 0
id: interview-talk-show
name: Interview / talk show
description: ...
models: [duo, pro2]          # 6 pads fit one bank on either console
author: ...
shareable: true              # default true; snapshots set false
pads:
  - pad: 2                   # 1-based, logical (padIdx order) within the target bank
    type: sound              # sound | mixer | unsupported
    name: Applause           # padName
    colour_index: 1          # padColourIndex 0..11 (colour names unmapped, D8)
    replay: true             # optional: padReplay
    loop: false              # optional: padLoop
    gain_db: -12.0           # optional: padGain
    envelope: {start: 0, fade_in: 0, fade_out: 1, stop: 1}   # optional; null = trim by ear first
    sound:
      source_url: https://freesound.org/people/<user>/sounds/<id>/   # the page, not a file link
      title: ...
      author: ...
      license: CC0-1.0
      license_url: http://creativecommons.org/publicdomain/zero/1.0/
      license_checked: 2026-11-29
      format: wav            # wav | mp3; must match the file's content
      duration_s: 12.566
      sample_rate_hz: 48000
      sha256: null           # pinned from the first real download; apply refuses null
  - pad: 6
    type: mixer              # no file
    name: Censor
    mixer_mode: censor       # censor | trash_talk | fade_in_out | back_channel | ducking
    trigger: momentary       # momentary | latching
```

- **The bank is chosen at apply time**, not in the template, so a template
  never lands on bank 1 (factory pads) or the Duo's bank 8 (system pads) by
  accident.
- `pad` is a logical slot. If D2 shows the display order differs, the tool
  translates and shows physical positions in the plan.
- A **placeholder** sound is `{placeholder: true, want: "..."}`. A template
  with a placeholder can't be applied until the user supplies a file (and
  then `shareable` becomes false unless that file is CC0 with a source).
- `type: unsupported` records an FX/MIDI/Quick Dial/system pad in a snapshot
  (`raw_pad_type`) and is skipped on apply.
- Downloads: Freesound originals need a logged-in account (or its API key), so
  the tool doesn't fetch them. The user downloads, the tool checks sha256.
  Proposal: a later `fetch` helper with the user's own Freesound API token.

---

## 7. Licensing policy: CC0 only

- **We ship manifests, not audio.** The repo never contains pad audio.
- **Only CC0 (`CC0-1.0`) sounds go in shipped templates.** CC-BY needs
  attribution wherever the sound is used (on every show), which a pad can't
  carry. CC-BY-NC and Sampling+ restrict commercial shows. RØDE's own
  sound-source article lists free sites without saying which licence applies,
  so each sound is checked on its own page.
- **Each entry records** the source page URL, author, licence, licence URL and
  the date the page was checked. A test (`tests/test_pad_template_examples.py`)
  holds the examples to this: CC0 with a Freesound page URL, or a placeholder.
- **Verification for this PR:** the 12 sounds used were found with Freesound's
  CC0 search filter, then each sound page was fetched on 2026-11-29 and shows
  "Creative Commons 0" with the CC0 1.0 link. No audio was downloaded, so
  sha256 is null everywhere and the durations/rates are as the pages state.
  Licences on a page can change; a re-check before any release is needed.
- **Snapshots are personal.** `export_pad_template` marks them
  `shareable: false` and `license: user-owned`; publishing one is the user's
  choice and responsibility.
- RØDE's factory pad sounds are restored by the console's own show reset
  [AC 7.7]; we never copy or ship them.

---

## 8. Safety

### 8.1 Proposed rule-2 amendment (proposal, NOT applied)

Rule 2 today: writes only to `(objID, property)` paths present in the device's
state dump and on the allowlist. Creating a PAD record writes to a node that
doesn't exist yet, and the outbound guard (`transport/outbound.py`) refuses
every structural frame. Proposed wording, to add under rule 2:

> **2a. Child-node creation (SMART pads only).** The host may add a child node
> only where all of these hold: (1) the parent is the first-run `SOUNDPADS`
> node from the device's own dump; (2) the child type is `PAD`, appended at
> index = current child count (never inserted, moved or removed); (3) every
> property it then sets is in the dump's existing PAD property set and on a
> dedicated PAD-create allowlist, with the values from one reviewed template
> (Sound or Mixer type only; never `padType` 2, 4, 5 or 6, never
> `PADEFFECTS`); (4) the target `padIdx` is in a user bank (Duo 0–41, Pro II
> 0–55) and has no existing record unless the user approved replacing it;
> (5) the operation was owner-approved at the desk for this model and
> firmware (rule 8). The outbound guard allows exactly that childAdded frame
> shape and nothing else structural.

Matching proposals, same PR:

- **Denylist:** `SYSTEM.transferModeType` and `remountPadStorage` are on the
  denylist under "firmware update, flash, reboot or reset", and SOUNDPADS /
  PAD / PADEFFECTS are denied as types. Keep them denied for `set_property`
  and for every generic path. Add a narrow exception that only the
  `PadOperation` sender can use, enforced in code and tests (the same pattern
  as `send_approved`'s single caller). Transfer Mode values limited to
  enter (D4's value) and 0.
- **Rule 5 fit:** Transfer Mode isn't a reset or flash, but it stops audio and
  re-enumerates storage, so it stays out of every generic write path.

### 8.2 Failure modes and mitigations

| Failure | Effect | Mitigation |
|---|---|---|
| Crash between childAdded and the last property write | A half-configured PAD record (orphan) | Write the full property set in one burst right after the create; on resume, `list_pads` flags a record whose properties don't match the plan; recovery = clear that record (D9 shape) after approval. Never retry the create blindly |
| Create handle/index wrong | Silent rejection, or an existing record overwritten [AC 7.5] | Append at index = live child count, read just before; resync and diff after |
| FX objects left in `PADEFFECTS` | Other pads' FX break [AC §5] | Never create FX pads; never let a Sound/Mixer create touch `PADEFFECTS`; verify its child count is unchanged |
| Half-mounted volume | Write fails mid-copy, or lands in cache | Require a real read before copying; fsync; read back + sha256 |
| Wrong volume | Writes to a user's USB stick | Only a disk on the console's own USB device; never by name/label |
| MP3 stored as `.wav` | Pad plays silent [AC 7.4] | Sniff content; extension follows content; refuse mismatches |
| Audio stops in Transfer Mode | Dead air on a live show [RØDE S1] | Refuse while recording/streaming; say so in the approval text; keep the window short (one mount per batch) |
| Transfer Mode left on (crash, timeout) | Console stuck without audio | Recovery path always exits Transfer Mode; `get_status` reports `transferModeType != 0` with a fix |
| Volume never mounts | Operation hangs | Deadline, then recovery path; no auto-mount of a guessed disk |
| macOS metadata files on the FAT volume | Unknown | D6 |
| `padTriggerCustom = false` written | Discards a MIDI mapping [AC] | Never written by templates |
| Reader stops during a long copy | Controls freeze (rule 3) | The HID session and its reader stay open throughout; copying runs in a worker |

### 8.3 Recovery path

Always, on any error after Transfer Mode entry: stop copying → `fsync` →
eject if mounted → `transferModeType = 0` → resync → report: which files were
copied, which records exist, and what is left for the user (e.g. "slot 2 has a
file but no pad record"). It never deletes anything on its own.

### 8.4 Desk-check list for Scott's Duo (read-only first)

Read-only (no approval needed beyond the usual):

- **D1 (H13):** with `list_pads`, read `padIdx`, `padType`, `padName`,
  `padFilePath` for every record. Do they match the console's screen
  (bank/slot)? Is Duo bank 8 the system pads (`padType 6`)?
- **D2 (H13):** press each pad of one bank; does `PADBUTTON 35 + n` follow the
  `[0,3,1,4,2,5]` display order? What are PADBUTTON 49–88 (other banks)?
- **D3:** change bank on the console; does `GUI.selectedBank` follow, and do
  PADBUTTON indices stay bank-relative?
- **D8:** set a pad's colour on the screen and read `padColourIndex`, to map
  0..11 to colour names.

Need Scott's approval at the desk (rule 8), each one at a time, not mid-show:

- **D4:** RØDE App or touchscreen "Transfer Mode" once while we only *watch*
  notifications: which `transferModeType` value appears (1 or 2), and does
  `remountPadStorage` change?
- **D5:** in that state, does macOS mount the volume by itself? What do
  `diskutil list` and `ioreg` show (vendor, model "File-Stor Gadget", parent
  VID 0x19F7, serial)? Is there an empty LUN?
- **D6:** after a Finder visit, are `._*` / `.Spotlight-V100` files left on
  the volume, and does the console still load its pads?
- **D7:** first real write: create one **Mixer** (Censor) pad on an empty
  slot in bank 7 via the rule-2a path; resync; diff; press it; check
  `PADEFFECTS` count unchanged.
- **D9:** clear that pad (prior art: padActive on/off + select; or
  childRemoved as rcp2 does). Which one the Duo needs is unknown.
- **D10:** one Sound pad upload of a short CC0 WAV; then the same with an MP3,
  and a deliberate MP3-as-.wav in a throwaway slot, to see the silent-pad
  failure ourselves.

---

## 9. Phased plan

1. **Read-only (this PR, plus D1–D3, D8).** `list_pads` (shipped). Next:
   `export_pad_template(include_audio=false)` and a `rodecaster://pads`
   resource. Flip `MAPPING_VERIFIED` after D1/D2. Pro II: Yash runs the same
   read-only checks.
2. **Mixer-pad templates (HID only, no Transfer Mode).** The rule-2a PR
   (both approve), the `PadOperation` sender, D7 and D9 at the desk, then
   `apply_pad_template` for Mixer entries only.
3. **Sound upload.** The volume layer (§3.3) with D4–D6, then
   `load_pad_sound`, sound entries in `apply_pad_template`, and
   `export_pad_template(include_audio=true)`; D10 at the desk.

---

## 10. Open questions for Scott

1. Is a one-bank template (6 pads) the right unit, or do you want multi-bank?
2. OK to keep CC-BY out entirely, even with an attribution field?
3. Which order does the Duo need (rcp2: copy → exit → remount → create;
   AccessCaster: create → copy → remount → exit)? Settled by D4/D7/D10.
4. Default target bank for templates: ask every time, or default to the
   first empty user bank?
5. Should templates be shipped in the package eventually (as data), or stay
   as docs the user copies?
6. CasterManager (MIT) is in PRIOR-ART-NOTES, but its upload flow wasn't read
   for this concept; worth a look before phase 3 for its auto Transfer Mode
   and remount handling.
