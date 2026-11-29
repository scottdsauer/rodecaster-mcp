# RØDE manual best practices for health checks

What RØDE's own user guides recommend for the RØDECaster Pro II and Duo,
turned into checks a health check (`run_checkup`, see
[the checkup design](../specs/2026-11-27-console-checkup-design.md)) can cite.

- **Sources:** [RØDECaster Pro II user guide](https://rode.com/en-us/user-guides/rodecaster-pro-ii)
  and [RØDECaster Duo user guide](https://rode.com/en-us/user-guides/rodecaster-duo),
  read on 2026-11-29. Section names below match the guides' page and heading
  names, so a rule's `source` can cite them as `RØDE <model> guide: <page> › <heading>`.
- **This is a paraphrase**, not a copy. Check the live guide before quoting it in
  user-facing text; RØDE edits these pages between firmware releases.
- **The guides describe the touchscreen, not the protocol.** Where a check names
  a device property, the mapping comes from our own state dumps (see
  [the Duo health-check example](../examples/duo-health-check/README.md)) and is
  marked *known*, *likely* or *unmapped*. Nothing here unlocks a write: the
  allowlist, dry-run and owner-approval rules in CLAUDE.md still apply.

## Severity key

Same scale as the checkup design.

| Severity | Meaning |
|---|---|
| **blocker** | Will likely ruin or lose a recording |
| **warning** | Worse sound, echo, or a surprise during the show |
| **tip** | RØDE recommends it; harmless to skip |
| **info** | Context the assistant should tell the user, not a finding |

## Model differences that change the checks

| | Pro II | Duo |
|---|---|---|
| Combo (XLR/TRS) inputs | 4 | 2 |
| Wireless receivers | 2 | 1 receiver, up to 2 Series IV transmitters |
| 3.5 mm TRRS headset input | no | yes (shares Headphone 1's mix and level knob) |
| Headphone outputs | 4 | 2 |
| Faders | 6 physical + 3 virtual | 4 physical + 3 virtual |
| Outputs | 10 | 8 |
| Default fader layout | 1–4 Inputs 1–4 · 5 Bluetooth · 6 SMART pads · 7 USB 1 · 8 USB 1 Chat · 9 USB 2 | 1–2 Inputs 1–2 · 3 Bluetooth · 4 SMART pads · 5 USB 1 · 6 USB 1 Chat · 7 USB 2 |
| USB multitrack channels | 16 | 15 on the recording page, 16 on the USB page (the guide contradicts itself) |
| Multitrack "bypass processing" | Any multitrack mode | Recording page says **pre-fader multitrack only** |

The default layout is what the Setup Wizard assigns. Users move channels
around, so a check must read each strip's source, never assume the defaults.
Our strip order (`Channel N`) also doesn't have to match RØDE's fader numbers.

## 1. Gain staging and levels

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| G1 | Set mic gain while talking normally at your usual distance; speech should sit in the **green** part of the meter. (Get Started › Setting Microphone Levels) | Can't be judged from settings alone; needs live meters. Tell the user how to do it. | info | meters: unmapped |
| G2 | The thick white mark just over halfway up a fader is **unity gain**, a good starting point. If the signal is still low at unity, **raise preamp gain instead of pushing the fader** further. (Channels and Outputs › Using the Physical and Virtual Faders) | An in-use voice channel far above unity with modest gain suggests gain is too low. | tip | fader `mixLevelWithAnchor` (known, 0–127; where unity falls on that scale isn't mapped yet) · gain `inputMicrophoneGain` (known) |
| G3 | Pick the actual mic from the **mic locker**, or "universal dynamic / condenser" if it isn't listed. It sets level, voicing and phantom power. Use **Line-in** or **Instrument** for non-mic sources. (Get Started › Microphone Basic Setup; Connecting Instruments) | Input type doesn't match the user's described source (profile `mic_type`). | warning | input type: likely on the input node; not yet confirmed |
| G4 | The **meter moves even with the fader down**: the fader sets what goes to the outputs, not the input level. (Get Started › Setting Microphone Levels, note) | Explain this when the user says "it's down but I see signal". | info | |
| G5 | Don't use an inline **lifter/booster** (Cloudlifter-style) with the Revolution preamps: they have enough gain, and the lifter adds noise. (Get Started › Microphone Basic Setup, Pro Tip) | Ask about it when phantom is on for a dynamic mic (a lifter is a common reason). | tip | `inputPower` (known) |

## 2. Microphone inputs and phantom power

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| M1 | Condensers need phantom; the mic locker turns it on when needed, and it can be switched manually. (Get Started › Microphone Basic Setup) | Phantom **on** with profile `mic_type: dynamic`, or **off** with `condenser`. | warning | `inputPower` (known) |
| M2 | Phantom power raises power draw (matters on battery). (Get Started › Powering, note) | Phantom on for an input that isn't in use. | tip | `inputPower` |
| M3 | Stereo-link only adjacent inputs (Pro II: 1+2, 2+3, 3+4); linked inputs are hard-panned L/R. Recheck the input type after linking. (Get Started › Stereo Linking Inputs) | Linked pair with mismatched input types. | tip | link: unmapped |
| M4 | A RØDE USB mic on USB 2 uses **its own** processing; the console's processing and effects don't apply. For zero-latency monitoring, plug headphones into the mic. (Channels and Outputs › Connecting a RØDE USB Microphone) | Don't report "processing off" on a USB-mic channel as a problem. | info | |

## 3. Mutes and Listen (solo)

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| L1 | Mute removes the channel from the outputs, but the preamp still sees signal. (Channels and Outputs › Using the Mute Buttons) | In-use channel muted (`in-use-channel-muted`). | blocker | `channelOutputMute` (known; `true` = muted, CLAUDE.md rule 4) |
| L2 | **Don't solo every channel.** Listen is for checking one channel; with many soloed, a source you can't hear can still be recorded. (Channels and Outputs › Using the Listen Buttons, Pro Tip) | Two or more Listen buttons engaged at once. | warning | listen state: unmapped |
| L3 | Listen is heard only on **Headphone 1**; the host/producer should use Headphone 1. (Get Started › Connecting Headphones, Pro Tip) | Tell the user who will be soloing. | info | |
| L4 | Listen can be after-fader (at fader level) or pre-fader (at unity). (Channels and Outputs › Using the Listen Buttons) | Report the mode so "I can't hear it in solo" makes sense. | info | unmapped |
| L5 | Pressing Listen + Mute together enters **Back Channel** (off-air talk). (Channels and Outputs › Using the Listen Buttons, note) | Channel in Back Channel during a recording: it is off-air. | warning | unmapped |

## 4. Routing, sub-mixes and mix-minus

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| R1 | By default **every output gets the main mix**. Use Custom sub-mixes to change what a stream, chat or headphone hears. (Setting Up USB Connections › Mixer Architecture) | Report which outputs are Custom vs Main Mix vs Mix-Minus. | info | output mode: partly mapped (`outputMixMinus`) |
| R2 | Turn on **mix-minus for any USB or Bluetooth channel used for a call**, so callers don't hear themselves (delayed echo). It's on by default for **USB Chat** and **USB 2**, not for USB 1 Main. (USB Connections › Mix-minus for the USB Outputs) | Call source on a USB/Bluetooth output that isn't mix-minus, or whose custom mix includes its own input. | warning | `outputMixMinus` (known on Duo), mix cells `mixMute` / `mixLevelWithAnchor` (known) |
| R3 | For **iOS** callers use USB 2 (MFi) with an SC15/SC19 cable and mix-minus on. Native iPhone calls don't work over USB; use Bluetooth. (Connecting Callers › Connecting iOS devices) | Phone call profile on USB 1, or USB 2 without mix-minus. | tip | |
| R4 | In a sub-mix, a **linked** cell keeps an offset from the main fader; an **unlinked** cell ignores the main fader. Muting a cell clears its custom level. (Channels and Outputs › Creating Custom Sub-mixes) | Unlinked cells on outputs the user expects to follow the faders. Also needed to model strip-mute cascades (#33). | info | `mixLink` (known) |
| R5 | A caller on USB 2 hears everything in the main mix, including USB 1 and Chat audio, unless USB 2 has a custom mix. (USB Connections › USB Secondary) | Music or game audio on USB 1 reaching a USB 2 caller. | tip | mix cells (known) |

## 5. Callers and Bluetooth

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| C1 | Give Bluetooth its own fader after pairing. (Connecting Callers › Connecting a Device via Bluetooth) | Call profile but no strip has Bluetooth as its source. | warning | strip source (known) |
| C2 | No audio from Bluetooth? Turn up the volume **on the phone**. (Connecting Callers, Pro Tip) | Troubleshooting step for "caller is silent". | info | |
| C3 | Select the matching RØDECaster device (Main, Chat or Secondary) as **both input and output** in the OS and in the call app. (Connecting Callers › Selecting Audio Devices) | Troubleshooting step; the console can't see this. | info | |
| C4 | Use the Chat device for chat apps (Zoom, Discord, Skype) and Secondary for extra audio such as music. (USB Connections › USB Chat, USB Secondary) | Call profile with the caller on USB 1 Main. | tip | |
| C5 | **Trash Talk** cuts what mix-minus guests hear; Back Channel takes channels off-air. (Connecting Callers › Using Mixer Actions) | Either left active when recording starts. | warning | unmapped |

## 6. Processing

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| P1 | Processing can go on **any channel except the SMART pads**, including USB and Bluetooth. (On-board Processing › Accessing Audio Processing) | **See [open question Q1](#open-questions).** Don't flag "processing on" for the pads channel until it's resolved. | info | `channelBypassProcessing` (known) |
| P2 | VoxLab's Depth / Sparkle / Punch each move several processors; **Punch also moves the noise gate**. Fine-tune in Advanced afterwards. (On-board Processing › VoxLab, Pro Tip) | When reporting gate settings, mention they may come from Punch. | info | |
| P3 | Uses RØDE gives for each processor: **compressor** evens levels; **EQ** is 3-band parametric; **de-esser** tames "s" sounds; **aural exciter** adds high-end detail; **noise gate** cuts background noise in untreated rooms; **Big Bottom** adds low-end depth; **high-pass filter** cuts low rumble or tightens a muddy voice. (On-board Processing › Understanding the APHEX Processing) | Citation for `voice-mic-hpf-off` (HPF reduces background noise and muddiness). RØDE doesn't say "always on", so keep it a **tip**. | tip | HPF, gate, comp, de-esser, EQ, Aphex flags (known) |
| P4 | Start from the presets **Neutral**, **Podcast Studio** or **Broadcast**, then tweak. (Get Started › Using Microphone Presets; On-board Processing › Presets) | Heavily stacked processing on a voice channel: suggest resetting from a preset. | tip | preset id: unmapped |
| P5 | The **Compellor** master compressor glues the mix, but only on outputs set to **Main Mix**, not Custom. (On-board Processing › Compellor) | Compellor on while the recording or stream output is Custom: it isn't applied there. | warning | Compellor flag on master (known) |
| P6 | **Output delay** (up to 2 s) syncs audio to video. It hits every Main Mix output, and **analog outputs (headphones, monitors) can't be excluded**. To exclude USB/Bluetooth, use a Custom mix. (On-board Processing › Output Delay) | Delay > 0 on a podcast or call profile: hosts hear themselves late and callers hear a delay. | warning | master delay (known) |
| P7 | Channel **effects** (reverb, echo) can be always on, like processing. (On-board Processing › Channel Effects) | `voice-effect-on-in-use-channel`. | tip | effects slots (known) |

## 7. Monitoring (headphones and speakers)

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| H1 | **Start headphone levels low**, then bring them up. (Get Started › Adjusting Headphone Levels, Pro Tip) | Pre-show reminder. | info | |
| H2 | Set the **headphone type** (high or low sensitivity) so levels behave consistently. (Get Started › Adjusting Headphone Levels) | Report the setting; ask if it matches the headphones. | tip | unmapped |
| H3 | Use **balanced TRS cables** for monitors to avoid noise. (Get Started › Connecting Speakers, Pro Tip) | Troubleshooting step for monitor hum. | info | |
| H4 | **Auto-mute monitor output** mutes speakers when a mic fader is up, to prevent feedback. **Auto-mute Bluetooth output** does the same for Bluetooth. (Get Started › Monitor Output Settings) | Monitors in use alongside open mics, with auto-mute off. | warning | unmapped |
| H5 | **Fixed output level** sets the monitor outs to line level, for feeding outboard gear, not speakers. (Get Started › Monitor Output Settings) | Fixed level on while the user drives speakers: the volume knob won't work. | tip | monitor fixed-level flag (known on Duo) |
| H6 | Duo: the headset output shares **Headphone 1's** mix and level knob. (Duo Get Started › Connecting a Headset; Channels and Outputs › Understanding the Outputs) | Explain why the headset and Headphone 1 move together. | info | |

## 8. Recording

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| E1 | Use a **microSDHC/SDXC card or USB-C drive rated ≥ 100 MB/s**; unbranded or slow media can glitch. (Recording › Connecting a MicroSD Card / USB Storage) | Can't read the card's speed; remind the user if recording glitches. | info | |
| E2 | An unformatted card triggers a format prompt, and **formatting erases everything**. (Recording › Formatting) | Never automate this: format/erase is on our denylist (CLAUDE.md rule 5). | info | denylisted |
| E3 | **REC** is green when media is ready, red while recording, orange when paused. Default mode is *press to pause*, hold to stop; it can be swapped to *press to stop*. Minimum take is 3 s. (Recording › Starting and Stopping) | Report the REC mode so a short press doesn't surprise the user. No media mounted is a blocker for an on-board recording profile. | blocker (no media) / info | recorder state (known) |
| E4 | Turn on **multitrack** to edit tracks separately in post (off by default). **Pre-fader** records each track at unity whatever the fader; **post-fader** follows the fader (a track faded down records silence). The stereo mix always follows the faders. (Recording › Activating Multitrack Recording) | Post-fader multitrack with an in-use channel faded down to 0. | warning | multitrack mode (known on Duo) |
| E5 | In multitrack you can **bypass processing** to record raw tracks; the mix still has processing. **Duo: pre-fader multitrack only** (recording page). (Recording › Bypassing Processing) | Editing-in-post profile with processing baked into tracks: suggest a raw copy. On Duo, flag "bypass on but post-fader", since it may not apply. | tip | recording bypass flag (known on Duo) |
| E6 | Tap the timer to drop **markers** while recording. (Recording › Placing Markers) | Tip only. | tip | |
| E7 | Record to a computer with the **Main** device on **USB 1**. It's the only device with multitrack; USB 2 and Chat are stereo only. (Recording › Selecting the Main USB Device) | DAW profile on USB 2. | tip | |
| E8 | Turn **multitrack off** for apps that can't pick channels (Ecamm Live mixes all channels together) and for browser streaming on Windows (restream.io). (USB Connections › USB Main) | Streaming profile with USB multitrack on. | warning | USB multitrack mode (known on Duo) |
| E9 | The REC button doesn't start a DAW by default; map **MIDI CC 17, channel 1** to record if you want it to. (Recording › Using the REC Button…) | Tip for DAW users. | info | |
| E10 | Opening the **playback** screen mutes all other audio. (Recording › Listening to your Recordings) | Explain a sudden "everything went silent". | info | |

## 9. SMART pads

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| S1 | Loading or exporting pad sounds puts the console in **Transfer Mode**: audio stops. Don't do it while recording or streaming. (SMART Pads › Connecting to the RØDECaster App) | Never suggest pad transfers mid-show. | info | |
| S2 | Pads accept **MP3 or WAV** only; 4 GB internal storage. (SMART Pads) | | info | |
| S3 | Before recording audio onto a pad, **set faders and processing first**: the pad records the whole mix except the pads. (SMART Pads › Recording Audio Directly to a Sound Pad) | | tip | |
| S4 | An **FX pad targets one mic channel** (since Pro II fw 1.1.1); set up one pad per mic. (SMART Pads › Setting up an FX Pad) | | info | |
| S5 | **Ducking**, and Fade with *Exclude Host*, treat **mic channel 1 as the host**. (SMART Pads › Mixer Actions) | Ducking/fade pads configured while the host isn't on channel 1. Also backs up L3: the host belongs on input 1 and headphone 1. | tip | strip source (known) |
| S6 | **Censor** mutes all channels while it plays. (SMART Pads › Mixer Actions) | Censor pad latched on at recording start. | warning | unmapped |

## 10. Power, firmware and shows

| # | RØDE recommends | Check | Sev | Property |
|---|---|---|---|---|
| F1 | Use the supplied PSU, or a **USB-C PD power bank of at least 30 W (15 V, 2 A)**. Roughly 1 hour per 10 Wh; screen brightness, LEDs, USB and phantom power affect it. The console shows a warning screen when power is short. (Get Started › Powering) | Troubleshooting for battery use. | info | |
| F2 | **Keep firmware up to date**; settings survive an update. Update on the console (Wi-Fi or Ethernet) or with the RØDECaster App. (Updating Firmware) | Report the firmware; compare it with `firmware_tested`. Never trigger an update ourselves (CLAUDE.md rules 1 and 5). | info | firmware (known, `get_status`) |
| F3 | Beta firmware is opt-in; going back to stable needs a factory reset from the RØDECaster App. (Updating Firmware › Beta Mode) | A beta firmware string → `firmware-untested` warning. | warning | |
| F4 | **Export a Show** (all settings) to microSD or a drive before big changes, and keep one per show or per creator. (Get Started › Saving and Exporting Settings as a Show) | Recommend before applying several checkup fixes. Export is the user's job on the console; show-delete is denylisted. | tip | |
| F5 | A **factory reset** erases all configuration; export a Show first. (Get Started › Factory Reset) | Never automated (denylisted). Only point the user to it with that warning. | info | denylisted |

## Open questions

These came up while comparing the guides with our Duo dumps. Each one needs a
desk check before a rule depends on it.

- **Q1. Processing on the SMART pads channel.** The guides say pads can't take
  processing, yet our Duo fw 1.7.7 dump shows the pads strip with gate,
  compressor, de-esser and Aphex enabled (finding 1 in the
  [health-check example](../examples/duo-health-check/README.md)). Either that
  strip isn't the pads, or the flags exist but the console ignores them on pads.
  Until a Duo desk check settles it (listen to a pad with processing toggled),
  no rule should flag "processing on the pads channel", and the example's
  finding 1 should carry a caveat.
- **Q2. Strip order vs fader numbers.** RØDE's default Duo layout puts Bluetooth
  on fader 3 and pads on fader 4; our dump labels strip 3 as pads and strip 7 as
  Bluetooth. Strip `Channel N` and the fader numbers may not match. Map them
  before any rule mentions a fader number.
- **Q3. Duo multitrack channel count.** The guide says 15 channels on one page
  and 16 on another. Count the USB device's channels on hardware.
- **Q4. Duo "bypass processing" scope.** Is it really pre-fader only on the Duo,
  as the recording page says? Check `recording bypass` together with the
  multitrack mode on the Duo.
- **Q5. Unity on the 0–127 scale.** G2 needs the `mixLevelWithAnchor` value
  that matches the white unity mark. Read it with a fader set exactly to the mark.

## Mapping to the first rule set

How the [checkup design's](../specs/2026-11-27-console-checkup-design.md#first-rule-set)
rules line up with this document, and suggested additions.

| Rule id | Status | RØDE source (this doc) |
|---|---|---|
| `in-use-channel-muted` | in design | L1 |
| `unused-channel-live` | in design | R1 (everything goes to every output by default) |
| `processing-bypassed` | in design | P1, P3 |
| `voice-mic-hpf-off` | in design; needed a RØDE citation | **P3** (keep it a tip) |
| `voice-effect-on-in-use-channel` | in design | P7 |
| `firmware-untested` | in design | F2, F3 |
| `phantom-mismatch` | proposed | M1 |
| `call-output-not-mix-minus` | proposed | R2, R3 |
| `compellor-on-custom-output` | proposed | P5 |
| `output-delay-on-podcast` | proposed | P6 |
| `post-fader-multitrack-silent-track` | proposed | E4 |
| `usb-multitrack-for-streaming` | proposed | E8 |
| `multiple-listen-engaged` | proposed; listen state unmapped | L2 |
| `host-not-on-channel-1` | proposed | L3, S5 |
| `no-recording-media` | proposed | E3 |
| `monitor-auto-mute-off` | proposed; property unmapped | H4 |
