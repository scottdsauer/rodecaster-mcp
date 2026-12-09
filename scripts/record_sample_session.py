"""Record a scripted simulator session for the panel's replay mode (#117).

Drives the real server in process against RCD_SIMULATOR=duo, with RCD_RECORD
set, through a short "get me ready for a call" session with reasons, and
writes docs/examples/simulator-session/session.jsonl. No hardware.

    uv run python scripts/record_sample_session.py [out.jsonl]

The calls are scripted here, not chosen by a model; phase 3 records a real
Claude session. Pauses between calls keep the replay readable.
"""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
from mcp.client import Client

from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore

OUT = Path("docs/examples/simulator-session/session.jsonl")
PAUSE_S = 1.5

STEPS: list[tuple[str, dict[str, Any]]] = [
    ("open_panel", {}),
    ("list_channels", {}),
    ("take_snapshot", {"label": "before call", "reason": "a safety net before changing anything"}),
    (
        "set_processing",
        {
            "channel": "Channel 3",
            "processor": "hpf",
            "enabled": True,
            "reason": "cut the laptop fan rumble on the computer audio",
        },
    ),
    (
        "mute_channel",
        {"channel": "Channel 3", "reason": "stop laptop notifications reaching the call"},
    ),
    ("mute_channel", {"channel": "Channel 2", "reason": "make sure the wireless mic stays off"}),
    ("@desk", {"action": "fader", "fader": 4, "level": 0.85}),  # a hand: call volume up
    ("@desk", {"action": "mute", "fader": 1}),  # a hand: cough button
    ("@desk", {"action": "mute", "fader": 1}),
    ("unmute_channel", {"channel": "Channel 3", "reason": "call's over: computer audio back on"}),
    ("diff_snapshot", {}),
]


def _desk(url: str, action: dict[str, Any]) -> int:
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
    if status != 200:  # the sample must not silently lack its 'at the console' events
        raise SystemExit(f"desk action {action} failed: HTTP {status}")
    return status


async def main(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # the recorder never overwrites; this script replaces its own
    with tempfile.TemporaryDirectory() as snapshots:
        settings = Settings(simulator="duo", dry_run=False, record=str(out))
        server = build_server(settings, snapshot_store=SnapshotStore(Path(snapshots)))
        async with Client(server) as client:
            url = ""
            for name, args in STEPS:
                if name == "@desk":  # a person at the (virtual) console, not Claude
                    status = await anyio.to_thread.run_sync(_desk, url, args)
                    print(f"{'desk ' + args['action']:16} {status}")
                else:
                    result = await client.call_tool(name, args)
                    if name == "open_panel":
                        url = (result.structured_content or {})["url"]
                    print(f"{name:16} {'refused' if result.is_error else 'ok'}")
                await anyio.sleep(PAUSE_S)
    print(f"wrote {out}")  # (the recorder logs the exact path it used)


if __name__ == "__main__":
    anyio.run(main, Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
