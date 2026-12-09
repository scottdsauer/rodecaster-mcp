# Virtual console phase 1: shipped simulator: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `RCD_SIMULATOR=duo|pro2` runs the real MCP server against a
built-in virtual console (Duo starts from a hand-written meeting show), with
safety rules A–D from the spec and a CI job that drives it over stdio.

**Architecture:** A new `rodecaster_mcp.simulator` package owns the
`SimulatedDevice` (moved from `transport/mock.py`), the shipped structure
fixtures, the firmware's mute cascade, and the demo show loader. `Settings`
gains `simulator`; `build_server` swaps in a simulator transport factory and
a separate snapshot folder. `DeviceManager.simulated` skips the RØDECaster App
guard (nothing to share) and is reported in status, server info and every
write outcome.

**Tech Stack:** Python 3.12, mcp 2.x `MCPServer`, pytest + anyio, hatchling
(package data is included automatically), `tomllib`.

Spec: `docs/specs/2026-12-08-virtual-console-design.md`. Issue #117.

## Global Constraints

- No CLAUDE.md safety rule changes. Do not edit `src/rodecaster_mcp/safety/`.
- Tests never touch hardware and never `import hid`.
- Simulator mode never constructs `HidTransport`; real mode never falls back to the simulator.
- In simulator mode `RCD_DRY_RUN` defaults to off; explicit values are honored. Real mode default stays on.
- `verified_on` is never changed by simulator code.
- Simulator snapshots live in `<snapshot dir>/simulated/` and carry `simulated: true`; untagged snapshots count as real; restore refuses a mismatch.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Gates before each commit: `uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest -q`.

## File structure

| File | Responsibility |
|---|---|
| `src/rodecaster_mcp/simulator/__init__.py` | Public API: `SimulatedDevice`, `SimModel`, `simulator_from_env`, `simulator_factory` |
| `src/rodecaster_mcp/simulator/device.py` | `SimulatedDevice` (moved verbatim) |
| `src/rodecaster_mcp/simulator/console.py` | Load shipped fixture, link first-run MIX cells, firmware mute cascade, build the factory |
| `src/rodecaster_mcp/simulator/show.py` | Parse + apply a demo show TOML |
| `src/rodecaster_mcp/simulator/data/*.frame` | Copies of the two public structure fixtures |
| `src/rodecaster_mcp/simulator/shows/duo-meeting.toml` | The hand-written Duo show |
| `src/rodecaster_mcp/transport/mock.py` | Keeps `MockTransport`; re-exports `SimulatedDevice` |
| `src/rodecaster_mcp/config.py` | `ENV_SIMULATOR`, `simulator_from_env` parsing |
| `src/rodecaster_mcp/server.py` | `Settings.simulator`, wiring, instructions line, `[SIMULATOR]` approval prefix |
| `src/rodecaster_mcp/device.py` | `DeviceManager(simulated=...)`, skip app guard when simulated |
| `src/rodecaster_mcp/schemas.py`, `handlers.py` | `simulated` on `Status`, `ServerInfo`, `WriteOutcome` |
| `src/rodecaster_mcp/snapshot/capture.py`, `restore.py`, `handlers.py` | `simulated` tag, mismatch refusal |
| `scripts/sim_smoke.py` + `.github/workflows/ci.yml` | stdio smoke job |
| `tests/test_simulator_*.py` | New tests |

---

### Task 1: `simulator` package with the moved device and shipped fixtures

**Files:**
- Create: `src/rodecaster_mcp/simulator/__init__.py`, `simulator/device.py`, `simulator/console.py`, `simulator/data/duo-fw1.7.7.frame`, `simulator/data/pro2-fw1.8.0.frame`
- Modify: `src/rodecaster_mcp/transport/mock.py` (remove the class, import it)
- Test: `tests/test_simulator_console.py`

