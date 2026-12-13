# RØDECaster Duo: protocol map

What we know about the Duo's vendor USB HID control protocol, from read-only
discovery on Scott's unit (**firmware 1.7.7, 2026-11-25**) compared with
Yeradon's sanitized **1.7.4** capture. Prior art and citations are in
[`research/PRIOR-ART-NOTES.md`](research/PRIOR-ART-NOTES.md). The checklist
items (H1–H20) are its §11.2.

Unofficial and reverse-engineered. Not affiliated with RØDE Microphones.

Fixtures behind this page:
- `fixtures/duo-fw1.7.7/full-sync-structure.frame`: Scott's 1.7.7 full sync with every value zeroed (only `boardType` and `systemFirmwareVersion` kept).
- `fixtures/duo-fw1.7.7/mic1-mute-press.toml`: the H3 mute-press notifications.
- `fixtures/third_party/yeradon/duo-fw1.7.4/`: Yeradon's 1.7.4 capture (TCP bridge, MIT).

## 1. Transport

| | Value | Source |
|---|---|---|
| USB vendor ID | `0x19F7` (RØDE) | ioreg, hidapi |
| HID usage page / usage | `0xFF00` / `1` | hidapi enumerate |
| Interface | 9 | hidapi `interface_number` (macOS reports it) |
| hidapi product string | `RODECaster Duo` (no Ø) | hidapi enumerate |
| HID PID / bcdDevice on 1.7.7 | `0x0093` / `0x0177` | ioreg. **Documentation only**: the PID changes with firmware, so never match on it |
| Report 3 (host → device) | 256 bytes: ID + 255 payload | prior art; our session-open was accepted |
| Report 4 (device → host) | 256 bytes: ID + 255 payload | every one of the 584 inbound reports was 256 bytes |
| Report 1 (mode) | **never sent** (§2) | H1 |
| Report 2 (ACK) | never received | H2 |

Messages are `u32le body_len | body`, cut into 255-byte pieces, one per
report. Continuations carry no sub-header, and every message starts on a
report boundary. The last report of a message is **zero-padded**: the 1.7.7
full sync ended with 158 zero bytes (H4/H5). The reassembler's head-lookalike
check relies on this.

## 2. Handshake: session-open only

```
host -> 03 04 00 00 00 AD 10 A7 B0 00 … 00     (one 256-byte report 3)
dev  -> full sync: one message, change type 02, 584 report-4s
```

- **H17:** nothing arrives before session-open. With the handle open and
  nothing sent, no input reports came in 1 s.
- **H1:** session-open alone produced the full sync in **0.43 s**, with 0
  drops. **Report 1 (`01 4E`) is not needed**, so this code never sends it,
  and the outbound guard refuses every report-1 write. `0x4D` (firmware-update
  mode) and `0x55` (firmware flash) stay documented in
  `protocol/constants.py` as forbidden.
- **H2:** no report-2 ACK arrived at any point. Model detection uses
  `SYSTEM.boardType`, not an ACK string.
- **H16 (part b):** after a clean close (stop the reader, then close the
  handle), the console's physical controls worked normally.
- Resending session-open asks for a fresh full sync. Write verification uses
  this, because the device does not echo writes.

## 3. Full sync (1.7.7)

| | 1.7.7 (Scott, USB HID) | 1.7.4 (Yeradon, TCP bridge) |
|---|---|---|
| Reports | 584 × 256 B, 0 dropped, 0 desyncs | n/a (TCP); re-chunks to 613 |
| Body | 148,758 bytes, one change-type-`02` message | 156,191 bytes |
| Root children | 702 | 702 |
| Nodes / properties | 847 / 6,663 | 870 / 6,923 |
| Var types | bool 3,581, double 1,457, int 808, string 804, binary 10, int64 3 | |

No unknown var markers. Our codec round-trips the 1.7.7 tree byte for byte.

## 4. Identity (H6)

