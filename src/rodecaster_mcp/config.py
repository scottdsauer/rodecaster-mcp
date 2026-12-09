"""Environment flags shared by the server, session and safety layer."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Final

ENV_DRY_RUN: Final[str] = "RCD_DRY_RUN"
"""Encode and log writes instead of sending them. Default ON."""

ENV_READ_ONLY: Final[str] = "RCD_READ_ONLY"
"""Register no mutating MCP tools. Default OFF."""

ENV_WRITE_TIER: Final[str] = "RCD_WRITE_TIER"
"""Highest allowlist tier the MCP server's write gate accepts (1-3). Default 1.

Tier 1 is the Phase 3 smoke-test set (strip mute, HPF on/off). Raising it lets
more allowlisted properties through the gate; it never bypasses dry-run, the
denylist or the hardware-verified approval check."""

ENV_APPROVAL: Final[str] = "RCD_APPROVAL"
"""How a first real write of an unverified property gets the owner's approval.

``off`` (default): never; such writes are refused (CLAUDE.md rule 8).
``elicit``: the server asks the human through MCP elicitation, with a typed
confirmation code (see :mod:`rodecaster_mcp.safety.approval`). Has no
effect while dry-run is on, because dry-run never sends."""

ENV_SIMULATOR: Final[str] = "RCD_SIMULATOR"
"""Run against a virtual console instead of USB hardware: ``duo`` or ``pro2`` (#117).

Unset or empty: real hardware. In simulator mode ``RCD_DRY_RUN`` defaults to off
(writes change the fake console); the USB transport is never constructed."""

ENV_RECORD: Final[str] = "RCD_RECORD"
"""Path of a ``.jsonl`` file to record the session's panel events into (#117).
Only with ``RCD_SIMULATOR``: recordings are meant to be published."""

SIMULATOR_MODELS: Final[tuple[str, ...]] = ("duo", "pro2")

REMOVED_ENV_FLAGS: Final[dict[str, str]] = {
    "RCD_SEND_MODE_APP": (
        "removed: report 1 is never sent (checklist H1, fw 1.7.7: session-open alone "
        "produces the full sync)"
    ),
    "RCD_MUTE_POLARITY": (
        "removed: mute polarity is hardware-verified, true = muted "
        "(checklist H3, fw 1.7.7, 2026-11-25)"
    ),
}
"""Flags that older versions read. Setting one now only logs a warning."""

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


def env_flag(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    """Parse a boolean flag. Unset **or empty** means the default (PR #5 review L9):
    an empty ``RCD_DRY_RUN=`` in a Desktop ``env`` block must not turn dry-run off."""
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"{name} must be one of {sorted(_TRUE | _FALSE)}, got {raw!r}")


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def dry_run_from_env(env: Mapping[str, str] | None = None) -> bool:
    return env_flag(_env(env), ENV_DRY_RUN, default=True)


def read_only_from_env(env: Mapping[str, str] | None = None) -> bool:
    return env_flag(_env(env), ENV_READ_ONLY, default=False)


def write_tier_from_env(env: Mapping[str, str] | None = None) -> int:
    raw = _env(env).get(ENV_WRITE_TIER)
    if raw is None or not raw.strip():
        return 1
    try:
        tier = int(raw.strip())
    except ValueError:
        raise ValueError(f"{ENV_WRITE_TIER} must be 1, 2 or 3, got {raw!r}") from None
    if tier not in (1, 2, 3):
        raise ValueError(f"{ENV_WRITE_TIER} must be 1, 2 or 3, got {raw!r}")
    return tier


def removed_flags_set(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The removed flags present in ``env``, with why each was removed."""
    e = _env(env)
    return {name: why for name, why in REMOVED_ENV_FLAGS.items() if name in e}


def approval_from_env(env: Mapping[str, str] | None = None) -> str:
    """``off`` or ``elicit``. Unset or empty means ``off``."""
    raw = _env(env).get(ENV_APPROVAL)
    if raw is None or not raw.strip():
        return "off"
    value = raw.strip().lower()
    if value not in ("off", "elicit"):
        raise ValueError(f"{ENV_APPROVAL} must be 'off' or 'elicit', got {raw!r}")
    return value


def simulator_from_env(env: Mapping[str, str] | None = None) -> str | None:
    """``"duo"``, ``"pro2"`` or None (real hardware). Unset or empty means None."""
    raw = _env(env).get(ENV_SIMULATOR)
    if raw is None or not raw.strip():
        return None
    value = raw.strip().lower()
    if value not in SIMULATOR_MODELS:
        raise ValueError(f"{ENV_SIMULATOR} must be one of {list(SIMULATOR_MODELS)}, got {raw!r}")
    return value


def record_path_from_env(env: Mapping[str, str] | None = None) -> str | None:
    raw = _env(env).get(ENV_RECORD)
    return raw.strip() if raw is not None and raw.strip() else None
