"""Read-only desk watcher for hardware checks (issue #13; see DUO-PROTOCOL.md §8).

Sends ONLY session-open (report 3). Never report 1, never propertyChanged.
Holds the device, drains continuously (rule 3), logs every inbound change
with node type + path, secrets redacted.

Usage (from the repo, console connected, RØDECaster App QUIT - see #32):

    RCD_DRY_RUN=1 uv run python scripts/desk_watch.py OUT_DIR

Write OUT_DIR outside the repo (e.g. a scratch dir). Values are redacted with
the same rules as the MCP, but logs are a private record of one console and
are never committed.

Control: append a line to OUT_DIR/cmd:
  mark <text>   write a marker into events.log
  resync        resend session-open, diff new full sync vs. previous tree
  dump          rewrite tree.json + channels.txt from the current tree
  quit          close cleanly
"""

from __future__ import annotations

import collections
import json
import signal
import sys
import time
from pathlib import Path

from rodecaster_duo_mcp.model.diff import diff_trees, node_type_at
from rodecaster_duo_mcp.model.layout import discover_layout
from rodecaster_duo_mcp.model.redaction import REDACTED, is_secret
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.session import DeviceSession
from rodecaster_duo_mcp.transport.hid_transport import HidTransport

if len(sys.argv) != 2:
    raise SystemExit(__doc__)
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
EVENTS = open(OUT / "events.log", "a", buffering=1)  # noqa: SIM115 - lives for the whole run
CMD = OUT / "cmd"
CMD.touch()
T0 = time.monotonic()

# H18: per-key change counts; throttle chatty keys in the log.
counts: collections.Counter[tuple[str, str]] = collections.Counter()
window: dict[tuple, list[float]] = collections.defaultdict(list)
suppressed: collections.Counter[tuple] = collections.Counter()
WINDOW_S, WINDOW_MAX = 2.0, 4


def log(line: str) -> None:
    EVENTS.write(f"{time.monotonic() - T0:9.3f} {line}\n")


def val(node_type: str | None, name: str, v: jv.Var | None) -> object:
    if v is None:
        return None
    if node_type and is_secret(node_type, name):
        return REDACTED
    return jv.to_python(v)


def dump(tree) -> None:
    (OUT / "tree.json").write_text(json.dumps(tree.to_json(redact=True), indent=1))
    lay = discover_layout(tree)
    lines = [f"layout: {lay}", ""]
    root = tree.root
    for t in ("CHANNEL", "INPUTSOURCE", "MIXMINUSES", "HEADPHONE", "OUTPUT", "RECORDER", "SYSTEM"):
        for start, n in tree.runs(t):
            lines.append(f"== {t} run start={start} len={n}")
            for i in range(start, start + n):
                node = root.children[i]
                props = {k: val(node.type, k, v) for k, v in node.properties.items()}
                lines.append(f"[{i}] {json.dumps(props, default=str)}")
            lines.append("")
    (OUT / "channels.txt").write_text("\n".join(lines))
    log(f"DUMP generation={tree.generation} stale={tree.stale}")


transport = HidTransport()
session = DeviceSession(transport, dry_run=True)


def install_hook(tree) -> None:
    orig = tree.apply

    def apply(frame):
        now = time.monotonic()
        if isinstance(frame, ch.PropertyChanged):
            node = tree.node_at(frame.path)
            ntype = node.type if node is not None else None
            before = node.properties.get(frame.name) if node is not None else None
            key = (frame.path, frame.name)
            counts[(ntype or "?", frame.name)] += 1
            w = [t for t in window[key] if now - t < WINDOW_S]
            w.append(now)
            window[key] = w
            if len(w) <= WINDOW_MAX:
                log(
                    f"PROP {ntype} {list(frame.path)} {frame.name}: "
                    f"{val(ntype, frame.name, before)!r} -> {val(ntype, frame.name, frame.value)!r}"
                )
            else:
                suppressed[key] += 1
        elif not isinstance(frame, ch.FullSync):
            log(f"STRUCT {type(frame).__name__} {frame}")
        result = orig(frame)
        if not isinstance(frame, (ch.PropertyChanged, ch.FullSync)):
            log(f"  -> {result} stale={tree.stale} reason={tree.stale_reason}")
        return result

    tree.apply = apply


running = True


def stop(*_a) -> None:
    global running
    running = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)

t_open = time.monotonic()
tree = session.open()
log(
    f"OPEN full sync in {time.monotonic() - t_open:.3f}s gen={tree.generation} "
    f"children={len(tree.root.children)}"
)
dump(tree)
install_hook(tree)

cmd_pos = CMD.stat().st_size
last_stats = time.monotonic()
try:
    while running:
        session.pump(0.1)
        size = CMD.stat().st_size
        if size > cmd_pos:
            with open(CMD) as f:
                f.seek(cmd_pos)
                new = f.read()
            cmd_pos = size
            for line in new.splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("mark"):
                    log(f"===== MARK {line[4:].strip()} =====")
                elif line == "dump":
                    dump(session.require_tree())
                elif line == "resync":
                    before = session.require_tree().copy()
                    t = time.monotonic()
                    after = session.resync()
                    diffs = diff_trees(before.root, after.root)
                    log(f"RESYNC {time.monotonic() - t:.3f}s, {len(diffs)} diffs")
                    for d in diffs[:200]:
                        log("  " + d.describe(node_type_at(after.root, d.path)))
                elif line == "quit":
                    running = False
        if time.monotonic() - last_stats > 5:
            last_stats = time.monotonic()
            stats = {
                "elapsed_s": round(last_stats - T0, 1),
                "counts": {f"{t}.{n}": c for (t, n), c in counts.most_common()},
                "suppressed": {f"{list(p)}.{n}": c for (p, n), c in suppressed.most_common(40)},
                "decode_errors": session.decode_errors,
                "discarded": session.discarded_messages,
                "stale": session.require_tree().stale,
            }
            (OUT / "stats.json").write_text(json.dumps(stats, indent=1))
finally:
    log("CLOSE")
    session.close()
