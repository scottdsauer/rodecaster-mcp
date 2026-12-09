"""Record a scripted simulator session for the panel's replay mode (#117).

Drives the real server in process against RCD_SIMULATOR=duo, with RCD_RECORD
set, through a short "get me ready for a call" session with reasons, and
writes docs/examples/simulator-session/session.jsonl. No hardware.

    uv run python scripts/record_sample_session.py [out.jsonl]

The calls are scripted here, not chosen by a model; phase 3 records a real
Claude session. Pauses between calls keep the replay readable.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp.client import Client

from rodecaster_mcp.server import Settings, build_server
from rodecaster_mcp.snapshot.store import SnapshotStore

OUT = Path("docs/examples/simulator-session/session.jsonl")
PAUSE_S = 1.5

STEPS: list[tuple[str, dict[str, Any]]] = [
    ("get_status", {}),
    ("list_channels", {}),
    ("take_snapshot", {"label": "before call", "reason": "a safety net before changing anything"}),
    (
        "set_processing",
        {
            "channel": "Channel 2",
            "processor": "hpf",
            "enabled": True,
            "reason": "cut the laptop fan rumble on the computer audio",
        },
    ),
    ("unmute_channel", {"channel": "Channel 3", "reason": "the dial-in guest joins on the phone"}),
    (
        "mute_channel",
        {"channel": "Channel 2", "reason": "stop laptop notifications reaching the call"},
    ),
    ("mute_channel", {"channel": "Channel 9"}),  # the master strip: refused, on purpose
    ("diff_snapshot", {}),
]


async def main(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # the recorder never overwrites; this script replaces its own
    with tempfile.TemporaryDirectory() as snapshots:
        settings = Settings(simulator="duo", dry_run=False, record=str(out))
        server = build_server(settings, snapshot_store=SnapshotStore(Path(snapshots)))
        async with Client(server) as client:
            for name, args in STEPS:
                result = await client.call_tool(name, args)
                print(f"{name:16} {'refused' if result.is_error else 'ok'}")
                await anyio.sleep(PAUSE_S)
    print(f"wrote {out}")  # (the recorder logs the exact path it used)


if __name__ == "__main__":
    anyio.run(main, Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
