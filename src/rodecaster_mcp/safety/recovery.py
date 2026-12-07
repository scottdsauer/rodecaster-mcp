"""The recovery exception to rule 2 (spec 2026-12-07 §5, #102).

Rule 2 stops writes to **guessed** paths and values. A value taken from a
snapshot is not a guess: the console itself reported it, at that path, on this
model and firmware. So ``restore_snapshot`` may put back a property that is
not on the allowlist, when it passes every gate check up to the allowlist step
(stale tree, denylist, fader, property already on the node...) **and** all of:

* :class:`RecoveryEvidence` from a snapshot of the same model and firmware
  says the property was at this exact path, on a node of this type, with
  exactly the value being written;
* the value is a bool, int or double of the same type as the live value;
* the node type is a settings node (:data:`RECOVERY_NODE_TYPES`), and the
  property name is not a link, request, state, status, identity, position,
  serial or meter property (:func:`recovery_refusal`).

The write is then issued with a synthetic entry that is **never verified**,
so SafeWriter asks the owner's approval (rule 8, the 4-digit confirmation
code) for every recovery write, every time, and verifies strictly: only the
target may change. The denylist, report 1, faders, dry-run and one process at
a time are untouched.

An allowlisted property keeps its own entry, type check, validator and
verification (a strip mute still needs its mapped cascade), but in a recovery
the write tier is not applied: it would be backwards for recovery to write a
property that is not allowlisted at all but not an allowlisted tier-3 one.
Unverified entries still need the owner's approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Final

from rodecaster_mcp.model.volatile import VOLATILE
from rodecaster_mcp.model.volatile import matches as volatile_matches

Path = tuple[int, ...]
JsonScalar = bool | int | float

RECOVERY_TYPES: Final[frozenset[str]] = frozenset({"bool", "int", "double"})
"""Var types a recovery write may carry (``juce_var.type_name``)."""

RECOVERY_NODE_TYPES: Final[frozenset[str]] = frozenset(
    {
        "CHANNEL",
        "MASTERCHANNEL",
        "EFFECTS_PARAMETERS",
        "OUTPUT",
        "HEADPHONE",
        "INPUTSOURCE",
        "GUI",
        "MIX",
    }
)
"""Node types that hold settings. Left out on purpose (Duo 1.7.7 dump):
``SYSTEM`` (status flags such as ``usb1Connected``, ``badPadDetected``,
``lastRecordingID``), ``PLAYER`` (transport state and positions),
``RECORDER`` (``requestRecordState`` would start a recording) and
``PHYSICALINTERFACE`` (``onOffSw``). Most other node types are denylisted as
a whole already."""

_REFUSED_NAMES: Final[tuple[str, ...]] = (
    "*link*",  # structure: a link change moves other cells (rule 4)
    "*request*",  # commands, not settings
    "*state",
    "*active",
    "*detected",
    "*connected",
    "*progress",
    "*position*",
    "*serial*",
    "*id",
)
"""Case-insensitive fnmatch patterns for names that are never recovered."""


def recovery_refusal(node_type: str, name: str) -> str | None:
    """Why ``node_type.name`` can never be a recovery write (None: it may be)."""
    if node_type not in RECOVERY_NODE_TYPES:
        return f"{node_type} is not a settings node"
    if (reason := recovery_name_refusal(name)) is not None:
        return reason
    if volatile_matches(node_type, name, VOLATILE):
        return f"{name} changes on its own (meter or clock)"
    return None


def recovery_name_refusal(name: str) -> str | None:
    """The name-only part of :func:`recovery_refusal`, which the transport's
    outbound guard re-checks (it sees the frame, not the node type)."""
    low = name.lower()
    for pattern in _REFUSED_NAMES:
        if fnmatchcase(low, pattern):
            return f"{name} looks like a {pattern.strip('*')} property, not a setting"
    if low.startswith(("meterlevel", "meterpeak")):
        return f"{name} changes on its own (meter)"
    return None


@dataclass(frozen=True)
class RecoveryEvidence:
    """What a snapshot recorded for one property: the only value recovery may write."""

    snapshot_id: str
    model: str
    firmware: str | None
    path: Path
    node_type: str
    name: str
    value_type: str
    value: JsonScalar