**Interfaces:**
- Produces: `SimModel` (StrEnum `duo`, `pro2`); `base_root(model: SimModel) -> Node` (fresh copy, first-run MIX cells linked); `mute_cascade(frame: ch.PropertyChanged, root: Node) -> None`; `SimulatedDevice` importable from both `rodecaster_mcp.simulator` and `rodecaster_mcp.transport`.

- [ ] **Step 1: Copy fixtures into the package.** `cp fixtures/duo-fw1.7.7/full-sync-structure.frame src/rodecaster_mcp/simulator/data/duo-fw1.7.7.frame` (same for pro2-fw1.8.0).
- [ ] **Step 2: Failing tests.**

```python
# tests/test_simulator_console.py
from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.simulator import SimModel, SimulatedDevice
from rodecaster_mcp.simulator.console import DATA_DIR, base_root, mute_cascade
from rodecaster_mcp.transport import SimulatedDevice as ReExported
from tests import fixture_data as fx

def test_shipped_fixtures_match_repo_fixtures() -> None:
    assert (DATA_DIR / "duo-fw1.7.7.frame").read_bytes() == fx.duo177_raw()
    assert (DATA_DIR / "pro2-fw1.8.0.frame").read_bytes() == fx.pro2_180_raw()

def test_reexport_is_same_class() -> None:
    assert ReExported is SimulatedDevice

def test_base_root_detects_model_and_links_first_run() -> None:
    for model, expected, fw in ((SimModel.DUO, DeviceModel.DUO, "1.7.7"), (SimModel.PRO2, DeviceModel.PRO2, "1.8.0")):
        root = base_root(model)
        ident = detect_model(root)
        assert (ident.model, ident.firmware) == (expected, fw)
        lay = discover_layout(StateTree(root))
        start, length = lay.mix_runs[0]
        assert all(root.children[i].properties["mixLink"] == jv.VBool(True) for i in range(start, start + length))

def test_base_root_is_a_fresh_copy() -> None:
    a = base_root(SimModel.DUO); a.children[0].properties["x"] = jv.VBool(True)
    assert "x" not in base_root(SimModel.DUO).children[0].properties

def test_mute_cascade_follows_linked_cells() -> None:
    root = base_root(SimModel.DUO)
    lay = discover_layout(StateTree(root))
    strip = lay.first_channel
    src = root.children[strip].properties["channelInputSource"].value
    mute_cascade(ch.PropertyChanged((strip,), "channelOutputMute", jv.VBool(True)), root)
    cells = [lay.mix_cell(src, b) for b in range(lay.mixes_per_source)]
    assert all(root.children[p[0]].properties["mixMute"] == jv.VBool(True) for p in cells)
```

(Adjust the `StateTree(...)` constructor and `DeviceModel.PRO2` member name to what the code defines; check `model/tree.py` and `model/capabilities.py` first.)

- [ ] **Step 3: Run** `uv run pytest tests/test_simulator_console.py -q` → FAIL (no module).
- [ ] **Step 4: Implement.** Move the `SimulatedDevice` class and `SideEffect` alias verbatim from `transport/mock.py` to `simulator/device.py`; in `mock.py` replace them with `from rodecaster_mcp.simulator.device import SideEffect, SimulatedDevice` (keep the name in `__all__`). `console.py`:

