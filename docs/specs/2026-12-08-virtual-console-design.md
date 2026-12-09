# Virtual console: simulator, live panel and website replay: design

Status: design approved by Scott section by section (2026-12-08); awaiting
his review of this written spec. The tracking issue is filed with the spec PR.
Owner: Scott. Pro II simulation: Yash reviews phase 1.
Builds on `transport/mock.py` (`SimulatedDevice`), the DeviceManager's
`transport_factory`, snapshots (#102) and the voice check (#95).

## Why

You should be able to **see and trust** what an AI does to the things in your
world before you let it touch them, and undo it afterwards.

- **How:** practice on a simulator first; see every change as it happens;
  every change is explained and reversible (snapshots).
- **What:** a virtual RØDECaster plus a live view of what Claude is doing,
  for a simulated or a real console.

Who it is for:

| Audience | Their why |
|---|---|
| Console owners | Let Claude touch the console before a call only if they can see what it did and put it back. |
| Curious, no console | Try it before an AI touches a $500 console. No hardware needed. |
| MCP / agent builders | A reference pattern for hardware MCP servers: simulator first, visible agent actions, read-only mirror, approvals. |
| Scott and Yash | Test each other's console model without owning it. |

"Flashy" is the hook; trust is the reason. The panel therefore leads with
**what Claude changed and why**, and the console graphics are the backdrop.

Why not just the RØDECaster App: the app and this server cannot share the
console (rule 7, H15). Today, while Claude drives the console, there is no
visual of it at all. A panel served by this server's own process can show it.
It also runs without hardware, and shows things the app has no concept of
(Claude's changes and reasons, approvals, snapshots, checkup and voice-check
findings).

## Decisions (brainstorm, 2026-12-08)

1. Audience: both try-it-out users and contributors/CI, **phased**: engine
   and CI first, then the demo.
2. Demo show values: **hand-written** file over the zeroed structure fixture.
   Private by construction. (Every fixture in the repo, including the
   third-party Duo 1.7.4 one, has its values zeroed, so there is no realistic
   value set to start from.)
3. Panel scope: **simulator and a real console, read-only.** No controls; all
   writes go through the MCP safety path.
4. Website: a **replay** of a recorded real Claude session against the
   simulator (static files). A hosted live simulator (visitors bring their own
   Claude as a remote MCP connector) is out of scope; it would need the parked
   scottdsauer.com security fixes first.
5. Panel delivery: **one web component, three wrappers**: localhost tab
   (phase 2), website replay (phase 3), MCP App inline in the chat (phase 4,
   after Claude Desktop support is confirmed; MCP Apps is an official MCP
   extension since 2026-01, SEP-1865, `mcp.server.apps` in the Python SDK).
6. Design: original look, not a clone of RØDE's UI or branding (the project
   is unaffiliated). The panel's visual design and build go to Fable.

## 1. Components

