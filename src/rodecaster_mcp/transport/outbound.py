"""Message-level outbound guard (review M-1), run by every transport.

``check_outbound_report`` already refuses every report 1 and pins report 3
to full 256-byte reports. This module adds a check on what report 3
*says*: report-3s are held back until the whole message has arrived, and the
message is sent only if it is

* the session-open body, or
* one canonical **propertyChanged** frame with a non-empty path, whose
  property name is on the allowlist and matches no deny rule's property
  pattern, whatever that rule's node type (review N-2).

The one exception is a **recovery** write (:mod:`rodecaster_mcp.safety.recovery`):
the session, holding the clearance for it, arms :meth:`OutboundStager.allow_recovery_once`
with the exact encoded body just before sending. That body, once, may carry a
property that is not allowlisted, if its name still passes the deny patterns
and :func:`~rodecaster_mcp.safety.recovery.recovery_name_refusal`. The pass
is spent by the next message, whatever it is.

Structural frames (childAdded/Removed/Moved, propertyRemoved, fullSync) and
anything undecodable are refused, and none of their reports reaches the wire.
This is defence in depth: the gate is still the real check.
"""

from __future__ import annotations

from typing import Final

from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol.constants import (
    REPORT_PAYLOAD,
    REPORT_PROPERTY_OUT,
    SESSION_OPEN_BODY,
)
from rodecaster_mcp.protocol.errors import DecodeError, UnsafeFrameError
from rodecaster_mcp.safety import allowlist as _allowlist
from rodecaster_mcp.safety.denylist import deny_property_reason
from rodecaster_mcp.safety.recovery import recovery_name_refusal

MAX_OUTBOUND_MESSAGE: Final[int] = 4096
"""Host messages are single property writes; anything bigger is refused."""


def check_outbound_message(body: bytes, *, recovery: bool = False) -> None:
    if body == SESSION_OPEN_BODY:
        return
    try:
        frame = ch.decode_change(body)
    except DecodeError as exc:
        raise UnsafeFrameError(f"outbound report-3 message does not decode: {exc}") from exc
    if not isinstance(frame, ch.PropertyChanged):
        raise UnsafeFrameError(
            f"the host only ever sends propertyChanged frames, not {type(frame).__name__}"
        )
    if ch.encode_change(frame) != body:
        raise UnsafeFrameError("outbound propertyChanged frame is not canonical")
    if not frame.path:
        raise UnsafeFrameError("outbound write to the root node")
    if (reason := deny_property_reason(frame.name)) is not None:
        raise UnsafeFrameError(f"outbound write to denylisted property {frame.name!r}: {reason}")
    if frame.name in {e.property for e in _allowlist.ALLOWLIST}:
        return
    if not recovery:
        raise UnsafeFrameError(f"outbound write to {frame.name!r}, which is not on the allowlist")
    if (reason := recovery_name_refusal(frame.name)) is not None:
        raise UnsafeFrameError(f"outbound recovery write to {frame.name!r} refused: {reason}")


class OutboundStager:
    """Holds report-3s until a full message is present, then validates it."""

    def __init__(self) -> None:
        self._held: list[bytes] = []
        self._needed = 0
        self._length = 0
        self._recovery: bytes | None = None

    def allow_recovery_once(self, body: bytes) -> None:
        """Let exactly this message body through once as a recovery write."""
        self._recovery = body

    def clear_recovery_pass(self) -> None:
        self._recovery = None

    def stage(self, report: bytes) -> list[bytes]:
        """Reports that may be sent now (empty while a message is incomplete)."""
        if report[0] != REPORT_PROPERTY_OUT:
            return [report]  # unreachable: the report guard refuses everything but report 3
        if not self._held:
            length = int.from_bytes(report[1:5], "little")
            if not 1 <= length <= MAX_OUTBOUND_MESSAGE:
                raise UnsafeFrameError(f"outbound report-3 message length {length} refused")
            self._length = length
            self._needed = -(-(4 + length) // REPORT_PAYLOAD)
        self._held.append(report)
        if len(self._held) < self._needed:
            return []
        held, self._held = self._held, []
        framed = b"".join(r[1:] for r in held)
        if any(framed[4 + self._length :]):
            raise UnsafeFrameError("outbound report-3 padding is not zero")
        body = framed[4 : 4 + self._length]
        recovery, self._recovery = self._recovery == body, None
        check_outbound_message(body, recovery=recovery)
        return held

    def reset(self) -> None:
        self._held = []
        self._recovery = None
