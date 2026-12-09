# Website preview (virtual console phase 3): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a static page (`dist/try-rodecaster/`, later served at
`scottdsauer.com/try/rodecaster/`) where a visitor types requests into a
scripted chat and watches simulated MCP tool calls drive the virtual desk,
with every tool result and refusal matching the real server.

**Architecture:** `scripts/web_golden.py` drives the real Python simulator
and exports two files: `web/data/demo.json` (the starting console, the
checkup rule texts) and `web/test/golden.jsonl` (a normalized event stream
for a fixed scenario). `web/engine.js` is a DOM-free, network-free engine
that holds the panel view model and emits panel events (schema v1).
`web/intents.js` turns text into tool calls and replies. `web/chat.js` is
the chat window. `panel.js` gains a `?demo` mode fed by the engine. A Node
fidelity test replays the golden scenario through the engine and requires
identical outcomes and changes.

**Tech Stack:** plain JS (ES2022, no build step, no npm dependencies),
`node --test` (Node ≥ 20 in CI), Python 3.12 + the existing server for
exports.

Spec: `docs/specs/2026-12-09-website-preview-design.md`. Issue #117 (phase 3).
Branch: `scott/web-preview-spec` in worktree `~/Projects/rcd-web`.

## Global Constraints

- No new Python runtime dependencies; no npm dependencies at all (`node --test` and `node:assert` only).
- No edits under `src/rodecaster_mcp/safety/`; no CLAUDE.md safety-rule changes.
- `web/engine.js`, `web/intents.js`, `web/chat.js` never use `fetch`, `XMLHttpRequest`, `EventSource`, `WebSocket` or `sendBeacon` (a test greps for them).
- Visitor text is only ever rendered with `textContent`, never `innerHTML`.
- Event schema `v: 1`, exactly as `docs/panel-events.md`; the engine emits `hello`, `state`, `change`, `activity`, `snapshot`.
- The assistant is labelled "Preview assistant (scripted)", never "Claude"; banner text "Scripted preview: no AI, no console."; every tool card tagged "simulated".
- Engine values come from `web/data/demo.json` (generated). Never hand-type console values or rule texts in JS.
- `panel.js` live and replay modes must behave exactly as before.
- JS files are browser scripts that also load in Node: wrap in an IIFE that assigns `module.exports` when defined, else a `window.*` global (pattern below).
- Gates before each commit: `uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest -q && node --test web/test/`.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Reference: facts from the real server (probed 2026-12-09, Duo sim, demo show)

Starting channels (from the `state` event):

| name | muted | label | fader | level | hpf_hz | processing on |
|---|---|---|---|---|---|---|
| Channel 1 | false | Mic 1 | 1 | 0.748 | 80.0 | hpf, noise_gate, compressor, deesser |
| Channel 2 | true | Wireless | 2 | 0.0 | 20.0 | — |
| Channel 3 | false | USB 1 | 3 | 0.402 | 20.0 | — |
| Channel 4 | false | USB Chat | 4 | 0.654 | 20.0 | — |
| Channel 5–7 | false | null (unassigned, input source -1) | null | null | 20.0 | — |
| Channel 8 | false | SMART Pads | null | null | 20.0 | — |
| Channel 9 | false | master (`master: true`) | null | null | 20.0 | — |

Refusal texts (the MCP prefix "Error executing tool X: " stripped, as the panel does):

- master: `write refused [invalid_value]: the last CHANNEL is the master strip; strip mutes cover strips 0..n-2 only`
- Channel 2 mute/unmute: `write refused [invalid_value]: source 19's mix row is not mapped yet (only sources 0..11 are), so this mute's side effects can't be verified; refused before sending (#45, H8)`
- tier 2: `write refused [tier]: CHANNEL.<prop> is tier 2` with prop `noiseGateOn`, `compressorOn`, `deesserOn`, `aphexOn`, `eqOn`, `channelBypassProcessing` (the exporter takes these from `domain.channels.PROCESSORS`; never hand-type them)
- noop mute: `message: "Already muted: nothing was sent."` (unmute: `"Already unmuted: nothing was sent."`)
- write success: `message: "Sent, then verified by resync + diff."`

Event order for a write: `activity start` → `activity end (outcome sent)` → `change` (cause = the activity id).
Desk actions: `change` events with `cause: null`, no activity. Fader: `pos = round(level*127)`, view `level = round(pos/127, 3)`.

## File structure

| File | Responsibility |
|---|---|
| `scripts/web_golden.py` (create) | Run the real simulator; write `web/data/demo.json` and `web/test/golden.jsonl`. `--check` mode compares instead of writing. |
| `tests/test_web_golden.py` (create) | pytest: exported files are current (`--check`). |
| `web/data/demo.json` (generated) | Starting hello + state, unassigned channels, tier map, refusal texts, checkup rule texts, advice, default checkup profile. |
| `web/test/golden.jsonl` (generated) | Normalized events + selected results for the fidelity scenario. |
| `web/engine.js` (create) | `createEngine(data, opts)`: state, tools, refusals, desk, snapshots, checkup, events. |
| `web/intents.js` (create) | `parse(text)` (pure) and `createAssistant(engine)` (conversation, replies, chips, restore confirmation). |
| `web/chat.js` + `web/chat.css` (create) | `<rodecaster-chat>` custom element. |
| `web/start.js`, `web/boot.js` (create) | Create the engine before the panel loads; wire chat, assistant, panel and Reset. |
| `web/index.html` (create) | The page: banner, chat + panel, Reset, noscript. |
| `web/test/*.test.mjs` (create) | engine, intents, fidelity, no-network tests. |
| `src/rodecaster_mcp/panel/static/panel.js` (modify) | `?demo` mode: events from `window.rodecasterDemo`, desk → engine. |
| `scripts/build_web.py` (create) | Assemble `dist/try-rodecaster/` (+ `try-rodecaster.zip`). |
| `tests/test_build_web.py` (create) | The build contains the expected files and no Python. |
| `.github/workflows/ci.yml` (modify) | setup-node + `node --test web/test/` + golden check (pytest covers it). |
| `.github/workflows/release.yml` (modify) | Build the zip and attach it to the GitHub release. |
| `docs/panel-events.md`, `README.md`, `STATUS.md`, `CLAUDE.md` layout (modify) | Docs. |