```python
DATA_DIR = Path(__file__).parent / "data"

class SimModel(StrEnum):
    DUO = "duo"
    PRO2 = "pro2"

_FRAMES = {SimModel.DUO: "duo-fw1.7.7.frame", SimModel.PRO2: "pro2-fw1.8.0.frame"}

@cache
def _body(model: SimModel) -> bytes:
    raw = (DATA_DIR / _FRAMES[model]).read_bytes()
    if int.from_bytes(raw[:4], "little") != len(raw) - 4:
        raise ValueError(f"{_FRAMES[model]}: bad length prefix")
    return raw[4:]

def base_root(model: SimModel) -> Node:
    frame = ch.decode_change(_body(model))
    assert isinstance(frame, ch.FullSync)
    root = frame.root  # decode returns a fresh tree each call
    lay = discover_layout(StateTree(root))
    if lay.mix_runs:  # the sanitizer zeroed mixLink; a real console links its first run
        start, length = lay.mix_runs[0]
        for i in range(start, start + length):
            root.children[i].properties["mixLink"] = jv.VBool(True)
    return root

def mute_cascade(frame: ch.PropertyChanged, root: Node) -> None:
    """What the firmware does after a strip mute (rule 4): linked mixMute cells follow."""
    if frame.name != "channelOutputMute" or len(frame.path) != 1:
        return
    src = root.children[frame.path[0]].properties.get("channelInputSource")
    if not isinstance(src, jv.VInt):
        return
    lay = discover_layout(StateTree(root))
    if not lay.mix_addressable or not 0 <= src.value < lay.sources:
        return
    for bus in range(lay.mixes_per_source):
        cell = root.children[lay.mix_cell(src.value, bus)[0]]
        if cell.properties.get("mixLink") == jv.VBool(True):
            cell.properties["mixMute"] = frame.value
```

- [ ] **Step 5: Run** the new tests plus `uv run pytest -q` → all pass.
- [ ] **Step 6: Commit** `simulator: ship SimulatedDevice, fixtures and the mute cascade (#117)`.

### Task 2: Demo show

**Files:**
- Create: `src/rodecaster_mcp/simulator/show.py`, `simulator/shows/duo-meeting.toml`
- Test: `tests/test_simulator_show.py`

**Interfaces:**
- Consumes: `base_root`, `SimModel`.
- Produces: `class ShowError(ValueError)`; `load_show(text: str) -> Show`; `apply_show(root: Node, show: Show) -> None`; `builtin_show(model: SimModel) -> Show | None` (Duo: `duo-meeting`; Pro II: `None`).

Show format (every key optional except `[show]`):

```toml
[show]
name = "meeting"
model = "duo"          # must match the console
firmware = "1.7.7"
description = "..."

[[channel]]
channel = "Channel 1"  # resolved with domain.channels.resolve_channel
source = 0             # channelInputSource code
muted = false          # through domain.mute.mute_to_wire
hpf_hz = 80            # through domain.units.hpf_stored (verified map only)
[channel.processing]   # keys from domain.channels.PROCESSORS
hpf = true
noise_gate = true
compressor = true
```

- [ ] **Step 1: Failing tests**: the shipped Duo show loads and applies (Channel 1 unmuted, HPF on at ~80 Hz via `units.hpf_hz`, compressor on); unknown top-level key, unknown channel key, unknown processor, out-of-range `hpf_hz`, `channel = "Channel 99"`, and a model/firmware mismatch each raise `ShowError` naming the offending setting (`"channel[0].processing.reverb"` style); `muted` writes the value `mute_to_wire` returns (polarity stays in the domain layer); `builtin_show(SimModel.PRO2) is None`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `show.py` with frozen dataclasses `Show(name, model, firmware, description, channels)` and `ChannelSettings(channel, source, muted, hpf_hz, processing)`; strict key checking; `apply_show` builds a `StateTree(root)`, checks `detect_model` against the show, resolves each channel, and sets `channelInputSource` (`jv.VInt`), `channelOutputMute`, `hpfFrequency` (`jv.VDouble.of`), and processor bools. Write `duo-meeting.toml`: Channel 1 = podcast mic for calls (source 0, unmuted, HPF on 80 Hz, noise gate, compressor, de-esser on), Channel 2 = USB 1 computer audio (source 7, unmuted, processing off), Channel 3 = Bluetooth phone (source 10, muted), remaining strips untouched. Add a comment header: "Hand-written. Every value here was typed by a person; nothing came from a real console."
- [ ] **Step 4: Run** → pass. **Step 5: Commit** `simulator: hand-written Duo meeting show (#117)`.

### Task 3: Simulator transport factory and env parsing

