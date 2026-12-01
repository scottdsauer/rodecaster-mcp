# RØDECaster Pro II: protocol map

What we know about the Pro II's vendor USB HID control protocol, from
read-only discovery on Yash's unit (**firmware 1.8.0, 2026-11-30**). The Duo
equivalent is [`DUO-PROTOCOL.md`](DUO-PROTOCOL.md); prior art and citations
are in [`research/PRIOR-ART-NOTES.md`](research/PRIOR-ART-NOTES.md). Pro II
checks are named `P-H<n>` (PLAN.md §4, Phase 1b).

Unofficial and reverse-engineered. Not affiliated with RØDE Microphones.

**Status: P-H1 and P-H3 done, structural fixture in the repo.** Sources:
- this server's own read-only MCP tools (`get_status`, `list_channels`,
  `list_properties`, `get_routing`, `run_checkup`) at commit `dc1e2a0`
  (0.2.0), with dry-run on;
- a hidapi enumerate, which never opens a device (§1.1);
- one raw full-sync capture with `scripts/capture_full_sync.py`, which sends
  only session-open (§1.2). The raw file stays on Yash's machine.

Fixture behind this page:
- `fixtures/pro2-fw1.8.0/full-sync-structure.frame`: the 1.8.0 full sync with
  every value zeroed (only `boardType` and `systemFirmwareVersion` kept),
  checked by `tests/test_fixture_pro2_180.py`.
- `fixtures/pro2-fw1.8.0/mic1-mute-press.toml`: the P-H3 mute-press
  notifications (§5).

## 1. P-H1: session-open alone is enough (no report 1)

**Result: pass.** On Pro II firmware 1.8.0, the session-open report 3 alone
produced a full sync. The host sent **no report 1**: the outbound guard
(`transport/outbound.py`, `check_outbound_report`) refuses every report-1
write, so this code path cannot send one.

Evidence (2026-11-30, Yash at the desk, RØDECaster App not running):
- `get_status`: `connected: true`, `error: null`, `reconnects: 0`, tree
  `generation: 1`, `stale: false`.
- The tree held the whole root (702 children, §3) and every channel strip's
  properties.