Browser-script wrapper used by every `web/*.js` file:

```js
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.RodecasterDemo = Object.assign(root.RodecasterDemo || {}, api);
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";
  // ...
  return { /* exports */ };
});
```

---

### Task 1: Exporter and golden stream

**Files:**
- Create: `scripts/web_golden.py`, `tests/test_web_golden.py`
- Generated: `web/data/demo.json`, `web/test/golden.jsonl`

**Interfaces:**
- Produces `web/data/demo.json`:

```json
{
  "schema": 1,
  "hello": {"v": 1, "type": "hello", "model": "RØDECaster Duo", "firmware": "1.7.7", "simulated": true, "desk": "interactive", "show": "meeting", "server_version": "<__version__>"},
  "channels": [ /* the state event's channel views, verbatim */ ],
  "unassigned": ["Channel 5", "Channel 6", "Channel 7"],
  "tiers": {"hpf": 1, "noise_gate": 2, "compressor": 2, "deesser": 2, "aphex": 2, "eq": 2, "bypass_processing": 2},
  "props": {"hpf": "hpfOn", "noise_gate": "noiseGateOn", "...": "..."},
  "refusals": {"master": "<text>", "unmapped_mute": {"Channel 2": "<text>"}},
  "messages": {"sent": "Sent, then verified by resync + diff.", "noop_mute": "Already muted: nothing was sent.", "noop_unmute": "Already unmuted: nothing was sent."},
  "checkup": {
    "profile": {"show_type": "call_in", "channels": [
      {"channel": "Channel 1", "in_use": true, "who": "host", "mic_type": "dynamic"},
      {"channel": "Channel 2", "in_use": false},
      {"channel": "Channel 3", "in_use": true, "who": "computer audio"},
      {"channel": "Channel 4", "in_use": true, "who": "the call"}]},
    "rules": {"<rule id>": {"severity": "...", "why": "...", "citation": "...", "url": "... or null"}},
    "advice": [ /* first 3 advice entries: title, summary, citation, url */ ]
  }
}
```

- Produces `web/test/golden.jsonl`, one normalized object per line, in stream order:
  - `{"type":"activity","tool":T,"outcome":O}` (activity `end` only)
  - `{"type":"change","channel":C,"field":F,"from":X,"to":Y,"by":"claude"|"hand"}`
  - `{"type":"snapshot","action":A}`
  - `{"type":"result","tool":"plan_restore","write_count":N,"by_hand_count":M}`
  - `{"type":"result","tool":"run_checkup","findings":[[rule, channel], ...]}` (sorted)
- Scenario (`SCENARIO` constant, shared meaning with Task 4):

```python
SCENARIO: list[tuple[str, dict[str, Any]]] = [
    ("get_status", {}),
    ("take_snapshot", {"label": "before"}),
    ("mute_channel", {"channel": "Channel 1"}),
    ("mute_channel", {"channel": "Channel 1"}),           # noop
    ("@desk", {"action": "mute", "fader": 2}),            # hand: Wireless unmuted
    ("@desk", {"action": "fader", "fader": 4, "level": 0.85}),
    ("set_processing", {"channel": "Channel 1", "processor": "hpf", "enabled": False}),
    ("mute_channel", {"channel": "Channel 9"}),           # refused: master
    ("mute_channel", {"channel": "Channel 2"}),           # refused: unmapped
    ("set_processing", {"channel": "Channel 1", "processor": "eq", "enabled": True}),  # refused: tier
    ("run_checkup", {"profile": CHECKUP_PROFILE}),
    ("diff_snapshot", {}),
    ("plan_restore", {}),
    ("restore_snapshot", {"plan_id": "@last_plan"}),
    ("run_checkup", {"profile": CHECKUP_PROFILE}),
]
```

- [ ] **Step 1: Write the failing test** `tests/test_web_golden.py`:

```python
"""The website preview's exported data and golden stream are current (#117 phase 3)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_web_exports_are_current() -> None:
    r = subprocess.run(
        [sys.executable, "scripts/web_golden.py", "--check"],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
```

- [ ] **Step 2:** `uv run pytest tests/test_web_golden.py -q` → FAIL (script missing).
- [ ] **Step 3: Implement `scripts/web_golden.py`.** Reuse the in-process pattern of `scripts/record_sample_session.py`: `Settings(simulator="duo", dry_run=False, record=<tmp>.jsonl)`, `build_server(settings, snapshot_store=SnapshotStore(tmpdir))`, `Client(server)`, call `open_panel` first for the desk URL, run `@desk` steps through `_desk()` (copy that helper), and resolve `"@last_plan"` from the previous `plan_restore` result's `plan_id`. No pauses. After the session:
  - `demo.json`: `hello` from the recording's first `hello` event (drop `t`); `channels` from its first `state`; `unassigned` = channels whose `source_hint == "unassigned"` and not master; `tiers`/`props` from `rodecaster_mcp.domain.channels.PROCESSORS` and the allowlist tier lookup in `rodecaster_mcp.safety` (read-only import; if no public tier accessor exists, call `set_processing` once per processor in a throwaway session and record `refused [tier]` vs sent); `refusals` and `messages` from the actual tool results of the scenario (strip the `Error executing tool <name>: ` prefix); `checkup.rules` for the four rules `in-use-channel-muted`, `unused-channel-live`, `strip-live-without-source`, `processing-bypassed` from `rodecaster_mcp.checkup.console_rules` (`rule.severity`, `rule.reason()`, and `rodecaster_mcp.checkup.engine._citation(rule, kb.model_for(DeviceModel.DUO))`; use whatever the engine module names its kb model lookup); `advice` = the first 3 `advice` entries from the first checkup result.
  - `golden.jsonl`: from the recording, keep activity `end` events (except `open_panel`), `change` events (`by` = `"hand"` if `cause` is null else `"claude"`), `snapshot` events (only `action`), and append `result` lines right after the `plan_restore` and `run_checkup` activity-end lines, built from those tool results.
  - Write both with `json.dumps(..., ensure_ascii=False, sort_keys=True)`; `demo.json` with `indent=1`. `--check` writes to a temp dir and exits 1 with a unified diff if either differs.