**Files:**
- Modify: `src/rodecaster_mcp/config.py`, `src/rodecaster_mcp/simulator/__init__.py`, `simulator/console.py`
- Test: `tests/test_simulator_factory.py`

**Interfaces:**
- Produces: `config.ENV_SIMULATOR = "RCD_SIMULATOR"`; `config.simulator_from_env(env=None) -> str | None` (`"duo"`, `"pro2"` or `None`; anything else `ValueError`); `simulator.simulator_factory(model: SimModel) -> Callable[[], MockTransport]` (each call returns a transport over **one shared** `SimulatedDevice`, so a reconnect keeps state; Duo has `late_side_effects = True`).

- [ ] **Step 1: Failing tests**: env parsing (unset/empty → None, `DUO` → `"duo"`, `x` → ValueError); the factory's transport opens and a `DeviceSession` over it syncs a tree whose Channel 1 is unmuted with HPF on (Duo show applied); two factory calls share the device; Pro II factory yields a Pro II tree.
- [ ] **Step 2–4:** implement, run, pass. **Step 5: Commit** `simulator: transport factory and RCD_SIMULATOR (#117)`.

### Task 4: Server wiring, simulated flag, app guard

**Files:**
- Modify: `server.py` (`Settings`, `build_server`, `_instructions`, approval message), `device.py`, `schemas.py`, `handlers.py`
- Test: `tests/test_simulator_server.py`

**Interfaces:**
- Consumes: `simulator_from_env`, `simulator_factory`.
- Produces: `Settings.simulator: str | None = None`; `DeviceManager(..., simulated: bool = False)` + `.simulated`; `Status.simulated`, `ServerInfo.simulated`, `WriteOutcome.simulated` (all `bool = False`).

- [ ] **Step 1: Failing tests** (in-memory `Client(server)` as in `tests/test_mcp_server.py`):
  - `Settings.from_env({"RCD_SIMULATOR": "duo"})` → `simulator="duo"`, `dry_run=False`; with `RCD_DRY_RUN=1` too → `dry_run=True`; without → unchanged defaults.
  - `build_server(Settings(simulator="duo", dry_run=False))`: `get_status` → connected, model duo, `simulated` true; `server_info.simulated` true; `mute_channel("Channel 1")` → `sent` true, `simulated` true, and a second `list_channels` shows it muted.
  - Pro II: `mute_channel` refused (real writes refused on Pro II), nothing sent.
  - App guard skipped: monkeypatch `app_guard.running_conflicting_apps` to return `["RØDE Central"]`; simulator status still connected.
  - **No fallback:** `build_server(Settings())` with `device.default_transport_factory` monkeypatched to raise `DeviceNotFoundError` → `connected` false, `simulated` false.
  - **No HID:** a subprocess (`sys.executable -I -c ...`) with `RCD_SIMULATOR=duo` builds the server, calls the `get_status` handler, and prints `"hid" in sys.modules` → `False`; and `HidTransport` never constructed (monkeypatch it to raise in-process).
  - Instructions mention `RCD_SIMULATOR` and "say it is simulated".
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement.**
  - `Settings.from_env`: `sim = simulator_from_env(env)`; `dry_run=env_flag(env, ENV_DRY_RUN, default=sim is None)`.
  - `build_server`: if `settings.simulator` and neither `transport_factory` nor `manager` given → `transport_factory = simulator_factory(SimModel(settings.simulator))`; `DeviceManager(..., simulated=settings.simulator is not None)`; snapshot store dir `default_dir() / "simulated"` when simulated (Task 5 uses it).
  - `DeviceManager._guard_apps`: `if self.simulated: return` first line, with a comment (rule 7 protects the real console; a simulated one has nothing to share).
  - `get_status` base dict and `ServerInfo` add `simulated`; `_write` in `handlers.py` sets `simulated=mgr.simulated` on `WriteOutcome`.
  - `_instructions()`: add "If get_status says simulated, you are driving a virtual console started with RCD_SIMULATOR: say it is simulated whenever you report a change; nothing reaches real hardware."
  - Approval elicitation message (server.py around line 554): prefix `"[SIMULATOR] "` when `mgr.simulated`.
