"""SMART pad records, read-only (issue #85, phase 1).

``SOUNDPADS`` holds one ``PAD`` child per *configured* pad, not one per slot:
the Duo 1.7.7 fixture has 16 PAD records and 48 ``PADBUTTON`` s, the Duo 1.7.4
fixture 21 records and 48 buttons. A record says which slot it fills with
``padIdx``. On Scott's Duo (H13, 2026-11-27) ``SOUNDPADS`` child 0 is pad 1 of
bank 1 (``padName "Music_Bed"``, ``padType 1``).

What is **not** verified on our hardware, and so is labelled as a hint:

* ``padIdx`` being the 0-based slot (bank-major, ``pads_per_bank`` per bank),
  and the ``padType`` / ``padMixerMode`` labels. Both come from AccessCaster's
  docs (GPL-3.0; facts only, no code) and match rcp2-cli (MIT), which stores a
  pad's audio under ``pads/<padIdx + 1>/``. Desk check H13 closes this.
* Pads per bank: 6 on the Duo, 8 on the Pro II (RØDE's specs, PLAN.md §1.5).

Nothing here writes. ``SOUNDPADS`` / ``PAD`` stay on the denylist.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.model.redaction import REDACTED, is_secret
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node

BANKS: Final[int] = 8
"""Banks per console (Duo and Pro II; AccessCaster, RØDE user guides)."""

PADS_PER_BANK: Final[Mapping[DeviceModel, int]] = MappingProxyType(
    {DeviceModel.DUO: 6, DeviceModel.PRO2: 8}
)

PAD_TYPE_HINTS: Final[Mapping[int, str]] = MappingProxyType(
    {
        1: "sound",
        2: "effects",
        3: "mixer",
        4: "midi",
        5: "quick_dial",
        6: "system",
    }
)
"""``padType`` labels from prior art (AccessCaster). UNVERIFIED on our consoles."""

MIXER_MODE_HINTS: Final[Mapping[int, str]] = MappingProxyType(
    {
        0: "censor",
        1: "trash_talk",
        2: "fade_in_out",
        3: "back_channel",
        4: "ducking",
    }
)
"""``padMixerMode`` labels (AccessCaster: 0 and 4 from factory pads, 1-3 from the
manual's order). UNVERIFIED on our consoles."""

MAPPING_VERIFIED: Final[bool] = False
"""Flip only after desk check H13 confirms padIdx -> (bank, slot) and the type labels."""

MIXER_TYPE: Final[int] = 3


@dataclass(frozen=True)
class PadEnvelope:
    start: float | None
    fade_in: float | None
    fade_out: float | None
    stop: float | None


@dataclass(frozen=True)
class PadRecord:
    position: int
    """Child index under SOUNDPADS (the record's stream position)."""
    path: tuple[int, ...]
    pad_idx: int | None
    bank: int | None
    """1-based bank derived from ``pad_idx`` (a hint, see MAPPING_VERIFIED)."""
    slot: int | None
    """1-based pad within the bank, in padIdx order (a hint). Prior art maps the
    Duo's display order to padIdx order as ``[0,3,1,4,2,5]`` (PRIOR-ART-NOTES
    §5.2), so this need not be the physical position. H13."""
    pad_type: int | None
    type_hint: str | None
    name: str | None
    colour_index: int | None
    file_path: str | None
    active: bool | None
    loop: bool | None
    replay: bool | None
    gain_db: float | None
    mixer_mode: int | None
    mixer_mode_hint: str | None
    envelope: PadEnvelope


@dataclass(frozen=True)
class PadTable:
    model: DeviceModel
    pads_per_bank: int | None
    banks: int
    slots: int | None
    pad_buttons: int
    selected_bank: int | None
    """Raw ``GUI.selectedBank``."""
    soundpads_path: tuple[int, ...] | None
    records: tuple[PadRecord, ...] = field(default_factory=tuple)
    duplicate_pad_idx: tuple[int, ...] = ()
    """padIdx values held by more than one record (a sign of a polluted table,
    or of a sanitized fixture where every value is zero)."""
    out_of_range_pad_idx: tuple[int, ...] = ()


def _int(node: Node, name: str) -> int | None:
    v = node.get(name)
    return v.value if isinstance(v, jv.VInt | jv.VInt64) else None


def _bool(node: Node, name: str) -> bool | None:
    v = node.get(name)
    return v.value if isinstance(v, jv.VBool) else None


def _float(node: Node, name: str) -> float | None:
    v = node.get(name)
    if not isinstance(v, jv.VDouble):
        return None
    f = v.value
    return f if math.isfinite(f) else None  # NaN / inf are not JSON


def _str(node: Node, name: str) -> str | None:
    v = node.get(name)
    if not isinstance(v, jv.VString):
        return None
    return REDACTED if is_secret(node.type, name) else v.value


def _first_root(tree: StateTree, node_type: str) -> int | None:
    runs = tree.runs(node_type)
    return runs[0][0] if runs else None


def _record(position: int, path: tuple[int, ...], pad: Node, per_bank: int | None) -> PadRecord:
    pad_idx = _int(pad, "padIdx")
    bank = slot = None
    if per_bank is not None and pad_idx is not None and 0 <= pad_idx < per_bank * BANKS:
        bank, slot = pad_idx // per_bank + 1, pad_idx % per_bank + 1
    pad_type = _int(pad, "padType")
    mixer_mode = _int(pad, "padMixerMode") if pad_type == MIXER_TYPE else None
    return PadRecord(
        position=position,
        path=path,
        pad_idx=pad_idx,
        bank=bank,
        slot=slot,
        pad_type=pad_type,
        type_hint=None if pad_type is None else PAD_TYPE_HINTS.get(pad_type),
        name=_str(pad, "padName"),
        colour_index=_int(pad, "padColourIndex"),
        file_path=_str(pad, "padFilePath"),
        active=_bool(pad, "padActive"),
        loop=_bool(pad, "padLoop"),
        replay=_bool(pad, "padReplay"),
        gain_db=_float(pad, "padGain"),
        mixer_mode=mixer_mode,
        mixer_mode_hint=None if mixer_mode is None else MIXER_MODE_HINTS.get(mixer_mode),
        envelope=PadEnvelope(
            start=_float(pad, "padEnvStart"),
            fade_in=_float(pad, "padEnvFadeIn"),
            fade_out=_float(pad, "padEnvFadeOut"),
            stop=_float(pad, "padEnvStop"),
        ),
    )


def pad_table(tree: StateTree) -> PadTable:
    """Every PAD record in the first SOUNDPADS node, in stream order."""
    model = detect_model(tree.root).model
    per_bank = PADS_PER_BANK.get(model)

    pi = _first_root(tree, "PHYSICALINTERFACE")
    buttons = 0
    if pi is not None:
        buttons = sum(1 for c in tree.root.children[pi].children if c.type == "PADBUTTON")

    gui = _first_root(tree, "GUI")
    selected = _int(tree.root.children[gui], "selectedBank") if gui is not None else None

    sp = _first_root(tree, "SOUNDPADS")
    records: list[PadRecord] = []
    if sp is not None:
        for i, child in enumerate(tree.root.children[sp].children):
            if child.type == "PAD":
                records.append(_record(i, (sp, i), child, per_bank))

    seen = Counter(r.pad_idx for r in records if r.pad_idx is not None)
    slots = None if per_bank is None else per_bank * BANKS
    return PadTable(
        model=model,
        pads_per_bank=per_bank,
        banks=BANKS,
        slots=slots,
        pad_buttons=buttons,
        selected_bank=selected,
        soundpads_path=None if sp is None else (sp,),
        records=tuple(records),
        duplicate_pad_idx=tuple(sorted(i for i, n in seen.items() if n > 1)),
        out_of_range_pad_idx=tuple(
            sorted(i for i in seen if slots is not None and not 0 <= i < slots)
        ),
    )