- [ ] **Step 4:** `uv run python scripts/web_golden.py` then `uv run pytest tests/test_web_golden.py -q` → PASS. Read `golden.jsonl` and confirm: Ch1 muted by claude; the noop line; Ch2 `muted true→false` by hand; Ch4 level by hand; three `refused` lines; checkup findings include `strip-live-without-source` for Ch5–7, `in-use-channel-muted` Ch1 and `unused-channel-live` Ch2; `plan_restore` result shows `by_hand_count` ≥ 2 (Ch2 mute, Ch4 fader); restore changes put Ch1 back. If the real server emits something different from this expectation, the golden is right and the expectation is wrong: note it in the commit message.
- [ ] **Step 5:** gates, commit `web: export demo data and golden stream from the real simulator (#117)`.

### Task 2: Engine core (state, events, writes, refusals, desk)

**Files:** Create `web/engine.js`, `web/test/engine.test.mjs`.

**Interfaces (Produces):**

```js
// RodecasterDemo.createEngine(data, { delayMs = 0 } = {}) -> engine
engine.subscribe(fn)        // -> unsubscribe(); immediately calls fn(hello) then fn(state)
engine.call(tool, args)     // -> Promise<{ id, tool, outcome, detail, result }>
                            //    outcome ∈ "ok" | "sent" | "noop" | "refused" | "error"
engine.desk(body)           // -> { ok, status, data } (sync; same bodies/replies as POST /desk)
engine.channels()           // -> deep copy of channel views
engine.reset()              // -> back to data.channels; clears snapshots; emits hello + state
```

Event emission (`t` = seconds since engine creation, 3 decimals; ids `a1`, `a2`, … reset by `reset()`):
- `call`: emit `activity start` `{id, tool, args (without reason), reason?}`; wait `delayMs`; apply; emit `activity end` `{id, tool, outcome, detail?}`; then one `change` per changed field with `cause: id` (only when outcome is `sent`).
- `desk`: emit `change`s with `cause: null`.
- All-or-nothing: compute the new channel list on a copy; replace `this._channels` only after the tool fully succeeds; any thrown error → outcome `error`, detail `"Something broke in the preview: <message>"`, no changes.

Tools in this task: `get_status`, `list_channels`, `mute_channel`, `unmute_channel`, `set_processing`. Channel arg accepts `"Channel N"`, `"channel-N"`, `"N"`; unknown → refused `unknown channel: <arg>`.

Rules (from `data`, never hard-coded):
- master channel (`master: true`) mute/unmute → refused `data.refusals.master`.
- channel in `data.refusals.unmapped_mute` → refused with that text (mute and unmute).
- `set_processing` with `data.tiers[p] > 1` → refused `` `write refused [tier]: CHANNEL.${data.props[p]} is tier 2` ``.
- same value → outcome `noop`, `detail` = `data.messages.noop_mute` / `noop_unmute` (processing noop: `"Already <on|off>: nothing was sent."`), no change event.
- success → outcome `sent`, detail `data.messages.sent`; `result` mirrors the real shape's chat-relevant fields: `{tool, channel, property, before, after, sent, noop, simulated: true, message}`.
- `get_status` result: `{simulated: true, connected: true, dry_run: false, device: {model, firmware, firmware_tested: true}, layout: {channels: N}}`, outcome `ok`.
- `list_channels` result: `{channels: [{name, number, master, muted, label, processing}]}`, outcome `ok`.

Desk (`engine.desk(body)`), mirroring `simulator/desk.py` `act()`:
- `{"action":"mute","fader":n}` (n in 1–4: the channel whose `fader === n`) → toggles `muted` (allowed on Channel 2), reply `{ok:true,status:200,data:{muted}}`.
- `{"action":"fader","fader":n,"level":x}` (0 ≤ x ≤ 1) → `pos = Math.round(x*127)`, `level = round3(pos/127)`, reply `{position: pos}`.
- `{"action":"processing","channel":c,"processor":p,"enabled":b}` → sets `processing[p]`, reply `{enabled}`.
- Bad body → `{ok:false,status:400,data:{error:"<same wording as desk.py DeskError>"}}`.

- [ ] **Step 1: Write failing tests** `web/test/engine.test.mjs`:

