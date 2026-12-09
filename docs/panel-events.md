# Panel events (schema v1)

The contract between the server and the live panel (#117 phase 2). The same
stream feeds the panel live (Server-Sent Events from `open_panel`'s URL) and
is saved as JSON lines by the recorder (`RCD_RECORD`, simulator only) for the
website replay. Sample: [`examples/simulator-session/session.jsonl`](examples/simulator-session/session.jsonl).

Every event has:

| field | meaning |
|---|---|
| `v` | schema version, `1`. A panel that sees a higher `v` says so plainly instead of guessing. |
| `t` | seconds since the server's hub started (3 decimals). Replays use it for timing. |
| `type` | one of the types below. Unknown types are ignored, so older panels survive newer streams. |

## Types

**`hello`**: which console this is. Sent first, and again whenever the console
changes shape (a reconnect to a different model, firmware or strip count).
`model`, `firmware`, `simulated` (bool), `desk`, `show` (the simulator's demo
show, or null), `server_version`. `desk` is `"interactive"` (the simulator's
virtual desk: its controls act as a hand on the console, see below),
`"mirror"` (a real Duo 1.7.7: the desk shows the hardware, read-only) or null
(no mapped desk: show channel strips).

**`state`**: the full picture. Follows every `hello`, and goes to every new
subscriber first. `connected` (bool) and `channels`: a list of channel views:

```json
{"name": "Channel 1", "number": 1, "master": false, "muted": false,
 "source_hint": "Mic 1", "source_verified": false,
 "processing": {"hpf": true, "noise_gate": true, "compressor": true, "deesser": true,
                "aphex": false, "eq": false, "bypass_processing": false},
 "hpf_hz": 80.0, "fader": 1, "level": 0.75, "label": "Mic 1"}
```

`fader` is the physical fader driving the strip (Duo: the first four), `level`
its position 0-1 (`faderLevel / 127`), `label` the hardware-verified source
name (Duo 1.7.7, desk check H7); all three are null where not mapped.

`muted` and the processing flags can be null (unknown). `hpf_hz` is null
unless the Hz map is hardware-verified for this model and firmware (Duo 1.7.7
today). `source_hint` is an unverified label: show it as a hint, never as fact.
`master` is the master strip (its mute is refused). A `state` with
`connected: false` and no channels means the console is gone: show a
disconnected banner, not stale values.

**`change`**: one field of one channel changed. `channel`, `field` (`muted`,
`level`, `hpf_hz` or `processing.<name>`), `from`, `to`, and `cause`: the `id` of the
activity that caused it, or null, meaning it changed at the console (by hand)
rather than by Claude. Only tool calls that could write to the console are
ever blamed: real (non-dry-run) writes that ended `sent` or `partial`. A read,
a dry run or a refusal running at the same moment never is.

**`activity`**: a tool call, in two events with the same `id`.
`phase: "start"` has `tool`, `args` (small values only), and `reason` when
Claude gave one. `phase: "end"` has `tool`, `outcome` and an optional `detail`.
`outcome` is one of:

| outcome | meaning |
|---|---|
| `sent` | a real write reached the console and was verified (a restore: every step) |
| `partial` | a restore stopped partway: some settings were written, then one failed |
| `dry_run` | dry-run: encoded, nothing sent |
| `noop` | already in that state |
| `refused` | the safety layer (or bad input) refused it; `detail` says why |
| `approval_needed` | waiting for the console owner's confirmation code |
| `error` | something unexpected failed |
| `ok` | a read, or a local action such as a snapshot |

**`snapshot`**: `action` `taken` (`id`, `label`) or `restored` (`id` = plan id;
only when every step was written).

**`approval`**: `state` `pending`, with `tool`.

## The virtual desk (`POST /desk`, simulator only)

When `hello.desk` is `"interactive"`, the panel may send desk actions to
`POST /desk` with headers `Content-Type: application/json` and
`X-Panel-Token: <the token from the page URL>` (same origin):

```json
{"action": "mute", "fader": 1}
{"action": "fader", "fader": 3, "level": 0.5}
{"action": "processing", "channel": "Channel 1", "processor": "eq", "enabled": true}
```

The reply is `200` with `{"muted": true}`, `{"position": 64}` or
`{"enabled": true}`, or `400` with `{"error": "..."}`. Each action changes the
simulated console the way a hand on a real Duo does (mute button, fader,
touchscreen) and comes back through the stream as `change` events with
`cause: null`. For a real console `/desk` is a 404: the desk is a mirror.

## Demo mode

`?demo` runs the panel with no server. The events come from an in-page engine
(`window.rodecasterDemo`, created by the host page before the panel starts):
the panel subscribes to it, receives the same `hello`/`state`/activity events
(same schema) and sends desk actions to it instead of `POST /desk`. The desk is
interactive, not a replay. The page's Reset calls `panel.clearFeed()` and then
`engine.reset()`, which re-sends `hello` and `state`.

## Privacy

Only the fields above exist. The view is built from explicitly mapped fields,
so a real console's Wi-Fi password, serials, network addresses and raw
property values have no path into the stream (tested with a planted canary).
