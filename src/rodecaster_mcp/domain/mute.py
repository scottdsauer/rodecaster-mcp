"""Mute polarity: the ONE place that maps "muted" to a wire bool (CLAUDE.md rule 4).

**Hardware-verified: JUCE ``true`` (``0x02``) = muted.** Checklist H3 on
Scott's Duo, firmware 1.7.7, 2026-11-25: pressing the physical Mic 1 mute
sent ``CHANNEL[26].channelOutputMute = 02`` and unmuting sent ``03``
(``fixtures/duo-fw1.7.7/mic1-mute-press.toml``). This matches JUCE and every
JUCE-correct implementation (Yeradon, gcdkgrnvle, x1h0, RitzOli); rodey's
"inverted" reading came from its swapped bool tags (PRIOR-ART-NOTES §3.4).

There is no override: the ``RCD_MUTE_POLARITY`` flag was removed once H3
passed (setting it only logs a warning). Re-verify on any new firmware.

Polarity is verified per ``(model, firmware)`` (issue #10): the Duo on 1.7.7
(H3) and the Pro II on 1.8.0 (P-H3, Yash's unit, 2026-11-30: channel 1 mute
sent ``CHANNEL[28].channelOutputMute = 02``, unmute ``03``). Any other
firmware needs its own check before it counts.

Knowing the polarity is not the same as having written a mute: the
``channelOutputMute`` allowlist entry has an empty ``verified_on`` until the
console's owner approves the first real write (Phase 3, CLAUDE.md rule 8).

Task-level tools must call these helpers and never expose the raw bool.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from types import MappingProxyType
from typing import Final

from rodecaster_mcp.model.capabilities import (
    DeviceIdentity,
    DeviceKey,
    DeviceModel,
    device_key,
    device_label,
)
from rodecaster_mcp.protocol import juce_var as jv

MUTE_PROPERTY: Final = "channelOutputMute"
"""The CHANNEL property mute_channel / unmute_channel write."""


class MutePolarity(Enum):
    TRUE_IS_MUTED = "true_is_muted"
    FALSE_IS_MUTED = "false_is_muted"


MUTE_POLARITY: Final[MutePolarity] = MutePolarity("true_is_muted")
"""The polarity the Duo (H3) and the Pro II (P-H3) use."""

MUTE_POLARITY_VERIFIED: Final[Mapping[DeviceKey, str]] = MappingProxyType(
    {
        (DeviceModel.DUO, "1.7.7"): "2026-11-25",
        (DeviceModel.PRO2, "1.8.0"): "2026-11-30",
    }
)
"""Device key -> date the polarity check passed on it. Duo 1.7.7: Scott's unit,
checklist H3. Pro II 1.8.0: Yash's unit, checklist P-H3
(``fixtures/pro2-fw1.8.0/mic1-mute-press.toml``)."""


MUTE_PROPERTIES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("CHANNEL", "channelOutputMute"),
        ("MIX", "mixMute"),
        ("OUTPUT", "outputMonMute"),
    }
)
"""(node type, property) pairs whose bool is a mute, i.e. the allowlist's
polarity-sensitive entries. Shown to people as muted/unmuted, never as a bool."""


def polarity_verified_summary() -> str:
    """Where polarity is verified, e.g. "RØDECaster Duo 1.7.7 (2026-11-25)"."""
    labelled = sorted((device_label(key), day) for key, day in MUTE_POLARITY_VERIFIED.items())
    return ", ".join(f"{label} ({day})" for label, day in labelled) or "no device"


def mute_polarity_verified(ident: DeviceIdentity) -> bool:
    """Whether mute polarity was hardware-verified on exactly this model and firmware."""
    key = device_key(ident)
    return key is not None and key in MUTE_POLARITY_VERIFIED


def _apply_polarity(flag: bool) -> bool:
    """The single polarity decision. Maps muted<->wire bool (it is its own inverse)."""
    if MUTE_POLARITY is MutePolarity.TRUE_IS_MUTED:
        return flag
    if MUTE_POLARITY is MutePolarity.FALSE_IS_MUTED:  # pragma: no cover - not the Duo
        return not flag
    raise ValueError(f"unknown polarity {MUTE_POLARITY!r}")  # pragma: no cover


def mute_to_wire(muted: bool) -> jv.VBool:
    """The ``channelOutputMute`` / ``mixMute`` value that means ``muted``."""
    return jv.VBool(_apply_polarity(muted))


def wire_is_muted(value: jv.Var) -> bool:
    """Whether a ``channelOutputMute`` / ``mixMute`` value read from the device means muted."""
    if not isinstance(value, jv.VBool):
        raise TypeError(f"mute properties are bools, got {jv.type_name(value)}")
    return _apply_polarity(value.value)