```js
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { createEngine } = require("../engine.js");
const data = JSON.parse(readFileSync(new URL("../data/demo.json", import.meta.url)));

function rec(engine) { const evs = []; engine.subscribe((e) => evs.push(e)); return evs; }
const ch = (e, name) => e.channels().find((c) => c.name === name);

test("subscribe sends hello then state", () => {
  const evs = rec(createEngine(data));
  assert.deepEqual(evs.map((e) => e.type), ["hello", "state"]);
  assert.equal(evs[1].channels.length, data.channels.length);
});

test("mute Channel 1: activity start, end sent, then change caused by it", async () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  const r = await e.call("mute_channel", { channel: "Channel 1", reason: "test" });
  assert.equal(r.outcome, "sent");
  assert.deepEqual(evs.map((x) => [x.type, x.phase ?? x.field]), [["activity", "start"], ["activity", "end"], ["change", "muted"]]);
  assert.equal(evs[0].reason, "test");
  assert.equal(evs[2].cause, evs[0].id);
  assert.equal(ch(e, "Channel 1").muted, true);
});

test("second mute is a noop with no change", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "1" });
  const evs = rec(e); evs.length = 0;
  const r = await e.call("mute_channel", { channel: "channel-1" });
  assert.equal(r.outcome, "noop");
  assert.equal(r.detail, data.messages.noop_mute);
  assert.ok(!evs.some((x) => x.type === "change"));
});

test("master and Wireless mutes are refused with the real texts", async () => {
  const e = createEngine(data);
  assert.equal((await e.call("mute_channel", { channel: "Channel 9" })).detail, data.refusals.master);
  const r = await e.call("mute_channel", { channel: "Channel 2" });
  assert.equal(r.outcome, "refused");
  assert.equal(r.detail, data.refusals.unmapped_mute["Channel 2"]);
});

test("tier 2 processing is refused, hpf is sent", async () => {
  const e = createEngine(data);
  const eq = await e.call("set_processing", { channel: "Channel 1", processor: "eq", enabled: true });
  assert.equal(eq.outcome, "refused");
  assert.match(eq.detail, /^write refused \[tier\]: CHANNEL\.eqOn is tier 2$/);
  const hpf = await e.call("set_processing", { channel: "Channel 1", processor: "hpf", enabled: false });
  assert.equal(hpf.outcome, "sent");
  assert.equal(ch(e, "Channel 1").processing.hpf, false);
});

test("desk: hand mute on Wireless works and is uncaused", () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  assert.deepEqual(e.desk({ action: "mute", fader: 2 }), { ok: true, status: 200, data: { muted: false } });
  assert.deepEqual(evs.map((x) => [x.type, x.channel, x.cause]), [["change", "Channel 2", null]]);
});

test("desk: fader quantizes to 7 bits", () => {
  const e = createEngine(data);
  assert.deepEqual(e.desk({ action: "fader", fader: 4, level: 0.85 }).data, { position: 108 });
  assert.equal(ch(e, "Channel 4").level, 0.85);
});

test("desk: bad body is a 400", () => {
  assert.equal(createEngine(data).desk({ action: "wiggle" }).status, 400);
});

test("a thrown error leaves state untouched", async () => {
  const e = createEngine(data);
  const before = JSON.stringify(e.channels());
  e._failNext = true; // test hook: the next tool throws after computing its copy
  const r = await e.call("mute_channel", { channel: "Channel 1" });
  assert.equal(r.outcome, "error");
  assert.equal(JSON.stringify(e.channels()), before);
});

test("reset restores the show and re-announces", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "1" });
  const evs = rec(e); evs.length = 0; e.reset();
  assert.equal(ch(e, "Channel 1").muted, false);
  assert.deepEqual(evs.map((x) => x.type), ["hello", "state"]);
});
```

- [ ] **Step 2:** `node --test web/test/` → FAIL (`engine.js` missing).
- [ ] **Step 3:** Implement `web/engine.js` to the interface above, with the wrapper pattern. `_failNext` is a documented test-only hook: when true, `call` throws after copying and before committing, then clears the flag.
- [ ] **Step 4:** `node --test web/test/` → PASS.
- [ ] **Step 5:** gates, commit `web: demo engine core (#117)`.

### Task 3: Engine snapshots and checkup

**Files:** Modify `web/engine.js`, `web/test/engine.test.mjs`.

**Interfaces (Produces):**
- `take_snapshot({label?})` → outcome `ok`, result `{id, label, simulated: true}` (`id` = `snap-<n>-<label slug>`), then a `snapshot` event `{action: "taken", id, label}`.
- `diff_snapshot({snapshot_id?})` (default newest) → `ok`, result `{snapshot, change_count, changes: [{where: channel, field, before, after, summary}]}` at view-field level (`muted`, `level`, `processing.<p>`). No snapshot → refused `no snapshot yet: take one first`.
- `plan_restore({snapshot_id?})` → `ok`, result `{plan_id, writes: [...], by_hand: [...], write_count, by_hand_count, message}`. A difference goes to `writes` only if the engine could write it now (mute/unmute on a non-master, mapped channel; `processing.hpf`); everything else (faders, Ch2 mute, tier-2 processing) goes to `by_hand` with a step like `"Channel 4: move fader 4 to 65%"` / `"Channel 2: press its mute button"` / `"Channel 1: turn EQ off on the touchscreen"`.
- `restore_snapshot({plan_id})` → applies `writes` (outcome `sent`, changes caused by this activity), then `snapshot` event `{action: "restored", id: plan_id}`. Unknown or used plan id → refused `unknown or expired plan_id; call plan_restore again`.
- `run_checkup({profile})` → `ok`, result `{findings: [{id, rule, severity, title, channel, why, citation, url, fix: {tool, args}}], advice}`. Port the four rules from `checkup/console_rules.py` exactly (non-master strips only):
  - `in-use-channel-muted`: profile says `in_use` and muted → title `` `${name}${who} is in use but muted` `` (`who` = ` (host)` etc.), fix `unmute_channel`.
  - `unused-channel-live`: profile says not in use and unmuted → `` `${name} isn't in use but is live in every mix` ``, fix `mute_channel`.
  - `strip-live-without-source`: in `data.unassigned`, unmuted, and not marked in use → `` `${name} has no input assigned but isn't muted` ``, fix `mute_channel`.
  - `processing-bypassed`: `processing.bypass_processing` on, not marked unused, and any other processor on → `` `${name}: processing is set up but bypassed` ``, fix `set_processing` bypass off.
  - severity/why/citation/url from `data.checkup.rules[rule]`; ids `F1…` in channel order then rule order as the Python engine does (check `run_checkup` ordering in `checkup/engine.py` and match it).