1. **`rodecaster_mcp/simulator/`** (new, shipped in the wheel).
   `SimulatedDevice` moves here from `transport/mock.py`; `MockTransport`
   stays in `transport/` and imports it, so tests are unchanged. Package data:
   the Duo 1.7.7 and Pro II 1.8.0 structure fixtures (zeroed, already public).
   `RCD_SIMULATOR=duo|pro2` makes the DeviceManager use a factory that returns
   `MockTransport(SimulatedDevice(...))` with the late mute-cascade behavior
   (#107) on, like the real Duo 1.7.7. In simulator mode `RCD_DRY_RUN`
   defaults to **off** (writes change the fake console, otherwise the demo
   shows nothing happening); an explicit `RCD_DRY_RUN=1` is still honored.
   The real-console default (dry-run on) is unchanged.
2. **Demo show** (`simulator/shows/meeting.toml`). Hand-written settings in
   friendly names (for example `Channel 1`: muted = false, HPF on, 80 Hz),
   resolved to tree paths by the domain layer. Declares its model and
   firmware, which must match the fixture. Properties it does not name keep
   the fixture's neutral value. Values in physical units are allowed only
   where a hardware-verified unit map exists (HPF frequency today); other
   amounts are on/off only. Phase 1 ships one show, for the Duo. The Pro II
   simulator starts from the fixture's neutral values; a Pro II show is
   Yash's to add later.
3. **View-model builder.** Turns the live tree into a panel view model:
   channels with friendly names and labeled values, never objIDs or raw
   values. Only explicitly mapped fields exist in the output.
4. **Event stream.** Publishes view-model events (section 3) from the
   DeviceManager's change notifications plus activity events from a wrapper
   around each MCP tool call.
5. **Recorder.** Writes the stream with timestamps to a `.jsonl` file.
   Simulator sessions only.
6. **Panel.** A plain-JS web component, no build step, shipped as static
   files. Read-only. Live mode (SSE) and replay mode (file + transport bar).
7. **Local host.** HTTP + SSE server inside the MCP server process. Nothing
   listens until the `open_panel` tool is called; it then starts the server
   and returns the URL. No env flag.
8. **MCP App wrapper** (phase 4). The same component as a `ui://` resource.

## 2. Safety

No CLAUDE.md safety rule changes. Each item below has a test.

- **A. Explicit mode, no mixing.** With `RCD_SIMULATOR` set the server never
  constructs the HID transport and never imports `hid`. Without it, the server
  never falls back to the simulator when no console is found. Status, write
  results and `server_info` carry `simulated: true`; the server instructions
  tell Claude to say so.
- **B. The simulator behaves like the real model.** It reports the fixture's
  model and firmware, so allowlist, denylist, fader refusal, stale-tree
  checks, write tiers and approval prompts run unchanged. Pro II real writes
  are refused, exactly as on hardware. Approval prompts say "simulator";
  nothing about them persists.
- **C. No hardware verification from the simulator.** `verified_on` is a code
  constant changed only by reviewed PRs; a test pins that no simulator code
  path touches it.
- **D. Snapshots stay on their side.** Simulator snapshots are tagged
  `simulated: true` and stored in a `simulated/` subfolder of the snapshot
  directory. `plan_restore` refuses a simulated snapshot on a real console and
  the reverse. (The model/firmware match alone would not catch this, because
  the simulator reports the same model and firmware.) Snapshots taken before
  this change have no tag and count as real.
- **E. Nothing private leaves the Mac.** The view model is privacy by
  construction (decision in section 3); real-console trees also pass through
  the existing snapshot redaction first. The recorder refuses non-simulator
  sessions, because recordings are meant to be published.
- **F. Local host lockdown.** Binds 127.0.0.1 only, random port, an
  unguessable token in the URL, Host header checked (blocks other pages and
  DNS rebinding). No endpoint writes anything.

## 3. Data flow and event stream

```
SimulatedDevice / real console
  -> DeviceManager change notifications
  -> view-model builder -> event stream -> SSE (local panel)
                                        -> recorder (.jsonl, sim only)
                                        -> MCP App (phase 4)
MCP tool wrapper -> activity events ----^
```

Events are JSON lines with `v` (schema version, starting at 1) and `t`
(seconds since session start):

| type | fields |
|---|---|
| `hello` | model, firmware, simulated, show |
| `state` | full view model, `connected`; sent on connect and after any resync |
| `change` | channel, field, from, to, cause (activity id, or null = "changed at the console") |
| `activity` | id, tool, args, reason, outcome (`sent` / `dry_run` / `refused` + why) |
| `snapshot` | `taken` / `restored`, name |
| `approval` | `pending` / `approved` / `declined`, property |

- **Reasons.** Mutating tools and `take_snapshot` get an optional `reason`
  argument that Claude fills in. Without it the feed shows tool and outcome.
- **Causes.** A change is linked to an activity when it lands inside that
  write's verification window; otherwise `cause` is null.
- **Panel layout** (Fable owns the visual design): top bar with model,
  firmware and a large SIMULATED badge when it applies; channel strips (name,
  mute, badges for HPF, gate, compressor, EQ, effects; changed elements flash
  and link to their activity); an activity feed (reasons, refusals,
  approvals); replay mode adds play, pause, scrub and speed.
- A recording is the stream with timestamps, so replay and live share all
  rendering code.

## 4. Error handling

- Demo show errors (unknown name, wrong type, model/firmware mismatch) fail
  at startup and name the offending setting (for example
  `channel[0].processing.reverb`).
- The panel is never on the critical path. Each SSE client has a bounded
  queue and is dropped when it fills; publishing never blocks the
  DeviceManager (the panel's version of rule 3).
- `open_panel` returns a clear error if it cannot bind; other tools are
  unaffected.
- Console unplugged: `state` with `connected: false`; the panel shows a
  disconnected banner, not stale values.
- Replay: a newer schema version shows a plain message; unknown event types
  are ignored.
- Voice check in the simulator before phase 3 returns "not available in the
  simulator yet".

## 5. Testing

| Phase | Tests |
|---|---|
| 1 | MCP integration tests under `RCD_SIMULATOR` for Duo and Pro II; no `hid` import in simulator mode; no fallback without it; cross-restore refused both ways; `verified_on` pinned; every demo show name resolves; new CI job runs the real server over stdio against the simulator and calls `get_status` and `list_channels` through an MCP client. |
| 2 | View-model unit tests incl. mute labels; secrets canary (a planted fake Wi-Fi password and serial in a simulated tree never appear in the stream); event schema validation; SSE tests (token required, Host check, 127.0.0.1 only, a stalled client never blocks); one local (not CI) headless-browser smoke test rendering the panel from a recorded stream. |
| 3 | Recorder refuses non-simulator sessions; replay page loads a known-good recording; the canned voice clip grades as expected. |

## 6. Phases

| Phase | Delivers |
|---|---|
| 1 | Shipped simulator (Duo + Pro II), demo show, safety A–D, CI job. |
| 2 | View model, event stream, `reason` arguments, recorder, panel (Fable), local host, safety E–F. |
| 3 | Canned voice clip for voice check in the simulator; record a real Claude session; website replay page for scottdsauer.com (ask Scott before anything is pushed to the blog). |
| 4 | MCP App wrapper, after Claude Desktop support is confirmed. |

Each phase gets its own plan and PRs.

## Out of scope

- Controls on the panel (any write from the panel).
- A hosted live simulator or remote MCP endpoint.
- Copying values from a real console into a show.
- A clone of RØDE's UI or branding.

## Addendum (2026-12-08): phase 2b, the virtual desk

Scott: "when i said simulator i was thinking virtual 3d rodecaster that you
can click on slide faders etc." Approved: controls act as the simulator's
**physical** controls (option A); a faithful Duo look ("free advertising for
them"), with a text label instead of RØDE's logo artwork and an "unofficial"
tag; **2.5D** (tilted SVG/CSS, no three.js).

- **Desk view.** The panel shows a 2.5D Duo in place of the strip cards: the
  4 physical faders (draggable caps) with their mute buttons, the touchscreen
  area with each strip's processing (tap to toggle), SMART pads, headphone
  knobs and dial (display only). Against a real console it is a read-only
  mirror of the hardware.
- **How a click becomes a hand on the console.** `POST /desk` on the panel
  host exists only in simulator mode (404 otherwise; not wired for a real
  console). It needs the token (`X-Panel-Token` header), the Host check, an
  `Origin` of the panel itself and a JSON body (so other sites can't even
  send it without a refused preflight). A desk action goes to the
  **simulated device**, never through Claude's tools or the SafeWriter: the
  device changes its tree and sends notifications as the firmware does for a
  person (DUO-PROTOCOL §8: `SOLOMUTEBUTTON.mutePressed`, then
  `channelOutputMute` and the linked `mixMute` cascade, then release;
  `FADER.faderLevel` 0-127 and `mixLevelWithAnchor` on the source's linked
  row cells). Claude sees it through its normal tools; the panel shows it
  "at the console" (`cause: null`).
- **Safety F changes** from "GET only" to "GET only, except `POST /desk` in
  simulator mode". No CLAUDE.md rule changes: rule 6 governs what we write to
  real hardware, and Claude still cannot move a fader.
- **Simulated Duo sources** follow H7 (DUO-PROTOCOL §8.1): strips 1-4 carry
  sources 0, 19, 7, 8 (Mic 1, Wireless, USB 1, USB Chat), strip 8 carries 11
  (SMART pads), the rest are unassigned (-1). Source 19's mix row lives in a
  later MIX run (H8 open), so its mute has no cascade in the simulator yet.
- **Contract (v1, additive).** Channel views gain `fader` (physical fader
  number or null), `level` (0-1, `faderLevel/127`, Duo 1.7.7 only, else
  null) and `label` (the H7 source name on the Duo, else null). `change`
  gains field `level`. `hello` gains `desk`: `"interactive"` (simulator),
  `"mirror"` (real Duo 1.7.7) or null.
- **Shows** gain `fader_level` (0-1) per channel.
