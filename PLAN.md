# rodecaster-mcp — Project Plan

An unofficial, open-source MCP server for the **RØDECaster Duo**. It lets an AI assistant read and control the console: mutes, levels, routing, processing, SMART pads and recorder state.

Status: **PLANNING** · Created 2026-11-25 · Owner: Scott Sauer (github.com/scottdsauer)

---

## 1. Research findings

### 1.1 There is no official API and no developer key
- RØDE does not publish a host API, an SDK or a documented control protocol for the RØDECaster Pro II or Duo. Third-party integrations reach the console in one of two ways:
  - **MIDI Control mode** (official). It is enabled on the touchscreen or in the RØDECaster App, and the Stream Deck integrations use it. It is limited to mutes, faders and pads.
  - **The vendor USB HID protocol** (unofficial, reverse-engineered). This is the same channel RØDE Central / the RØDECaster App uses.
- **No developer key or token exists to apply for.** Everything below talks to the device locally over USB, with no cloud involved.
- Consequence: the protocol is empirical. **A firmware update can move object IDs or change behaviour without notice.** The project has to discover the layout at runtime and must not hard-code a table.

### 1.2 Prior art (all for the Pro II, all MIT)
| Project | Lang | What it is | Duo? |
|---|---|---|---|
| [seanheiney/rodey](https://github.com/seanheiney/rodey) (+ fork lukasmk87/rodey) | Python | Library, CLI and **MCP server** (`get_property`, `set_property` with verify, `list_properties`, `list_known_objects`, `watch_changes`). Has the best protocol doc ([PROTOCOL.md](https://github.com/seanheiney/rodey/blob/main/docs/PROTOCOL.md)). Tested on FW 1.7.3, macOS Apple Silicon. | Not mentioned |
| [gcdkgrnvle/companion-module-rode-rodecaster2](https://github.com/gcdkgrnvle/companion-module-rode-rodecaster2) | JS / node-hid | Bitfocus Companion module: mutes, cue, levels, record, SMART pads, monitor, FX. **Discovers the layout at runtime.** | "untested" |
| [x1h0/rcp2-cli](https://github.com/x1h0/rcp2-cli) / jnbr/rcp2-cli | Rust | CLI/TUI. FW 1.7.3–1.7.7. Based on JUCE ValueTreeSynchroniser. | Pro II only |
| [ernestoacostame/CasterManager](https://github.com/ernestoacostame/CasterManager) | PyQt6 + Rust | Linux desktop manager on top of rcp2-cli. | Listed "Yes" (no test evidence) |
| RitzOli/companion-module-rode-rodecaster-pro2 | JS | Companion module, HID + MIDI | Pro II |
| Jordan-Milner/rodecaster-control, parzival-space/rodecaster-utility | Python | Early-stage Linux tools | Pro II |

**Gap this project fills:** no project has verified the Duo on real hardware, and the only MCP server (rodey) is Pro II-only and exposes raw property get/set. Our version is a **Duo-verified MCP server with task-level tools** (for example `mute_channel("Mic 1")` rather than `set_property(0x1C, "channelOutputMute", false)`).

### 1.3 Protocol summary (from rodey and gcdkgrnvle; to be re-verified on the Duo)
- USB vendor HID on **interface 9**, usage page `0xFF00`, usage 1.
- Report IDs:
  - 1 = host→device mode command (63 B)
  - 2 = device→host response (63 B)
  - 3 = host→device property write / session (255 B)
  - 4 = device→host notifications and state dump (255 B)
- Handshake:
  - Report 1 `0x4E` ('N'), then report 2 ACKs with `'A' + product name`. **H1 (fw 1.7.7): report 1 is not needed and is never sent**; x1h0 never sends it either, and no ACK arrives (H2).
  - Then report 3 `04 00 00 00 AD 10 A7 B0`. **Without it, writes are silently ignored.**
- **Corrected 2026-11-25:** the framing is standard JUCE ValueTreeSynchroniser (see docs/research/PRIOR-ART-NOTES.md §3.3–3.4).
  - Address = change type, path depth, then child indexes, each a JUCE compressed int. Indexes of 256 or more need `02 lo hi`, so rodey's 1-byte "objID" model is too narrow.
  - var tags follow JUCE: `01` int, `02` **true**, `03` **false**, `04` double, `05` string, `06` int64, `07` array, `08` binary, `09` undefined. rodey has true and false swapped.
- Value ranges: faders and pots are u32 0–127. Processing values are f64 0.0–1.0, with unknown mapping to real units.
- Root child indexes:
  - Pro II: channel strips at `0x1C + i`, mix matrix at `0x4C + 13·source + bus`.
  - **Duo (fixture, firmware 1.7.4):** the tree has the same shape as the Pro II (10 CHANNEL, 9 FADER, 4 HEADPHONE, 13 mixes per source). The channel base is 28 (0x1C), the same as the Pro II, but the mix base is **62**. Indexes are discovered at runtime, never hard-coded.
- Quirks:
  - ~~`channelOutputMute = false` means MUTED (inverted)~~ **DISPUTED (2026-11-25):** rodey swaps the JUCE bool tags (`T_FALSE=0x02, T_TRUE=0x03`, rodey protocol.py:120). In JUCE `0x02`=true and `0x03`=false, and Yeradon, gcdkgrnvle, x1h0 and RitzOli all write `true` to mute. The likely truth is **`true` = muted, not inverted**. To be confirmed by hardware checklist H3. See docs/research/PRIOR-ART-NOTES.md.
  - The state dump must be drained immediately. A pause of ~300 ms loses the head of the tree.
  - hidapi opens the device exclusively, so only one handle is allowed at a time.
  - Physical faders are not motorised, so fader-position writes are refused.

### 1.4 Safety hazards found in prior art (these become hard guardrails)

> Updated 2026-11-25 with Phase 1 research (docs/research/PRIOR-ART-NOTES.md §7):
> - Firmware updates can also be triggered by ordinary property writes (`downloadInitiateRequested`, `updateInitiateRequested`, `updateRebootRequested`), so deny those too.
> - Deny `systemChannelSelected` outright, not just the 0xFF value.
> - x1h0/rcp2-cli never sends report 1. If the Duo full-syncs with session-open alone (H1), we never send report 1 at all.
1. **Report 1 is never sent** (the outbound guard refuses every report-1 write).
   - `0x4D` ('M') enters firmware-update mode (the screen goes dark).
   - `0x55` ('U') **triggers a firmware flash**. At least one popular project wrongly "pings" with `0x55`.
2. **Never write to guessed object IDs.** Sweeping `noiseGateOn` across objIDs 0x1C–0x33 *permanently* added that property to objects that never had it.
3. `systemChannelSelected = 0xFF` restarted a console.
4. Device reset, SD erase, firmware flash and show delete properties must be denied.
5. **Freeze risk.** The firmware sends notifications with a blocking write. If nothing drains the input reports, the physical controls freeze until the cable is replugged. This is seen on Linux, and we will assume it can happen on macOS too. **The transport must always keep reading.**

### 1.5 What's different about the Duo
| | Duo | Pro II |
|---|---|---|
| Physical faders | 4 | 6 |
| Virtual faders | 3 (RØDE spec) / 2 "software" (CasterManager) | 3 |
| Pots | 2 | 4 |
| Combo XLR/TRS inputs | 2 | 4 |
| 3.5 mm TRRS headset input | **yes** | no |
| Headphone outs / submixes | 2 | 4 |
| SMART pads | 6 per bank (2×3) | 8 per bank (2×4) |
| USB interfaces, Series IV wireless | same | same |
| Firmware | same release train | same |

**Verified on Scott's unit (2026-11-25, `ioreg` / `hidutil`):**
- Device: `RODECaster Duo`, VID `0x19F7`. Composite PID `0x83B5`, `bcdDevice 0x0177` (likely firmware **1.7.7**).
- Vendor HID interface: PID **`0x0093`**, usage page `0xFF00`, usage 1, 256-byte in/out reports. **This is the same transport shape as the Pro II.**
- Note: the PID changes with firmware. Match on VID plus usage page and product name, never on the PID alone.
- Expected differences that we must *discover* rather than assume: channel strip count and objIDs, mix-bus count (which changes the `13·source + bus` stride), the extra TRRS source, 2 headphone buses, 6-pad banks, and the product-name string in the ACK.

---

## 2. Goals and non-goals

**Goals**
1. Use the full MCP surface well: tools, resources, prompts, notifications/subscriptions, elicitation, stdio transport, testing, packaging and registry publishing.
2. Build a safe MCP server, **hardware-verified on both the RØDECaster Duo and the RØDECaster Pro II**, with **task-level tools** and a constrained raw-property escape hatch. (Pro II added 2026-11-27, when Yash Khemani joined with his Pro II.)
3. Publish as an MIT open-source project on GitHub (and PyPI), with docs good enough for others to use and to add more RØDECaster models.

**Non-goals (v1)**
- Firmware updates, show management, SD card file operations, sound-pad sample uploads.
- Audio capture or streaming. The MCP server controls the console only; it does not handle audio.
- Windows support (best effort later; macOS first, Linux second).
- Physical fader positions (not motorised, so read-only).

---

## 3. Architecture

```
┌────────────────────────┐  stdio (JSON-RPC)  ┌─────────────────────────────────────────┐
│ Claude Code / Desktop  │ ◄────────────────► │ rodecaster-mcp                          │
└────────────────────────┘                    │  mcp/      tools · resources · prompts  │
                                              │  domain/   Channel, Bus, Pad, Recorder  │
                                              │            (friendly names ↔ objIDs)    │
                                              │  model/    live state tree (from dump   │
                                              │            + notifications)             │
                                              │  safety/   allowlist · denylist ·       │
                                              │            write-verify · dry-run       │
                                              │  protocol/ frame codec, handshake       │
                                              │  transport/ hidapi + always-on reader   │
                                              └───────────────┬─────────────────────────┘
                                                              │ USB HID (iface 9, 0xFF00)
                                                        RØDECaster Duo
```

**Stack (decided 2026-11-25): Python.**
- Python 3.12, managed by `uv`. The system Python is 3.9, which is too old for the `mcp` package.
- The official `mcp` SDK (FastMCP), `hidapi` (the `hid` binding), and `pydantic` for tool schemas.
- `pytest` + `hypothesis` for tests, `ruff` + `mypy` for linting and typing, `hatchling` for builds.
- Ships via `uvx rodecaster-mcp` (PyPI).
- rodey (Python, MIT) is the closest reference. We write our own code with credit, porting rather than copying.

**Key design rules**
- One long-lived device session owned by the server. The reader loop **never stops draining** reports.
- The state tree is built from the full dump at connect and kept current by notifications. Reads come from the cache; writes go to the device and are **verified by re-sync + diff**. The device does not echo writes to the handle that made them (rodey, gcdkgrnvle), so verification means resending session-open, re-draining the dump, and checking the target changed and nothing else did.
- **Writes are allowlisted.** Only `(objID, property)` pairs that exist in the device's own dump *and* sit on the allowlist can be written. Raw writes to unknown paths are impossible by construction.
- A **dry-run** mode logs encoded frames without sending them. It's the default in tests and is enabled with `RCD_DRY_RUN=1`.
- A **read-only** mode (`RCD_READ_ONLY=1`) registers no mutating tools.
- If the RØDECaster App / RØDE Central already holds the device, the server reports it clearly instead of failing obscurely.

### MCP surface (v1 target)
**Tools**
- `get_status`: model, firmware, connection, recorder state, active show.
- `list_channels`: each strip with name, source (Mic 1/2, Headset, USB 1/2, Bluetooth, Wireless, SMART pads), level, mute, solo/cue.
- `mute_channel` / `unmute_channel`: by friendly name. Polarity is handled internally; see the §1.3 dispute.
- `set_channel_level`: 0–127 or dB if mapped. Only for virtual/USB levels the device accepts; never physical fader positions.
- `get_routing` / `set_routing`: source → output mix (Stream, Headphone 1/2, USB 1/2) on/off.
- `set_processing`: high-pass filter, noise gate, compressor and APHEX on/off plus normalized amounts.
- `trigger_pad` / `list_pads`: for 6-pad banks.
- `recorder`: start / stop / pause / status.
- `get_property` / `set_property` / `list_properties`: the raw escape hatch, read-anywhere and write-allowlist-only.

**Resources**
- `rodecaster://state`: the full state tree as JSON.
- `rodecaster://channels/{name}`
- `rodecaster://protocol`: the discovered object map for this device and firmware.
- Subscriptions push `notifications/resources/updated` when the console changes.

**Prompts:** `podcast-preflight` (check mics are unmuted, levels set, recording armed) and `troubleshoot-audio`.

---

## 4. Phases, agents and checkpoints

Legend: 🤖 = agents run autonomously · 🧑 = needs the device owner (Duo: Scott, Pro II: Yash) for hardware hands, a decision or approval · ✅ = exit criteria

**Two devices (from 2026-11-27).** Phases 1, 3 and 5 now run once per device, each by that device's owner. Software phases are shared. Tasks live in GitHub Issues labeled `duo`, `pro-ii` or `software`.

### Phase 0 — Bootstrap (🤖, ~1 session)
- Create the private GitHub repo `scottdsauer/rodecaster-duo-mcp` and set it up:
  - MIT license
  - README stub with an "unofficial, not affiliated with RØDE" disclaimer
  - CI (GitHub Actions: lint, typecheck, unit tests)
  - CLAUDE.md with the safety rules from §1.4 written in as non-negotiable
- Agent: 1 general-purpose.
- ✅ `uv run pytest` is green in CI; the repo is private.

### Phase 1 — Read-only discovery on the Duo (🤖 + 🧑 checkpoint) — PARTLY DONE 2026-11-25 (see STATUS.md, docs/DUO-PROTOCOL.md)
- A transport spike: open the HID interface, send **session-open only** (H1 showed report 1 isn't needed; it is never sent), drain the full state dump and decode it into a JSON tree. **No report-3 writes except the session-open frame.**
  - Raw captures hold secrets such as the Wi-Fi PSK and are never committed. Only a sanitized structural fixture goes in the repo (`model/sanitize.py`, `fixtures/duo-fw1.7.7/`), with privacy-scan tests.
- Diff the Duo tree against rodey's Pro II object map, then write `docs/DUO-PROTOCOL.md`:
  - strip count and objIDs
  - bus count and stride
  - TRRS source
  - pad banks
  - ~~ACK product string~~ (moot: no ACK arrives, H2; the model comes from `SYSTEM.boardType`)
- Agents:
  - **Protocol agent:** transport and codec, test-driven against rodey's documented frames.
  - **Research agent:** reads rodey, gcdkgrnvle and rcp2-cli source for codec edge cases.
  - They run in parallel; the protocol agent owns the hardware.
- 🧑 Checkpoint:
  - Scott quits the RØDECaster App and confirms the agent may open the device.
  - Scott reviews DUO-PROTOCOL.md, and we decide the write allowlist together.
- ✅ The decoded tree round-trips (decode → encode → identical bytes). The Duo map is documented.

### Phase 1b — Read-only discovery on the Pro II (🤖 + 🧑 Yash)
- Same method as Phase 1, run by Yash's Claude on Yash's machine. Checks are named `P-H<n>`.
- **P-H1 first:** does session-open alone produce a full sync on the Pro II, with no report 1? rodey sends report 1 `N` here. If the Pro II needs it, stop: that is a CLAUDE.md rule 1 change, approved by both Scott and Yash, limited to the single byte `0x4E`.
- Capture a sanitized structure fixture into `fixtures/pro2-fw<version>/` (raw captures stay local) and write `docs/PRO2-PROTOCOL.md`: strip and bus counts, layout start indexes, the second 0xFF00 interface, differences from the Duo and from rodey's map.
- P-H3: mute polarity and the size of the mute cascade on the Pro II.
- ✅ The Pro II tree decodes and round-trips; the fixture is in CI; PRO2-PROTOCOL.md is reviewed by Scott.

### Phase 2d — Multi-device model (🤖)
- Hardware verification keyed by `(model, firmware)`, not a single boolean per allowlist entry. A Duo verification never unlocks a Pro II write, and the reverse.
- The mute cascade size and any other per-model counts come from the device's layout, not constants.
- Device-neutral wording in server instructions, prompts and errors (the model comes from `SYSTEM.boardType`). The repo was renamed to `rodecaster-mcp` on 2026-11-27; the package, command and server were renamed on 2026-11-29.
- Tests run against both fixture sets.
- ✅ Every allowlist entry reports its verification per model; both fixtures pass the full suite.

### Phase 2 — Core library + safety layer (🤖)
- Build the protocol codec, state model, notification handling, friendly-name domain layer and safety layer (allowlist, denylist, dry-run, write-verify).
- Unit tests run against the recorded fixtures with a **mock HID transport**, so there's no hardware in the CI loop.
- The safety layer also needs **property tests**: fuzz the encoder to prove report 1 can never be emitted, and that unknown paths are rejected.
- Agents:
  - **Library agent:** test-driven development, with property tests in `hypothesis`.
  - **Reviewer agent:** a separate code review focused on safety.
- ✅ >90% coverage on `protocol/` and `safety/`; the reviewer has no HIGH findings.

### Phase 3 — First hardware writes (🧑 required, short, once per device)
- Needs Phase 2d first. Each owner runs it on their own console: Scott on the Duo, Yash on the Pro II.
- The owner sits at the console while a scripted smoke test runs with **only the reversible, low-risk writes**: mute and unmute one channel, toggle the HPF on one channel and set it back.
- Each write is verified by re-sync + diff, and the original state is restored at the end.
- ✅ Every write is verified and restored; there are no freezes over 10 minutes of idle connection.

### Phase 4 — MCP server (🤖)
- Wrap the library in the MCP SDK: the tools, resources, subscriptions and prompts from §3.
- Testing:
  - Integration tests use the SDK in-memory client session against the mock transport.
  - Manual testing uses the MCP Inspector (`npx @modelcontextprotocol/inspector uv run rodecaster-mcp`).
  - Then register the server in Claude Code (`claude mcp add rodecaster -- uv run --directory ~/Projects/rodecaster-mcp rodecaster-mcp`).
- Agents:
  - **MCP agent** for the server.
  - **Docs agent** in parallel, writing the README tool reference and a Claude Desktop / Claude Code setup guide.
- ✅ All tools pass integration tests. The Inspector lists the tools, resources and prompts correctly.

### Phase 4c — Console checkup (🤖, fixes need 🧑 per write)
- A read-only `run_checkup(profile)` tool and a `console-checkup` prompt: audit the user's console against a cited, tested rule set for their setup, then apply each fix only after the user agrees, through the existing write tools. Design: `docs/specs/2026-11-27-console-checkup-design.md`.
- ✅ Every rule has a citation and tests; reports are stable on both fixtures; fix status always matches what the writer would allow.

### Phase 5 — Real-world validation (🧑 + 🤖)
- Scott and Yash each run a real session in Claude Code on their own console ("prep for a podcast with a guest on Mic 2", "mute everything but me") and agents fix whatever breaks.
- Also test hot-plug, unplug mid-session, the RØDECaster App conflict, and a firmware-version mismatch warning.
- ✅ A one-week soak with no freezes, no unexpected state changes and no crashes.

### Phase 6 — Publish (🧑 approval, then 🤖)
- 🧑 Scott approves going public. A secret scan of history and the device serial redacted from fixtures come first.
- 🤖 Then:
  - flip the repo to public
  - tag `v0.1.0`
  - publish to PyPI (`uvx rodecaster-mcp`)
  - add a `server.json` and publish to the official MCP Registry
  - optionally submit to awesome-mcp-servers
- The repo is already renamed (`rodecaster-mcp`, 2026-11-27; GitHub redirects the old URL); the package, command and server were renamed on 2026-11-29 (redoing private PR #30), so the PyPI name is `rodecaster-mcp`.
- Rewrite or squash history first: older commits still contain salted hashes from the dropped privacy test (see PR #6, issue #17). Collaborators already have clones of that history, so the rewrite doesn't hide the hashes from them, and it breaks existing clones and branches: coordinate it with Yash and re-clone afterwards.
- Add CONTRIBUTING.md, with a call for testers of other models (Pro II mk1, Caster Pro): the domain layer is device-agnostic, so a new model mostly needs a capability map and a fixture.
- Also offer the Duo findings upstream to rodey and the gcdkgrnvle Companion module as issues or PRs.
- ✅ Public repo, PyPI package, and a registry listing that installs cleanly on a fresh machine.

---

## 5. How agents will work (the autonomy model)
- **There are two orchestrators:** Scott's Claude session and Yash's. Each works from GitHub Issues assigned to its person, owns only its person's device, and coordinates through issues and PR reviews, never through local memory. PLAN.md, CLAUDE.md and STATUS.md are shared and change through PRs.
- **Parallel subagents for independent work**, each with a tight brief and a definition of done:
  - protocol, research, library, MCP, docs and reviewer agents
  - each one in its own git worktree where code overlaps
- **Hardware lock:** only one agent at a time may open the device (hidapi is exclusive). That is always the orchestrator or the named protocol agent, never a parallel fan-out.
- **What agents may do without asking:**
  - write code and tests
  - commit to feature branches and push to the private repo
  - open PRs; merge into `main` once CI is green, the reviewer agent has no HIGH findings, **and the other person has approved**
  - read-only device access after the Phase 1 go-ahead
  - dry-run writes
- **What always stops for the device owner** (Duo: Scott, Pro II: Yash):
  - the first time any property is written to that device model
- **What always stops for Scott and Yash together:**
  - any change to the CLAUDE.md safety rules or the `safety/` package
  - anything touching report 1 or firmware/show/SD properties (never allowed)
- **What always stops for Scott (repo owner):**
  - making the repo public, publishing to PyPI or the registry, posting upstream issues or PRs
  - spending money

## 6. Risks
| Risk | Mitigation |
|---|---|
| Bricking or flash mode via a wrong mode byte | Report 1 never sent; outbound guard refuses it; fuzz-tested; code review |
| Permanent tree pollution from writes to guessed paths | Writes only to paths in the device's own dump **and** on the allowlist |
| Console freeze from an undrained input report | Always-on reader; watchdog; documented replug recovery |
| A firmware update breaks object IDs | Runtime discovery; firmware version stamped in fixtures; warn on an untested version |
| Conflict with the RØDECaster App holding the device | Detect it and give a clear error; document "quit the app first" |
| Legal / trademark | "Unofficial / not affiliated" disclaimer; no RØDE logos; clean-room code (reference the MIT projects with credit, no copied code without attribution) |

## 7. Decisions
1. **Language:** Python — DECIDED 2026-11-25.
2. **Build vs extend:** a new Duo-first project, crediting rodey and offering Duo findings upstream — DECIDED.
3. **Repo name:** `rodecaster-mcp` (renamed from `rodecaster-duo-mcp` on 2026-11-27; package, command and server renamed 2026-11-29).
4. **Hardware-write gate:** the device owner approves the first real write of each property on their model (Duo: Scott, Pro II: Yash) — DECIDED, updated 2026-11-27.
5. **Supported devices:** Duo and Pro II, both hardware-verified — DECIDED 2026-11-27.
6. **Collaboration:** GitHub Issues for tasks, one branch and PR per issue, the other person approves every PR; both approve safety changes — DECIDED 2026-11-27.
7. **Repo/package rename** away from "duo": repo renamed 2026-11-27; package, command and server renamed 2026-11-29 — DONE.
