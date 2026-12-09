"""Export the website preview's engine data and golden event stream (#117 phase 3).

Drives the real server in process against RCD_SIMULATOR=duo, records the panel
event stream, and writes:

* ``web/data/demo.json``: the console values, refusal texts and checkup rules
  the browser engine copies (never hand-typed; they come from the real server);
* ``web/test/golden.jsonl``: a normalized event stream the JS engine must
  reproduce exactly;
* ``web/test/scenario.json``: SCENARIO as ``[[tool, args], ...]`` (the checkup
  profile as ``"@profile"``) so the JS fidelity test runs the same steps.

    uv run python scripts/web_golden.py           # regenerate
    uv run python scripts/web_golden.py --check   # exit 1 with a diff if stale

No hardware. Snapshot ids and event timestamps never reach the outputs.
"""

from __future__ import annotations

import difflib
import http.client
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
from mcp.client import Client

from rodecaster_mcp import __version__
from rodecaster_mcp.checkup import console_rules, engine, kb
from rodecaster_mcp.domain.channels import PROCESSORS
from rodecaster_mcp.domain.mute import MUTE_PROPERTY
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.safety.allowlist import find_entry
from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore

ROOT = Path(__file__).resolve().parent.parent
DEMO = Path("web/data/demo.json")
GOLDEN = Path("web/test/golden.jsonl")
SCENARIO_JSON = Path("web/test/scenario.json")

CHECKUP_PROFILE: dict[str, Any] = {
    "show_type": "call_in",
    "channels": [
        {"channel": "Channel 1", "in_use": True, "who": "host", "mic_type": "dynamic"},
        {"channel": "Channel 2", "in_use": False},
        {"channel": "Channel 3", "in_use": True, "who": "computer audio"},
        {"channel": "Channel 4", "in_use": True, "who": "the call"},
    ],
}

# Shared meaning with the JS engine tests (Task 4): "@desk" is a hand at the
# virtual console, "@last_plan" is the previous plan_restore's plan_id.
SCENARIO: list[tuple[str, dict[str, Any]]] = [
    ("get_status", {}),
    ("mute_channel", {"channel": "Channel 5"}),  # refused: no input source assigned
    ("mute_channel", {"channel": "Channel 12"}),  # refused: unknown channel
    ("mute_channel", {"channel": "Channel 3"}),  # sent: takes "auto: before mute_channel"
    ("diff_snapshot", {}),  # no user snapshot yet: compares with the automatic one
    ("unmute_channel", {"channel": "Channel 3"}),  # same burst: no second auto snapshot
    ("take_snapshot", {"label": "before"}),
    ("mute_channel", {"channel": "Channel 1"}),
    ("mute_channel", {"channel": "Channel 1"}),  # noop
    ("@desk", {"action": "mute", "fader": 2}),  # hand: Wireless unmuted
    ("@desk", {"action": "fader", "fader": 4, "level": 0.85}),
    ("set_processing", {"channel": "Channel 1", "processor": "hpf", "enabled": False}),
    ("mute_channel", {"channel": "Channel 9"}),  # refused: master
    ("mute_channel", {"channel": "Channel 2"}),  # refused: unmapped
    ("set_processing", {"channel": "Channel 1", "processor": "eq", "enabled": True}),  # tier
    ("run_checkup", {"profile": CHECKUP_PROFILE}),
    ("diff_snapshot", {}),
    ("plan_restore", {}),
    ("restore_snapshot", {"plan_id": "@last_plan"}),
    ("run_checkup", {"profile": CHECKUP_PROFILE}),
]

RULES = (
    console_rules.IN_USE_CHANNEL_MUTED,
    console_rules.UNUSED_CHANNEL_LIVE,
    console_rules.STRIP_LIVE_WITHOUT_SOURCE,
    console_rules.PROCESSING_BYPASSED,
)

ERROR_PREFIX = "Error executing tool "
SETTLE_S = 1.2
"""After each step: longer than the hub's 1.0s cause window, so a later hand change
is never blamed on an earlier write, and the poller (0.1s) has published every change."""


def _desk(url: str, action: dict[str, Any]) -> None:
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    conn.request(
        "POST",
        "/desk",
        body=json.dumps(action).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Panel-Token": url.split("token=")[1],
            "Origin": f"http://{parts.netloc}",
        },
    )
    try:
        status = conn.getresponse().status
    finally:
        conn.close()
    if status != 200:
        raise SystemExit(f"desk action {action} failed: HTTP {status}")


def _strip_error(text: str) -> str:
    """``Error executing tool <name>: <detail>`` -> ``<detail>``."""
    if text.startswith(ERROR_PREFIX):
        _, _, text = text.partition(": ")
    return text