| Property | 1.7.7 |
|---|---|
| `SYSTEM.boardType` | `1` (Duo; Yeradon's 1.7.4 capture is also `1`) |
| `SYSTEM.systemName` | `"RØDECaster Duo"` |
| `SYSTEM.systemFirmwareVersion` | `"1.7.7"` |

`model.capabilities.detect_model` uses `boardType` first, then `systemName`.

## 5. Root layout: 1.7.7 vs 1.7.4

Both firmwares have the **same 702 root children with the same type counts**.
Children 366–701 (the RCSYNC block onwards) are identical. Children 0–365
hold the same nodes in a **different order** on 1.7.7, and several families
are split into more than one run.

| Type | 1.7.4 count | 1.7.4 runs | 1.7.7 count | 1.7.7 runs |
|---|---|---|---|---|
| PHYSICALINTERFACE | 1 | 0 | 1 | 0 |
| DUCKER | 1 | 1 | 1 | 258 |
| RECBUTTON | 1 | 2 | 1 | 1 |
| RECORDER | 1 | 3 | 1 | 2 |
| PLAYER | 1 | 4 | 1 | 3 |
| EMERGENCYMUTE | 1 | 5 | 1 | 257 |
| ENCODER | 1 | 6 | 1 | 4 |
| GUI | 1 | 7 | 1 | 5 |
| APP | 1 | 8 | 1 | 6 |
| HEADPHONE | 4 | 9-12 | 4 | 7-10 |
| OUTPUT | 1 | 13 | 1 | 11 |
| MASTERCHANNEL | 1 | 14 | 1 | 12 |
| SYSTEM | 1 | 15 | 1 | 13 |
| NETWORK | 1 | 16 | 1 | 14 |
| AUDIO | 1 | 17 | 1 | 15 |
| STREAMERXMIXPRESET | 10 | 18-27 | 10 | 16-25 |
| **CHANNEL** | 10 | 28-37 | 10 | **26-34, 259** |
| EFFECTS_PARAMETERS | 11 | 38-48 | 11 | 35-44, 263 |
| **MIXMINUSES** | 13 | 49-61 | 13 | **45-54, 312-314** |
| **MIX** | 390 | 62-308, 380-522 | 390 | **55-210**, 221-223, 234-236, 247-249, 260-262, 264-303, 315-353, 380-522 |
| STREAMERXSTREAMMIX | 30 | 309-327, 649-659 | 30 | 211-220, 224-225, 304-307, 354-356, 649-659 |
| INPUTSOURCE | 30 | 328-346, 660-670 | 30 | 226-233, 237-240, 308-311, 357-359, 660-670 |
| SHOWS | 1 | 347 | 1 | 241 |
| CURRENTSHOW | 1 | 348 | 1 | 242 |
| SHOWCONTROL | 1 | 349 | 1 | 243 |
| RECORDINGS | 1 | 350 | 1 | 244 |
| TEST | 1 | 351 | 1 | 245 |
| BUILD | 1 | 352 | 1 | 246 |
| THEME | 1 | 353 | 1 | 250 |
| SIPCALLSLOTS | 3 | 354-356 | 3 | 360-362 |
| RADIO | 1 | 357 | 1 | 251 |
| RADIORX | 1 | 358 | 1 | 252 |
| SIPCALLING | 1 | 359 | 1 | 363 |
| SIPADVANCED | 1 | 360 | 1 | 364 |
| SOUNDPADS | 1 | 361 | 1 | 253 |
| PADRECORDER | 1 | 362 | 1 | 254 |
| SIPPHONEBOOKARRAY | 1 | 363 | 1 | 365 |
| PADEFFECTS | 1 | 364 | 1 | 255 |
| FXPRESETS | 1 | 365 | 1 | 256 |
| RCSYNCMIXMINUES | 17 | 366-379, 671-673 | 17 | 366-379, 671-673 |
| RCSYNCMIX | 153 | 523-648, 674-700 | 153 | 523-648, 674-700 |
| OAUTH | 1 | 701 | 1 | 701 |

`tests/test_fixture_duo177.py` pins the 1.7.7 run list exactly as read from
the device.

### 5.1 What `discover_layout` uses

| | 1.7.4 | 1.7.7 | Rule |
|---|---|---|---|
| first CHANNEL / count | 28 / 10 | **26 / 9** | first contiguous run |
| first MIX | 62 | **55** | first contiguous MIX run, after the first CHANNEL |
| sources (MIX rows) | 19 | **12** | first MIX run length / 13 (247 / 13, 156 / 13) |
| buses per source | 13 | 13 | pinned; MIXMINUSES must total 13 over **all** runs |
| MIX cell | `[62 + 13·src + bus]` | `[55 + 13·src + bus]` | first run only |
| HEADPHONE | 4 | 4 | |
| INPUTSOURCE (first run) | 19 | 8 | |
| EFFECTS_PARAMETERS (first run) | 11 | 10 | |
| FADER | 9 | 9 | inside PHYSICALINTERFACE |
| PAD (in SOUNDPADS) | 21 | 16 | |
| SIPCALLSLOTS / SIPREGISTRATION | 3 / 2 | 3 / 2 | |

Before this fix, 1.7.7 gave `sources=0, first_mix=None`: the old check wanted
the *first* MIXMINUSES run to be 13 long, and on 1.7.7 it is 10 (plus 3 at
312–314). H3 confirmed the new base: muting source 0 cascaded to MIX[55..67].

### 5.2 The split runs: what they probably are (not verified)

Counting is fact; meaning is not. On 1.7.7, the runs of each family before the
RCSYNC block add up to **exactly** that family's 1.7.4 first-run count:
CHANNEL 9 + 1 = 10, EFFECTS_PARAMETERS 10 + 1 = 11, MIXMINUSES 10 + 3 = 13,
MIX 156 + 3 + 3 + 3 + 3 + 40 + 39 = 247 = 19 × 13, INPUTSOURCE 8 + 4 + 4 + 3
= 19, STREAMERXSTREAMMIX 10 + 2 + 4 + 3 = 19. The likeliest reading is that
1.7.7 stores the same families with some members moved (for example, a node
removed and re-added goes to a new position). The tree after 365 is
unchanged.

What that does **not** tell us:
- which source, bus, strip or input each moved node is;
- whether the later MIX nodes continue `13·src + bus` in order;
- whether the lone CHANNEL at 259 is the master strip that 1.7.4 had at 37.

So only first-run nodes are addressable (H8). On 1.7.7 the `channelOutputMute`
validator treats the last strip of the first run (26 + 8 = 34) as the master
and refuses it. If 259 is the master, that is one strip more cautious than
needed.

### 5.3 PHYSICALINTERFACE children

| Child | 1.7.4 | 1.7.7 |
|---|---|---|
| POT | 0-3 | 0-3 |
| FADER | 4-12 | 4-12 |
| METER | 13-34 | 13-34 |
| PADBUTTON | 35-82 (48) | **35-42, 49-88** (8 + 40) |
| SOLOMUTEBUTTON | 83-88 (6) | **43-48** (6) |

Mic 1's mute button is `SOLOMUTEBUTTON (0, 43)`, the first of the six. The
PADBUTTON run split at 43 means "pad slot n = `[0, 35 + n]`" (prior art)
cannot hold for n ≥ 8 on 1.7.7 (H13).

## 6. Mute (H3, verified)

**`channelOutputMute = true` (JUCE `0x02`) means muted.** This is not
inverted; CLAUDE.md rule 4 records it. Pressing the physical **Mic 1** mute
button produced, in order:

| t (ms) | Path | Node | Property | Value | Body tail |
|---|---|---|---|---|---|
| 0 | (0, 43) | SOLOMUTEBUTTON | `mutePressed` | true | `…6564 00 01 01 02` |
| 150 | (26,) | CHANNEL | `channelOutputMute` | **true** | `…7465 00 01 01 02` |
| 150–170 | (55,) … (67,) | MIX × 13 | `mixMute` | true | `…7465 00 01 01 02` |
| 210 | (0, 43) | SOLOMUTEBUTTON | `mutePressed` | false | `…6564 00 01 01 03` |

Unmuting was the same sequence with `03` (false) for `channelOutputMute` and
`mixMute`. The full bodies are in `fixtures/duo-fw1.7.7/mic1-mute-press.toml`.
For example, `CHANNEL[26].channelOutputMute = true` is

```
01 | 01 01 | 01 1A | "channelOutputMute" 00 | 01 01 02
 |     |       |                               '-- var: length 1 (01 01), bool true (02)
 |     |       '-- child index 26 (compressed int: 1 byte, 0x1A)
 |     '-- path depth 1 (compressed int)
 '-- change type 01 = propertyChanged
```

**The cascade.** A strip mute sets `mixMute` to the same value on the MIX
cells of that strip's source row, `[first_mix + B·source + 0..B-1]` where B is
the bus count read from MIXMINUSES (13 on the Duo; only `mixLink: true` cells
change, see §8.2 and #33), within
about 20 ms of the strip change. In code:

- The `channelOutputMute` allowlist entry declares this as a `VerifyPolicy`
  cascade. After a real write, the resync diff must show exactly those
  cells with the written value. Any other change, or a row cell with the
  other value, fails verification.
- The row is chosen by `channelInputSource`, because the matrix is
  source-major. H3 used strip 0, whose source is 0, so it cannot tell "row =
  strip index" from "row = source code". H7 settles that.
- A source outside the first MIX run (12+ on 1.7.7) declares no cascade, so a
  cascade there fails verification until H8 maps the later runs.
- `SOLOMUTEBUTTON.mutePressed` is **not** ignored. Our writes never press a
  button, and a physical press is released before the cascade settles. A press
  still visible in the resync means someone is holding a button, and
  verification should fail.

The `channelOutputMute` entry's `verified_on` is still empty. Polarity is
known (`MUTE_POLARITY_VERIFIED`: Duo 1.7.7), but no real write has been sent
yet. That is Phase 3, at the desk, with Scott approving (CLAUDE.md rule 8);
afterwards `(DeviceModel.DUO, "1.7.7")` is added to the entry's `verified_on`.

## 7. Secrets and identity in a full sync (H20)

A Duo full sync carries credentials **and** identity. `model/redaction.py`
replaces these in every export, log and MCP resource:

| Class | Properties (1.7.7) |
|---|---|
| Credentials | `wifiPSK`, `proxyPassword`, `icecastPassword`, `sipAccountPassword`, `sipNATTraversalPassword`, `sipWebPassword`, all of `OAUTH` |
| SSIDs | `wifiSSID`, `WIFISCANRESULT.wifiScanResultSSID`, `NETWORK.wifiScan1..10` |
| IP addressing | `ipAddress`, `wifiIpAddress`, `cellIpAddress`, gateways, DNS servers, subnet masks; any `*Address*` on NETWORK / PROXY / SIP* (`proxyAddress`, `icecastAddress`, `sipAccountProxyAddress`, `sipSlotCallAddress`), `sipNATTraversalServer` |
| Serials and radio IDs | `systemSerialNumber`, `RADIOTX.txDeviceSN`, `INPUTSOURCE.inputWirelessSN`, `RADIORX.rxRadioId` |
| Bluetooth | `btConnectedAddress`, `btPairedNumber1..5`, `btScan1..10`, `btPairCode`, `btDoConnect` / `btDoDisconnect` / `btDoPair` / `btDoUnPair` |
| Usernames and accounts | `*Username*`, `OAUTH.userName` / `userCode`, `sipRodeCode`, `sipAccountDomain` |
| UUIDs and content | `*UUID*` (`currentShowUUID`, `sipSlotCallUUID`, 1.7.4's `showUUID`), `RECORDING.recordingContent` (embeds show UUIDs) |
| SIP call details | `sipIncomingCallDetails`, `sipOutgoingCallDetails`, `sipRegistrationDetails` |

Committed fixtures don't rely on this list. They are built with
`model/sanitize.py`, which zeroes **every** value, and their tests scan the
bytes for the capture's private values.

## 8. Desk session 2026-11-27 (fw 1.7.7, read-only)

Scott at the desk; the watcher sent only session-open. Every change below was
made by hand on the console (or in the RØDECaster App), never by us.

### 8.1 Strip ↔ source (H7, closed)

`channelInputSource` is the source's `inputId`. Confirmed by colour: each
fader's on-screen colour equals its source's `inputColour`.

| Fader | Strip | Source | On screen |
|---|---|---|---|
| 1 | CHANNEL[26] | 0 | Mic 1 |
| 2 | CHANNEL[27] | 19 | Wireless (`inputType 3`), assigned to Mic 2's fader |
| 3 | CHANNEL[28] | 7 | USB 1 |
| 4 | CHANNEL[29] | 8 | USB Chat |

- The four physical faders are the first four strips, in order.
- Strips [30]–[34] have no physical fader.
- SMART Pads are **source 11** (see §8.3).
- `−1` means unassigned.

### 8.2 Mute cascade: row = source, linked cells only (H7 / H8)

Muting fader 3 (source 7) set `mixMute` on MIX[146–158], which is
`55 + 13·7 + 0..12`. That confirms the source-major formula.

Muting fader 2 (source 19) set `mixMute` on **MIX[380–392], skipping [384]**:
- **Later sources live in later MIX runs.** Run 380 (length 143 = 11 × 13)
  holds sources 19–29, matching the 11-member INPUTSOURCE run at 660
  (`inputId` 19–29). The full split-run mapping (H8) is still open.
- **The cascade touches only cells with `mixLink: true`.** [384] (bus 4) was
  the only unlinked cell in that row. Rows 0, 7 and 8 are fully linked,
  which is why H3 saw 13.
  - **Code impact:** the `channelOutputMute` verify policy expects exactly
    13 cells. It must expect the linked cells only.

Timing:
- `SOLOMUTEBUTTON.mutePressed` first.
- `channelOutputMute` about 60–100 ms later.
- The row cells within about 15 ms of that.
- Button release after about 140–160 ms.

### 8.3 Fader reassignment

Scott moved SMART Pads onto fader 3 (Settings → Faders):
- CHANNEL[28] `channelInputSource` went 7 → 11.
- CHANNEL[33], which held source 11, went to −1.
- One source per strip at a time.
- About 20 processing properties on [28] were rewritten (EQ, comp, gate,
  de-esser, FX preset, bypass) to match the pads' settings. **A reassignment
  rewrites the whole strip.**

### 8.4 Fader level (H12, partial)

The fader writes `MIX.mixLevelWithAnchor = "level|anchor"` on all 13 cells of
the source's row:
- Every observed value is an exact multiple of **1/127**: 5, 27, 44, 79, 40
  and 26 steps. The fader is a 7-bit position.
- Bus 4 carries its own offset (`0.471255|0.346457` = level +16 steps over
  the anchor).
  - Bus 4 is also the unlinked bus in §8.2, so it is probably a separate mix
    with its own trim (personal / headphone?). Unverified.
- The console's mixer screen shows no number for fader level, so there is no
  dB mapping yet.
- Report fader levels as position/127, not dB.

### 8.5 Pads (H13, partial)

PHYSICALINTERFACE children:

| Children | Type |
|---|---|
| 0–3 | POT |
| 4–12 | FADER |
| 13–34 | METER |
| **35–42** | PADBUTTON (8) |
| **43–48** | SOLOMUTEBUTTON (6) |
| **49–88** | PADBUTTON (40) |

- The "PADBUTTON split at 43" is the SOLOMUTEBUTTON block in the middle;
  48 PADBUTTONs in all.
- Fader N's mute button is SOLOMUTEBUTTON `[0, 42+N]` (fader 2 → 44,
  fader 3 → 45).
- Pad 1 (top-left, current bank):
  - the button is `PADBUTTON [0, 35]`;
  - the pad is `SOUNDPADS[253]` child 0 (`padName "Music_Bed"`,
    `padType 1`, `padReplay true`).
- A press gives `padButtonPressed` true → false (about 70 ms), then
  `padActive` true, then `padProgress` ticks.
- **`padProgress` streams at about 20 Hz while a pad plays** (786 updates in
  44 s), then `padActive` false.

### 8.6 Recorder (H14, closed for the SD-card case)

| | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `recordState` | stopped | paused | recording | — |
| `requestRecordState` | stop | pause | record | idle |

- `requestRecordState` is a request latch. It goes 3 → 0/1/2, and the device
  snaps it back to 3 within about 5 ms.
- `lastRecordingID` increments at record start.
- **On stop the device sends a structural `ChildAdded`:** a RECORDING node
  under RECORDINGS[244], then `recordingUID`, `recordingContent` (redacted),
  `recordingTotalCount` and `recordingTotalDuration`.
  - Our tree correctly went stale. The resync afterwards had 0 diffs.
  - This closes H5 for one structural trigger (stopping a recording).
- `recordTimeMs` is **not** pushed while recording.
  `STORAGEVOLUME.storageVolumeState` (`total|free|…`) is pushed at about 2 Hz
  instead, and free space falls about 2 MB/s.
- A take started by a stray screen touch, so record is one tap away on the
  console.

### 8.7 Volatility (H18)

With `GUI.broadcastMeters = false` and `GUI.metering = 0` (the default; we
never wrote them), **meters do not stream**. An idle console sends nothing.

The self-changing properties seen:

| Property | When | Rate |
|---|---|---|
| `PAD.padProgress` | a pad is playing | about 20 Hz |
| `STORAGEVOLUME.storageVolumeState` | recording | about 2 Hz |
| `GUI.screenTouched`, `ENCODER.encoderColour`, `SYSTEM.systemChannelSelected` | someone is using the console | per touch |

L5 should treat at least `padProgress` and `storageVolumeState` as volatile.

### 8.8 Headphone jack (H9, partial)

Plugging and unplugging a TRS (non-headset) headphone sends **no
notification**. TRRS headset detection is untested.

### 8.9 Coexistence with the RØDECaster App (H15) — important

1. macOS does **not** stop two clients opening the Duo's vendor HID interface.
   - With the RØDECaster App connected (showing the mixer), our probe opened
     and got a full sync in 0.41 s.
   - The app showed no hiccup.
2. **They cannot share it.** While our watcher was connected:
   - **The app's changes never reached the console.** `autoBrightness` on,
     then pad 1 → blue: the console didn't change, and our resync showed 0
     diffs.
   - **We saw none of the app's traffic:** no deltas, no extra full sync.
   - When the app re-entered the device, it hung at "SYNCHRONIZING DEVICE"
     with a warning icon.
   - Working guess, unproven: the console talks to one connection at a time,
     the last to send session-open (ours at start, and the resync at 230 s).
3. The comment in `device.py` about "seizing the exclusive handle" is wrong
   about the mechanism but right about the outcome. Connecting while the app
   is open silently breaks the app, so the MCP must detect a running
   RØDECaster App and refuse or warn, not rely on the OS.
4. RØDE Central (updated today) never saw the Duo, with or without us
   connected. The Duo is managed by the separate RØDECaster App.

### 8.10 Reader crash (new)

- **One crash.** About 33 s after the H13 marker, hidapi returned three read
  errors in a row (`OSError('read error')`). The reader thread stopped and
  `pump` raised `TransportError`.
- **The device stayed enumerated.** A new session synced cleanly, and later
  pad playback was fine.
- **Cause unknown.** It may coincide with Scott's first pad tap; nothing was
  received before the errors.
- **Code gap:** the MCP has no auto-reconnect on this path. Our watcher had
  to be restarted by hand.

## 9. Audio interface and processing units (H21, desk session 2026-12-07, fw 1.7.7)

Done for the voice check (#95, runbook `docs/runbooks/voice-check-desk-check.md`).
Read-only over HID; audio over Core Audio; no audio saved. Scott changed
settings on the console screen and restored them afterwards.

### 9.1 USB audio devices and the multitrack layout

- macOS (27.2) sees two devices at 48 kHz: **RODECaster Duo Main Multitrack**
  (20 in / 2 out) and **RODECaster Duo Chat** (2 in / 2 out).
- Multitrack USB is set on the console: Settings → Outputs → Multitrack →
  **USB 1 Output** tab: Off / Pre-fader / Post-fader. (The **Recording** tab
  next to it is the same choice for SD-card multitrack.) It was already
  **Post-fader** on Scott's Duo.
- With multitrack on, the 20 inputs are the stereo mix plus one stereo pair
  per strip, in strip order. Mapped by voice (Mic 1) and a SMART pad:

| USB in | Carries | Evidence |
|---|---|---|
| 1–2 | Stereo mix | voice and pad |
| 3–4 | Channel 1 (Mic 1), mono copied to L and R | voice; pad only as room bleed |
| 5–6 | Channel 2 | silent (nothing playing) |
| 7–8 | Channel 3 (SMART pads), true stereo | pad only |
| 9–12 | Channels 4–5, two each | silent |
| 13–14 | Channel 6, mono copied to L and R | voice, on Windows (#131, SirColeslaw: Mic 1 on strip 6) |
| 15–20 | Channels 7–9, two each | silent |

- Idle strips are digital zero (−180 dBFS in the probe), not noise.
- **Raw tracks exist:** in **Pre-fader** mode a **Bypass processing** switch
  appears. With it on, the per-strip tracks carry the unprocessed signal; the
  mix stays processed. Evidence (same take, `audiocheck.analyze`): pause noise
  floor −86.4 dBFS on the mix (gate working) vs −72.2 dBFS on the raw Mic 1
  track; low/mid balance +1.2 dB processed vs −3.1 dB raw (Scott's processing
  adds about 4 dB of low end).
- First real-voice measurements (Scott, Mic 1, USB mix): −32.6 LUFS
  integrated, true peak −11.2 dBTP, hum score 10.8 dB at 60 Hz, echo score
  0.09, decay 80–90 ms.

### 9.2 Playback paths

- **Main** output (2 ch): reaches neither the headphones nor the recording
  (mix and strip tracks stayed at their floor while a tone played). Probably
  needs a USB 1 strip assigned, or the Multitrack → **USB 1 Input** tab.
- **Chat** output: heard on the speakers (monitor mix) but **not** in the
  headphones, with Mic 1 audible in the headphones. Chat feeds Channel 4, so
  it is also part of the recorded mix (that's how calls work).
- So there is **no private headphone-only preview path** in the default
  routing. The voice check's "play previews through the console" decision
  needs revisiting in the phase 2 plan.
- Probe note: opening an input and an output stream on the Main device at
  once fails in PortAudio (`AUHAL -10863`); use one full-duplex `playrec`.

### 9.3 Processing units: stored 0–1 value ↔ screen value

Most ranges are JUCE `NormalisableRange` with **skew 0.5**:
`stored = sqrt((value − min) / (max − min))`, i.e.
`value = min + (max − min) × stored²`. Mic 1, advanced processing:

| Property | Screen | Stored | Mapping | Status |
|---|---|---|---|---|
| `hpfFrequency` | 70.0 Hz; 100.1 Hz | 0.527046; 0.667046 | skew 0.5, **20–200 Hz** | **verified** by prediction (100 Hz predicted 0.6667, read 0.66705) |
| `compressorRatio` | 1.5:1 (min); 2.0:1; 3.0:1; 4.5:1 (max) | 0; 0.408248 (= √(1/6)); 0.700000; 1 | skew 0.5, **1.5–4.5** (no 1:1 position) | **verified** (#134: SirColeslaw's range predicts our 2.0:1 point exactly; 1–7 fitted only that one point) |
| `deesserRatio` | 3.0:1 | 0.471405 (= √(2/9)) | skew 0.5, **1–10** | exact fit, one point |
| `eqHighBell` | 10,000 Hz | 0.894427 (= √0.8) | skew 0.5, maybe 2–12 kHz | guess |
| `compressorThreshold` | −60.0 (min); −25.2; −16.2; −12.0; 0.0 dB (max) | 0; 0.58; 0.730000; 0.800000; 1 | linear **−60…0 dB** | **verified** (#134) |
| `compressorGain` | 0.0 (min); 2.1; 4.0; 9.0 dB (max) | 0; 0.233333 (= 7/30); 0.450000; 1 | linear **0–9 dB** | **verified** (#134); 0.45 is 4.05 dB and the screen shows 4.0, so a tie rounds down |
| `noiseGateThreshold` | −37.8 dB | 0.366667 | linear −60…0 gives −38.0 | **no fit yet** |
| `deesserThreshold` | −28.2 dB | 0.525 | linear −60…0 gives −28.5 | **no fit yet** |
| `eqLowGain` / `eqMidGain` / `eqHighGain` | +2.2 / −1.2 / +2.2 dB | 0.59375 / 0.453125 / 0.59375 | 0.5 = 0 dB, not linear | **needs more points** |
| `noiseGateHold` | 50 ms | 0 | minimum 50 ms | one point |
| `noiseGateRange` | −16.0 dB | 0.301662 | ? | one point |
| `noiseGateHysteresis` | 0.20 | 0.2 | identity | one point |
| `aphexAEMix` (harmonics) | 72% | 0.72 | identity | one point |
| `aphexBBDrive` | 67% | 0.675 | identity (screen rounds) | one point |

The #134 points were read by SirColeslaw on a Duo (fw 1.7.7, Mic 1), each set on
the touchscreen and read with `get_property`. Two side notes from that session:

- **Screen rounding.** The screen shows 0.1 steps, and an exact half rounds down
  (gain 0.45 × 9 = 4.05 shows as 4.0). `UnitMap.shown` does the same.
- **Float jitter.** Setting the same screen value again can store a slightly
  different double (gain 0.4500000775 vs 0.4500001967; threshold 0.7300000191 vs
  0.7300002575), so a snapshot diff can report a change the screen doesn't show.
| `aphexBBTune` / `aphexAETune` | 90 Hz / 3500 Hz | 0.345 / 0.811844 | ? | one point |
| `hpfSlope` | 12 dB/oct | 0.333333 | step index? | one point |
| `channelPan` | C | 0.5 | centre = 0.5 | one point |
| comp/de-esser attack | 0.70 ms | 0.422549 | skewed, range ? | one point |
| comp release / de-esser release | 21.0 ms / 210 ms | 0.389030 / 0.389030 | same stored value, ranges ×10 apart | one point |
| gate attack / release | 30 ms / 200 ms | 0.619280 / 0.375804 | ? | one point |

- Input gain (screen "Level 45 dB") and P48 are not CHANNEL properties; they
  live elsewhere in the tree (not on the allowlist).

### 9.4 Windows: one entry per host API (#131)

Reported by SirColeslaw (Duo fw 1.7.7, main USB-C port, Windows 11 Pro).

- With **USB 1 Output = Off** (`OUTPUT.outputMultiMode = 0`) Windows names the
  device **RODECaster Duo Main Stereo** (2 inputs). Switching to Post-fader
  (`0 -> 2`) re-enumerates the console (HID PID 0x0050 -> 0x0093) and Windows
  shows **Mikrofon (RODECaster Duo Main Multitrack)** (the prefix is localized).
- PortAudio (`sounddevice`) lists that device once per host API:

| Host API | Inputs | Rate | Levels with Mic 1 on strip 6 |
|---|---|---|---|
| MME | 20 | 44100 | name cut to 31 characters |
| DirectSound | 20 | 44100 | only inputs 1–2 carry audio; the rest is resampler noise (−90 dBFS) |
| WASAPI | 2 | 48000 | (stereo only) |
| WDM-KS | 20 | 48000 | §9.1 layout: inputs 1–2 mix, 13–14 strip 6, others −180 dBFS |

- So the voice check uses the entry with the most inputs at 48 kHz (WDM-KS).
- PortAudio reads the device list once per process; a device that appears
  later is seen only after a rescan.
- WDM-KS needs the device to itself (#132, same setup). Any other capture
  session on the endpoint, even an inactive one, makes opening the stream fail
  with `Invalid device [PaErrorCode -9996]`. Seen with NVIDIA Broadcast, which
  follows the Windows default input once the multitrack device becomes the
  default; with Broadcast and Discord closed the stream opens.

## 10. Still unknown

- **H8:** the full meaning of the split MIX / INPUTSOURCE / CHANNEL /
  EFFECTS_PARAMETERS / MIXMINUSES runs. Known so far: MIX run 380 = sources
  19–29.
- **H9:** TRRS headset as a source.
- **H12:** dB for fader positions; monitor floats. (HPF and most comp
  units: see §9.3, H21.)
- **H21 follow-ups:** EQ gain curve, gate and de-esser threshold ranges; a
  private preview playback path (§9.2); the Multitrack → USB 1 Input tab.
  The voice check previews (#95) assume a 12 dB/oct high-pass and shelf EQ
  at 200 Hz / 5 kHz; the Duo's actual EQ band shapes and HPF slope behavior
  are unverified.
- **H13:** bank mapping, `padType` for empty pads, what PADBUTTON 49–88 are,
  the `[0,3,1,4,2,5]` order.
- **H14:** `recordState` with no SD card.
- **H15:** whether the last session-open wins, and whether the app recovers
  without a relaunch.
- **H4**, **H10** (write echo, Phase 3), **H11**, **H16a** (freeze when
  reading stops), **H19** (secondary USB port).
- What the `inputMicrophoneType` codes mean (wireless went 11 → 0 by a stray
  touch).
- What triggered the read-error crash (§8.10).
