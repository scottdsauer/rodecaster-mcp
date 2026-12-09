# Website preview: virtual desk + scripted chat on scottdsauer.com: design

Status: design approved by Scott section by section (2026-12-09); awaiting
his review of this written spec. Tracking issue: #117 (phase 3). Replaces the
"website replay" part of phase 3 in
[`2026-12-08-virtual-console-design.md`](2026-12-08-virtual-console-design.md).

## 0. Why, and what changed

There are now **two simulators** for two audiences:

1. **Local, inside the MCP** (phases 1, 2, 2b, merged): `RCD_SIMULATOR=duo`,
   real Claude making real tool calls, live panel in a browser tab.
2. **Website preview** (this spec): a "try before you install" page at
   `scottdsauer.com/try/rodecaster/` for people who have neither the console
   nor the MCP.

The 12/8 spec planned the website as a passive replay of a recorded session.
Scott (12/9): visitors should be able to *type*, not just watch or move
sliders. Testing the local panel showed why: without the chat beside it, the
panel reads as "a page where I click buttons". The website has to put the
"you ask, Claude acts" half on screen itself.

Decisions (one question each):

| Question | Picked |
|---|---|
| What answers the chat? | **Scripted, fully static**: an intent matcher in the browser. No API, no cost, no abuse surface. Labelled as simulated. |
| How much does it understand? | **Exactly the real MCP tools and refusals**, nothing aspirational. |
| Where does it live? | **Its own page**, `scottdsauer.com/try/rodecaster/`, linked from posts and the README. |
| Visitor feedback form? | **Dropped** (too complex: needs a backend). |
| How is it built? | **A small JS engine that speaks the panel's event format** (schema v1), reusing `panel.js` + `desk.js`. Not Pyodide (10-15 MB), not pre-recorded answers (state explosion). |

Out of scope: real Claude on the site, voice check on the site, storing
anything a visitor types, Pro II on the site. (The canned voice clip for the
*local* simulator stays a separate phase 3 item.)

## 1. Components

```
scottdsauer.com/try/rodecaster/
┌──────────────────────────────┬─────────────────────────────┐
│  CHAT  (new)                 │  PANEL  (existing)          │
│  "mute my mic"               │  activity feed │ virtual desk│
│   ↳ tool card: mute_channel  │                │             │
│  [chips: status · snapshot…] │                │             │
└──────────────┬───────────────┴──────▲──────────┬───────────┘
               │ request              │ events   │ desk clicks
               ▼                      │          ▼
        ┌─────────────────────────────┴─────────────────┐
        │  DEMO ENGINE  (new, plain JS, no network)     │
        └───────────────────────────────────────────────┘
```

All code lives in the public repo under `web/` (MIT). The blog vendors a
pinned build.

