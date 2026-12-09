"""CI smoke test: start the real server over stdio against the simulator (#117).

Runs `python -m rodecaster_mcp.server` with RCD_SIMULATOR=duo, as an MCP host
would, then calls get_status and list_channels through an MCP client. Exits
non-zero on any failure. No hardware.

    uv run python scripts/sim_smoke.py
"""

from __future__ import annotations

import sys
import tempfile
from typing import Any

import anyio
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters


def _payload(result: Any, name: str) -> dict[str, Any]:
    if result.is_error or result.structured_content is None:
        raise SystemExit(f"{name} failed: {result.content}")
    return dict(result.structured_content)


async def main() -> None:
    with tempfile.TemporaryDirectory() as snapshots:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "rodecaster_mcp.server"],
            env={"RCD_SIMULATOR": "duo", "RCD_SNAPSHOT_DIR": snapshots},
        )
        async with Client(params) as client:
            status = _payload(await client.call_tool("get_status", {}), "get_status")
            assert status["connected"] is True, status
            assert status["simulated"] is True, status
            assert status["device"]["model"] == "RØDECaster Duo", status
            channels = _payload(await client.call_tool("list_channels", {}), "list_channels")
            ch1 = next(c for c in channels["channels"] if c["name"] == "Channel 1")
            assert ch1["muted"] is False, ch1
    print("simulator smoke OK: Duo connected over stdio, simulated, Channel 1 unmuted")


if __name__ == "__main__":
    anyio.run(main)