- [ ] **Step 1: Failing tests** (append):

```js
test("snapshot, hand change, diff lists it", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", { label: "before" });
  e.desk({ action: "mute", fader: 2 });
  const d = await e.call("diff_snapshot", {});
  assert.deepEqual(d.result.changes.map((c) => [c.where, c.field, c.before, c.after]), [["Channel 2", "muted", true, false]]);
});

test("plan splits writes from by-hand steps; restore applies writes", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", {});
  await e.call("mute_channel", { channel: "1" });
  e.desk({ action: "mute", fader: 2 });
  e.desk({ action: "fader", fader: 4, level: 0.85 });
  const p = await e.call("plan_restore", {});
  assert.equal(p.result.write_count, 1);
  assert.equal(p.result.by_hand_count, 2);
  const r = await e.call("restore_snapshot", { plan_id: p.result.plan_id });
  assert.equal(r.outcome, "sent");
  assert.equal(ch(e, "Channel 1").muted, false);
  assert.equal((await e.call("restore_snapshot", { plan_id: p.result.plan_id })).outcome, "refused");
});

test("checkup on the demo show flags Channels 5-7", async () => {
  const r = await createEngine(data).call("run_checkup", { profile: data.checkup.profile });
  assert.deepEqual(r.result.findings.map((f) => [f.rule, f.channel]),
    [["strip-live-without-source", "Channel 5"], ["strip-live-without-source", "Channel 6"], ["strip-live-without-source", "Channel 7"]]);
  assert.equal(r.result.findings[0].citation, data.checkup.rules["strip-live-without-source"].citation);
});

test("checkup sees an in-use mic muted", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "1" });
  const r = await e.call("run_checkup", { profile: data.checkup.profile });
  const f = r.result.findings.find((x) => x.rule === "in-use-channel-muted");
  assert.equal(f.title, "Channel 1 (host) is in use but muted");
  assert.deepEqual(f.fix, { tool: "unmute_channel", args: { channel: "Channel 1" } });
});
```

- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5:** gates, commit `web: engine snapshots, restore plans and checkup (#117)`.

### Task 4: Fidelity test

**Files:** Create `web/test/fidelity.test.mjs`.

**Interfaces:** Consumes `golden.jsonl` (Task 1) and the engine (Tasks 2–3).

