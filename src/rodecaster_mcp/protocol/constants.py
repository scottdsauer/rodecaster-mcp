"""Safety-critical protocol constants for the RØDECaster vendor HID protocol.

These values come from prior art (seanheiney/rodey, gcdkgrnvle's Companion
module) and from ``ioreg``/``hidutil`` on Scott's Duo (2026-11-25). They are
pinned by tests in ``tests/test_constants.py``. Change them only with a matching
test change and a clear reason in the commit message.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Final

# --- Device matching ---------------------------------------------------------
# Match on VID + usage page (+ usage / interface) + product name. Never on PID.
# Windows can report a generic product string; then manufacturer "RØDE" on
# interface 9 stands in for the name (#125, hid_transport.select_device).

VENDOR_ID: Final[int] = 0x19F7
"""RØDE Microphones USB vendor ID."""

HID_USAGE_PAGE: Final[int] = 0xFF00
"""Vendor-defined usage page of the control interface."""

HID_USAGE: Final[int] = 1
"""Usage within the vendor usage page."""

HID_INTERFACE: Final[int] = 9
"""USB interface number of the vendor HID control interface."""


# --- Report IDs --------------------------------------------------------------


class ReportId(IntEnum):
    """HID report IDs used by the control protocol."""

    MODE_OUT = 1
    """Host -> device mode command (63 B). NEVER SENT: H1 showed the Duo does not
    need it, and the outbound guard refuses every report 1."""

    RESPONSE_IN = 2
    """Device -> host response (63 B), e.g. the ``'A' + product name`` ACK."""

    PROPERTY_OUT = 3
    """Host -> device property write / session frames (255 B)."""

    NOTIFY_IN = 4
    """Device -> host notifications and state dump (255 B). Must always be drained."""


REPORT_MODE_OUT: Final[int] = ReportId.MODE_OUT
REPORT_RESPONSE_IN: Final[int] = ReportId.RESPONSE_IN
REPORT_PROPERTY_OUT: Final[int] = ReportId.PROPERTY_OUT
REPORT_NOTIFY_IN: Final[int] = ReportId.NOTIFY_IN


# --- Report 1 mode bytes (documentation; report 1 is never sent) -------------
# Checklist H1, Duo fw 1.7.7, 2026-11-25: session-open alone (no report 1)
# produced the full sync in 0.43 s (584 report-4s, 0 drops), and no report-2
# ACK ever arrived (H2). The session therefore never sends report 1, and
# ``hid_framing.check_outbound_report`` refuses ALL report-1 writes, including
# MODE_APP_REPORT. These constants stay so the forbidden bytes stay documented
# and pinned by tests.

MODE_APP: Final[int] = 0x4E
"""'N': enter app/control mode (rodey, gcdkgrnvle). Not needed on the Duo (H1);
never sent by this code."""

FORBIDDEN_MODE_BYTES: Final[frozenset[int]] = frozenset(
    {
        0x4D,  # 'M': enters firmware-update mode (screen goes dark). NEVER SEND.
        0x55,  # 'U': triggers a firmware flash. NEVER SEND (some projects wrongly "ping" with it).
    }
)
"""Report-1 bytes that must never be sent. Any encoder must reject them."""

ALLOWED_MODE_BYTES: Final[frozenset[int]] = frozenset({MODE_APP})
"""What prior art sends on report 1. Kept for the record: since H1 the guard
refuses every report-1 write, this byte included."""


MODE_REPORT_SIZE: Final[int] = 64
"""Bytes in the report-1 write, report ID included (report 1 is 63 data bytes).

rodey pads to 24 bytes, gcdkgrnvle to 64. Moot since H1: report 1 is never sent."""

MODE_APP_REPORT: Final[bytes] = bytes([ReportId.MODE_OUT, MODE_APP]) + bytes(MODE_REPORT_SIZE - 2)
"""The report-1 frame prior art sends: ``01 4E`` + zero padding.

Documentation only. Since H1 nothing sends it and the outbound guard refuses it."""


# --- Report 3/4 framing ------------------------------------------------------

REPORT_SIZE: Final[int] = 256
"""Bytes per report-3/report-4 transfer, report ID included."""

REPORT_PAYLOAD: Final[int] = REPORT_SIZE - 1
"""Message bytes carried per report-3/4 (continuations have no sub-header)."""

MAX_MESSAGE_LEN: Final[int] = 1024 * 1024
"""Sanity cap on a message body. A length of 0 or above this means desync."""


# --- Session ------------------------------------------------------------------

SESSION_OPEN_BODY: Final[bytes] = bytes.fromhex("AD 10 A7 B0")
"""The session-open message body (not a JUCE change frame)."""

SESSION_OPEN: Final[bytes] = bytes.fromhex("04 00 00 00 AD 10 A7 B0")
"""Report-3 session-open body. Without it, property writes are silently ignored.

This is ``u32le len(SESSION_OPEN_BODY) | SESSION_OPEN_BODY``. Resending it asks
the device for a fresh full sync."""


# --- Known Duo IDs (DOCUMENTATION ONLY) ---------------------------------------
# Observed on Scott's unit, 2026-11-25. The PID changes with firmware, so these
# must NEVER be used for device matching. Match on VID + usage page + product
# name (or RØDE on interface 9, #125) instead. They exist only to annotate fixtures and logs.

DOC_DUO_COMPOSITE_PID: Final[int] = 0x83B5
"""Composite-device PID seen on FW ~1.7.7. Documentation only; do not match on it."""

DOC_DUO_HID_PID: Final[int] = 0x0093
"""Vendor HID interface PID seen on FW ~1.7.7. Documentation only; do not match on it."""

DOC_DUO_BCD_DEVICE: Final[int] = 0x0177
"""bcdDevice seen on Scott's unit (likely FW 1.7.7). Documentation only."""
