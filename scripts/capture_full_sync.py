"""Capture one raw full sync from a connected console, for a structural fixture.

Usage (console connected, RØDECaster App / RØDE Central NOT running, see #32)::

    uv run python scripts/capture_full_sync.py hw/out/raw-reports-<model>-fw<version>.bin

Read-only. Sends ONLY session-open (one report 3); never report 1, never a
property change: every write goes through the transport's outbound guard.
The reader drains reports from open to close (rule 3).

The output is the full sync's raw report-4s, concatenated (256 bytes each),
which is what ``scripts/make_structure_fixture.py`` reads. It contains the
Wi-Fi password, SSID, IP addresses and serial numbers: write it to ``hw/out/``
or another private place and NEVER commit it (``.gitignore`` covers
``raw-reports*.bin`` and ``hw/out/``).

Prints the P-H1/H1 numbers: time to full sync, report count, drops, body size,
plus model and firmware. Values are not printed.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from rodecaster_mcp.model.capabilities import detect_model
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import hid_framing as hf
from rodecaster_mcp.protocol.constants import REPORT_NOTIFY_IN, REPORT_SIZE
from rodecaster_mcp.transport.hid_transport import HidTransport

SYNC_TIMEOUT_S = 10.0
DRAIN_AFTER_S = 1.0
"""Keep draining briefly after the sync so we never stop reading early (rule 3)."""


def main(out: Path) -> None:
    if out.exists():
        raise SystemExit(f"{out} exists; refusing to overwrite")
    out.parent.mkdir(parents=True, exist_ok=True)
    transport = HidTransport()
    reassembler = hf.Reassembler()
    sync_reports: list[bytes] = []
    body: bytes | None = None
    other_reports = 0
    transport.open()
    try:
        info = transport.device_info
        assert info is not None
        print(f"opened {info.product!r} interface {info.interface_number}")
        start = time.monotonic()
        transport.write(hf.session_open_report())
        deadline = start + SYNC_TIMEOUT_S
        while body is None and time.monotonic() < deadline:
            got = transport.read_stamped(0.2)
            if got is None:
                continue
            report, at = got
            if report[0] == REPORT_NOTIFY_IN:
                sync_reports.append(report)
            else:
                other_reports += 1
            for msg in reassembler.push(report, at=at):
                if isinstance(msg, hf.Message):
                    body = msg.body
        elapsed = time.monotonic() - start
        # Drain anything still arriving before closing (rule 3).
        drain_end = time.monotonic() + DRAIN_AFTER_S
        while time.monotonic() < drain_end:
            if transport.read_stamped(0.1) is not None:
                other_reports += 1
        dropped = transport.dropped_reports
    finally:
        transport.close()
        print("closed the console")

    if body is None:
        raise SystemExit(f"no full sync within {SYNC_TIMEOUT_S:.0f} s; nothing written")
    frame = ch.decode_change(body)
    if not isinstance(frame, ch.FullSync):
        raise SystemExit("first message was not a full sync; nothing written")
    if any(len(r) != REPORT_SIZE for r in sync_reports):
        raise SystemExit("a report was not 256 bytes; nothing written")
    out.write_bytes(b"".join(sync_reports))
    out.chmod(0o600)
    ident = detect_model(frame.root)
    print(f"model = {ident.model.value} (boardType {ident.board_type})")
    print(f"firmware = {ident.firmware}")
    print(f"time_to_full_sync_s = {elapsed:.2f}")
    print(f"capture_reports = {len(sync_reports)}")
    print(f"capture_body_bytes = {len(body)}")
    print(f"capture_dropped_reports = {dropped}")
    print(f"reassembler_desyncs = {reassembler.desyncs}")
    print(f"reassembler_integrity_errors = {reassembler.integrity_errors}")
    print(f"reports_after_sync_or_other = {other_reports}")
    print(f"wrote {out} (PRIVATE: never commit)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]))
