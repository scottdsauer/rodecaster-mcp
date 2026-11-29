"""HID report framing: fragmentation, reassembly and the outbound-report guard.

A message on the wire is ``u32le body_len | body``; the length counts the body
only. The framed message is cut into 255-byte pieces, each sent as one
256-byte report (report ID + piece), the last zero-padded. Continuation
reports carry no sub-header. Host-to-device uses report 3; device-to-host uses
report 4, and every inbound message starts on a report boundary.

Report 1 is not a message stream, and the host **never** sends it. Checklist
H1 (Duo fw 1.7.7, 2026-11-25) showed that session-open alone produces the full
sync, so :func:`check_outbound_report` (which every transport calls on every
write) refuses every report-1 write, including the ``MODE_APP_REPORT``
constant. See CLAUDE.md safety rule 1 and ``docs/DUO-PROTOCOL.md``.

Ported from the behaviour of Yeradon/rodecaster-protocol ``src/usb.rs`` and
gcdkgrnvle ``src/protocol/usb.js`` (both MIT); written independently. Unlike
rodey, reassembly never strips trailing zeros from a report: zeros inside a
message are data.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from rodecaster_mcp.protocol.change import decode_change
from rodecaster_mcp.protocol.constants import (
    MAX_MESSAGE_LEN,
    REPORT_MODE_OUT,
    REPORT_NOTIFY_IN,
    REPORT_PAYLOAD,
    REPORT_PROPERTY_OUT,
    REPORT_RESPONSE_IN,
    REPORT_SIZE,
    SESSION_OPEN_BODY,
)
from rodecaster_mcp.protocol.errors import DecodeError, UnsafeFrameError

_MESSAGE_REPORT_IDS: Final[frozenset[int]] = frozenset({REPORT_PROPERTY_OUT, REPORT_NOTIFY_IN})


# --- outbound ------------------------------------------------------------------


def check_outbound_report(report: bytes) -> None:
    """Raise :class:`UnsafeFrameError` unless ``report`` is safe to write.

    Exactly one shape is legal: a full 256-byte report 3 (the message guard in
    ``transport.outbound`` then checks what it says).

    **Every report 1 is refused**, ``MODE_APP_REPORT`` included: H1 showed the
    Duo does not need it, and ``0x4D`` / ``0x55`` on report 1 enter
    firmware-update mode / flash firmware. Every other report ID is refused too.
    """
    if not report:
        raise UnsafeFrameError("empty report")
    report_id = report[0]
    if report_id == REPORT_MODE_OUT:
        raise UnsafeFrameError(
            f"report 1 is never sent (H1: session-open alone is enough); refused "
            f"{report[:8].hex(' ')}... ({len(report)} bytes)"
        )
    if report_id == REPORT_PROPERTY_OUT:
        if len(report) != REPORT_SIZE:
            raise UnsafeFrameError(f"report 3 must be {REPORT_SIZE} bytes, got {len(report)}")
        return
    raise UnsafeFrameError(f"report ID {report_id} is never written by the host")


def frame_message(body: bytes) -> bytes:
    """Prefix ``body`` with its u32le length."""
    if len(body) > MAX_MESSAGE_LEN:
        raise ValueError(f"message too long: {len(body)} bytes > {MAX_MESSAGE_LEN}")
    return len(body).to_bytes(4, "little") + body


def _chunk(body: bytes, report_id: int) -> list[bytes]:
    if report_id not in _MESSAGE_REPORT_IDS:  # pragma: no cover - private, fixed callers
        raise UnsafeFrameError(f"report {report_id} is not a message stream")
    framed = frame_message(body)
    reports = []
    for start in range(0, len(framed), REPORT_PAYLOAD):
        piece = framed[start : start + REPORT_PAYLOAD]
        reports.append(bytes([report_id]) + piece + bytes(REPORT_PAYLOAD - len(piece)))
    return reports


def fragment(body: bytes) -> list[bytes]:
    """Split a host-to-device message body into 256-byte report-3s."""
    return _chunk(body, REPORT_PROPERTY_OUT)


def fragment_as_device(body: bytes) -> list[bytes]:
    """Split a body into report-4s as the device would send it (mocks and tests)."""
    return _chunk(body, REPORT_NOTIFY_IN)


def session_open_report() -> bytes:
    """The single report-3 that opens a session and requests a full sync."""
    (report,) = fragment(SESSION_OPEN_BODY)
    return report


def is_session_open(report: bytes) -> bool:
    return report == session_open_report()


# --- inbound -------------------------------------------------------------------


@dataclass(frozen=True)
class Message:
    """A reassembled message body (one change frame, or the session-open body)."""

    body: bytes


@dataclass(frozen=True)
class Ack:
    """A report-2 response, report ID stripped. Its format is unverified (H2)."""

    data: bytes


Inbound = Message | Ack


DEFAULT_PARTIAL_TIMEOUT_S: Final[float] = 0.5
"""A partial multi-report message older than this is abandoned (desync)."""

_HEAD_MIN: Final[int] = 5
"""A head report needs its ID byte plus the 4 length bytes."""


def _looks_like_head(piece: bytes) -> bool:
    """True if a 255-byte continuation piece is really a complete one-report message.

    That is the signature of a lost continuation: the device's next message
    (which always starts on a report boundary) is about to be glued onto the
    previous one. A legitimate continuation matching all of this by chance
    (small exact length, a decodable change frame, zero padding to the end) is
    very unlikely, and a false positive only marks the tree stale, which is
    the safe direction.
    """
    length = int.from_bytes(piece[:4], "little")
    if not 1 <= length <= REPORT_PAYLOAD - 4 or any(piece[4 + length :]):
        return False
    try:
        decode_change(piece[4 : 4 + length])
    except DecodeError:
        return False
    return True


class Reassembler:
    """Turn a stream of raw input reports into messages.

    * report 2 -> :class:`Ack`;
    * report 4 (or whatever ``accept_ids`` names) -> buffered into messages;
    * anything else -> ignored (counted in :attr:`ignored`).

    Integrity checks (review H-1). Each bumps a counter, so the session can
    mark its tree stale whenever :attr:`integrity_total` moves:

    * a head whose length is 0, above ``MAX_MESSAGE_LEN``, or that is shorter
      than 5 bytes is dropped (:attr:`desyncs`);
    * a continuation that looks like a complete one-report message means a
      continuation was lost: the partial message is abandoned and the report
      is treated as a new head (:attr:`integrity_errors`);
    * a partial message is abandoned (:attr:`integrity_errors`) when the next
      report *arrived* more than ``timeout_s`` after the previous one, or on
      :meth:`poll` (call it only once the input queue is drained) when that
      long has passed since the last arrival;
    * a report with an unexpected ID mid-message counts as an integrity error.
    """

    def __init__(
        self,
        accept_ids: frozenset[int] = frozenset({REPORT_NOTIFY_IN}),
        *,
        clock: Callable[[], float] | None = None,
        timeout_s: float = DEFAULT_PARTIAL_TIMEOUT_S,
    ) -> None:
        if REPORT_MODE_OUT in accept_ids or not accept_ids <= _MESSAGE_REPORT_IDS:
            raise ValueError("only report 3/4 carry messages; report 1 never does")
        self._accept = accept_ids
        self._clock = clock
        self._timeout = timeout_s
        self._pieces: list[bytes] = []
        self._needed = 0
        self._length = 0
        self._last = 0.0
        self.desyncs = 0
        self.integrity_errors = 0
        self.ignored = 0
        self.timed_out_on_push = False
        """Whether the last :meth:`push` abandoned a partial because it had timed
        out (the drop happened before this report, which starts a new message)."""

    @property
    def in_progress(self) -> bool:
        return bool(self._pieces)

    @property
    def integrity_total(self) -> int:
        return self.desyncs + self.integrity_errors

    def reset(self) -> None:
        self._pieces = []
        self._needed = 0
        self._length = 0

    def _abandon(self) -> None:
        self.integrity_errors += 1
        self.reset()

    def poll(self) -> bool:
        """Abandon a partial message that has timed out. True if one was."""
        if self._pieces and self._clock is not None and self._clock() - self._last > self._timeout:
            self._abandon()
            return True
        return False

    def push(self, report: bytes, *, at: float | None = None) -> list[Inbound]:
        """Feed one report. ``at`` is its arrival time (review N-4); default: now."""
        self.timed_out_on_push = False
        if not report:
            self.ignored += 1
            return []
        report_id = report[0]
        if report_id == REPORT_RESPONSE_IN:
            return [Ack(bytes(report[1:]))]
        if report_id not in self._accept:
            self.ignored += 1
            if self._pieces:
                self._abandon()
            return []
        if len(report) > REPORT_SIZE:
            if self._pieces:
                self._abandon()
            raise DecodeError(f"report longer than {REPORT_SIZE} bytes: {len(report)}")
        arrived = at if at is not None else (self._clock() if self._clock is not None else 0.0)
        if self._pieces and self._clock is not None and arrived - self._last > self._timeout:
            self._abandon()  # this continuation arrived too long after the last one
            self.timed_out_on_push = True
        self._last = arrived
        piece = bytes(report[1:]) + bytes(REPORT_SIZE - len(report))
        if self._pieces and _looks_like_head(piece):
            self._abandon()
        if not self._pieces:
            length = int.from_bytes(piece[:4], "little")
            if len(report) < _HEAD_MIN or length == 0 or length > MAX_MESSAGE_LEN:
                self.desyncs += 1
                return []
            self._length = length
            self._needed = -(-(4 + length) // REPORT_PAYLOAD)
        self._pieces.append(piece)
        if len(self._pieces) < self._needed:
            return []
        framed = b"".join(self._pieces)
        body = framed[4 : 4 + self._length]
        self.reset()
        return [Message(body)]