- [ ] **Step 4:** full gates pass (update exact listings in existing tests if a schema snapshot compares fields). **Step 5: Commit** `server: RCD_SIMULATOR runs against the virtual console (#117)`.

### Task 5: Snapshots stay on their side

**Files:**
- Modify: `snapshot/capture.py` (`Snapshot.simulated: bool = False`, `to_json`/`from_json` with missing → False, `capture(..., simulated: bool = False)`), `snapshot/handlers.py` and `snapshot/auto.py` call sites (pass `mgr.simulated`), `snapshot/restore.py` (refuse mismatch), `server.py` (store dir)
- Test: `tests/test_simulator_snapshots.py`

- [ ] **Step 1: Failing tests**: a simulator server's `take_snapshot` writes into `<dir>/simulated/` and the JSON has `"simulated": true`; a real server's `list_snapshots` (same base dir) doesn't see it; an untagged JSON loads as real; `plan_restore` of a simulated snapshot against a real (rig) console is refused with a message containing "simulated", and the reverse is refused too (copy the file across folders to set it up).
- [ ] **Step 2–4:** implement, run, pass. In `restore.py`, compare `snapshot.simulated` with a `live_simulated: bool` passed in from the handler (from `mgr.simulated`), next to the existing model/firmware check, same refusal style. **Step 5: Commit** `snapshot: keep simulated and real snapshots apart (#117)`.

### Task 6: Pins, CI smoke, docs

**Files:**
- Create: `scripts/sim_smoke.py`, `tests/test_simulator_pins.py`
- Modify: `.github/workflows/ci.yml`, `README.md`, `CLAUDE.md` (layout + env flags only, not the safety rules), `STATUS.md`

- [ ] **Step 1: Pins test**: `verified_on` of every allowlist entry equals a literal copy of today's values (so any simulator code path that changes it fails), and `rodecaster_mcp.simulator` source contains no `verified_on` reference (grep the package files).
- [ ] **Step 2: Smoke script**: uses `mcp.client.stdio` to spawn `sys.executable -m rodecaster_mcp.server` (or the `rodecaster-mcp` entry point) with `RCD_SIMULATOR=duo` and a temp `RCD_SNAPSHOT_DIR`, calls `get_status` (asserts connected, simulated, model duo) and `list_channels` (asserts Channel 1 unmuted), exits non-zero on any failure. Check the mcp 2.x stdio client API in the installed package before writing it.
- [ ] **Step 3: CI**: add a step `Simulator smoke (stdio)` → `uv run python scripts/sim_smoke.py` after Tests.
- [ ] **Step 4: Docs**: README "Try it without a console" section (`RCD_SIMULATOR=duo`, what's simulated, what isn't: voice check not yet); CLAUDE.md layout line for `simulator/` and env flag `RCD_SIMULATOR`; STATUS.md dated entry.
- [ ] **Step 5:** gates + `uv run python scripts/sim_smoke.py` pass. **Commit** `simulator: CI smoke over stdio, pins and docs (#117)`.

## Self-review

- Spec coverage: components 1–2 (Tasks 1–3), safety A (Task 4 no-HID/no-fallback/flags/instructions), B (Task 4 Pro II refusal, approval prefix, unchanged gates), C (Task 6 pins), D (Task 5), dry-run default (Task 4), phase 1 testing table (Tasks 1–6), CI job (Task 6). Voice check "not available in the simulator yet" message: add to Task 4. `voicecheck_handlers` status check: when `mgr.simulated`, voice-check tools return a `ToolError("not available in the simulator yet (phase 3)")`.
- Show errors report the setting name, not a line number (tomllib gives no positions after parsing); spec updated to match.