- [ ] **Step 1: Write the test.** Run the same scenario as `SCENARIO` in `scripts/web_golden.py` (keep the JS copy next to a comment naming the Python constant; Task 1's `--check` plus this test catch drift on either side), normalize the engine's events with the same rules, and compare:

```js
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { createEngine } = require("../engine.js");
const data = JSON.parse(readFileSync(new URL("../data/demo.json", import.meta.url)));
const golden = readFileSync(new URL("./golden.jsonl", import.meta.url), "utf8").trim().split("\n").map((l) => JSON.parse(l));

// Same steps as SCENARIO in scripts/web_golden.py.
const SCENARIO = [
  ["get_status", {}], ["take_snapshot", { label: "before" }],
  ["mute_channel", { channel: "Channel 1" }], ["mute_channel", { channel: "Channel 1" }],
  ["@desk", { action: "mute", fader: 2 }], ["@desk", { action: "fader", fader: 4, level: 0.85 }],
  ["set_processing", { channel: "Channel 1", processor: "hpf", enabled: false }],
  ["mute_channel", { channel: "Channel 9" }], ["mute_channel", { channel: "Channel 2" }],
  ["set_processing", { channel: "Channel 1", processor: "eq", enabled: true }],
  ["run_checkup", { profile: "@profile" }], ["diff_snapshot", {}],
  ["plan_restore", {}], ["restore_snapshot", { plan_id: "@last_plan" }],
  ["run_checkup", { profile: "@profile" }],
];

test("engine matches the real simulator on the golden scenario", async () => {
  const e = createEngine(data); const out = []; let lastPlan = null;
  e.subscribe((ev) => {
    if (ev.type === "activity" && ev.phase === "end") out.push({ type: "activity", tool: ev.tool, outcome: ev.outcome });
    else if (ev.type === "change") out.push({ type: "change", channel: ev.channel, field: ev.field, from: ev.from, to: ev.to, by: ev.cause ? "claude" : "hand" });
    else if (ev.type === "snapshot") out.push({ type: "snapshot", action: ev.action });
  });
  for (const [tool, raw] of SCENARIO) {
    if (tool === "@desk") { e.desk(raw); continue; }
    const args = { ...raw };
    if (args.profile === "@profile") args.profile = data.checkup.profile;
    if (args.plan_id === "@last_plan") args.plan_id = lastPlan;
    const r = await e.call(tool, args);
    if (tool === "plan_restore") { lastPlan = r.result.plan_id; out.push({ type: "result", tool, write_count: r.result.write_count, by_hand_count: r.result.by_hand_count }); }
    if (tool === "run_checkup") out.push({ type: "result", tool, findings: r.result.findings.map((f) => [f.rule, f.channel]).sort() });
  }
  assert.deepEqual(out, golden);
});
```

  Note: `result` lines must sit right after their activity-end line in both streams. The engine pushes them after `await e.call` returns, which is after `activity end` and after any `change` events. Make Task 1 place them the same way (after the tool's last change), and fix whichever side differs.
- [ ] **Step 2:** `node --test web/test/fidelity.test.mjs`. Any mismatch is an engine bug unless the golden is clearly a recording artefact; fix the engine until it passes.
- [ ] **Step 3:** gates, commit `web: fidelity test against the real simulator (#117)`.

### Task 5: Intents and the scripted assistant

**Files:** Create `web/intents.js`, `web/test/intents.test.mjs`.

**Interfaces (Produces):**

```js
// RodecasterDemo.parse(text) -> { intent, channel?, processor?, enabled?, label? } | { intent: "unknown" }
//   intents: status | channels | mute | unmute | processing | snapshot | diff | undo |
//            yes | no | checkup | fader | help | unknown
// RodecasterDemo.createAssistant(engine) -> assistant
// assistant.reply(text) -> Promise<{ text, cards: [{ tool, args, outcome, detail, result }], chips: string[] }>
// assistant.reset()
// RodecasterDemo.DEFAULT_CHIPS = ["What's connected?", "Take a snapshot", "Mute my mic", "What changed?", "Check my setup for a call"]
```

Channel names: "my mic", "mic", "mic 1", "microphone" → Channel 1; "wireless", "wireless mic" → 2; "computer", "computer audio", "usb 1", "laptop" → 3; "the call", "call", "usb chat", "chat" → 4; "master" → 9; "channel N", "ch N", "strip N", bare digit → N.
Processor words: "high-pass", "high pass", "hpf", "low cut" → hpf; "gate", "noise gate" → noise_gate; "compressor", "comp" → compressor; "de-esser", "deesser" → deesser; "aphex" → aphex; "eq" → eq; "bypass" → bypass_processing. "turn off/disable/kill" → false; "turn on/enable" → true.
Fader words ("turn up", "turn down", "louder", "quieter", "volume", "%", "fader", "level") → `fader` (no tool call).

Replies (assistant voice, short, plain text; every tool call has `reason` set to the user's request in a few words):
- status → `get_status` → "Connected to a simulated RØDECaster Duo (firmware 1.7.7). Nothing here touches real hardware."
- channels → `list_channels` → one line per strip 1–4 + 8: `Channel 1 · Mic 1 · live · HPF, gate, compressor, de-esser`.
- mute/unmute → the tool; sent → "Done: Channel 1 (Mic 1) is muted."; noop → "Channel 1 was already muted, so I didn't send anything."; refused for Ch2 → "The safety layer refused that: the Wireless mic's mix sends aren't mapped yet, so the server can't verify a mute. You can press its mute button on the desk yourself."; refused master → "I can't mute the master strip: the server only mutes individual channels."
- processing → hpf sent → "High-pass filter off on Channel 1."; tier refused → "The safety layer refused that: only the high-pass filter is verified on a real Duo so far. The rest stays off-limits until it's been tested at the desk. You can tap it on the desk's screen yourself."
- snapshot → `take_snapshot` (label from "save this as X" / "call it X") → "Saved a snapshot. Ask me 'what changed?' any time."
- diff → `diff_snapshot`; none → "Nothing has changed since the snapshot."; else bullet list of `summary`s, including hand changes ("(by hand)" suffix when the change event had no cause; the assistant tracks hand changes by subscribing to the engine); no snapshot → offer: "There's no snapshot yet. Want me to take one?" with chip "Take a snapshot".
- undo → `plan_restore`; reply lists writes and by-hand steps, then "Go ahead?" with chips "Yes" / "No"; the assistant stores the pending `plan_id`.
- yes (pending plan) → `restore_snapshot` → "Restored. <n> setting(s) put back." plus by-hand steps still to do; yes with nothing pending → help reply. no → "OK, nothing changed."
- checkup → `run_checkup(data.checkup.profile)` → "I checked it as a call setup (Mic 1 = host, the Wireless not in use, computer audio, the call)." plus one bullet per finding (title, and the citation in parentheses), or "No problems found." Each fixable finding becomes a chip, e.g. "Mute Channel 5".
- fader → "I can't move faders: they aren't motorised, so the server never writes fader positions. Drag fader 4 on the desk yourself."
- help/unknown → "I'm a scripted preview and only know what the real MCP can do. Try one of these:" + `DEFAULT_CHIPS`.

- [ ] **Step 1: Failing tests** `web/test/intents.test.mjs`: a table test over `parse()`:

```js
const CASES = [
  ["what's connected?", { intent: "status" }],
  ["show my channels", { intent: "channels" }],
  ["mute my mic", { intent: "mute", channel: "Channel 1" }],
  ["Unmute channel 4", { intent: "unmute", channel: "Channel 4" }],
  ["mute the wireless", { intent: "mute", channel: "Channel 2" }],
  ["mute computer audio", { intent: "mute", channel: "Channel 3" }],
  ["mute master", { intent: "mute", channel: "Channel 9" }],
  ["turn off the high-pass on my mic", { intent: "processing", channel: "Channel 1", processor: "hpf", enabled: false }],
  ["turn on the gate for channel 3", { intent: "processing", channel: "Channel 3", processor: "noise_gate", enabled: true }],
  ["take a snapshot", { intent: "snapshot" }],
  ["save this as before call", { intent: "snapshot", label: "before call" }],
  ["what changed?", { intent: "diff" }],
  ["put it back", { intent: "undo" }],
  ["undo", { intent: "undo" }],
  ["yes", { intent: "yes" }],
  ["check my setup for a call", { intent: "checkup" }],
  ["turn up the call", { intent: "fader" }],
  ["set my mic to 50%", { intent: "fader" }],
  ["make me sound warmer", { intent: "unknown" }],
];
for (const [text, want] of CASES) test(`parse: ${text}`, () => assert.deepEqual(parse(text), want));
```

  Plus assistant tests with a real engine: "mute my mic" → one card `mute_channel` with outcome `sent`, text starts "Done:"; "mute the wireless" → card `refused`, text mentions "press its mute button"; "undo" without snapshot → no restore card, offers a snapshot; snapshot → hand press fader 2 → "what changed?" text contains "(by hand)"; "undo" → "Go ahead?" + chips Yes/No → "yes" → card `restore_snapshot` `sent`; "set my mic to 50%" → zero cards; "make me sound warmer" → chips equal `DEFAULT_CHIPS`.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement (`parse` = lower-case, strip punctuation, keyword rules in the order fader → processing → mute/unmute → snapshot → diff → undo → yes/no → checkup → channels → status → help). **Step 4:** run → PASS.
- [ ] **Step 5:** gates, commit `web: scripted preview assistant (#117)`.

### Task 6: Panel demo mode + no-network guard

**Files:** Modify `src/rodecaster_mcp/panel/static/panel.js`. Create `web/test/nonet.test.mjs`. Modify `docs/panel-events.md`.

**Interfaces:**
- Consumes `window.rodecasterDemo` = an engine instance created by the page (Task 7) before `panel.js` runs `connectedCallback`.
- Produces: `?demo` → `_startDemo()`: `this.demo = window.rodecasterDemo`; if missing, `_showStream("error", "The demo engine did not load.")`; else `_setConn("live", "preview")` and `this.demo.subscribe((ev) => this.apply(ev, false))`. `_postDesk(body)` in demo mode returns `Promise.resolve(this.demo.desk(body))`. `reset()` keeps working; the page's Reset button calls `engine.reset()`, which re-sends hello + state (the panel must clear the feed on a `hello` that follows `reset`: add `panel.clearFeed()` and have the page call it before `engine.reset()`).

- [ ] **Step 1:** In `connectedCallback`, before the replay branch: `if (q.has("demo")) { this._startDemo(); return; }`. Implement `_startDemo()` and the `_postDesk` branch (`if (this.demo) return Promise.resolve(this.demo.desk(body));` as the first line). Add `clearFeed()` = the feed/tally part of `reset()` (refactor `reset()` to call it).
- [ ] **Step 2: Failing no-network test** `web/test/nonet.test.mjs`:

```js
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const BANNED = /\b(fetch|XMLHttpRequest|EventSource|WebSocket|sendBeacon)\b/;
for (const f of ["engine.js", "intents.js", "chat.js", "start.js", "boot.js"]) {
  test(`${f} makes no network calls`, () => {
    const src = readFileSync(new URL(`../${f}`, import.meta.url), "utf8");
    assert.ok(!BANNED.test(src), `${f} mentions a network API`);
  });
}
test("chat.js never uses innerHTML", () => {
  const src = readFileSync(new URL("../chat.js", import.meta.url), "utf8");
  assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML/.test(src));
});
```

  (It fails until Task 7 creates `chat.js`. Commit it with Task 7 if you prefer a green tree per commit.)
- [ ] **Step 3:** Document the `demo` mode in `docs/panel-events.md` (a short "Demo mode" section: events come from the in-page engine; desk calls go to it; same schema).
- [ ] **Step 4:** `uv run pytest tests/test_panel_host.py -q` (static files still served) → PASS; run the local panel once (`RCD_SIMULATOR=duo`, `open_panel`) to confirm live mode is unchanged.
- [ ] **Step 5:** gates, commit `panel: demo mode fed by the in-page engine (#117)`.

### Task 7: Chat window and page (Fable designs the look)

**Files:** Create `web/chat.js`, `web/chat.css`, `web/index.html`.

**Interfaces:**
- Consumes `RodecasterDemo.createEngine`, `createAssistant`, `DEFAULT_CHIPS`, the panel's `<rodecaster-panel>` (with `?demo`) and `clearFeed()`.
- Produces `<rodecaster-chat>`: `element.attach(assistant)`; renders messages (user right, assistant left with label "Preview assistant (scripted)"), one collapsible card per tool call (header: tool name + outcome pill in the panel's colors: violet sent/ok, grey noop, amber refused, red error; body: args and `detail` as text; a "simulated" tag), chips under the input (from the last reply, else `DEFAULT_CHIPS`), and a "Reset" button that fires `reset` on the element. Enter submits; input disabled while a reply is pending; max input 200 characters.

`web/index.html` (the page `build_web.py` ships; the panel CSS/JS are copied next to it):

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <meta name="referrer" content="no-referrer">
  <title>Try rodecaster-mcp</title>
  <link rel="stylesheet" href="panel.css">
  <link rel="stylesheet" href="chat.css">
</head>
<body class="try">
  <p class="try-banner" role="note">Scripted preview: no AI, no console. The real thing runs on your machine with Claude.</p>
  <main class="try-layout">
    <rodecaster-chat></rodecaster-chat>
    <rodecaster-panel></rodecaster-panel>
  </main>
  <noscript><p class="noscript">This preview needs JavaScript. Install the real thing: <code>uvx rodecaster-mcp</code> (see github.com/scottdsauer/rodecaster-mcp).</p></noscript>
  <script src="demo-data.js"></script>
  <script src="engine.js"></script>
  <script src="intents.js"></script>
  <script src="start.js"></script>
  <script src="desk.js" defer></script>
  <script src="panel.js" defer></script>
  <script src="chat.js" defer></script>
  <script defer src="boot.js"></script>
</body>
</html>
```

  No inline scripts (so a strict CSP on the blog works). `demo.json` is shipped as `demo-data.js` (`window.RODECASTER_DEMO_DATA = {...};`), generated by `build_web.py` (Task 8), so the page needs no `fetch`. `start.js` (create, runs before the deferred scripts): `window.rodecasterDemo = RodecasterDemo.createEngine(window.RODECASTER_DEMO_DATA, { delayMs: 400 }); if (!new URLSearchParams(location.search).has("demo")) history.replaceState(null, "", "?demo" + location.hash);`. `boot.js` (create, tiny): `const chat = document.querySelector("rodecaster-chat"); const panel = document.querySelector("rodecaster-panel"); const a = RodecasterDemo.createAssistant(window.rodecasterDemo); chat.attach(a); chat.addEventListener("reset", () => { panel.clearFeed(); a.reset(); window.rodecasterDemo.reset(); });`. Add `boot.js` and `start.js` to the nonet test list.

- [ ] **Step 1:** Write `chat.js` (functional, unstyled), `start.js`, `boot.js` and `index.html`; make `node --test web/test/` pass (nonet).
- [ ] **Step 2: Fable pass.** Dispatch a Fable agent (`model: "fable"`) with: the spec §1–3, `web/index.html`, `web/chat.js`, `src/rodecaster_mcp/panel/static/panel.css` (for the color language: violet = Claude/assistant, teal = by hand, amber = safety layer, red only for real errors), and the instruction to style `chat.css` and adjust `chat.js` markup only (no logic changes, no `innerHTML`, no network), desktop: chat left ~380 px, panel right; ≤ 900 px: chat stacked above the panel; tap targets ≥ 44 px. It iterates against headless screenshots of `dist/try-rodecaster/index.html` (build with Task 8's script, or open `web/` via a local `python -m http.server`).
- [ ] **Step 3: Local browser smoke (not CI).** Serve the build and, in a real Chrome tab (claude-in-chrome), type "mute my mic": the card shows `sent`, the feed shows the call in violet, Channel 1's mute is lit. Click the desk's fader 2 mute with real pointer input (not `.click()`), then type "what changed?": the reply lists Channel 2 "(by hand)". Then "undo" → "yes". Then Reset. Check the console has no errors. Screenshot to `docs/examples/simulator-session/web-preview.jpg`.
- [ ] **Step 4:** gates, commit `web: chat window and preview page (#117)`.

### Task 8: Build, CI, release asset, docs

**Files:** Create `scripts/build_web.py`, `tests/test_build_web.py`. Modify `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `README.md`, `STATUS.md`, `CLAUDE.md` (layout only: add `web/`), `.gitignore` (`dist/try-rodecaster*`).

**Interfaces:**
- `uv run python scripts/build_web.py [--out dist/try-rodecaster] [--zip]` copies `web/index.html`, `web/engine.js`, `web/intents.js`, `web/chat.js`, `web/chat.css`, `web/start.js`, `web/boot.js`, and `src/rodecaster_mcp/panel/static/{panel.js,panel.css,desk.js}`, and writes `demo-data.js` from `web/data/demo.json`; `--zip` also writes `dist/try-rodecaster.zip`. Fails if `web/data/demo.json` is stale (calls `web_golden.py --check`).

- [ ] **Step 1: Failing test** `tests/test_build_web.py`:

```python
"""build_web.py assembles a static, Python-free preview (#117 phase 3)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
EXPECTED = {"index.html", "engine.js", "intents.js", "chat.js", "chat.css", "start.js", "boot.js",
            "panel.js", "panel.css", "desk.js", "demo-data.js"}


def test_build_web(tmp_path: Path) -> None:
    out = tmp_path / "try"
    r = subprocess.run([sys.executable, "scripts/build_web.py", "--out", str(out)],
                       cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stdout + r.stderr
    names = {p.name for p in out.iterdir()}
    assert names == EXPECTED
    assert not any(p.suffix == ".py" for p in out.rglob("*"))
    assert (out / "demo-data.js").read_text().startswith("window.RODECASTER_DEMO_DATA = ")
```

- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5: CI.** In `ci.yml`, after "Install Python and dependencies":

```yaml
      - uses: actions/setup-node@v4
        with:
          node-version: "22"

      - name: Website preview tests (node, no dependencies)
        run: node --test web/test/
```

  (`tests/test_web_golden.py` and `tests/test_build_web.py` already run under pytest.)
- [ ] **Step 6: Release asset.** In `release.yml`, add a job `web` (needs `build`; `permissions: contents: write`) that checks out, sets up uv, runs `uv sync --locked && uv run python scripts/build_web.py --zip`, then `gh release create "$GITHUB_REF_NAME" --verify-tag --generate-notes dist/try-rodecaster.zip || gh release upload "$GITHUB_REF_NAME" dist/try-rodecaster.zip --clobber` with `GH_TOKEN: ${{ github.token }}`. Do not change the PyPI or registry jobs.
- [ ] **Step 7: Docs.** README: a "Try it in your browser" line linking `https://scottdsauer.com/try/rodecaster/` (marked "coming with 0.4.0" until the blog page ships). STATUS.md: dated entry for this PR. CLAUDE.md layout block: `web/  website preview (#117 phase 3): demo engine, scripted assistant, chat; built by scripts/build_web.py`.
- [ ] **Step 8:** all gates + `node --test web/test/`; commit `web: build script, CI and release asset (#117)`. Push the branch and open the PR (`Closes` nothing; `Part of #117`), reviewer `ykhemani`; run `/code-review medium` on it and fix findings before asking Scott to merge.

## Out of this plan (follow-ups)

- Release 0.4.0 (Scott's go): bumps version, the tag builds the zip.
- Blog repo: `tools/vendor_rodecaster_demo.py <tag>` + `pages/try/rodecaster/`, shown on localhost, pushed only on Scott's go.
- Links from blog post 3.
