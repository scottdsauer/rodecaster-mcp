# Virtual console phase 2: event stream, recorder, live panel: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a read-only panel in a browser tab on the user's Mac shows the
console (simulated or real) and what Claude did and why, live. A recorder
saves simulator sessions as `.jsonl` for the phase 3 website replay.

**Architecture:** `panel/viewmodel.py` turns the tree into a small,
explicitly mapped view model (privacy by construction). `panel/hub.py` is a
thread-safe event hub: the server's poll loop feeds it view-model diffs; a
`MCPServer` subclass feeds it one activity event per tool call (with the
optional `reason` argument). Subscribers are the SSE host (`panel/host.py`,
stdlib `ThreadingHTTPServer` on 127.0.0.1, token + Host check, bounded
per-client queues) and the recorder (`panel/recorder.py`, `RCD_RECORD`,
simulator only). The panel is static files (`panel/static/`), a plain-JS
web component built by Fable against `docs/panel-events.md` and a recorded
sample session.

**Tech Stack:** Python 3.12 stdlib (`http.server`, `queue`, `threading`,
`secrets`), mcp 2.x; plain JS custom element, no build step, no CDN.

Spec: `docs/specs/2026-12-08-virtual-console-design.md` §1 items 3–7, §2 E–F,
§3, §4, §5 phase 2. Issue #117.

## Global Constraints

- No new runtime dependencies. No edits under `src/rodecaster_mcp/safety/`, no CLAUDE.md safety rule changes.
- The panel can never write: the host serves GET only; no endpoint changes console or server state.
- Only explicitly mapped fields reach a view model; raw objIDs, raw values and unmapped properties never do. Mute state only via `domain.channels.is_muted`.
- Publishing never blocks the DeviceManager or the poll loop: per-client queue max 1,000 events, a full client is dropped.
- Host binds 127.0.0.1 only, random port, 32-byte URL-safe token required on `/events`, Host header must be `127.0.0.1:<port>` or `localhost:<port>`.
- `RCD_RECORD` is refused at startup unless `RCD_SIMULATOR` is set.
- Event schema version `v: 1`; every event has `v`, `t` (seconds since hub start, 3 decimals), `type`.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; gates before each commit: `uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest -q`.

## Event schema (contract with the panel; also written to `docs/panel-events.md`)

```json
{"v":1,"t":0.0,"type":"hello","model":"RØDECaster Duo","firmware":"1.7.7","simulated":true,"show":"meeting","server_version":"0.3.0"}
{"v":1,"t":0.1,"type":"state","connected":true,"channels":[ChannelView...]}
{"v":1,"t":4.2,"type":"change","channel":"Channel 1","field":"muted","from":false,"to":true,"cause":"a3"}
{"v":1,"t":4.1,"type":"activity","id":"a3","phase":"start","tool":"mute_channel","args":{"channel":"Channel 1"},"reason":"cut the mic before the call"}
{"v":1,"t":4.3,"type":"activity","id":"a3","phase":"end","tool":"mute_channel","outcome":"sent","detail":"Sent, then verified by resync + diff."}
{"v":1,"t":6.0,"type":"snapshot","action":"taken","id":"20261208-200000-before-call","label":"before call"}
{"v":1,"t":7.0,"type":"approval","state":"pending","detail":"..."}
```

`ChannelView`: `{"name":"Channel 1","number":1,"master":false,"muted":false,"source_hint":"Mic 1","source_verified":false,"processing":{"hpf":true,"noise_gate":true,"compressor":true,"deesser":true,"aphex":false,"eq":false,"bypass_processing":false},"hpf_hz":80.0}`
(`hpf_hz` only where the map is verified, else `null`.) `outcome` is one of
`sent`, `dry_run`, `noop`, `refused`, `error`, `ok` (read tools). `cause` is
the id of the activity whose `[start, end + 1.0 s]` window contains the
change, else `null` ("changed at the console"). `change.field` is `muted`,
`hpf_hz`, `processing.<name>`, or `connected`.

## File structure

| File | Responsibility |
|---|---|
| `src/rodecaster_mcp/panel/__init__.py` | Package doc |
| `panel/viewmodel.py` | `ChannelView`, `ConsoleView`, `build_view(tree, simulated)`, `diff_views(a, b)` |
| `panel/hub.py` | `EventHub`: clock, `publish`, `subscribe/unsubscribe`, activity windows, `update_view(view)` |
| `panel/recorder.py` | `Recorder`: hub subscriber writing JSON lines |
| `panel/host.py` | `PanelHost`: HTTP + SSE, token, Host check, static files |
| `panel/static/index.html`, `panel.js`, `panel.css` | The panel (Fable) |
| `device.py` | `DeviceManager.peek(fn)`: run `fn` on the current tree only if connected |
| `server.py` | `_PanelServer(MCPServer)` activity hook, `reason` args, poll-loop view updates, `open_panel` tool, `RCD_RECORD` |
| `config.py` | `ENV_RECORD`, `record_path_from_env` |
| `docs/panel-events.md`, `docs/examples/simulator-session/session.jsonl` | Contract + sample |
| `scripts/record_sample_session.py` | Drives the simulator through a scripted session to produce the sample |

