"""Owner approval of first real writes, asked through MCP elicitation.

CLAUDE.md rule 8: the first real write of a property on a given model and
firmware needs the console owner's explicit approval at the desk. Until now
the only approval hook was :func:`~.writer.refuse_unverified` (always no), so
a first write could not happen through the MCP server at all.

This module adds an **opt-in** path (``RCD_APPROVAL=elicit``):

1. A mutating tool tries the write. The SafeWriter refuses it with
   :class:`~.writer.ApprovalRequiredError`, which carries the exact gated
   write, the device identity and the reasons.
2. The server asks the human through MCP elicitation. The prompt shows the
   node, property, old and new value, the device, the reasons and the exact
   report bytes, plus a fresh random confirmation code that must be typed
   back. A client that blindly accepts elicitations cannot approve: it would
   also have to copy the code into the form.
3. Only then is a :class:`OneShotGrants` entry created for that exact write:
   path, property, value, model and firmware. The tool retries; the SafeWriter's
   approval hook consumes the grant once. Any other write, or the same write a
   second time, is still refused. Grants expire after :data:`GRANT_TTL_S`.

Nothing here bypasses the gate, the denylist, dry-run, the model check or
write verification: approval is only consulted at step 6 of
:meth:`~.writer.SafeWriter.write`, after all of those.

An approval proves the write was allowed once. It does **not** mark the
property verified: that still takes a reviewed PR adding the device to the
entry's ``verified_on`` after the verified write (issue #14).
"""

from __future__ import annotations

import copy
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from pydantic import BaseModel, Field, create_model

from rodecaster_mcp.model.capabilities import DeviceIdentity, identity_label
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.gate import ApprovedWrite

GRANT_TTL_S: Final[float] = 120.0
"""How long an approval stays usable. Long enough to retry once; short enough
that an approval given now cannot be spent much later."""

APPROVAL_OFF: Final[str] = "off"
APPROVAL_ELICIT: Final[str] = "elicit"
APPROVAL_MODES: Final[frozenset[str]] = frozenset({APPROVAL_OFF, APPROVAL_ELICIT})


@dataclass(frozen=True)
class GrantKey:
    """Everything a grant is bound to. A different value, path or device is a different write."""

    path: tuple[int, ...]
    name: str
    value: str
    model: str
    firmware: str | None


def grant_key(approved: ApprovedWrite, ident: DeviceIdentity) -> GrantKey:
    r = approved.request
    return GrantKey(
        path=tuple(r.path),
        name=r.name,
        value=f"{jv.type_name(r.value)}:{jv.to_python(r.value)!r}",
        model=ident.model.value,
        firmware=ident.firmware,
    )


