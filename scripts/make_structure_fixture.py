"""Build a publishable structural fixture from a private full-sync capture.

Usage (offline; never touches the device)::

    uv run python scripts/make_structure_fixture.py RAW_REPORTS.bin OUT.frame

``RAW_REPORTS.bin`` is a private capture: concatenated 256-byte report-4s of
one full sync. It holds secrets (the Wi-Fi password among them) and must never
be committed. This script reassembles it, decodes it with our codec, replaces
every value with a type-preserving neutral value
(:func:`rodecaster_duo_mcp.model.sanitize.sanitize_structure`), re-encodes the
tree and writes ``u32le body_len | body`` (one HID message, unchunked).
It prints the manifest numbers for the result.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from rodecaster_duo_mcp.model.sanitize import is_sanitized, sanitize_structure
from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol.constants import REPORT_SIZE
from rodecaster_duo_mcp.protocol.valuetree import Node


def _size(node: Node) -> tuple[int, int]:
    nodes, props = 1, len(node.properties)
    for child in node.children:
        n, p = _size(child)
        nodes, props = nodes + n, props + p
    return nodes, props


def main(src: Path, out: Path) -> None:
    raw = src.read_bytes()
    if len(raw) % REPORT_SIZE:
        raise SystemExit(f"{src}: not a whole number of {REPORT_SIZE}-byte reports")
    reassembler = hf.Reassembler()
    messages: list[hf.Inbound] = []
    for i in range(0, len(raw), REPORT_SIZE):
        messages += reassembler.push(raw[i : i + REPORT_SIZE])
    bodies = [m.body for m in messages if isinstance(m, hf.Message)]
    if len(bodies) != 1 or reassembler.integrity_total:
        raise SystemExit(f"expected exactly one clean message, got {len(bodies)}")
    frame = ch.decode_change(bodies[0])
    if not isinstance(frame, ch.FullSync):
        raise SystemExit("the capture is not a full sync")
    clean = sanitize_structure(frame.root)
    assert is_sanitized(clean)
    body = ch.encode_change(ch.FullSync(clean))
    data = hf.frame_message(body)
    out.write_bytes(data)
    nodes, props = _size(clean)
    print(f"capture_reports = {len(raw) // REPORT_SIZE}")
    print(f"capture_body_bytes = {len(bodies[0])}")
    print(f"fixture_bytes = {len(data)}")
    print(f'sha256 = "{hashlib.sha256(data).hexdigest()}"')
    print(f"expected_nodes = {nodes}")
    print(f"expected_properties = {props}")
    print(f"root_children = {len(clean.children)}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