---

### Task 1: View model

- [ ] Tests (`tests/test_panel_viewmodel.py`): on the simulator Duo with the meeting show, `build_view` returns 9 channels, Channel 1 `muted False`, `hpf_hz ≈ 80`, `processing.compressor True`, Channel 3 muted; Pro II `hpf_hz` is `None`; `diff_views` reports `muted` False→True after a mute and `processing.eq`; **secrets canary**: set a fake Wi-Fi password string and a fake serial on every node's every string property of the simulated tree, plus a weird `channelFooBar` property, then assert neither string nor `channelFooBar` appears in `json.dumps(view.to_json())`.
- [ ] Implement `viewmodel.py` (frozen dataclasses, `to_json()`); `hpf_hz` via `domain.units.hpf_hz` only when `detect_model` is Duo 1.7.7. Commit `panel: view model (privacy by construction) (#117)`.

### Task 2: Event hub, peek, activity hook, reason args, poll-loop feed

- [ ] Tests (`tests/test_panel_hub.py`): publish order and `t`; slow subscriber (queue full) is dropped and others keep receiving; `update_view` emits `state` the first time and `change` events after, with `cause` set inside an activity window and `null` outside; `activity` start/end pair; thread-safety smoke (publish from 4 threads).
- [ ] Tests (`tests/test_panel_server.py`): a simulator server built with `build_server(..., hub=hub)`: calling `mute_channel` with `reason="cut the mic"` yields activity start (with reason) + end (`outcome: sent`), and after one poll-loop tick a `change` event for Channel 1 `muted` with that cause; `take_snapshot` also emits a `snapshot` event; a refused write ends with `outcome: refused`; tool listing unchanged except new optional `reason` params and `open_panel`.
- [ ] Implement: `DeviceManager.peek`; `EventHub`; `_PanelServer.call_tool` override (start event before, end event after, outcome from structured result: `sent`/`dry_run`/`noop` from WriteOutcome fields, `refused` on ToolError, `ok` otherwise); optional `reason: str | None` (max 200 chars) on mutating tools and `take_snapshot`; `_poll_loop` calls `hub.update_view(mgr.peek(build_view))` after every poll when the hub has subscribers. Commit `panel: event hub and activity stream (#117)`.

### Task 3: Recorder + sample session + contract doc

- [ ] Tests: `RCD_RECORD` without `RCD_SIMULATOR` → `Settings.from_env` raises `ValueError`; with it, a session writes valid JSON lines starting with `hello` then `state`; the recorder refuses a hub whose `hello.simulated` is false.
- [ ] `scripts/record_sample_session.py`: in-process simulator server + recorder; scripted calls with reasons (status, list_channels, take_snapshot "before call", set_processing Channel 1 eq on, mute Channel 2, unmute Channel 3, plan_restore + restore_snapshot) → `docs/examples/simulator-session/session.jsonl`. `docs/panel-events.md` = schema above. Commit `panel: recorder, sample session and event contract (#117)`.

### Task 4: Local host + `open_panel`

- [ ] Tests (`tests/test_panel_host.py`): binds 127.0.0.1 and a non-zero port; `/events` without/with wrong token → 403; wrong Host → 421; POST → 405; `/events` with token streams `hello` then `state` as `data: {...}\n\n`; static `/`, `/panel.js`, `/panel.css` served with correct types and `Content-Security-Policy: default-src 'self'`; stopping closes clients; a client that never reads does not block `hub.publish`.
- [ ] `open_panel` tool (registered always, read-only-safe; annotations like `take_snapshot`): starts the host once, returns `{url, simulated}`. Commit `panel: local SSE host and open_panel (#117)`.

### Task 5: The panel (Fable)

- [ ] Fable builds `panel/static/{index.html,panel.js,panel.css}`: custom element `<rodecaster-panel>`; live mode (EventSource `/events?token=` from the page URL) and replay mode (`?replay=<url>`, with play/pause/scrub/speed); original design (no RØDE branding); SIMULATED badge; channel strips; activity feed with reasons; changed elements flash and link to their activity; disconnected banner; unknown `v` message; works at 375 px width; no external requests.
- [ ] Local smoke (not CI): headless Chrome renders the sample session in replay mode without console errors; screenshot for the PR. Commit `panel: the live panel (#117)`.

### Task 6: Docs

- [ ] README "Watch it live" section; CLAUDE.md layout (`panel/`) and env flag `RCD_RECORD`; STATUS entry; spec status line. Commit; PR; owner-merge after CI.