class OneShotGrants:
    """Thread-safe, single-use, expiring approvals."""

    def __init__(self, ttl_s: float = GRANT_TTL_S, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        self._grants: dict[GrantKey, float] = {}

    def grant(self, key: GrantKey) -> None:
        with self._lock:
            self._grants[key] = self._clock() + self._ttl

    def revoke(self, key: GrantKey) -> None:
        with self._lock:
            self._grants.pop(key, None)

    def consume(self, key: GrantKey) -> bool:
        """True exactly once for a live grant; expired grants are dropped."""
        with self._lock:
            deadline = self._grants.pop(key, None)
            return deadline is not None and self._clock() <= deadline

    def __len__(self) -> int:
        with self._lock:
            return len(self._grants)


ApprovalHook = Callable[[ApprovedWrite, DeviceIdentity], bool]


def grants_then(grants: OneShotGrants, fallback: ApprovalHook) -> ApprovalHook:
    """An approval hook that spends a matching grant, otherwise asks ``fallback``."""

    def hook(approved: ApprovedWrite, ident: DeviceIdentity) -> bool:
        return grants.consume(grant_key(approved, ident)) or fallback(approved, ident)

    return hook


def new_confirm_code() -> str:
    """Four random digits, fresh for every approval request."""
    return f"{secrets.randbelow(10_000):04d}"


class ApprovalForm(BaseModel):
    """What the owner fills in. Elicitation allows only primitive fields."""

    confirm_code: str = Field(
        description="Type the 4-digit confirmation code shown above to send this write"
    )


def approval_summary(approved: ApprovedWrite, code: str) -> str:
    """One line with the target, the change and the code.

    Some clients (Claude Code, seen at the desk 2026-11-28) show the form fields but
    not the elicitation message, so this line also goes into the field's title and
    description: the owner must always be able to see what is approved and the code.
    """
    r = approved.request
    recovery = ""
    if approved.recovery is not None:
        what = "above the write tier" if approved.allowlisted else "NOT on the allowlist"
        recovery = f"RECOVERY of a setting {what}, from snapshot {approved.recovery.snapshot_id}. "
    return (
        f"{recovery}Approve {approved.node_type}{list(r.path)}.{r.name}: "
        f"{jv.to_python(approved.previous)!r} -> {jv.to_python(r.value)!r}. "
        f"Type {code} to send it."
    )


def approval_schema(base: dict[str, Any], approved: ApprovedWrite, code: str) -> dict[str, Any]:
    """The rendered :class:`ApprovalForm` schema, with the summary and code on the field."""
    schema = copy.deepcopy(base)
    field = schema["properties"]["confirm_code"]
    field["title"] = f"Confirmation code: type {code}"
    field["description"] = approval_summary(approved, code)
    return schema


def approval_form(approved: ApprovedWrite, code: str) -> type[ApprovalForm]:
    """A per-request :class:`ApprovalForm` with the summary and code on the field.

    For the legacy ``ctx.elicit`` path, which takes a model class, not a schema
    (#57). Renders to the same field title/description as :func:`approval_schema`.
    """
    form: type[ApprovalForm] = create_model(
        "ApprovalForm",
        __base__=ApprovalForm,
        confirm_code=(
            str,
            Field(
                title=f"Confirmation code: type {code}",
                description=approval_summary(approved, code),
            ),
        ),
    )
    return form


def approval_message(
    approved: ApprovedWrite,
    ident: DeviceIdentity,
    reasons: list[str],
    reports: list[bytes],
    code: str,
) -> str:
    r = approved.request
    frames = "\n".join(f"  report {i + 1}: {rep.hex(' ')}" for i, rep in enumerate(reports))
    why = "\n".join(f"  - {reason}" for reason in reasons)
    return (
        f"{approval_summary(approved, code)}\n\n"
        "FIRST REAL WRITE: needs the console owner's approval (CLAUDE.md rule 8).\n\n"
        f"Device:   {identity_label(ident)}\n"
        f"Target:   {approved.node_type}{list(r.path)}.{r.name}\n"
        f"Change:   {jv.to_python(approved.previous)!r} -> {jv.to_python(r.value)!r}\n"
        f"Why it needs approval:\n{why}\n"
        f"Bytes that will be sent:\n{frames}\n\n"
        "After sending, the server resyncs and verifies that only this property (and "
        "its declared side effects) changed.\n\n"
        f"Only approve if you are at the console. To approve, type the code {code}. "
        "Decline or cancel to send nothing."
    )


@dataclass(frozen=True)
class _Pending:
    key: GrantKey
    code: str
    deadline: float


class PendingApprovals:
    """Approval questions asked through ``InputRequiredResult`` (protocol >= 2026-07-28).

    In the modern protocol a server cannot send an elicitation request mid-call:
    the tool returns the question and the client retries the call with the answer
    and an opaque ``request_state``. That state is only a random token; the
    write it is bound to and the expected code stay here on the server, so a
    client cannot forge or edit an approval by changing what it echoes back.
    Tokens are single-use and expire after :data:`GRANT_TTL_S`.
    """

    def __init__(self, ttl_s: float = GRANT_TTL_S, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, _Pending] = {}

    def issue(self, key: GrantKey, code: str) -> str:
        token = secrets.token_urlsafe(16)
        with self._lock:
            now = self._clock()
            self._items = {t: p for t, p in self._items.items() if p.deadline >= now}
            self._items[token] = _Pending(key, code, now + self._ttl)
        return token

    def take(self, token: str) -> tuple[GrantKey, str] | None:
        with self._lock:
            item = self._items.pop(token, None)
            if item is None or self._clock() > item.deadline:
                return None
            return item.key, item.code

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
