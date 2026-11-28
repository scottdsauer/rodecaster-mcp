# Prior-art notes: RØDECaster USB HID protocol (Phase 1 research)

Source-reading only. No device was opened. Cloned code was read but never run, built or installed.
The only code executed was an inline read-only parser that I wrote, run with `python3 -I` against the
Duo fixture file (data only), to list the tree's schema.

## 0. Repos, commits and citation keys

| Key | Repo (clone `--depth 1`, 2026-11-25) | HEAD | Lang | Notes |
|---|---|---|---|---|
| **R** | seanheiney/rodey | `bc3e70a` (2026-08-02) | Python | Pro II FW 1.7.3, macOS. Has a raw byte model (no ValueTree) and **bool tags swapped** (see §3.4) |
| **G** | gcdkgrnvle/companion-module-rode-rodecaster2 | `ed9c451` (2026-11-22) | JS / node-hid | A JS port of **Y**. Ships **Y**'s Duo fixture. Linux first |
| **Y** | Yeradon/rodecaster-protocol (**exists**) | `9373cce` (2026-09-11) | Rust, std only | The most rigorous JUCE codec. **Ships a real Duo FW 1.7.4 full-sync fixture** |
| **X** | x1h0/rcp2-cli | `862f088` (2026-11-24) | Rust | CLI/TUI. FW 1.7.3–1.7.7. **The code supports Duo PIDs**, although the README says Pro II |
| — | jnbr/rcp2-cli | **does not exist** (`git ls-remote`: "Repository not found") | — | **C** credits `jnbr/rcp2-cli` (C README.md:227), but C's own patches/README.md:3 says "rcp2-cli (MIT, © x1h0)". Most likely jnbr was the earlier name or a deleted fork. Treat **X** as the canonical rcp2-cli |
| **C** | ernestoacostame/CasterManager | `ebab779` (2026-11-17) | PyQt6 + bundled `bin/rcp2-cli` ELF (patched X; not run) | Linux. Duo, Pro II, Streamer X, PodMic USB |
| **O** | RitzOli/companion-module-rode-rodecaster-pro2 | `a797ba3` (2026-11-22) | JS / node-hid | A Pro II module with French comments. Uses a different, sloppier framing and is the source of the `systemChannelSelected=0xFF` warning |

Other prior art cited inside G but not cloned: "AccessCaster RODECASTER_PROTOCOL.txt" and "rodecasterpro2-linux `rcp2-proto`" (G src/protocol/usb.js:4-6, session.js:5-6).

Lineage: **Y** is the reference JUCE implementation. **G** is a line-by-line JS port of it (G src/protocol/layout.js:11, capabilities.js:4, README.md:46-47). **C** shells out to **X**'s binary. **R** and **O** were reverse-engineered independently, at the byte level, without recognising JUCE.

> **Headline:** the protocol is plain JUCE `ValueTreeSynchroniser` over a length-prefixed, report-chunked HID stream. Once it is decoded as JUCE, several "quirks" in PLAN.md turn out to be artefacts of R's byte-level decoder (see §3.4 and §12).

---

## 1. Device discovery and open

| Repo | Match rule | Evidence |
|---|---|---|
| R | `hid.enumerate(0x19F7, 0x37)`, then `usage_page == 0xFF00`. **Hard-coded Pro II PID 0x37** | R src/rodey/protocol.py:13-15, device.py:45-53 |
| G | VID `0x19F7` **and** (`interface == 9` **or** `usagePage == 0xFF00`). PID never hard-coded; first match, or match by serial | G src/hid-transport.js:13-15, 34-47, 90-100; docs/DESIGN.md:14-15 |
| X | VID `0x19F7` + PID in an allowlist + `interface_number == 9`. Model comes from the PID. Duo main PIDs `0x0050, 0x0079, 0x0093, 0x0095`; Duo "secondary port" `0x004E`. Pro II main `0x0030, 0x0037, 0x0072, 0x0078, 0x0094, 0x0092`, secondary `0x0026`. On the secondary port it errors with "connect via the main USB-C port" | X crates/rcp2-protocol/src/transport/hid.rs:9-17, 89-113; device/model.rs:65-73 |
| C | sysfs walk with the same PID tables as X, plus Streamer X `0x0038/0x0055` and PodMic `0x004A`. Falls back to product string containing "duo". Interface 9 (6 on Streamer X) | C src/backend/device_monitor.py:9-35, 138-183, 288-302 |
| O | Prefers `interface == 9 && usagePage == 0xFF00`, then interface 9, then usage page. **Warns that a second 0xFF00 interface exists** (Pro II: PID 0x0026 on interface 3, product "RØDECaster Pro II"), and that picking by usage page alone opens a mute interface depending on enumeration order | O src/index.js:140-148; README.md:105-124 |
| Y | Transport-agnostic, no discovery | Y README.md:5 |

- **Scott's PID 0x0093 appears in X's and C's Duo main-port list** (X hid.rs:14, C device_monitor.py:12). This independently confirms that PLAN §1.5 has the right interface.
- **Firmware from the USB descriptor:** `bcdDevice 0x0173` decodes to "1.7.3" (O src/protocol.js:15-23). So Scott's `0x0177` is FW 1.7.7. O claims "the console broadcasts no version property". That **contradicts** Y/G/X, which read `SYSTEM.systemFirmwareVersion` from the tree (G capabilities.js:102; X crates/rcp2-core/src/lib.rs:379). The Duo fixture carries it (§10).
- **Model detection:** Y/G use `SYSTEM.boardType` (0 = Pro II, **1 = Duo**), falling back to `SYSTEM.systemName` containing "duo", then defaulting to Pro II (Y src/names/core.rs:19-52; G src/protocol/names.js:30-62). X and C use the PID table. R and O are Pro II-only.

**macOS / exclusivity (repos disagree):**
- R: "hidapi **seizes** the device, so you cannot open two hidapi handles at once". RØDE's app "opens non-exclusively" and can coexist (R docs/PROTOCOL.md:46-48, device.py:30-31, tools/README.md:12-18).
- G: "RØDE Central and the RØDECaster app may stay open; the desk is shared, not seized" (G companion/HELP.md:12). That is Linux hidraw; G says macOS is untested (G README.md:7-8).
- X and O open **two handles to the same path** (RX + TX): X transport/hid.rs:51-58, O src/index.js:174-175. That works on Linux and Windows, and would fail under a macOS seize.
- No repo calls `hid_darwin_set_open_exclusive()` or handles macOS specially (grep: no hits). *My own hidapi knowledge, to verify:* hidapi ≥ 0.12 on macOS opens with `kIOHIDOptionsTypeSeizeDevice` unless `hid_darwin_set_open_exclusive(0)` is called first. Whether the PyPI `hid`/`hidapi` binding exposes it is an open question (§11).
- Coexisting with the RØDE app: nobody detects it. R's interposer shows the app holds a non-exclusive handle. If our seizing open succeeds while the app runs, the app loses its stream (unverified). If the app ever seizes, our open fails.

---

## 2. Handshake

### 2.1 Report 1 (mode byte)
- R: `01 4E`, padded to **24 bytes** ("the app uses a 24-byte buffer, not the full 63"). Refuses anything other than `0x4E`, naming `0x4D`/`0x55` (R protocol.py:23-31, 138-143; tests/test_protocol.py:9-25).
- G: `01 4E`, padded to **64 bytes** (G src/protocol/session.js:44, 60-69; usb.js:42). A diagnostic script also writes 64 bytes (G tools/probe-hid.mjs:38).
- **X sends no report 1 at all.** `DeviceConnection::open` sends only the session-open bytes (X device/connection.rs:62-64; packet/handshake.rs:1). It is reportedly tested on FW 1.7.3–1.7.7, including Duo PIDs.
- O sends no handshake. It writes a `selectedBank` property as a "wake" instead (O src/protocol.js:109-110; index.js:184-186; test-hardware.mjs:43-49).
- **Disagreement / opportunity:** R says "Nothing works before this" for the *pair* (R PROTOCOL.md:59-62). X suggests the `'N'` is not required. If the Duo produces a full sync from the report-3 session-open alone, **we could never write report 1 at all**, which removes the brick hazard by construction. This goes on the hardware checklist (§11).
- Pause: R and G both sleep **200 ms** between report 1 and report 3 ("as RODE's app does") (R device.py:89-93; G session.js:56-57, device.js:226-241).