async def _run(record: Path, snapshots: Path) -> list[tuple[str, dict[str, Any], Any]]:
    """Run SCENARIO; return (tool, args, result) with text/structured per call."""
    out: list[tuple[str, dict[str, Any], Any]] = []
    settings = Settings(simulator="duo", dry_run=False, record=str(record))
    server = build_server(settings, snapshot_store=SnapshotStore(snapshots))
    async with Client(server) as client:
        opened = await client.call_tool("open_panel", {})
        url = (opened.structured_content or {})["url"]
        last_plan = ""
        for name, args in SCENARIO:
            if name == "@desk":
                await anyio.to_thread.run_sync(_desk, url, args)
                out.append((name, args, None))
                await anyio.sleep(SETTLE_S)
                continue
            args = {k: (last_plan if v == "@last_plan" else v) for k, v in args.items()}
            result = await client.call_tool(name, args)
            text = " ".join(c.text for c in result.content if hasattr(c, "text"))
            if result.is_error:
                payload: Any = {"is_error": True, "text": _strip_error(text)}
            else:
                payload = {"is_error": False, "structured": result.structured_content or {}}
            if name == "plan_restore" and not result.is_error:
                last_plan = payload["structured"]["plan_id"]
            out.append((name, args, payload))
            await anyio.sleep(SETTLE_S)
    return out


async def _probe_unmute_noop(snapshots: Path) -> str:
    """The scenario never unmutes an unmuted strip, so ask a throwaway session."""
    settings = Settings(simulator="duo", dry_run=False)
    server = build_server(settings, snapshot_store=SnapshotStore(snapshots))
    async with Client(server) as client:
        result = await client.call_tool("unmute_channel", {"channel": "Channel 1"})
    assert not result.is_error and (result.structured_content or {})["noop"]
    return str((result.structured_content or {})["message"])


def _tiers() -> dict[str, int]:
    tiers: dict[str, int] = {}
    for proc, prop in PROCESSORS.items():
        entry = find_entry("CHANNEL", prop)
        assert entry is not None, prop
        tiers[proc] = int(entry.tier)
    return tiers


def _read_events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _call(
    results: list[tuple[str, dict[str, Any], Any]], tool: str, nth: int = 0
) -> dict[str, Any]:
    return [r for r in results if r[0] == tool][nth][2]


def _mute_call(results: list[tuple[str, dict[str, Any], Any]], channel: str, nth: int) -> Any:
    return [r for r in results if r[0] == "mute_channel" and r[1]["channel"] == channel][nth][2]


_BOOL_WORDS = {"muted": True, "unmuted": False, "True": True, "False": False}
_SUMMARY = re.compile(r"^(?P<where>.+) (?P<prop>\S+): (?P<from>.+) -> (?P<to>.+)$")


def _view_field(prop: str) -> str | None:
    """A CHANNEL property name -> the engine's view-model field (None: not mapped)."""
    if prop == MUTE_PROPERTY:
        return "muted"
    for proc, name in PROCESSORS.items():
        if name == prop:
            return f"processing.{proc}"
    return None


