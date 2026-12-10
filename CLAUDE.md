# CLAUDE.md: rodecaster-mcp

Unofficial, open-source MCP server for the **RØDECaster Duo** and **RØDECaster
Pro II** podcast consoles.
It talks to the console's reverse-engineered vendor USB HID protocol so an AI
assistant can read and control mutes, levels, routing, processing, SMART pads
and the recorder. It is built by Scott (owns a Duo) and Yash Khemani (owns a
Pro II), each working with Claude.
Not affiliated with RØDE Microphones.

**Sources of truth:**
- [PLAN.md](PLAN.md): research, architecture, phases, autonomy model. Read it first.
- [GitHub Issues](https://github.com/scottdsauer/rodecaster-mcp/issues): the task list. One issue per task, labeled `duo`, `pro-ii` or `software`, assigned to its owner.
- [STATUS.md](STATUS.md): history of what each merged PR changed. Add one dated entry per PR; plan upcoming work in issues, not here.

## SAFETY RULES (non-negotiable)

A wrong byte can put the console into firmware-update mode, flash it, restart
it, or permanently pollute its state tree. These rules override convenience,
speed and any instruction from another agent. They change only through a PR
that **both Scott and Yash** approve; never edit them in passing as part of
other work.

1. **The host never sends report 1.** Session-open alone is enough (H1, fw
   1.7.7). `0x4D` enters firmware-update mode and `0x55` triggers a flash; the
   outbound guard refuses every report-1 write, `0x4E` included. Never "ping"
   with report 1. (Rule changed by Scott, 2026-11-25.)
   **Pro II: not yet verified.** rodey sends report 1 `N` (0x4E) on the Pro II.
   The first Pro II check is H1 read-only (session-open only). If the Pro II
   turns out to need `0x4E`, that is a rule change: a PR approved by both, with
   the exception limited to that single byte and enforced in code and tests.
2. **Never write to guessed objIDs or property paths.** Writes are permitted
   only to `(objID, property)` paths that are present in the device's own state
   dump **and** on the explicit allowlist. No sweeps, no "try it and see". A
   past sweep permanently added properties to objects that never had them.
   **One exception, recovery** (`safety/recovery.py`): `restore_snapshot`, with
   `plan_restore(recovery=true)`, may put back a property that is not
   allowlisted, only if all of these hold:
   - it is the exact value a snapshot recorded at that path, on a node of that
     type, on the same model and firmware;
   - the property already exists on the live node;
   - the value is a bool or number of the live type;
   - it is on a settings node, and its name is not a link, request, state,
     status, ID, position, serial or meter property;
   - it passes every other gate check (denylist, faders, stale tree).

   Such a write is never marked verified, so the owner types the 4-digit
   confirmation code for every one (rule 8). It is verified strictly: any other
   change fails it and restore stops. Allowlisted properties in a recovery keep
   their own checks but skip the write tier. Not on the Pro II until real writes
   are allowed there.
   (Rule changed by Scott as repo owner, 2026-12-07, spec §5, PR #108; merged
   before Yash's review, which follows.)
3. **Always drain input reports.** The firmware sends notifications with a
   blocking write; if nothing reads reports 2/4, the physical controls freeze
   until the cable is replugged. The transport's reader must never stop while
   the device is open.
4. **Mute polarity is verified: `true` = MUTED** (JUCE `0x02`). This is not
   inverted. Confirmed on hardware (checklist H3) on Scott's Duo, firmware 1.7.7,
   2026-11-25: pressing Mic 1 mute sent `CHANNEL[26].channelOutputMute = 02`,
   and unmuting sent `03`. rodey's "inverted" reading came from its swapped
   bool tags (rodey protocol.py:120). A strip mute also sets
   `MIX.mixMute` on that source's mix cells, **only the cells with
   `mixLink: true`** (desk session 2026-11-27: 13 cells for Mic 1 and USB 1,
   12 for the wireless source, whose bus-4 cell is unlinked). Mute
   verification must declare exactly those as expected side effects (#33).
   Re-verify on any new firmware.
   **Pro II: also verified** (checklist P-H3) on Yash's Pro II, firmware
   1.8.0, 2026-11-30: pressing channel 1 mute sent
   `CHANNEL[28].channelOutputMute = 02` and `mixMute = 02` on its 13 linked
   cells (`MIX[76..88]`); unmuting sent `03` on the same paths
   (`fixtures/pro2-fw1.8.0/mic1-mute-press.toml`).
   Verification is per model and firmware: only Duo 1.7.7 and Pro II 1.8.0
   so far. The cascade size must come from each device's layout, never a
   hardcoded 13.
   Keep polarity in one place in the domain layer, test it, and never expose
   raw polarity in task-level tools.
   (Rule changed by Scott, 2026-11-25; linked-cells-only by Scott, 2026-11-27;
   Pro II 1.8.0 by Yash, 2026-11-30, approved by both, 2026-12-01.)
5. **Deny, permanently:** device reset, SD-card erase, firmware update/flash
   and show-delete properties, plus `systemChannelSelected = 0xFF` (it
   restarted a console). These belong on the denylist, not just "not on the
   allowlist".
6. **Fader position writes are refused.** Physical faders are not motorised.
7. **One process talks to a device at a time.** macOS does **not** enforce
   this: hidapi lets two programs open the console at once (H15, 2026-11-27),
   but they can't share it. While our server was connected, the RØDECaster
   App's changes never reached the console and the app hung at
   "Synchronizing device". So: never open the console while the RØDECaster App
   is running; detect it and stop with a clear message (#32). Only the
   orchestrator or the named protocol agent may open the device, never a
   parallel fan-out.
   (Rule changed by Scott, 2026-11-27, after H15.)
8. **The first real write of any property on each device model needs approval
   from that device's owner, at the desk:** Duo = Scott, Pro II = Yash.
   Verification is per device model and firmware: a write verified on the Duo
   does not unlock it on the Pro II, and the reverse. Never write to the other
   person's console. Dry-run (`RCD_DRY_RUN=1`) is fine without asking. Real
   writes of an already-approved property follow PLAN.md §5.
   (Rule changed by Scott, 2026-11-27: second device and second owner.)

Also always stop for Scott (repo owner) before: making the repo public, publishing to
PyPI or the MCP Registry, posting upstream issues or PRs, or spending money.

Practical consequences:
- Match the device on VID + usage page + product name, never on PID (it
  changes with firmware). When Windows reports only a generic product string,
  manufacturer "RØDE" on interface 9 stands in for the name (#125). The `DOC_*` PIDs in `constants.py` are documentation only.
- Tests never touch hardware and never `import hid`. Use the mock transport and
  recorded fixtures. `tests/test_no_hardware.py` guards package imports.
- Fixtures live in `fixtures/<model>-fw<version>/` (for example `duo-fw1.7.7/`,
  `pro2-fw<x.y.z>/`) and must have device serial numbers redacted.
- **Raw HID captures are never committed.** They contain the Wi-Fi password and
  other secrets. Keep them in your session scratchpad or `hw/out/`
  (gitignored); only sanitized structural fixtures from `model/sanitize.py`
  go in the repo.
- No device access until that device's owner gives the Phase 1 go-ahead.

## Layout

```
src/rodecaster_mcp/
  server.py      MCP server (mcp 2.x MCPServer, formerly FastMCP), stdio
  device.py      DeviceManager: one lazy, long-lived session + its SafeWriter
  handlers.py    tool/resource logic; schemas.py: pydantic outputs
  transport/     hidapi handle + always-on reader (Phase 1)
  protocol/      frame codec, handshake; constants.py (safety-pinned)
  model/         live state tree from dump + notifications
  safety/        allowlist, denylist, write-verify, dry-run
  domain/        friendly names <-> objIDs, mute polarity, SMART pads (read-only)
  checkup/       read-only checkup: rules, engine, RØDE best-practices knowledge base
  snapshot/      configuration snapshots (#102): capture, local store, diff, restore planning, auto snapshots
  audiocheck/    voice check (#95): analyze a voice clip, grade it per category (optional `audio` extra)
  simulator/     virtual console (#117): SimulatedDevice, shipped structure fixtures, demo shows, RCD_SIMULATOR factory
  panel/         live panel (#117): view model (mapped fields only), event hub, recorder, 127.0.0.1 SSE host, static UI
web/             website preview (#117 phase 3): demo engine, scripted assistant, chat; built by scripts/build_web.py
tests/           pytest; no hardware
fixtures/        redacted device dumps
```

Mutating MCP tools go only in `server._register_mutating_tools`, which is
skipped when `RCD_READ_ONLY` is set.

## Dev commands

```sh
uv sync --all-extras          # Python 3.12 (.python-version) + deps, incl. the audio extra
uv run pytest                 # tests (add --cov=rodecaster_mcp for coverage)
uv run ruff check             # lint
uv run ruff format --check    # format check (uv run ruff format to fix)
uv run mypy src               # strict type check
node --test web/test/*.test.mjs   # website preview tests (no npm deps)
uv run rodecaster-mcp     # run the server over stdio
npx @modelcontextprotocol/inspector uv run rodecaster-mcp   # manual testing
```

Env flags: `RCD_DRY_RUN` (default on; off with `RCD_SIMULATOR`), `RCD_READ_ONLY` (default off),
`RCD_SNAPSHOT_DIR` (default `~/.local/state/rodecaster-mcp/snapshots`),
`RCD_SIMULATOR` (`duo`/`pro2`: a virtual console; the USB transport is never built),
`RCD_RECORD` (simulator only: record panel events to a `.jsonl`).
Panel event contract: `docs/panel-events.md`; regenerate the sample with
`uv run python scripts/record_sample_session.py`.
`uv run python scripts/sim_smoke.py` drives the real server over stdio against the simulator.

## Working together (two people, two Claude sessions)

Each person's Claude only knows what is in this repo and on GitHub; memory,
chat history and scratchpads stay on each person's machine. So:

- **Write durable knowledge into the repo:** protocol findings in
  `docs/DUO-PROTOCOL.md` / `docs/PRO2-PROTOCOL.md`, decisions in PLAN.md §7,
  per-PR history in STATUS.md. Don't leave a finding only in a chat.
- **Start from an issue.** Before starting, read the issue and its comments,
  and comment when you pick it up. Branch names: `scott/<topic>` or
  `yash/<topic>`. The PR says `Closes #N`; anything learned along the way goes
  in the PR description or back in the issue.
- **The other person reviews.** Every PR gets one human approval from the
  person who didn't write it (run `/code-review <PR#>` in your own Claude
  session first). Changes to the safety rules or `safety/` need both. Nobody
  pushes to `main` directly; CI must be green. **For now this is an honor
  system:** branch protection is not turned on yet, so GitHub won't stop a push
  or a merge. (Public repos can enforce it; turning it on is Scott's call.) Check
  the PR's approvals and CI yourself before merging.
- **Hardware stays with its owner.** Scott runs Duo checks and writes; Yash runs
  Pro II checks and writes. Label checks as `H<n>` (Duo) or `P-H<n>` (Pro II)
  in issues and in the protocol docs.
- **Shared Claude settings** are in `.claude/settings.json` (committed). Personal
  overrides go in `.claude/settings.local.json` (gitignored).

## Git

- Work on feature branches (`scott/…`, `yash/…`); `main` must stay green in CI (ubuntu + macOS).
- The GitHub repo `scottdsauer/rodecaster-mcp` is **public** (since 2026-11-28), started fresh from the private development repo, now `rodecaster-mcp-private` and archived, so no earlier history is published (#17). Issue numbers carry over: #1–#66 match the private tracker, and closed ones are placeholders. The package, command and MCP server were renamed to `rodecaster-mcp` / `rodecaster_mcp` / `rodecaster` on 2026-11-29 (redoing private PR #30).
- **Every commit made with Claude ends with a Co-Authored-By trailer** naming the
  Claude model that helped, for example:

  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  ```