### 2.2 Report 2 ACK
- G: report 2 is the ACK to report 1, and "a normal response begins `02 41` ('A')" (G usb.js:19-20, 44-45, 161-167). The Reassembler counts report-2s and stores `lastAck` (G usb.js:185-206). **Nothing parses the product-name string, and nothing checks for "Duo".** `lastAck` is never read anywhere else (grep).
- R: "an ACK marker `0x41` on report 2 is described elsewhere but was **not observed** here" (R PROTOCOL.md:354-355).
- X does not distinguish report IDs on read. It strips byte 0 whatever it is (X transport/hid.rs:150-162). A report-2 would be fed into the report-4 reassembler.
- **Conclusion:** the "'A' + product name" claim in PLAN §1.3 / G DESIGN.md:10 is unverified everywhere. For model identity use `SYSTEM.boardType` / `systemName` from the tree plus USB product string and PID, not the ACK.

### 2.3 Session open (report 3)
All agree on the exact bytes: `03 | 04 00 00 00 | AD 10 A7 B0`, zero-padded to 256 (R protocol.py:33, 150-152; G session.js:51, 76-79; Y src/usb.rs:69-72, 208-219; X handshake.rs:1). Its effects are:
1. subscribing this handle to notifications;
2. triggering a full sync. **Resending it requests a fresh full sync** (X connection.rs:122-130, 330-333; G device.js:243-259 `resync()`; R device.py:147-151).

### 2.4 Keepalive / heartbeat
**None in any repo.** R lists it as an open question (R PROTOCOL.md:356). G has an 8 s "no full sync → reopen" watchdog (G device.js:36, 178-188) and a 3 s reconnect (G device.js:35). O has a HID-alive watchdog that re-enumerates (O index.js:195, 220-230).

---

## 3. Framing

### 3.1 HID transport layer (fragmentation and reassembly)
- A message on the wire is `u32_le body_len | body`. The **length counts the body only**, not its own 4 bytes (G usb.js:12-13, 58-63; Y usb.rs:92-110; X framing/mod.rs:86-114; R protocol.py:146-147).
- **Host → device:** the framed message is cut into **255-byte** pieces. Each piece is prefixed with report ID `0x03` and the last is zero-padded to 256. **Continuation reports carry no sub-header** (G usb.js:14-18, 73-84; Y usb.rs:97-110; X framing/mod.rs:107-113 with `FRAME_PAYLOAD_SIZE = 255`, transport/hid.rs:19, 133-148).
- **Device → host:** the same shape on report `0x04`. A message of body length L occupies `ceil((4+L)/255)` reports. **Every message starts on a report boundary**, and the tail of the last report is padding (G usb.js:17-18; Y usb.rs:147-167; X framing/mod.rs:20-54 discards the rest of the final frame).
- Reassembly (G usb.js:181-240; Y usb.rs:112-167):
  - route by report ID: 2 → ACK, 4 (or 3) → buffer, anything else → ignore;
  - read the length from bytes 1..4 of the first report;
  - wait for `n` reports;
  - a length of 0 or > 1 MiB means **desync**: drop one report and rescan.