def _plan_writes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Each planned write as channel, view field and live -> target value."""
    out = []
    for w in plan["writes"]:
        m = _SUMMARY.match(w["summary"])
        assert m and w["node_type"] == "CHANNEL", w
        field = _view_field(w["property"])
        assert field is not None, w
        out.append(
            {
                "channel": m["where"],
                "field": field,
                "from": _BOOL_WORDS[m["from"]],
                "to": _BOOL_WORDS[m["to"]],
            }
        )
    return out


def _diff_result(payload: dict[str, Any]) -> dict[str, Any]:
    """Which snapshot a diff used, and its strip-level changes in view fields.

    The real diff also lists every linked mixMute cell a strip mute sets, and
    properties the view model doesn't map; the engine shows only mapped fields.
    """
    s = payload["structured"]
    changes = sorted(
        [c["where"], f]
        for c in s["changes"]
        if c["node_type"] == "CHANNEL" and (f := _view_field(c["name"])) is not None
    )
    return {
        "type": "result",
        "tool": "diff_snapshot",
        "snapshot": s["snapshot"]["label"],
        "changes": changes,
    }


def _finding_pairs(payload: dict[str, Any]) -> list[list[str | None]]:
    pairs = [[f["rule"], f["channel"]] for f in payload["structured"]["findings"]]
    return sorted(pairs, key=lambda p: (p[0] or "", p[1] or ""))


def build(record: Path, snapshots: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    results = anyio.run(_run, record, snapshots)
    events = _read_events(record)

    hello = next(e for e in events if e["type"] == "hello")
    state = next(e for e in events if e["type"] == "state")
    hello = {k: v for k, v in hello.items() if k != "t"}
    channels = state["channels"]

    first_checkup = _call(results, "run_checkup", 0)
    model = kb.MODEL_KEYS[DeviceModel.DUO]
    rules = {
        r.id: {
            "severity": r.severity,
            "why": r.reason(),
            "citation": (c := engine._citation(r, model)).citation,
            "url": c.url,
        }
        for r in RULES
    }
    advice = [
        {k: a[k] for k in ("title", "summary", "citation", "url")}
        for a in first_checkup["structured"]["advice"][:3]
    ]

    demo = {
        "schema": 1,
        "hello": hello,
        "channels": channels,
        "unassigned": [
            c["name"] for c in channels if c["source_hint"] == "unassigned" and not c["master"]
        ],
        "tiers": _tiers(),
        "props": {**PROCESSORS, "mute": MUTE_PROPERTY},
        "refusals": {
            "master": _mute_call(results, "Channel 9", 0)["text"],
            "unassigned_mute": _mute_call(results, "Channel 5", 0)["text"],
            "unmapped_mute": {"Channel 2": _mute_call(results, "Channel 2", 0)["text"]},
            "tier": _call(results, "set_processing", 1)["text"],
        },
        "messages": {
            "sent": _mute_call(results, "Channel 1", 0)["structured"]["message"],
            "noop_mute": _mute_call(results, "Channel 1", 1)["structured"]["message"],
            "noop_unmute": anyio.run(_probe_unmute_noop, snapshots),
        },
        "checkup": {"profile": CHECKUP_PROFILE, "rules": rules, "advice": advice},
    }
    demo["server_version"] = __version__
    return demo, _golden(events, results)


def _golden(
    events: list[dict[str, Any]], results: list[tuple[str, dict[str, Any], Any]]
) -> list[dict[str, Any]]:
    plan = _call(results, "plan_restore")["structured"]
    checkups = iter([_call(results, "run_checkup", 0), _call(results, "run_checkup", 1)])
    diffs = iter([r[2] for r in results if r[0] == "diff_snapshot"])
    starts: dict[str, dict[str, Any]] = {}
    lines: list[dict[str, Any]] = []
    for e in events:
        t = e["type"]
        if t == "activity" and e["phase"] == "start":
            starts[e["id"]] = e
        elif t == "activity" and e["phase"] == "end" and e["tool"] != "open_panel":
            # the panel's args (server._panel_args); plan ids are random, so named
            args = {
                k: ("@last_plan" if k == "plan_id" else v)
                for k, v in starts[e["id"]]["args"].items()
            }
            line = {"type": "activity", "tool": e["tool"], "args": args, "outcome": e["outcome"]}
            if e["outcome"] == "refused":
                line["detail"] = e.get("detail")
            lines.append(line)
            if e["tool"] == "plan_restore":
                lines.append(
                    {
                        "type": "result",
                        "tool": "plan_restore",
                        "write_count": plan["write_count"],
                        "by_hand_count": plan["by_hand_count"],
                        "writes": _plan_writes(plan),
                    }
                )
            elif e["tool"] == "diff_snapshot":
                lines.append(_diff_result(next(diffs)))
            elif e["tool"] == "run_checkup":
                lines.append(
                    {
                        "type": "result",
                        "tool": "run_checkup",
                        "findings": _finding_pairs(next(checkups)),
                    }
                )
        elif t == "change":
            lines.append(
                {
                    "type": "change",
                    "channel": e["channel"],
                    "field": e["field"],
                    "from": e["from"],
                    "to": e["to"],
                    "by": "hand" if e["cause"] is None else "claude",
                }
            )
        elif t == "snapshot":
            lines.append({"type": "snapshot", "action": e["action"]})
    return _settle_restore(lines)


def _settle_restore(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Put a restore's changes after its ``snapshot restored`` line.

    The poller publishes those changes while the restore runs, so whether they land
    just before or just after the restore's own end events is a race in the real
    stream. The golden fixes one order; the JS engine emits the same.
    """
    start = next(
        i
        for i, x in enumerate(lines)
        if x.get("tool") == "plan_restore" and "findings" not in x and "write_count" in x
    )
    done = next(i for i, x in enumerate(lines) if x.get("action") == "restored")
    window = lines[start + 1 : done + 1]
    changes = [x for x in window if x["type"] == "change"]
    rest = [x for x in window if x["type"] != "change"]
    tail = lines[done + 1 :]
    # changes that landed after the restored line, up to the next checkup
    nxt = next((i for i, x in enumerate(tail) if x["type"] != "change"), len(tail))
    changes += tail[:nxt]
    return lines[: start + 1] + rest + changes + tail[nxt:]


def render_scenario() -> str:
    steps = [
        [tool, {k: ("@profile" if v is CHECKUP_PROFILE else v) for k, v in args.items()}]
        for tool, args in SCENARIO
    ]
    return json.dumps(steps, ensure_ascii=False, sort_keys=True, indent=1) + "\n"


def render(demo: dict[str, Any], golden: list[dict[str, Any]]) -> tuple[str, str]:
    d = json.dumps(demo, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    g = "".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in golden)
    return d, g


def main(argv: list[str]) -> int:
    check = "--check" in argv
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        (tmpdir / "snaps").mkdir()
        demo, golden = build(tmpdir / "session.jsonl", tmpdir / "snaps")
    demo_text, golden_text = render(demo, golden)
    targets = [
        (ROOT / DEMO, demo_text),
        (ROOT / GOLDEN, golden_text),
        (ROOT / SCENARIO_JSON, render_scenario()),
    ]
    if check:
        bad = False
        for path, text in targets:
            have = path.read_text() if path.exists() else ""
            if have != text:
                bad = True
                sys.stdout.writelines(
                    difflib.unified_diff(
                        have.splitlines(keepends=True),
                        text.splitlines(keepends=True),
                        f"a/{path.relative_to(ROOT)}",
                        f"b/{path.relative_to(ROOT)}",
                    )
                )
        return 1 if bad else 0
    for path, text in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