- `release_device` closed the session cleanly. The server reopened the console
  for a second checkup in the same session and released it again, with no
  error. (Whether the physical controls kept responding while connected was
  not checked; that is the Duo's H16 and still to do here.)

What this settles: rodey sends report 1 `N` (`0x4E`) on the Pro II (prior-art
notes, source R), but **the Pro II does not need it**, at least on 1.8.0.
CLAUDE.md rule 1 needs **no Pro II exception**. Re-check on new firmware.

Timing and sizes are in §1.2.

### 1.1 Transport (hidapi enumerate, macOS, console on its main USB-C port)

| | Value |
|---|---|
| USB vendor ID | `0x19F7` (RØDE) |
| Manufacturer string | `RØDE` |
| hidapi product string | `RODECaster Pro II` (no Ø) |
| HID usage page / usage | `0xFF00` / `1` |
| Interface | 9 |
| HID PID / bcdDevice on 1.8.0 | `0x0092` / `0x0180`. **Documentation only**: the PID changes with firmware, so never match on it |

With only the main port connected, that was the **only** RØDE HID interface
listed. `0x0092` is on prior-art source X's Pro II main-port list.
`select_device` (VID + usage page + product name) had exactly one candidate,
interface 9, and that is the interface that answered session-open.

**Secondary port (USB 2).** With a second cable from the console's USB 2 port
to the same Mac (main port still connected), a second interface appeared, the
one prior-art source O warns about:

| | Main (USB 1) | Secondary (USB 2) |
|---|---|---|
| PID / bcdDevice | `0x0092` / `0x0180` | `0x0026` / `0x0180` |
| hidapi product string | `RODECaster Pro II` (no Ø) | `RØDECaster Pro II` (with Ø) |
| Usage page / usage | `0xFF00` / `1` | `0xFF00` / `1` |
| Interface | **9** | 3 |

hidapi listed the secondary interface **first**. Both match VID + usage page +
product name (the match folds Ø), so only the interface-number rule (#54)
tells them apart: `select_device` drops interface 3 and picks interface 9.
That was checked by calling `select_device` on the live enumeration (nothing
was opened). Matching by usage page alone, or taking the first entry, would
have picked the wrong interface here.

### 1.2 Full sync (1.8.0)

`scripts/capture_full_sync.py`, 2026-11-30: open, one session-open report 3,
read until the full sync is reassembled, drain 1 s more, close.

| | Pro II 1.8.0 | Duo 1.7.7 (H1) |
|---|---|---|
| Time from session-open to full sync | **0.40 s** | 0.43 s |
| Reports | **614** × 256 B report-4s | 584 |
| Dropped reports / desyncs / integrity errors | 0 / 0 / 0 | 0 drops, 0 desyncs |
| Body | **156,506 bytes**, one change-type-`02` message | 148,758 |
| Report-2 ACK | none | none (H2) |
| Reports in the 1 s after the sync | none | |
| Nodes / properties | **865 / 7,007** | 847 / 6,663 |
| Var types | bool 3,731, double 1,481, int 958, string 827, binary 8, int64 2 | bool 3,581, double 1,457, int 808, string 804, binary 10, int64 3 |

No unknown var markers. Our codec round-trips the 1.8.0 tree byte for byte
(after sanitizing; `tests/test_fixture_pro2_180.py`).

## 2. Identity

| Property | 1.8.0 |
|---|---|
| `SYSTEM.boardType` | `0` (Pro II; prior art agrees: 0 = Pro II, 1 = Duo) |
| `SYSTEM.systemName` | `"RØDECaster Pro II"` |
| `SYSTEM.systemFirmwareVersion` | `"1.8.0"` |

`model.capabilities.detect_model` picked RØDECaster Pro II. 1.8.0 is newer
than any firmware in prior art (1.7.3 to 1.7.7) and is not on the server's
tested list, so the checkup reports `firmware-untested`.

## 3. Root layout (1.8.0)

702 root children, the same count as the Duo (1.7.4 and 1.7.7). Unlike Duo
1.7.7, **every family before the RCSYNC block is one contiguous run**, in the
same order as Duo 1.7.4.

| Type | Count | Runs |
|---|---|---|
| PHYSICALINTERFACE | 1 | 0 |
| DUCKER | 1 | 1 |
| RECBUTTON | 1 | 2 |
| RECORDER | 1 | 3 |
| PLAYER | 1 | 4 |
| EMERGENCYMUTE | 1 | 5 |
| ENCODER | 1 | 6 |
| GUI | 1 | 7 |
| APP | 1 | 8 |
| HEADPHONE | 4 | 9-12 |
| OUTPUT | 1 | 13 |
| MASTERCHANNEL | 1 | 14 |
| SYSTEM | 1 | 15 |
| NETWORK | 1 | 16 |
| AUDIO | 1 | 17 |
| STREAMERXMIXPRESET | 10 | 18-27 |
| **CHANNEL** | 10 | **28-37** |
| EFFECTS_PARAMETERS | 11 | 38-48 |
| MIXMINUSES | 13 | 49-61 |
| RCSYNCMIXMINUES | 14 + 3 | 62-75, 671-673 |
| **MIX** | 390 | **76-465** |
| RCSYNCMIX | 126 + 27 | 466-591, 674-700 |
| STREAMERXSTREAMMIX | 30 | 592-621 |
| INPUTSOURCE | 30 | 622-651 |
| SHOWS | 1 | 652 |
| CURRENTSHOW | 1 | 653 |
| SHOWCONTROL | 1 | 654 |
| RECORDINGS | 1 | 655 |
| TEST | 1 | 656 |
| BUILD | 1 | 657 |
| THEME | 1 | 658 |
| SIPCALLSLOTS | 3 | 659-661 |
| RADIO | 1 | 662 |
| RADIORX | 1 | 663 |
| SIPCALLING | 1 | 664 |
| SIPADVANCED | 1 | 665 |
| SOUNDPADS | 1 | 666 |
| PADRECORDER | 1 | 667 |
| SIPPHONEBOOKARRAY | 1 | 668 |
| PADEFFECTS | 1 | 669 |
| FXPRESETS | 1 | 670 |
| OAUTH | 1 | 701 |

Note that the Pro II places RCSYNCMIXMINUES and RCSYNCMIX **between** the
channel and mix families (62-75, 466-591), where the Duo has them at 366-379
and 523-648.

### 3.1 What `discover_layout` found

| | Pro II 1.8.0 | Duo 1.7.4 | Duo 1.7.7 |
|---|---|---|---|
| first CHANNEL / count | **28 / 10** | 28 / 10 | 26 / 9 |
| master strip | Channel 10 (`[37]`) | | |
| first MIX | **76** | 62 | 55 |
| sources (MIX rows) | **30** (390 / 13, one run) | 19 | 12 |
| buses per source | 13 (13 MIXMINUSES) | 13 | 13 |
| headphones | 4 | 4 | 4 |
| pads (`get_status`) | 24 | | |

The first MIX of **76 (`0x4C`)** matches rodey's Pro II 1.7.3 map
(PRIOR-ART-NOTES §5.2, citing R PROTOCOL.md:236), and the channel base
`0x1C` matches PLAN.md §1.3. So the 1.7.3 strip and mix indexes still hold on 1.8.0.

## 4. Property names seen (read-only)

Property names on the Pro II match the Duo's at the places read:
- **CHANNEL** (`[28]`): `channelInputSource`, `channelOutputMute`,
  `channelCueEnable`, `channelBypassProcessing`, VoxLab
  (`channelDepth`/`Sparkle`/`Punch`), and the APHEX, EQ, HPF, noise gate,
  de-esser and compressor families.
- **INPUTSOURCE** (`[622]`): `inputPower`, `inputType`,
  `inputMicrophoneType`, `inputMicrophoneGain`, `inputPhaseFlip`,
  `inputWirelessSN` (redacted by the server).
- **OUTPUT** (`[13]`): monitor and Bluetooth auto-mute, level, fixed level,
  multitrack mode and pre-fader flags.
- **MASTERCHANNEL** (`[14]`): Compellor and output delay.
- **MIXMINUSES**: one `outputMixMinus` int each.
- **HEADPHONE**: `headphoneType`, `headphoneColour`.

Value meanings (for example `headphoneType = 2`, `inputMicrophoneType = 3`,
`outputMixMinus = 1`) are **not mapped yet**. The channel `source_hint` and
bus `bus_hint` labels are still unverified on the Pro II (Duo H7/H8
equivalents to do). One oddity to check: strip 10 (master) and strip 5 both
report `channelInputSource = 9`.

## 5. Mute (P-H3, verified)

**`channelOutputMute = true` (JUCE `0x02`) means muted on the Pro II too**,
the same as the Duo (DUO-PROTOCOL.md §6). Checked on 2026-11-30 with
`scripts/desk_watch.py` (session-open only, no writes; RØDECaster App not
installed): Yash pressed the physical channel 1 mute button, waited about
5 s, and pressed it again. Before the presses, strip 1 (`CHANNEL[28]`,
`channelInputSource = 0`) was unmuted and all 13 cells of its mix row had
`mixLink: true`.

| t (ms) | Path | Node | Property | Value |
|---|---|---|---|---|
| 0 | (0, 99) | SOLOMUTEBUTTON | `mutePressed` | true |
| 46 | (28,) | CHANNEL | `channelOutputMute` | **true** |
| 49–68 | (76,) … (88,) | MIX × 13 | `mixMute` | true |
| 159 | (0, 99) | SOLOMUTEBUTTON | `mutePressed` | false |
| 5047 | (0, 99) | SOLOMUTEBUTTON | `mutePressed` | true |
| 5193 | (0, 99) | SOLOMUTEBUTTON | `mutePressed` | false |
| 5203 | (28,) | CHANNEL | `channelOutputMute` | **false** |
| 5205–5218 | (76,) … (88,) | MIX × 13 | `mixMute` | false |

- **Cascade:** 13 cells, exactly source 0's row,
  `[first_mix + 13·source + 0..12]` = `MIX[76..88]`, within 25 ms of the
  strip change. All 13 were linked, so this fits the linked-cells-only rule
  (CLAUDE.md rule 4, #33). The cascade size comes from the layout (13
  MIXMINUSES), not a constant.
- **Unmute applied on release.** Muting changed the strip 46 ms after the
  press, before the release, as on the Duo. Unmuting changed it only after
  the release (10 ms later). On the Duo both changes came before the release.
  This doesn't affect write verification: our writes never press a button.
- **Button path:** `SOLOMUTEBUTTON` is at `(0, 99)` inside PHYSICALINTERFACE
  on the Pro II; the Duo's Mic 1 mute is at `(0, 43)`.
- A resync after both presses showed **0 differences** from the tree before
  them.
- As on the Duo, strip 0 has source 0, so this can't tell "row = strip index"
  from "row = source code" (the Duo's H7).

The 32 events, re-encoded with our codec, are in
`fixtures/pro2-fw1.8.0/mic1-mute-press.toml`. The watcher logs decoded
values, not raw bytes, so unlike the Duo file there is no `logged_tail`:
the `0x02`/`0x03` bytes are what our codec (JUCE bool tags, tested against
prior art) decoded as true/false.

**Not yet in code.** `domain/mute.py`'s `MUTE_POLARITY_VERIFIED` and
CLAUDE.md rule 4 still list only the Duo 1.7.7. Adding the Pro II 1.8.0
changes a safety rule and a write gate, so it goes in its own PR that both
Scott and Yash approve.

## 6. Still to do on the Pro II

- **H16 equivalent:** confirm the physical controls keep responding while
  the server holds the console.
- Map source and bus labels and the enum values above.