- **Bug to avoid (R):** R concatenates `data[1:].rstrip(b"\x00")` per report (R device.py:105, 131). That deletes legitimate trailing zero bytes in the middle of a message and destroys the framing. It is why R scans the dump with regexes instead of parsing it.
- **Stale doc (Y):** Y's usb.rs module doc and lib.rs:18 say "64-byte reports", but the constants are 256/255 (Y usb.rs:3-6 vs 57-62). Trust the constants.
- **Disagreement (O):** O writes a **fixed `22 00 00 00` length (34) whatever the body**, pads the body to 229 bytes, and writes ints as 1 byte (`01 05 01 vv` plus zero padding) (O src/protocol.js:29-33, 73-80). It apparently works on Pro II 1.7.3 thanks to the zero padding. Do not copy it.
- Sizes: one full sync is ~112 KB in 440 reports on Pro II 1.7.3 (G DESIGN.md:12), "~139 KB across 63 groups" (R PROTOCOL.md:147-148; likely skewed by R's rstrip), and **156,191 bytes on Duo 1.7.4, i.e. 613 reports over HID** (Y fixture; computed).

### 3.2 Payload = one JUCE ValueTreeSynchroniser change frame
The first body byte is the change type (Y src/change_frame.rs:9-14; G src/protocol/change-frame.js:29-31):

| type | name | body after type byte |
|---|---|---|
| `01` | propertyChanged | `path`, `name\0`, `var` |
| `02` | fullSync | `ValueTree` (root) |
| `03` | childAdded | `path`, `ci index`, `ValueTree` subtree |
| `04` | childRemoved | `path`, `ci oldIndex` |
| `05` | childMoved | `path`, `ci old`, `ci new` |
| `06` | propertyRemoved | `path`, `name\0` |

- `path` = `ci depth` then `depth × ci childIndex` (child indexes from the root down) (Y change_frame.rs:130-156). Y requires exactly one frame per message (Y change_frame.rs:119).
- **compressed int (`ci`)** = JUCE `writeCompressedInt`: one size byte (low 7 bits = byte count ≤ 4, bit 7 = negative), then little-endian magnitude bytes. The value 0 is the single byte `00` (Y src/juce_var.rs:156-193).
- X implements only sizes 0/1/2 (X packet/property_update.rs:50-65; types/value.rs:35-40). That is enough in practice.

### 3.3 Address format (this explains R's "objID")
R's "address `01 01 01 01 <objID>`" (R PROTOCOL.md:78-84, protocol.py:34) is really:
```
01        changeType = propertyChanged
01 01     ci(depth = 1)
01 1C     ci(path[0] = 28)        <- R's "objID" is the root child index
```
Consequences:
- Root child index **0** encodes as `00`. Index **≥ 256** encodes as `02 lo hi`. R's 1-byte objID cannot reach either, and R's decoder only accepts the `01 01 01 01` prefix (R protocol.py:205-220, 249-266).
- On the Duo, every MIX cell at index ≥ 256, every INPUTSOURCE (328+), SOUNDPADS (361) and so on need `02 lo hi`.
- Two-level paths (FADER, PADBUTTON, PAD, SHOW…): e.g. faderLevel on fader 3 is `01 | 01 02 | 00 | 01 07 | "faderLevel"\0 | 01 05 01 4B 00 00 00` (Y change_frame.rs:197-221). That is R's "pads use 8 bytes" (R PROTOCOL.md:81-82) and O's `PAD_HDR … 01 01 02 00 01 <obj>` (O src/protocol.js:30).
- Worked example from R's captured RØDE-app frame (R tests/test_protocol.py:33-40): `03 | 14 00 00 00 | 01 01 01 01 1C | 6E 6F 69 73 65 47 61 74 65 4F 6E 00 ("noiseGateOn\0") | 01 01 03`. Length `0x14` = 20 = 5 + 12 + 3.

### 3.4 Property name and var encoding (CRITICAL disagreement)
- The name is UTF-8, NUL-terminated (JUCE `writeString`) (Y juce_var.rs:195-202).
- A var is `ci(1 + payloadLen) | marker | payload`. This is what R calls `01 <len>`: R's leading `01` is really the size byte of the compressed-int length (Y juce_var.rs:73-135, 204-271; README.md:65-79).

| marker | Y / G / X / O / JUCE | **R** |
|---|---|---|
| `01` | int32 LE (4 B, signed) | uint32 |
| `02` | **bool TRUE** | **bool FALSE** ← swapped |
| `03` | **bool FALSE** | **bool TRUE** ← swapped |
| `04` | double LE | float64 |
| `05` | string, UTF-8 + NUL (counted in len) | string |
| `06` | int64 LE (Y, G) / **"Double" f64 (X)** ← X disagrees | — |
| `07` | array: ci count, then N vars | — |
| `08` | binary (raw bytes; RØDE nests serialized vars in it) / X parses it as nested values ("Combined") | — |
| `09` | undefined/void; a frame of length 0 is also void | — |

Citations: Y juce_var.rs:11-27; G src/protocol/juce-var.js:30-43; X types/value.rs:46-73 (`02` true, `03` false; `06` as f64), 74-89; O src/protocol.js:79 ("02 = actif, 03 = inactif") and 163-164; R protocol.py:120 (`T_UINT32, T_FALSE, T_TRUE = 0x01, 0x02, 0x03`), tests/test_protocol.py:62-64.

**R has the bool markers backwards.** This single bug fully explains R's "INVERTED mute polarity" (R PROTOCOL.md:96-111, protocol.py:46-68):
- R decodes `02` (true, muted) as False and concludes "False = muted".
- R's "write True to mute *unmutes*" is because R emits `03`, which is JUCE false.
- "The resting state reads mostly True" is JUCE false: unmuted.

Every JUCE-correct project writes `channelOutputMute = true` (`01 01 02`) to **mute**:
- Y src/commands.rs:345-352;
- G test/protocol/commands.test.js:267 (`01 01 01 01 03 "channelOutputMute" 01 01 02`) and fixture-duo.test.js:118-131;
- X crates/rcp2-core/src/ops/fader.rs:18-29, lib.rs:317;
- O src/protocol.js:101-102 ("on=true -> muté").

**R's own captured app frame `noiseGateOn … 01 01 03` therefore *disabled* the gate.** That fits R's puzzlement that "the gate enables correctly but does not audibly attenuate" (R PROTOCOL.md:127-130, 178-181). Every boolean R reports is inverted.

→ **PLAN §1.3/§1.4 and CLAUDE.md rule 4 ("channelOutputMute = false means MUTED") are very likely wrong.** Only Scott may edit CLAUDE.md. Hardware item H3 settles it in one step: press Mic 1's mute and check that the tag byte in the notification is `0x02`.

### 3.5 Padding
- Report 1: zero-padded (24 B in R, 64 B in G).
- Report 3/4: the last chunk is zero-padded to 256.
- There is no padding inside messages. The length field gives the exact body.

### 3.6 ValueTree format and full sync vs delta
- **ValueTree** (`ValueTree::writeToStream`): `type\0 | ci numProps | numProps × (name\0 var) | ci numChildren | children…` (Y src/valuetree.rs:30-48, 79-105).
- **Full sync** = `02` plus the root tree. The whole payload must be consumed (Y valuetree.rs:112-129).
- First bytes of the Duo fixture after the TCP header: `02 | "Rodecaster"\0 | 00 (0 props) | 02 BE 02 (702 children) | "PHYSICALINTERFACE"\0 | 01 02 (2 props) | "onOffSw"\0 01 05 01 00 00 00 00 …`. R misread this as "`00 GROUPNAME 00 01 02`", "groups", and "after a group name comes `01 <len>` — a length, not an identifier" (R PROTOCOL.md:183-192). It is really ci counts.
- **Delta** = `01` propertyChanged with a path. Structural frames (`03/04/05`) invalidate every index. Y/G reset the layout and **resend session-open for a fresh full sync** (Y src/session.rs:128-133; G session.js:182-187, device.js:243-259).
- R's "the dump carries no object IDs" (R PROTOCOL.md:205-209) is false: the IDs *are* child positions.
- **Write side:** a host write is the same propertyChanged frame on report 3. Gotcha: on the device, `setProperty` on a node that lacks the property **creates it**. That is the "permanent pollution" R saw (R PROTOCOL.md:30-40). G refuses any write whose name is not already on the node (G src/device.js:461-487).

---

## 4. State dump and notifications

- **Request:** session-open (§2.3). Resend it to re-dump.
- **Receive:** one fullSync message of ~150 KB over ~440–613 report-4s, then a stream of propertyChanged messages.
- **Drain timing:**
  - R: "the device begins transmitting the instant it is subscribed… any pause, even 300 ms, silently loses the head of the tree" (R PROTOCOL.md:150-174, device.py:55-69, 89-93, 108-140). R's loop reads non-blocking with no sleep while data flows, and ends on 400 ms idle with a 25 s cap (R device.py:13, 108-140).
  - G: "Open the HID interface and **start reading before writing anything**" (G session.js:8-9). node-hid is event-driven, so the listener is attached before the handshake (G device.js:198-218).
  - X: a dedicated RX thread with 100 ms `read_timeout` loops forever (X connection.rs:72-79, 217-287; transport/hid.rs:150-162).
  - *My hidapi knowledge, to verify:* the macOS backend caps its per-device input-report queue at 30 and **drops the oldest** report on overflow. That matches R's "loses the *head*" symptom exactly. 30 reports is only ~7.6 KB. A Python reader must be in a blocking `read()` loop on its own thread before session-open is sent.
- **Echo:** "the device does **not** echo writes back to the handle that made them" (R PROTOCOL.md:141-145, device.py:164-169). G agrees: "The desk never echoes our own writes" and updates its tree optimistically (G device.js:461-463, 486; docs/DESIGN.md:58-59). X updates locally too (X ops/pad.rs:77-85). Exceptions:
  - request/trigger properties get a device-side reset. "Commands assert Press, and the device resets the property with a Release acknowledgment" (Y src/trigger.rs:11-13);
  - side-effect pushes still arrive (G device.js:462-463).
  - **This contradicts PLAN §3 "writes … verified by the echoed notification".** Verification must be: resend session-open, re-dump, diff (R device.py:218-228), or watch for side-effect properties (e.g. `recordState` after `requestRecordState`).
- **Applying deltas:** Y/G look up the node by path, set the property, and emit a typed event (G session.js:188-196, valuetree.js `applyChange`). X ignores updates before the first full sync (X connection.rs:249-256).
- Noise: `mixLevelWithAnchor` streams continuously as `"<L>|<R>"` strings, so filter it (R PROTOCOL.md:309-311). Live meters stream only under the vendor app (R docs/RESUME.md:122; CHANGELOG.md:27). `GUI.broadcastMeters` and `GUI.metering` exist in the Duo tree (fixture).

---

## 5. Runtime layout discovery (G, ported from Y)

Algorithm (G src/protocol/layout.js:259-312; Y src/layout.rs:140-300):
- `PHYSICALINTERFACE` = first root child of that type (required). FADERs are the first contiguous run of `FADER` inside it (two-level path `[phys, first + n]`).
- `CHANNEL` = first contiguous run at root (required), addressed `[firstChannel + n]`.
- `MIX` = first contiguous run at root. `sourceCount = runLength / 13` (it must divide). Cell = `[firstMix + 13·source + mix]`.
  - **The 13 is a pinned constant, not derived** ("one dimension cannot be recovered from the fullSync alone") (G layout.js:22-28, 281-295; Y layout.rs:266-283).
- Singletons (`OUTPUT`, `RECORDER`, `GUI`, `SYSTEM`, `MASTERCHANNEL`, `DUCKER`, …) and runs (`INPUTSOURCE`, `HEADPHONE`, `EFFECTS_PARAMETERS`, `MIXMINUSES`, …) use the first occurrence or first run. Containers: `SOUNDPADS/PAD`, `SHOWS/SHOW`, `FXPRESETS/FXPRESET`, `SIPCALLING/SIPREGISTRATION`, `RECORDINGS/RECORDING` (G layout.js:173-220).
- On any inconsistency, level control is disabled for the session (G DESIGN.md:35-37). A structural change triggers a re-sync.
- X/C find nodes by name: `root_child_index("RECORDER")`, `channel_indices()` (X ops/fader.rs:5-14, ops/recorder.rs:9-16). C mixes discovery with **hard-coded indices**: `28 + i` CHANNEL, GUI node `"7"`, Streamer X nodes 182–192, `[0, 4 + idx]` faders (C state_manager.py:870-871, 3374-3403, 3494-3499).

**A strip's source:** `CHANNEL.channelInputSource` (int; **-1 = unassigned**). Y writes -1 as `01 05 01 FF FF FF FF` (Y commands.rs:46-47, 369-379; juce_var.rs:367-369). R says `0xFF` = empty (R PROTOCOL.md:203); C tests for `4294967295` (C state_manager.py:966). R read it as unsigned. The real value is int32 -1.

**Source enum (disagreement for the Duo):**

| code | Y / G (model-independent) | C on **Duo** | R / O (Pro II) |
|---|---|---|---|
| 0, 1 | combo1, combo2 | Mic 1, Mic 2 | Mic 1, Mic 2 |
| 2, 3 | combo3, combo4 | **Wireless 1, Wireless 2** | Mic 3, Mic 4 |
| 4 | combo12 (stereo pair) | **Headset (TRRS)** | O: "Line 1" |
| 5, 6 | combo23, combo34 | — | O: 6 = "Line 2" |
| 7–11 | usb1, chat, usb2, bluetooth, soundpad | same | same (R "exact order to confirm") |
| 12–15 | game, music, virtualA, virtualB | — | — |
| 16–18 | callme1–3 (Y: "addressed outside the regular matrix on some firmware") | — | O: 0x10 "Call Me" |

Citations: G src/protocol/names.js:169-244; Y src/names/core.rs (Source); C state_manager.py:952-961, qml/AudioSetupView.qml:637-638; R PROTOCOL.md:196-203; O src/protocol.js:60-64. **The Duo meaning of codes 2–6 is unresolved.** C's mapping is the only Duo-specific claim, and it is unsourced.

**Mix outputs (the second index of the matrix):** 0–3 headphone1–4, 4 speaker, 5 recording, 6 bluetooth, 7 usb1, 8 chat, 9 usb2, 10–12 callme1–3 (G names.js:115-165). `MIXMINUSES[o].outputMixMinus` sets each output's mode: **0 Main Mix, 1 Mix-Minus, 2 Custom** (C state_manager.py:3241-3248, 3316-3322).

### 5.1 What the Duo fixture shows (FW 1.7.4, my decode)
Root child runs (702 children):
```
0 PHYSICALINTERFACE  (POT x4 @0-3, FADER x9 @4-12, METER x22 @13-34, PADBUTTON x48 @35-82, SOLOMUTEBUTTON x6 @83-88)
1 DUCKER  2 RECBUTTON  3 RECORDER  4 PLAYER  5 EMERGENCYMUTE  6 ENCODER  7 GUI  8 APP
9-12 HEADPHONE x4   13 OUTPUT  14 MASTERCHANNEL  15 SYSTEM(+STORAGEVOLUME x3)  16 NETWORK  17 AUDIO
18-27 STREAMERXMIXPRESET x10   28-37 CHANNEL x10   38-48 EFFECTS_PARAMETERS x11   49-61 MIXMINUSES x13
62-308 MIX x247 (=19x13)   309-327 STREAMERXSTREAMMIX x19   328-346 INPUTSOURCE x19
347 SHOWS 348 CURRENTSHOW 349 SHOWCONTROL 350 RECORDINGS 351 TEST 352 BUILD 353 THEME 354-356 SIPCALLSLOTS x3
357 RADIO 358 RADIORX 359 SIPCALLING 360 SIPADVANCED 361 SOUNDPADS(PAD x21) 362 PADRECORDER 363 SIPPHONEBOOKARRAY
364 PADEFFECTS(EFFECTS_PARAMETERS x7) 365 FXPRESETS(FXPRESET x3) 366-379 RCSYNCMIXMINUES x14
380-522 MIX x143 (=11x13)   523-648 RCSYNCMIX x126   649-659 STREAMERXSTREAMMIX x11   660-670 INPUTSOURCE x11
671-673 RCSYNCMIXMINUES x3   674-700 RCSYNCMIX x27   701 OAUTH
```
G pins the same positions: phys 0, firstFader 4, firstChannel 28, firstMix 62, firstInputSource 328, system 15, gui 7, output 13, master 14, recorder 3, soundpads 361 (G test/protocol/fixture-duo.test.js:46-61).

### 5.2 What changes for a Duo (vs PLAN §1.5's expectations)
- **The tree shape is Pro II-sized.** There are 10 CHANNEL (the 10th is the master strip), 9 FADER, 4 POT, **4 HEADPHONE**, 13 MIXMINUSES and 13 buses per source (Y tests/fixtures/duo/fw-1.7.4/manifest.toml:9-20; Y tests/captured_full_sync.rs:27-42).
- **The `13·source + bus` stride does NOT shrink** on the Duo. Only the base differs: Duo 1.7.4 `firstMix = 62 (0x3E)`; R's Pro II 1.7.3 has `0x4C = 76` (R PROTOCOL.md:236).
- `CHANNEL` base `0x1C = 28` is identical on both (R PROTOCOL.md:216; G fixture-duo.test.js:51).
- **Faders:** Duo = physical1–4 at indexes 0–3, then **virtual1–5** at 4–8. Pro II = physical1–6, then virtual1–3 (G names.js:272-296; X device/model.rs:41-53 `virtual_faders: 5`). **This contradicts** PLAN's "3 (RØDE spec) / 2 (CasterManager)". C's own README says "2 Software Faders" (C README.md:186), while its default Duo fader table has 6 entries (C state_manager.py:922-930).
- **Physical:** 2 combo jacks and 2 headphone jacks are **hard-coded by model**, not discovered (G capabilities.js:113-114; Y capabilities.rs).
- **Pads:**
  - 6 per bank, 2 columns × 3 rows, up to 8 banks; display→logical order `[0,3,1,4,2,5]`. Pro II: 8 per bank, order `[0,4,1,5,2,6,3,7]` (X device/model.rs:23-53; C state_manager.py:19).
  - PADBUTTON offset 35 inside PHYSICALINTERFACE on both models (X model.rs:38, 52). This matches the fixture's PADBUTTON @35-82 and O's Pro II pad IDs `0x23…0x2A` = 35 + `[0,4,1,5,2,6,3,7]` (O src/protocol.js:36).
  - Why there are 48 PADBUTTONs is unknown.
- **TRRS headset:** no repo models it on the Duo except C ("4: Headset"). It is unknown which INPUTSOURCE / source code it is.
- **Second runs:** `MIX` (380-522, 11 × 13), `INPUTSOURCE` (660-670), `STREAMERXSTREAMMIX`, `RCSYNCMIX*`. Y explicitly ignores the second INPUTSOURCE run as "rcSync / streamer-x placeholders" (Y layout.rs:285-290) without evidence. C collects *all* MIX nodes into one list, so its `src·13 + bus` would silently roll into the second run for src ≥ 19 (C state_manager.py:3251-3266). The total source space looks like 19 + 11 = 30.
- Duo-only property seen: `OUTPUT.headphone1Level:int` is in the Duo fixture but not in Y's 15-property OUTPUT list (Y src/names/output.rs:13-33).
- **Pollution is visible in the fixture itself.** Properties that do not belong exist on: EFFECTS_PARAMETERS[38], [39] (`channelOutputMute`); [40], [46] (`channelInputSource`); MIX[70] (`channelInputSource`); MIX[115] (**`creenTouched`**, void).
  - MIX[115] is exactly what Y's `SCREEN_TOUCHED_FRAME` `01 01 01 01 73 "creenTouched" 00 …` produces. Y's comment claims it targets "node index 1", but it decodes as path [0x73 = 115] with name "creenTouched", and it carries no var (Y src/commands.rs:49-57, 436). Y says RØDE Central emits it "verbatim". Either way it **creates junk properties**. **Never send `ScreenTouched` as written.**
  - Live proof of rodey's warning: whatever wrote these, the Duo persisted them.

---

## 6. Property catalog

All types are from the Duo 1.7.4 fixture unless marked otherwise. `int` = var `01`, `bool` = `02/03`, `dbl` = `04`, `str` = `05`, `i64` = `06`, `bin` = `08`. "W:" lists the projects that write it.

### 6.1 Strip (CHANNEL ×10, path `[28 + n]` on Duo 1.7.4)

| Property | Type | Range / semantics | W: |
|---|---|---|---|
| `channelOutputMute` | bool | **true = muted** (JUCE-correct; §3.4) | Y, G, X, O, R (R inverted) |
| `channelCueEnable` | bool | Listen / cue (PFL) | Y, G, X ("listen"), O ("pfl") |
| `channelInputSource` | int | Source code, -1 = none (§5). **Assigning sources changes routing.** | Y (AssignFaderSource), C (Streamer X repair) |
| `channelListenSource`, `channelTalkbackEnable`, `channelWirelessMute` | int, bool, bool | Unknown | — |
| `channelBypassProcessing`, `channelAdvancedProcessing` | bool | Processing bypass / advanced mode | R used bypass for objID harvesting |
| `channelDepth` / `channelSparkle` / `channelPunch` | dbl | 0–1 "VoxLab" macros | C |
| `channelPan`, `channelPanL`, `channelPanR`, `channelPanOn`, `channelPanMode` | dbl / bool | Pan (`channelPanMode` is in Y's list but not in the Duo fixture) | — |
| `channelCurrentFxPreset` | int | Index | — |
| `hpfOn`, `hpfFrequency`, `hpfSlope`, `hpfLowerOn`, `hpfHigherOn` | bool / dbl | Frequency is 0–1 | R, C |
| `noiseGateOn` + `Threshold/Range/Attack/Hold/Release/Hysteresis` | bool / dbl 0–1 | — | R, C |
| `compressorOn` + `Threshold/Ratio/Attack/Release/Gain` | bool / dbl 0–1 | — | R, C |
| `deesserOn` + `Threshold/Ratio/Attack/Release/Gain/Frequency` | bool / dbl 0–1 | — | R, C |
| `aphexOn`, `aphexAEMix`, `aphexAETune`, `aphexBBDrive`, `aphexBBTune` | bool / dbl 0–1 | — | R, C |
| `eqOn`; `eq{Low,Mid,High}{On,Gain,Q}`; `eqLowShelf`, `eqMidBell`, `eqHighBell` | bool / dbl | `eqParamMode*` are GUI state, not CHANNEL (Y src/names/channel.rs:27-29) | C |

Y lists all of these (Y src/names/channel.rs:12-88). Preamp gain, 48 V, phase and mic type are **not** on CHANNEL. They live on **INPUTSOURCE** (per source):
- `inputId`, `inputMicrophoneGain` (int, **dB**), `inputDigitalGain` (int, signed dB per O), `inputInstrumentGain`, `inputPower` (int, 48 V), `inputType`, `inputMicrophoneType`, `inputPhaseFlip` (bool), `inputColour` (str), `inputWirelessSN`, `inputSipCallSlot`, `inputRcvAudioSourceType` (Y src/names/input_source.rs:14-27).
- W: C writes `inputMicrophoneGain` (Streamer X; C state_manager.py:3374-3389), and O writes `inputDigitalGain` to "obj 0xE9" (O src/protocol.js:112-116).
- C matches INPUTSOURCE nodes by their `inputId` value, not by position (C state_manager.py:1593-1596).

### 6.2 Mix matrix (MIX, path `[firstMix + 13·src + bus]`)

| Property | Type | Semantics | W: |
|---|---|---|---|
| `mixMute` | bool | Mutes this source in this bus. **true = muted** (Y LinkMix sets `false` to unmute: Y commands.rs:400-417) | Y, G (headphone mix mute), C, R (inverted) |
| `mixDisabled` | bool | The send is disabled (RØDE app). G never re-enables it | Y |
| `mixLink` | bool | The send follows the strip fader | **C writes it directly**; Y/G use triggers instead ← disagreement |
| `mixLinkRequest` / `mixUnlinkRequest` | bin trigger `01 01 02 01 01 02` (press) | Link or unlink the send to the fader. Linking also needs `mixDisabled=false` and `mixMute=false` (Y commands.rs:127-137, 400-421; Y src/trigger.rs:17-46; G device.js:663, 739) | Y, G |
| `mixLevelWithAnchor` | str `"a|b"` | Send level. Y: `"anchor|value"`, formatted with **1 decimal** `{:.1}` (Y commands.rs:138-149, 422-435). C: `"<bus level>|<anchor = fader level>"`, 6 decimals, and it only sticks when `mixLink=false` and MIXMINUSES = Custom (C state_manager.py:3241-3248, 3312-3330). Test vector: `"0.472441|0.472441"` (= 60/127) (Y change_frame.rs:171-195) | Y, G (level borrow), C |
| `mixRcSyncLevelRequest` | dbl | rcSync | — |

CallMe routing on some firmware uses the path `[(source << 8) | (4 + mix)]` (Y commands.rs:59-63, 203-207). That is a magic path. **Deny it.**

### 6.3 Faders, pots, buttons (PHYSICALINTERFACE children)

| Property | Where | Type | Notes | W: |
|---|---|---|---|---|
| `faderLevel`, `faderMin`, `faderMax` | FADER[n] `[0, 4+n]` | int 0–127 | Unity detent at 90 (G src/model.js:6-7) | **Disputed:** Y `SetFaderLevel` for **virtual** faders (Y commands.rs:105-107, 361-368); C writes all faders (C state_manager.py:3400-3403); R refuses (R protocol.py:167-172); G refuses ("the desk has no writable fader level", G HELP.md:27-31) |
| `potLevel`, `potMin`, `potMax` | POT[n] | int 0–127 | — | — |
| `padButtonPressed`, `padButtonPreview` | PADBUTTON[35+slot] | bool | Press = true, wait 50–80 ms, release = false. The slot is relative to the **current bank** | G (G device.js:37, 1312-1356), X (X ops/pad.rs:8, 28-71), O |
| `soloPressed`, `mutePressed` | SOLOMUTEBUTTON ×6 | bool | Physical button pushes | read-only |
| `meterLevelL/R`, `meterPeakL/R`, `meterStereo` | METER ×22 | dbl / bool | — | read-only |
| `onOffSw`, `hwScreenBrightness` | PHYSICALINTERFACE | int | — | — |

### 6.4 Singletons

| Node.property | Type | Semantics | W: |
|---|---|---|---|
| `RECORDER.requestRecordState` | int | **2 record/resume, 1 pause, 0 stop** | X (ops/recorder.rs:5-16), G (device.js:1208; DESIGN.md:51), O (`02` / `00` only, on "obj 0x02", O protocol.js:106) |
| `RECORDER.recordState` | int | 0 ready, 1 paused, 2 recording, 3 no destination (G DESIGN.md:51). X: 1 paused, 2 recording, else stopped (X rcp2-core/src/lib.rs:61-73) | read |
| `RECORDER.recordTimeMs`, `recordBytesPerSecond` | int | Elapsed time. X reads it (X lib.rs:328), but G says "the desk does not report it" (G HELP.md:57-58) ← disagreement | read |
| `RECORDER.requestDropMarker` | **i64** in the Duo fixture | G writes it as **double 1** (G device.js:1218) ← type mismatch | G |
| `RECBUTTON.recButtonPressed` | int | Physical record button | — |
| `GUI.selectedBank` | int 0–7 | Pad bank | G (device.js:1251), X (ops/pad.rs:77-85), O (bank and "wake") |
| `GUI.screenBrightness`, `activeButtonsBrightness`, `inactiveButtonsBrightness` | int | 0–255 per C (C state_manager.py:3494-3499) | G, C |
| `GUI.screenTouched`, `lang`, `broadcastMeters`, `metering`, `padActiveEdit`, `eqParamMode*` | — | UI state | Y (`lang` in SetupSkip) |
| `OUTPUT.outputMonLevel` (dbl 0–1), `outputMonMute` (bool) | — | Monitor / speaker | G (device.js:1002, 1048) |
| `OUTPUT.outputBTLevel`, `outputBTMute`, `*AutoMute*`, `outputMultiMode`, `outputPrefader`, `recordingMultitrackMode`, `recordingProcessingBypass`, `headphone1Level` (Duo) | — | `outputMultiMode = 2` **re-enumerates USB** on Streamer X (C README.md:69) | G (BT level), C |
| `SYSTEM.disableAllHeadphoneOutputs` (also `…LineoutOutputs`, `…PhysicalButtons`) | bool | "Headphones off" / setup lockouts | G (device.js:1057), Y (SetupSkip) |
| `DUCKER.duckerDepth` | dbl, **dB 0…-60** | — | G (device.js:1475-1479) |
| `MASTERCHANNEL.masterCompellorOn/Threshold/Attack/Release/Gain`, `masterDelayOn`, `masterDelaySeconds` | — | Master processing / delay | — |
| `EMERGENCYMUTE.emergencyMuteActive` | bool | "does nothing audible on firmware 1.7.3, so it is not used" (G HELP.md:54-56). G's panic is composed of strip mutes + monitor + BT + headphones (G device.js:1071-1180) | — |
| `ENCODER.encoderSignal` (bin, ±1 tick + phase), `encoderPressed`, `encoderColour` | — | Emulates the big knob. Its effect is relative to whatever the knob is currently assigned to | G (device.js:1036), O (protocol.js:123-130) |
| `HEADPHONE[n].headphoneType`, `headphoneColour` | int / str | ×4 even on the Duo | — |
| `EFFECTS_PARAMETERS[n]` (root ×11): `effectsIdx`, `reverbOn/Mix/LowCut/HighCut/Model`, `echoOn/Mix/Delay/Decay/LowCut/HighCut`, `pitchShiftOn/Semitones`, `distortionOn/Intensity`, `robotOn/Mix/Level`, `voiceDisguiseOn` | bool / dbl | Voice FX per slot. `PADEFFECTS` has 7 more | G (DESIGN.md:55) |
| `SOUNDPADS/PAD[n]` (48 props): `padIdx`, `padName`, `padType`, `padColourIndex` (0–15; O: ≥16 undefined, O protocol.js:44-58), `padActive`, `padGain` (dB per X), `padLoop`, `padReplay`, `padPlayMode`, `padFilePath`, `padTrigger*`, `padMixer*`, `padProgressRequestSignal` (bin) | — | Pad content and config | X (edit / upload via childAdded), C |
| `SYSTEM.systemMidiControl` | int | Turns on RØDE's documented MIDI control surface (R PROTOCOL.md:276-278) | — |

---

## 7. Dangerous operations (everything any repo denylists or warns about)

| Item | Source | Notes |
|---|---|---|
| Report 1 `0x4D` 'M' | R PROTOCOL.md:14-28, protocol.py:26-31; G session.js:24-25 | Firmware-update mode; the screen goes dark; recovered by power-cycling |
| Report 1 `0x55` 'U' | Same | Triggers a flash. "A widely-linked project probes `0x55` as a ping" (R PROTOCOL.md:27-28). That project is **not among those cloned** (grep finds no 0x55 writes) |
| Report 1, any other byte | R protocol.py:138-143 | Unknown |
| Writes to guessed paths / properties | R PROTOCOL.md:30-40; G device.js:464-475; **proven in the Duo fixture** (§5.2) | They create persistent properties. "only a factory reset removes" them (G device.js:465) |
| `systemChannelSelected = 0xFF` | **O** README.md:102-103, src/protocol.js:107-108, 133-139 | Restarted a console. Note: O encodes ints as 1 byte (`01 05 01 FF` + zero padding = int **255**). RØDE's own setup writes **-1** (`FF FF FF FF`) (Y commands.rs:736-742; G commands.js:330). Deny both; deny the property entirely in v1 |
| `SYSTEM.updateInitiateRequested`, `updateRebootRequested`, `updateResetAppRequested`, `updateResetDeviceRequested`, `updateResetAfterFWURequested` | R protocol.py:160-165 | Reset or flash. **C actively writes** `downloadInitiateRequested`, `updateInitiateRequested`, `updateRebootRequested`, `updateCheckRequested` and `systemBetaMode` for OTA (C state_manager.py:4266-4418). So firmware *can* be driven from report 3 |
| `STORAGEVOLUME.storageVolumeErase`, `storageVolumeEject`, `storageVolumeFormatted` | R protocol.py:163 | SD card |
| `SHOWCONTROL.showControlDelete` (and Import/Export/NewFromDefault) | R protocol.py:164 | Shows |
| `PADRECORDER.padRecordClear` | R protocol.py:164 | Pad recording |
| `faderLevel`, `faderMin`, `faderMax` | R protocol.py:167-172; G HELP.md:27 | Physical, not motorised. Disputed for virtual faders (§6.3) |
| `SYSTEM.powerOffRequest` | Y commands.rs:153-154, 437-446; G commands.js:294 | Exposed as a command. Deny |
| `TEST.allLEDSWhite`, `toneGeneration` | Y src/names/test.rs:3-19 ("verified on Duo fw 1.7.3, write persists across refresh") | Factory test |
| `SYSTEM.transferModeType` | X ops/pad.rs:340-370; C state_manager.py:2895-3009 | Turns the device into USB mass storage, which drops the HID session |
| `SYSTEM.remountPadStorage` | X ops/pad.rs:372-385 | — |
| `OUTPUT.outputMultiMode` | C README.md:69 | USB re-enumeration (Streamer X) |
| childAdded / childRemoved frames (`03`/`04`) | X packet/child_added.rs, ops/pad.rs:330-345; C patches/rcp2-cli-streamerx-addchild.patch | Structural edits. They invalidate every index for every client |
| `ScreenTouched` verbatim frame | Y commands.rs:49-57 | Malformed. Polluted MIX[115] (§5.2) |
| CallMe magic path `(src << 8) | (4 + mix)` | Y commands.rs:59-63, 203-207 | Not a tree position |
| `SetupSkip` sequence | Y commands.rs:330-334 (`lang`, timezone, `showControlNewFromDefaultMuted`, `disableAll*`, `systemChannelSelected=-1`) | Setup flow |
| Writes before a full sync, or through a stale layout | Y session.rs:113-127; G session.js:162-170 | Misroutes after a structural change |
| `channelInputSource` reassignment | C state_manager.py:1570-1586 ("leaks an ungated mic signal into the headphones") | — |
| `padColourIndex ≥ 16` | O src/protocol.js:46-58 | Undefined behaviour |
| `encoderSignal` | G HELP.md:41-43 | Relative to whatever the knob is assigned to, so the effect is unpredictable |
| `emergencyMuteActive` | G HELP.md:56 | No audible effect on 1.7.3, so it is misleading |
| Two handles / closing without a drain | X README.md:114-126 | Freeze (§8) |
| Secrets in the dump | R SECURITY.md:28-31; also NETWORK.`wifiPSK`, `proxyPassword`, SIPADVANCED.`sip*Password`, `icecastPassword`, OAUTH.* | **Redact** them in fixtures, logs and MCP resources |

### 7.1 Proposed initial denylist (in code, matching by property name on any node)
```
REPORT1: everything except the constant MODE_APP frame (01 4E + zero pad). Prefer never sending it at all (H1).
STRUCTURAL: change types 03/04/05/06 (childAdded/Removed/Moved, propertyRemoved) from host: never.
SYSTEM: update*Requested, download*Requested, updateCheckRequested, updateViaUSB, systemBetaMode,
        powerOffRequest, transferModeType, remountPadStorage, systemChannelSelected, systemMixSelected,
        engineMode, systemMainMode, unifyMode, presenterMode, presenterSoftware, rcSyncModeRequest,
        disableAllPhysicalButtons, disableAllLineoutOutputs, boardType, usbHostOnUsb2, shareAnom, shareResource
STORAGEVOLUME: *  (esp. storageVolumeErase/Eject/Formatted/Transfer/RecDestination)
SHOWCONTROL / SHOWS / SHOW / CURRENTSHOW: *
RECORDINGS: requestDeleteUID, *   RECORDING: *
PADRECORDER: *  (padRecordClear, padRecordStateRequest)
SOUNDPADS/PAD: * in v1 (content/config edits; uploads)
TEST: *   NETWORK/*: *   OAUTH: *   SIP*: *   RADIO/RADIOTX/RADIORX: *   BUILD: *   AUDIO: *   THEME: *   APP: *
OUTPUT: outputMultiMode, outputMultiBypass, recordingMultitrackMode, recordingCompressionQuality, recordingProcessingBypass
FADER: faderLevel, faderMin, faderMax   POT: *   METER: *
ENCODER: encoderSignal, encoderPressed   EMERGENCYMUTE: *   GUI: screenTouched, lang
CHANNEL: channelInputSource, channelListenSource, channelTalkbackEnable
MIX: mixDisabled, mixLinkRequest, mixUnlinkRequest, mixLink, mixRcSyncLevelRequest   MIXMINUSES: outputMixMinus
RCSYNC*, STREAMERX*: *   INPUTSOURCE: inputPower (48V), inputType, inputMicrophoneType, inputWirelessSN, inputSipCallSlot, inputRcvAudioSourceType
Any path not resolving to an existing node of the expected type in the *current* tree generation.
Any property name not already present on that node. Any value whose var type differs from the current value's type.
```

### 7.2 Conservative v1 write allowlist (each item still needs Scott's first-write approval)
| Tier | (node type, property) | Value validation |
|---|---|---|
| **A** (Phase 3 smoke) | `CHANNEL.channelOutputMute` | bool. Strips 0..8 only, and only if `channelInputSource ≥ 0` |
| A | `CHANNEL.hpfOn` | bool |
| B | `CHANNEL.channelCueEnable` | bool |
| B | `CHANNEL.{noiseGateOn, compressorOn, deesserOn, aphexOn, eqOn, channelBypassProcessing}` | bool |
| B | `RECORDER.requestRecordState` | int ∈ {0, 1, 2}. Read `recordState` first; refuse when it is 3 (no destination) |
| B | `GUI.selectedBank` | int 0..7 |
| B | `PADBUTTON.padButtonPressed` | true then false within 50–100 ms. Always send the release. Only pads whose PAD has a non-empty `padType` |
| B | `OUTPUT.outputMonMute` | bool |
| C (later) | `OUTPUT.outputMonLevel` | dbl clamped to 0..1. Rate-limited |
| C | `MIX.mixMute` | bool. Only on non-disabled cells, sources < sourceCount (first run), bus < 13 |
| C | `CHANNEL.{hpfFrequency, noiseGate*, compressor*, deesser*, aphex*, eq*Gain}` | dbl clamped to [0, 1]. Write only when the current type is dbl |
| C | `DUCKER.duckerDepth` | dbl −60..0 |
| C | `EFFECTS_PARAMETERS.{reverbOn, echoOn, pitchShiftOn, distortionOn, robotOn, voiceDisguiseOn}` | bool |
| Never in v1 | faders, `mixLevelWithAnchor`, link/unlink, source assignment, INPUTSOURCE gains | — |

---

## 8. Freeze and recovery

- Root cause:
  - X: "The firmware sends its updates with a blocking write and no timeout, and Linux stops reading the device once the last program closes its handle. The device then blocks on its next update and freezes until you replug the cable" (X README.md:114-126). The TUI warns "Sending data MAY freeze or brick your device" (X crates/rcp2-tui/src/ui/mod.rs:85).
  - G: "the firmware freezes its physical controls when a control session is open and nothing reads it" (G HELP.md:19-23; DESIGN.md:16-19).
  - C: blocks "if an input report write cannot complete when Linux closes or neglects the device handle". C's drainer comment says it prevents freezes "when buttons/pads are pressed or faders move" (C README.md:197-203; bin/castermanager-drain:2-8). That implies pushes may happen even without our session. Unclear.
- **Linux mitigation:** the kernel quirk `usbhid.quirks=0x19f7:<pid>:0x00000400` (`HID_QUIRK_ALWAYS_POLL`) (X README.md:121-126; G HELP.md:19-23). C installs it for every known PID, including Duo `0x0093`, via `/etc/modprobe.d/99-rodecaster-quirks.conf` (C udev/99-rodecaster-quirks.conf; README.md:201-203).
- **Drain-daemon approach (C):** a systemd user service opens every RØDE `/dev/hidraw*` with `O_RDONLY | O_NONBLOCK` and `select`+`read`s forever. It yields while `/tmp/.castermanager_rcp.lock` exists, which is when the CLI needs exclusive use (C bin/castermanager-drain:16-94; src/backend/rcp_bridge.py:155-185; device_monitor.py:37-67 has an in-process `HidDrainer`). This works only because Linux hidraw allows multiple readers.
- **In-process mitigation:** the read loop must never stop while the device is open:
  - G src/hid-transport.js:1-9, 100-104;
  - X's always-on RX thread (connection.rs:72-79, 217-287);
  - R drains only during the dump/watch windows. It does not read between calls (R device.py:97-178), so it is at risk.
- **macOS:** no repo addresses it.
  - R runs on macOS and never mentions a freeze. But R opens briefly per operation (`with Rodecaster()` per MCP tool, R mcp_server.py:68-70), and each open re-dumps.
  - Unknowns: whether macOS IOHIDFamily keeps polling the interrupt-IN endpoint after our handle closes (as `ALWAYS_POLL` does on Linux), and whether hidapi's 30-report drop-oldest queue (my knowledge; verify) keeps the device unblocked while we hold the handle but stall.
  - No kernel quirk equivalent exists on macOS. The MCP server must own one long-lived handle with a dedicated reader thread, and close cleanly. The Phase 3 "10-minute idle" plus an "open, close, then press buttons" test is the macOS check.
- Recovery in every repo: replug USB (or power-cycle after report-1 accidents: R PROTOCOL.md:24-25).

---

## 9. Value mappings (all approximate or unverified)

| Quantity | Mapping | Source |
|---|---|---|
| Fader / pot | int 0–127. **0 dB at 90/127**; dB ≈ `20·log10((x/127)/(90/127))` (a "guide", with no published taper) | G src/model.js:6-7, 82-97; actions.js:83 |
| Mix send level | the float in `mixLevelWithAnchor` ≈ fader/127 (`0.472441` = 60/127) | Y change_frame.rs:171-195 |
| `outputMonLevel` | dbl 0–1 | G device.js:1002; DESIGN.md:47 |
| `duckerDepth` | **dB directly**, 0…−60 | G device.js:1475-1479; Y src/names/ducker.rs:4-9 |
| `inputMicrophoneGain` | int dB. UI 0–76 dB (Pro II / Duo / Streamer X mic), headset 0–40 dB, PodMic 0–63 | C qml/AudioProcessingView.qml:495-501; state_manager.py:3374-3389 |
| `inputDigitalGain` | signed int dB | O src/protocol.js:111-116 |
| `padGain` | dB (displayed `{:.1} dB`) | X crates/rcp2-tui/src/ui/pads.rs:142 |
| `masterDelaySeconds`, `pitchShiftSemitones` | the names imply seconds / semitones | fixture names only |
| HPF frequency | `20 + v·180` Hz (PodMic: 75 / 150 Hz) | C qml/AudioProcessingView.qml:568-573 (UI formula, **unsourced**) |
| Gate threshold / range | `−60 + 50v` dB / `−80 + 60v` dB | C AudioProcessingView.qml:588, 593 |
| De-esser threshold | `−50 + 40v` dB | C AudioProcessingView.qml:619 |
| Compressor threshold / ratio / makeup | `−40 + 40v` dB / `1 + 7v` : 1 / `+24v` dB | C AudioProcessingView.qml:638, 646, 651 |
| EQ band gain | `(v − 0.5)·24` dB | C AudioProcessingView.qml:681 |
| Screen / button brightness | int 0–255; inactive ≈ active·64/255 | C state_manager.py:3494-3499 |
| Processing floats in general | "0.0–1.0, mapping unknown" | R PROTOCOL.md:113-125, 349-353 |

C's formulas are display code with no cited calibration. Treat them as hypotheses. In Phase 1 they can be checked by comparing the console's on-screen readout against tree values (H12).

---

## 10. Test assets reusable under MIT (with attribution)

| Asset | Path | Model / FW | Notes |
|---|---|---|---|
| **Duo full sync (real hardware, sanitized)** | Y `tests/fixtures/duo/fw-1.7.4/full-sync.frame` (also byte-identical in G `test/fixtures/duo/fw-1.7.4/`) | **Duo, FW 1.7.4**, captured 2026-07-28 | 156,199 B, sha256 `b4f665dcace5f9d85552a940bfed655c080d441e97a4b3c9d3e043cd291a574d` (verified). **TCP framing** `2C 9E B4 F2 | u32 len 156191 | 02 …` (Y src/frame.rs:7-8), captured from the on-device `rc_audio_mixer` over a "tcp-bridge", **not USB**. All values are zeroed: strings are `<redacted>`, but `boardType=1`, `systemFirmwareVersion="1.7.4"` and `mixLevelWithAnchor="0.0|0.0"` are kept. Names, order, types and topology are preserved. It **contains the pollution artefacts** of §5.2. Good for structure and codec round-trip tests; useless for value semantics. © 2026 Yeradon, MIT (G test/fixtures/NOTICE) |
| Fixture manifest | Y `tests/fixtures/duo/fw-1.7.4/manifest.toml` | Same | Expected counts: 870 nodes, 6,923 properties, 9 faders, 10 channels, 19 sources, 13 mixes/source, 4 headphones, 11 effects, 21 pads |
| Fixture contract tests | Y `tests/captured_full_sync.rs`; G `test/protocol/fixture-duo.test.js` | Same | 3,068 initial events, byte-exact re-encode, rejection of truncated frames, HID re-chunking into report-4s (G fixture-duo.test.js:215-238) |
| Sanitizer | Y `examples/sanitize_full_sync.rs` | — | A model for our serial/secret redaction |
| JUCE var byte vectors | Y `src/juce_var.rs:350-377` | — | bool `01 01 02`/`01 01 03`, int 75 `01 05 01 4B 00 00 00`, -1 `01 05 01 FF FF FF FF`, trigger blob `01 07 08 01 01 02 01 01 02` |
| Change-frame vectors | Y `src/change_frame.rs:171-221` (+ more after) | — | `mixLevelWithAnchor` on path [217]; `faderLevel` two-level [0, 7] |
| HID framing vectors | Y `src/usb.rs:183-283`; G `test/protocol/usb.test.js` | — | Session-open bytes, multi-report 600 B → 3 reports, desync |
| **RØDE-app captured write** | R `tests/test_protocol.py:33-40` | Pro II 1.7.3 | `0314000000010101011c` `noiseGateOn\0` `010103`. **R labels it True; JUCE says it is False** |
| Pro II objID map | R `src/rodey/data/objid_map.json` (106 objects) | Pro II 1.7.3 | Child indexes for that FW; not valid for the Duo (MIX base differs) |
| X framing test | X `crates/rcp2-protocol/src/framing/mod.rs:143-167` | — | 10-byte frame chunking example |
| Large test suites | G `test/*.test.js` (pad transaction, panic retry, reconnect, repair journal) | synthetic | Behavioural ideas, not wire captures |

No repo ships a **raw USB HID capture** of a Duo. Phase 1's `fixtures/duo-fw1.7.7-dump.bin` will be the first.

---

## 11. Recommendation

### 11.1 Python module design
```
protocol/
  constants.py   REPORT_MODE=1, REPORT_ACK=2, REPORT_OUT=3, REPORT_IN=4; REPORT_SIZE=256, PAYLOAD=255;
                 MODE_APP_REPORT = bytes([1,0x4E]) + zero pad (frozen constant; no function takes a byte);
                 SESSION_OPEN_BODY = bytes.fromhex("ad10a7b0"); MAX_MESSAGE = 1 MiB.
  juce_var.py    compressed int (size byte low7 ≤4, bit7 sign); Var types Int(i32) Bool Double String Int64
                 Array Binary Undefined Unknown(type,raw) — lossless round-trip; Bool TRUE=0x02 FALSE=0x03.
  valuetree.py   Node(type, props: ordered list, children); parse/encode exact (must round-trip the fixture).
  change.py      6 change types; decode requires full consumption; encode only PropertyChanged (host side).
  hid_framing.py frame_body(); chunk(body)->[256B reports]; Reassembler.push(report)->[bodies]
                 (report-ID routing, desync drop-one-report, short-read pad); TCP-frame helper for fixtures.
transport/
  hid_transport.py  enumerate: VID 0x19F7 & interface 9 & usage_page 0xFF00 & product contains "RODECaster";
                    reject secondary-port PIDs with a clear message; single handle; dedicated reader thread
                    in blocking read(256, timeout=50ms) pushing raw reports to a lock-free deque — never parse
                    on that thread; writer serialised with a lock; started BEFORE any write.
  mock_transport.py replays fixture reports (incl. re-chunked Y fixture) and records writes.
model/
  tree.py        live Node tree; apply(PropertyChanged); generation counter bumps on full sync;
                 structural change -> invalidate + request resync (resend session-open).
  layout.py      discover runs by type at root and in PHYSICALINTERFACE / containers; record ALL runs
                 (incl. second MIX/INPUTSOURCE runs) but expose only first-run sources until H8 says otherwise;
                 MIX stride constant 13 asserted against (MIX run length % 13 == 0) and MIXMINUSES count == 13.
  capabilities.py boardType/systemName/firmware/USB bcdDevice; model profile (faders 4+5, pads 6/bank, order).
safety/
  policy.py      denylist (7.1) + allowlist (7.2) keyed by (node type, property) with validators;
                 path must resolve in current generation; property must already exist; var type must match;
                 redaction list for secrets.
  verify.py      post-write verification = resync + diff (no echo); timeouts; dry-run encoder log.
domain/          friendly names (strip by channelInputSource + fader position), mute polarity (true=muted,
                 pending H3), recorder states, pad bank/position mapping.
```
Key rules this design encodes:
- Never call report 1 unless H1 proves it necessary. The reader runs before session-open.
- One frame per message. Retry writes only by full resync.
- Store and expose child-index paths, not "objIDs". Cache nothing across firmware versions.

### 11.2 Phase 1 hardware checklist (only the Duo can answer these)
Read-only unless marked. Each item names the data to capture.
1. **H1** Does `03 04000000 AD10A7B0` **alone** (no report 1) produce a full sync and live notifications on the Duo 1.7.7? If yes, drop report 1 from the code entirely. If no, retry with `01 4E` padded to 64, after a 200 ms pause. Record which pad length (24 or 64) the device accepts.
2. **H2** Does report 2 arrive? Hex-dump it. Is it `41` + product name? What exactly is the string, and does it contain "Duo"?
3. **H3** Bool polarity: press the physical Mic 1 mute and capture the notification bytes. Expect `… "mutePressed"/"channelOutputMute" 00 01 01 02` when muted. This decides CLAUDE.md rule 4 (and R's inversion).
4. **H4** Full-sync size and report count. Does a 300 ms delay before the first read really drop the head on macOS? How many reports survive, and is the drop oldest-first?
5. **H5** Is the full sync one message (single u32 length, change type `02`)? Are any non-02/01 frames ever seen? Do structural frames appear on show changes?
6. **H6** Root layout on 1.7.7: firstChannel, firstMix, MIX run length(s), INPUTSOURCE runs, HEADPHONE count, FADER/POT/PADBUTTON/SOLOMUTEBUTTON counts, `SYSTEM.boardType`, `systemName`, `systemFirmwareVersion`. Diff against the 1.7.4 fixture.
7. **H7** Strip ↔ source: `channelInputSource` for each of the 10 CHANNELs on Scott's default show, cross-checked against the on-screen strip labels. This resolves what codes 2/3/4 mean on a Duo (Wireless? Headset?).
8. **H8** What are the second MIX run (380+) and INPUTSOURCE run (660+)? Read `inputId`/`inputType` values in both runs.
9. **H9** Which INPUTSOURCE is the TRRS headset (gain range, `inputType`)? Plug the headset in and out and watch for notifications.
10. **H10** Echo: after an approved mute write (Phase 3), does *any* notification come back on our handle? If not, verify by resync-diff.
11. **H11** Pollution check: list every node whose property set deviates from the modal set for its type (as in §5.2) on Scott's unit, so pre-existing junk is known before we write anything.
12. **H12** Value mappings: for several known on-screen values (HPF Hz, gate threshold dB, compressor ratio, monitor level), record the tree float. This gives ground truth for §9.
13. **H13** Pads: does the press/release of `PADBUTTON[35 + slot]` map to the current bank? Check the logical order `[0,3,1,4,2,5]`. Check `padType` for empty pads. Why 48 PADBUTTONs?
14. **H14** Recorder: is `recordTimeMs` pushed while recording? What are the `recordState` values with and without an SD card (is 3 = no destination)?
15. **H15** macOS exclusivity: with the RØDE app running, does our open fail or succeed? With us open, does the app still work? Does the Python `hid` binding seize? Is `hid_darwin_set_open_exclusive` reachable?
16. **H16** macOS freeze: (a) hold the session open and stop reading for 5 s (in a test harness), then press buttons; (b) open, session-open, close cleanly, then press buttons and move faders for 2 min. Do the controls freeze?
17. **H17** Are there input reports *without* a session-open (just an open handle)? (This tests C's claim that buttons can block.)
18. **H18** Does `GUI.broadcastMeters` / `metering` cause meter streaming, and at what report rate? This matters for reader throughput.
19. **H19** Does the secondary USB port (PID 0x004E per X) expose interface 9? This is just to make the error message accurate.
20. **H20** Which properties in the dump are secrets (`wifiPSK`, `sip*Password`, `icecastPassword`, OAUTH)? The redactor must be confirmed before any fixture is committed.

---

## 12. Contradictions with PLAN.md (and CLAUDE.md)
1. **Mute polarity (PLAN §1.3, CLAUDE.md rule 4):** almost certainly an artefact of rodey's swapped bool tags. JUCE has `02` = true and `03` = false, and Y, G, X and O all write true to mute. PLAN's tag table "02 false, 03 true" is R's bug. Only Scott can change rule 4; H3 settles it.
2. **Address `01 01 01 01 <objID>` (PLAN §1.3):** this is really changeType + compressed-int depth + compressed-int child index. Indexes 0 and ≥ 256 and multi-level paths need other encodings. Most Duo MIX cells sit at ≥ 256.
3. **Mix matrix (PLAN §1.3/§1.5):** "the Duo has fewer buses, so the stride will differ" is wrong per the 1.7.4 fixture. The stride is still 13 (with 4 HEADPHONE nodes), and only the base moves (62 vs 76). There is also a second MIX run.
4. **Strip count:** the tree has 10 CHANNEL / 9 FADER on the Duo too: 4 physical + **5 virtual** (not 3 or 2).
5. **"Writes verified by echoed notification" (PLAN §3):** the device does not echo writes to the writing handle (R, G). Use a resync-diff.
6. **Report-2 ACK with product name (PLAN §1.3/§1.5):** nobody parses it, R never saw it, and X ignores it. Use `SYSTEM.boardType`.
7. **"Without the session-open, writes are silently ignored" is fine, but the `0x4E` may be unnecessary** (X never sends it). That is a chance to remove the report-1 hazard entirely.
8. **"Faders refused" (PLAN §1.3, CLAUDE.md rule 6):** prior art disagrees for virtual faders (Y, C write them). Keep the rule; flag it as unverified.
9. **`systemChannelSelected = 0xFF`:** this came from O, whose int encoding is sloppy (1 byte). RØDE itself writes -1. Deny the property outright.
10. **Duo prior art is not "untested" everywhere:** Y has a real Duo 1.7.4 capture (`boardType=1`) and claims a Duo 1.7.3 TEST write. X/C carry Duo PIDs (including Scott's 0x0093). The fixture came over the internal TCP bridge, though, so the **USB HID** path on a Duo is still unverified by anyone's committed evidence.