1. **`web/engine.js`: demo engine.** It holds the console as the panel view
   model (the `state` event's channel views) and starts from the same demo
   show as the Python simulator (`simulator/shows/duo-meeting.toml`), exported
   to JSON at build time so there's a single source. It exposes the real tool
   names: `get_status`, `list_channels`, `mute_channel`, `unmute_channel`,
   `set_processing`, `take_snapshot`, `diff_snapshot`, `plan_restore`,
   `restore_snapshot`, `run_checkup`. Results are shaped like the real
   server's (the subset of fields the chat shows). It emits `hello`, `state`,
   `change` and `activity` events per `docs/panel-events.md`, and accepts
   desk actions with the same body as `POST /desk`. It has no DOM and no
   network, and it runs under Node.
2. **`web/intents.js`: the scripted assistant.** Text in, a plan out (zero or
   more tool calls, the reply text and follow-up chips). Pure functions.
3. **`web/chat.js`: chat window.** Messages, a collapsible tool-call card per
   call (name, args, result, "simulated" tag), suggestion chips under an
   empty input, and a Reset button.
4. **Panel changes.** A third mode, `?demo`, beside `live` (`?token=`) and
   `replay` (`?replay=`). Events come from the engine instead of
   `EventSource`, and desk clicks call the engine instead of `fetch("desk")`.
   The desk runs in `interactive` mode. Live and replay behaviour is
   unchanged.
5. **Fidelity test** (section 5).
6. **Blog page.** `pages/try/rodecaster/` in the blog repo: the vendored
   build, plus a short intro (what this is, "scripted preview, the real thing
   runs on your machine with Claude", the install command, links to the
   posts).

## 2. Behaviour

### Starting state (the demo meeting show)

| Strip | Source (H7 wiring) | Starting state |
|---|---|---|
| Channel 1 | Mic 1 | fader 75%, HPF 80 Hz, gate, compressor, de-esser on |
| Channel 2 | Wireless | muted, fader down |
| Channel 3 | USB 1 (computer audio) | fader 40%, no processing |
| Channel 4 | USB Chat (the call) | fader 65% |

### Intents

Channels resolve by number ("channel 4", "4") or by name: "my mic"/"mic 1"
→ 1, "the wireless" → 2, "computer audio"/"usb 1" → 3, "the call"/"usb chat"
→ 4, "master" → the master strip.

| Visitor types (examples) | Tool call(s) | Notes |
|---|---|---|
| "status", "what's connected?" | `get_status` | "Simulated Duo, firmware 1.7.7" |
| "show my channels", "what's muted?" | `list_channels` | reply is a short table |
| "mute my mic", "unmute channel 4" | `mute_channel` / `unmute_channel` | already-muted → noop, said plainly |
| "mute the wireless" | `mute_channel` → **refused** | unmapped mix row (#45/H8): "press its mute on the desk" |
| "mute master" | `mute_channel` → **refused** | master strip mute is refused |
| "turn off the high-pass on my mic" | `set_processing(hpf, false)` | |
| "turn off the gate / compressor / EQ" | `set_processing` → **refused** | tier 2, not desk-verified |
| "take a snapshot", "save this as before call" | `take_snapshot(label)` | |
| "what changed?" | `diff_snapshot` | includes changes made by hand on the desk |
| "undo", "put it back" | `plan_restore` → show plan → "go ahead?" → `restore_snapshot` on yes | mirrors the real approval step; no snapshot → offer to take one |
| "check my setup for a call" | `run_checkup(profile={show_type: "call_in", Ch1 host, Ch2 not in use, Ch3 computer audio, Ch4 the call})` | the four console rules ported from `checkup/console_rules.py`, with their real titles, reasons and citations (exported, not retyped) |
| "turn up the call", "set my mic to 50%" | none | faders aren't motorised (rule 6): "drag fader 4 yourself" |
| anything else | none | honest fallback + chips |

Fallback text: "I'm a scripted preview and only know what the real MCP can
do. Try one of these:" followed by chips.

Default chips: *What's connected?* · *Take a snapshot* · *Mute my mic* ·
*What changed?* · *Check my setup for a call*.

### One request, end to end

1. The visitor types "mute my mic".
2. `intents.js` returns `mute_channel("Channel 1", reason="you asked to mute your mic")`.
3. The chat shows the assistant's line and a tool card (running).
4. After about 400 ms, `engine.js` applies the call and emits `activity` start, `change`, `activity` end.
5. The panel feed shows the call in violet and the desk's mute lights.
6. The card fills in the result.

Desk clicks go straight to the engine and show in teal "at the console". The
assistant doesn't comment unless asked, but "what changed?" includes them.

**Reset** restores the demo show, clears the chat and snapshots. State lives
only in the tab, and a reload starts fresh.

## 3. Honesty and safety

- **Labels.** A permanent banner: "Scripted preview: no AI, no console."
  Every tool card is tagged "simulated". The desk keeps "UNOFFICIAL ·
  VIRTUAL".
- **Not presented as Claude.** The persona is "Preview assistant
  (scripted)". The intro says it mimics what Claude does with the real MCP.
- **Only real behaviour.** Every tool and refusal shown matches the real
  server (the fidelity test enforces it), and the assistant never improvises
  a capability.
- **No network after load.** No `fetch`, `XMLHttpRequest`, `EventSource`,
  `WebSocket` or `sendBeacon` in `engine.js`, `intents.js` or `chat.js`. A
  test greps for them and fails the build.
- **Typed text** is never stored or sent. It's rendered with `textContent`
  only (never `innerHTML`).
- **No hardware path.** The web build contains no Python and no transport.
  It's static files served by the blog's existing Caddy + Cloudflare setup:
  no new endpoint, so the parked scottdsauer.com security audit is not a
  blocker.

## 4. Error handling

- **JavaScript off:** `<noscript>` with the install command and a screenshot.
- **Engine throws on a request:** the chat says "Something broke in the
  preview. Press Reset." and logs to the console. A call builds its new state
  and swaps it in only on success (all-or-nothing, like the local desk), so a
  failure never leaves the desk half-changed.
- **Phones:** the chat stacks above the desk, the desk scales to its projected
  width, and tap targets are at least 44 px.
- **Unknown or newer event schema:** handled by the panel's existing rules
  (a newer `v` shows a plain message, unknown types are ignored).

## 5. Testing

In the rodecaster-mcp repo. All but the browser smoke run in CI on ubuntu +
macOS (adds `actions/setup-node`; no npm dependencies, `node --test` only):

| Test | What it proves |
|---|---|
| intents table | each example phrasing → the expected tool call(s) or refusal; channel name resolution; fallback |
| engine unit | each tool, each refusal, noop mute, snapshot/diff (incl. hand changes)/plan/restore, desk actions, reset, all-or-nothing on a thrown error |
| **fidelity** | `scripts/web_golden.py` drives the real Python simulator through a fixed scenario and writes `web/test/golden.jsonl`; the Node test runs the same scenario through `engine.js` and compares `state`/`change` events and activity outcomes (timestamps and ids normalized). A pytest fails if the golden is stale. |
| no-network | grep guard (section 3) |
| browser smoke (local, not CI, like phase 2) | headless Chrome loads `?demo`, types "mute my mic", checks the desk mute is lit; clicks use real pointer events, not `.click()` (lesson from PR #121) |

Fidelity scenario: get_status → take_snapshot → mute Ch1 → hand-press Ch2
mute → HPF off Ch1 → mute master (refused) → EQ off Ch1 (refused) →
diff_snapshot → plan_restore → restore_snapshot.

## 6. Build and rollout

- `web/` builds to `dist/try-rodecaster/`: plain files, no bundler, with the
  panel's JS and CSS and the demo show JSON copied in.
- The release workflow attaches `try-rodecaster.zip` to the GitHub release.
- Blog repo: `tools/vendor_rodecaster_demo.py <tag>` fetches that zip into
  `pages/try/rodecaster/`. The page uses the blog template around the
  full-width app.
- **Publishing gate:** Claude builds and commits locally and shows Scott the
  page on localhost. Nothing is pushed to the blog's `main` without his
  go-ahead.

Division of labour: Fable designs the chat window's look to match the panel
(violet = Claude/assistant, teal = by hand, amber = safety layer). Claude
(Opus) builds the engine, intents, panel mode and tests.

| Step | Where | Contents |
|---|---|---|
| 1 | rodecaster-mcp PR | engine, intents, chat, `?demo` mode, golden script, tests, CI |
| 2 | release 0.4.0 | ships the local simulator; attaches `try-rodecaster.zip` |
| 3 | blog | vendor script + `/try/rodecaster/` page (ask before push); later, links from post 3 |
