# Example: RØDECaster Duo health check

<p align="center">
  <img src="health-check-summary.svg" alt="RØDECaster Duo Health Check: 26 read calls, 0 writes, firmware 1.7.7, nine channel strips with fader positions. Channels 3 (sound pads) and 7 (Bluetooth) are flagged." width="100%">
</p>

An AI assistant was asked, in one sentence, to health-check a RØDECaster Duo.
Using only this MCP server's read tools, it walked the console's live state
over USB (channels, inputs, routing, master bus, outputs, effects, recorder),
compared it with podcast-mixing practice, and wrote up what it found.
**It changed nothing on the console: 26 read calls, 0 writes.**

The same session then turned the findings into the two visuals on this page.
Everything below came from Scott's Duo on firmware 1.7.7 on 2026-11-29.
The [prompts and the full trail of tool calls](#try-it-yourself) are at the
bottom so you can run it on your own console.

## Findings

> [!CAUTION]
> **1. Sound pads (CH 3) run through the full voice chain.**
> Music and SFX get the noise gate, compressor, de-esser, Aphex and an EQ boost.
> The gate can cut quiet tails and fades, the compressor flattens music, and the
> de-esser dulls cymbals.
> `channelBypassProcessing=false · noiseGateOn · compressorOn · deesserOn · aphexOn`
> **Fix:** bypass processing on CH 3, like the USB channels already are.

> [!CAUTION]
> **2. Bluetooth callers (CH 7) get voice processing and a low fader.**
> Phone audio is already compressed and narrow-band, so a gate can clip the
> first syllable and Aphex mostly adds hiss. The fader sits at **17/127**,
> against 79 for the host mic and 40 for USB chat.
> **Fix:** bypass processing (or keep only the HPF) and raise the fader to roughly match USB chat.

> [!WARNING]
> **3. Mic 1 has 48V phantom power on.**
> `inputPower=1 · inputMicrophoneGain=45`. A passive dynamic mic (SM7B, PodMic,
> RE20) doesn't need it. With a condenser, 45 dB of gain picks up room noise.
> **Check:** which mic is on input 1, then set 48V and gain on the console.

> [!WARNING]
> **4. Mic 2 may not be on any fader.**
> Input 2 is set up (50 dB, no phantom), but CH 2's source is code 19, not
> Mic 2's code, and no strip lists Mic 2.
> **Check:** if a second mic is used, confirm on the console that it reaches a fader.

> [!WARNING]
> **5. The host voice may be over-processed.**
> CH 1 runs compressor with makeup gain, de-esser, Aphex (AE mix 0.72, Big
> Bottom drive 0.68) and low/high EQ boosts (0.59, where 0.5 is flat), and the
> master Compellor is also on.
> **Check by ear:** if it sounds pumpy or tiring, lower Aphex first, then flatten the EQ.

> [!WARNING]
> **6. Confirm callers don't hear themselves on USB chat.**
> USB chat audio is sent back to the USB chat output at fader level
> (`mixLevelWithAnchor 0.314961`). Mix-minus is on auto (`outputMixMinus=0`),
> which should remove it.
> **Check:** on the next Zoom or Meet call, ask whether they hear an echo.

**Already set well:** HPF on every channel · voice effects (reverb, echo, pitch,
robot) off on Mic 1 · master delay off · USB channels bypass processing ·
multitrack recording on · no stray mutes across the 156 routing cells
(12 sources × 13 buses) · ducking off.

**Smaller tweaks:** recordings currently include processing, so consider
recording a dry copy if you edit afterward · the speaker output is set to a
fixed level · USB 2 (CH 5) sits at 0/127, which is fine if nothing plays there.

## The signal board

The same data drawn as a chalkboard sketch: inputs on the left, channel strips
with fader positions, the master bus, and all 13 output buses. Red markers are
the findings above, the orange loop is the USB chat return to callers, and the
green lane at the bottom shows how the MCP server read the console.

<p align="center">
  <img src="signal-board.svg" alt="Chalkboard sketch of the Duo's signal flow: five inputs, nine channel strips with fader levels and processing state, master bus, thirteen output buses, six red finding markers and sticky-note explanations." width="100%">
</p>

## How it worked

```
"run a healthcheck"  →  AI assistant  →  rodecaster-mcp  →  USB-C (HID)  →  Duo device tree
                         (MCP client)     allowlist ·         binary         9 strips ·
                                          dry-run · approval  frames         156 mix cells
```

The assistant never needed a write. Even if it had, the server's guardrails
decide what is possible:

| Area | Read | Change | Why |
|---|---|---|---|
| Channel mute | yes | yes | Verified on Duo fw 1.7.7 |
| HPF on/off | yes | yes | Verified on Duo fw 1.7.7 |
| Gate, compressor, de-esser, EQ, Aphex, processing bypass | yes | with owner approval | Allowlisted, not yet hardware-verified |
| Voice effects (reverb, echo, pitch, robot) | yes | with owner approval | Allowlisted, not yet hardware-verified |
| Mic gain, 48V, input type | yes | blocked | Risk to mics and ears |
| Source assignment, talkback | yes | blocked | Could send ungated audio to air |
| Fader levels, mix links, mix-minus mode | yes | blocked | Level plumbing not yet mapped safely |
| USB mode, recording format | yes | blocked | Forces USB re-enumeration |
| Wireless serials, secrets | redacted | blocked | Never shown to the assistant |

## Try it yourself

**You need:** a RØDECaster Duo connected over USB, this server set up in an MCP
client (see [Setup](../../../README.md#setup)), and the RØDE desktop app
closed (only one program can hold the console). The session that produced this
page used Claude Code. Any MCP client that can call tools works for the health
check. The visuals need a client that can write files or publish pages.

### The prompts

Run these in order in one session. They are lightly cleaned up from the
originals; the wording isn't magic.

1. **Health check**
   ```text
   Run a health check on my RØDECaster Duo. Look for best practices not
   followed, configuration tweaks, levels, filters and effects.
   ```
2. **Shareable report**
   ```text
   Save these recommendations to a nice report I can share with people, so they
   understand what's possible with this MCP server.
   ```
3. **Signal board sketch**
   ```text
   Create a "whiteboard" sketch of the current RØDECaster with connections and
   level details. Make it look professional but slightly artistic, a mashup of a
   whiteboard sketch and a chalkboard sketch.
   ```
4. **GitHub-ready versions**
   ```text
   Make GitHub-safe versions of both (SVG with embedded fonts and Markdown) so
   they display correctly in the repo README.
   ```

A health check only needs reads. Writes are dry-run by default
(`RCD_DRY_RUN=1`). To be certain nothing can be written, start the server with
`RCD_READ_ONLY=1`, which doesn't register the write tools at all.

### What the assistant called

Prompt 1 produced these 26 calls. Paths are for the Duo on firmware 1.7.7;
`get_status` reports the layout (`first_channel: 26`, `first_mix: 55`) so the
assistant can find them on other firmware.

| # | Tool | Target | What it was looking for |
|---|---|---|---|
| 1 | `get_status` | | Model, firmware, layout, recorder state |
| 2 | `server_info` | | Safety flags (dry-run, read-only, approval) |
| 3 | `list_channels` | | All 9 strips: source, mute, processing on/off |
| 4 | `get_routing` | | 12 × 13 mix matrix: mutes and links |
| 5 | `list_properties` | `[26]` | CH 1: every HPF, gate, comp, de-esser, EQ, Aphex value |
| 6 | `list_properties` | `[]` | Root map of node types |
| 7 | `list_properties` | `[226]` | Input 1: gain, 48V, mic type |
| 8 | `list_properties` | `[12]` | Master bus: Compellor, delay |
| 9 | `list_properties` | `[27]` | CH 2 processing |
| 10 | `list_properties` | `[258]` | Ducker depth |
| 11 | `list_properties` | `[45]` | Mix-minus mode |
| 12 | `list_properties` | `[11]` | Outputs: monitor level, multitrack, recording bypass |
| 13 | `list_properties` | `[55]` | One mix cell, to learn the level format |
| 14 | `list_properties` | `[227]` | Input 2: gain, 48V, mic type |
| 15 | `list_properties` | `[7]` | Headphone 1 |
| 16 | `list_properties` | `[29]` | CH 4 (USB chat) processing |
| 17 | `list_properties` | `[35]` | Voice effects slot 0 |
| 18 | `get_property` | `[159] mixLevelWithAnchor` | USB chat fader level |
| 19 | `get_property` | `[185] mixLevelWithAnchor` | Bluetooth fader level |
| 20 | `get_property` | `[198] mixLevelWithAnchor` | Sound pads fader level |
| 21 | `get_property` | `[172] mixLevelWithAnchor` | USB 2 fader level |
| 22 | `list_properties` | `[2]` | Recorder state |
| 23 | `get_property` | `[167] mixLevelWithAnchor` | USB chat → USB chat return level |
| 24 | `get_property` | `[191] mixLevelWithAnchor` | Bluetooth → Bluetooth return level |
| 25 | `list_properties` | `[28]` | CH 3 (pads) processing |
| 26 | `get_property` | `[146] mixLevelWithAnchor` | USB 1 level |

### Going further

The same tools support other one-sentence workflows. These are ideas, not
shipped features:

- **Pre-show checklist:** "Are we ready to record?" flags muted mics, faders at zero, 48V on the wrong input, processing on music.
- **Hands-free mutes:** mute a guest by asking, using the write already verified on hardware.
- **Show-to-show diff:** compare tonight's settings with last week's and explain what changed.
- **Echo troubleshooting:** walk the routing matrix and point at the bus feeding audio back.

## Limits

- Most processing values come back on the console's raw 0–1 scale. Their dB and Hz mapping isn't known yet, so findings compare settings with each other and with defaults.
- Fader levels are positions out of 127, not dB. CH 2's level wasn't read.
- Source and bus names (Mic 1, USB chat, Headphone 1) are community labels, not yet hardware-verified.
- Advice is general mixing practice applied to one console; trust your ears.

## Files

| File | What it is |
|---|---|
| [`health-check-summary.svg`](health-check-summary.svg) | Header graphic. Fonts embedded; follows light/dark mode. |
| [`signal-board.svg`](signal-board.svg) | Chalkboard signal-flow sketch. Fonts and chalk filters embedded. |
| [`html/health-check.html`](html/health-check.html) | The full interactive report. Download and open locally. |
| [`html/signal-board.html`](html/signal-board.html) | The signal board as a web page. Download and open locally. |

GitHub strips styles, fonts and filters from HTML in Markdown, but keeps them
inside an SVG shown as an image. That's why the visuals here are SVG files.
