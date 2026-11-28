"""Device model detection from the state tree.

Uses ``SYSTEM.boardType`` (0 = Pro II, 1 = Duo) first, then ``SYSTEM.systemName``
containing "duo" / "pro", per Yeradon ``src/names/core.rs`` and gcdkgrnvle
``names.js`` (PRIOR-ART-NOTES §1). The report-2 ACK string is not used: nobody
has verified its format (H2).

Deviation from the reference: with neither field usable, we return UNKNOWN
rather than defaulting to Pro II. A wrong guess is worse than no guess here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Final

from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node


class DeviceModel(Enum):
    DUO = "RØDECaster Duo"
    PRO2 = "RØDECaster Pro II"
    UNKNOWN = "unknown"


_BOARD_TYPES = {0: DeviceModel.PRO2, 1: DeviceModel.DUO}


DeviceKey = tuple["DeviceModel", str]
"""``(model, firmware)``: the unit hardware verification is recorded against
(CLAUDE.md rule 8). A verification on one key never counts for another."""

TESTED_FIRMWARE: Final[Mapping[DeviceModel, frozenset[str]]] = MappingProxyType(
    {
        DeviceModel.DUO: frozenset({"1.7.4", "1.7.7"}),
        DeviceModel.PRO2: frozenset(),
    }
)
"""Firmware this server was tested on, per model. Duo 1.7.4: the Yeradon
fixture; Duo 1.7.7: Scott's unit (bcdDevice 0x0177). Pro II: none yet
(PLAN.md Phase 1b). Read-only (``MappingProxyType``), like the frozenset it
replaced: changing it is a code change, never a runtime one."""


def device_label(key: DeviceKey) -> str:
    model, firmware = key
    return f"{model.value} {firmware}"


@dataclass(frozen=True)
class DeviceIdentity:
    model: DeviceModel
    board_type: int | None
    system_name: str | None
    firmware: str | None
    source: str
    """Which field decided the model: "boardType", "systemName" or "none"."""


def _system(root: Node) -> Node | None:
    return next((c for c in root.children if c.type == "SYSTEM"), None)


def detect_model(root: Node) -> DeviceIdentity:
    system = _system(root)
    props = system.properties if system is not None else {}
    board = props.get("boardType")
    name = props.get("systemName")
    fw = props.get("systemFirmwareVersion")
    board_type = board.value if isinstance(board, jv.VInt | jv.VInt64) else None
    system_name = name.value if isinstance(name, jv.VString) else None
    firmware = fw.value if isinstance(fw, jv.VString) else None

    model, source = DeviceModel.UNKNOWN, "none"
    if board_type in _BOARD_TYPES:
        model, source = _BOARD_TYPES[board_type], "boardType"
    elif board_type is None and system_name is not None:
        # Only when there is no boardType at all. An explicit but unknown boardType
        # is a new model: a name like "Duo II" must not inherit the Duo's
        # verified writes (#55). A wrong guess is worse than no guess.
        lowered = system_name.lower()
        if "duo" in lowered:
            model, source = DeviceModel.DUO, "systemName"
        elif "pro" in lowered:
            model, source = DeviceModel.PRO2, "systemName"
    return DeviceIdentity(model, board_type, system_name, firmware, source)


def device_key(ident: DeviceIdentity) -> DeviceKey | None:
    """The verification key for a detected device, or None if the model or
    firmware is unknown (then nothing counts as verified)."""
    if ident.model is DeviceModel.UNKNOWN or not ident.firmware:
        return None
    return (ident.model, ident.firmware)


def identity_label(ident: DeviceIdentity) -> str:
    key = device_key(ident)
    if key is not None:
        return device_label(key)
    return f"{ident.model.value} (firmware {ident.firmware or 'unknown'})"


def firmware_tested(ident: DeviceIdentity) -> bool:
    return ident.firmware in TESTED_FIRMWARE.get(ident.model, frozenset())
