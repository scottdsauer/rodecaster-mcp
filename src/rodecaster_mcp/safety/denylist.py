"""The permanent denylist (CLAUDE.md rule 5, PRIOR-ART-NOTES §7).

A denylisted ``(node type, property)`` can never be written, whatever the
allowlist says and whatever tier is enabled. The gate checks this list
*before* the allowlist, and a test asserts the two lists are disjoint.

Three kinds of rule:

1. whole node types (every property), e.g. STORAGEVOLUME, SHOW*, TEST, FADER;
2. property-name patterns on any node, e.g. ``update*Requested``,
   ``systemChannelSelected``;
3. danger words, matched case-insensitively anywhere in a property name
   (reset, erase, format, delete, firmware, flash, ...), to catch names no
   repo has documented yet.

Patterns are ``fnmatch`` style and matched case-insensitively. A whole-type
rule also denies everything *under* that node type (the gate checks every
ancestor). Over-denying is fine; under-denying is not.
Only Scott may remove an entry (CLAUDE.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Final


@dataclass(frozen=True)
class DenyRule:
    node_type: str
    """fnmatch pattern on the node type; ``*`` = any node."""
    property: str
    """fnmatch pattern on the property name; ``*`` = every property."""
    reason: str


def _types(reason: str, *types: str) -> list[DenyRule]:
    return [DenyRule(t, "*", reason) for t in types]


def _props(reason: str, *names: str, node_type: str = "*") -> list[DenyRule]:
    return [DenyRule(node_type, n, reason) for n in names]


DENYLIST: Final[tuple[DenyRule, ...]] = tuple(
    # --- firmware / power / reset / USB mode (rule 5) -------------------------------
    _props(
        "firmware update, flash, reboot or reset",
        "update*Requested",
        "download*Requested",
        "updateCheckRequested",
        "updateViaUSB",
        "systemBetaMode",
        "powerOffRequest",
        "transferModeType",
        "remountPadStorage",
    )
    + _props(
        "systemChannelSelected (0xFF restarted a console); denied for every value",
        "systemChannelSelected",
    )
    + _props(
        "system mode / identity / lockout setting",
        "systemMixSelected",
        "engineMode",
        "systemMainMode",
        "unifyMode",
        "presenterMode",
        "presenterSoftware",
        "rcSyncModeRequest",
        "disableAllPhysicalButtons",
        "disableAllLineoutOutputs",
        "boardType",
        "usbHostOnUsb2",
        "shareAnom",
        "shareResource",
    )
    # --- storage, shows, recordings, pads content -----------------------------------
    + _types("SD card / storage", "STORAGEVOLUME")
    + _props("SD card / storage", "storageVolume*")
    + _types("shows (incl. show delete)", "SHOWCONTROL", "SHOWS", "SHOW", "CURRENTSHOW")
    + _props("shows (incl. show delete)", "showControl*")
    + _types("recordings (incl. delete)", "RECORDINGS", "RECORDING")
    + _props("recordings (incl. delete)", "requestDeleteUID")
    + _types("pad recorder", "PADRECORDER")
    + _props("pad recorder", "padRecordClear", "padRecordStateRequest")
    + _types(
        "sound pad content / config, pad effects, FX presets (v1)",
        "SOUNDPADS",
        "PAD",
        "PADEFFECTS",
        "FXPRESETS",
        "FXPRESET",
    )
    # --- factory test, network, secrets, misc subsystems ------------------------------
    + _types("factory test (writes persist)", "TEST")
    + _types(
        "network / accounts / secrets",
        "NETWORK*",
        "OAUTH",
        "SIP*",
        "RADIO*",
        "WIFI*",
    )
    + _types("build / audio engine / theme / app", "BUILD", "AUDIO", "THEME", "APP")
    + _types("rcSync / Streamer X", "RCSYNC*", "STREAMERX*")
    + _props("secret", "*Password*", "*PSK*", "*Psk*")
    # --- outputs that re-enumerate USB or change recording format -----------------------
    + _props(
        "USB re-enumeration / recording format",
        "outputMultiMode",
        "outputMultiBypass",
        "recordingMultitrackMode",
        "recordingCompressionQuality",
        "recordingProcessingBypass",
        node_type="OUTPUT",
    )
    # --- physical controls (rule 6: faders are not motorised) ----------------------------
    + _types(
        "physical control (read-only)",
        "FADER",
        "POT",
        "METER",
        "SOLOMUTEBUTTON",
        "RECBUTTON",
        "ENCODER",
    )
    + _props("fader position (rule 6)", "fader*")
    + _types("emergency mute (no audible effect on 1.7.3; misleading)", "EMERGENCYMUTE")
    # --- UI state and the malformed ScreenTouched frame -----------------------------------
    + _props("UI state / known-malformed frame", "screenTouched", "creenTouched", "lang")
    # --- routing and source assignment ------------------------------------------------------
    + _props(
        "source assignment (can leak ungated audio)",
        "channelInputSource",
        "channelListenSource",
        "channelTalkbackEnable",
    )
    + _props(
        "mix link/level plumbing (v1)",
        "mixDisabled",
        "mixLinkRequest",
        "mixUnlinkRequest",
        "mixLink",
        "mixRcSyncLevelRequest",
        "mixLevelWithAnchor",
    )
    + _props("mix-minus mode", "outputMixMinus")
    + _props(
        "input hardware (48V, type, gain) (v1)",
        "inputPower",
        "inputType",
        "inputMicrophoneType",
        "inputWirelessSN",
        "inputSipCallSlot",
        "inputRcvAudioSourceType",
        "inputMicrophoneGain",
        "inputDigitalGain",
        "inputInstrumentGain",
        node_type="INPUTSOURCE",
    )
)

DANGER_WORDS: Final[tuple[str, ...]] = (
    "reset",
    "erase",
    "format",
    "delete",
    "firmware",
    "flash",
    "reboot",
    "poweroff",
    "upgrade",
    "download",
    "eject",
    "factory",
    "remount",
    "transfermode",
    "update",
    "restart",
    "wipe",
    "shutdown",
    "dfu",
    "boot",
    "unpair",
    "beta",
    "clear",
)
"""Case-insensitive substrings that deny a property name on any node."""


def _match(text: str, pattern: str) -> bool:
    return fnmatchcase(text.lower(), pattern.lower())


def deny_reason(node_type: str, name: str) -> str | None:
    """Why ``(node_type, name)`` is denylisted, or None if it is not. Case-insensitive."""
    for rule in DENYLIST:
        if _match(node_type, rule.node_type) and _match(name, rule.property):
            return rule.reason
    lowered = name.lower()
    for word in DANGER_WORDS:
        if word in lowered:
            return f"property name contains danger word {word!r}"
    return None


def deny_node_reason(node_type: str) -> str | None:
    """Why every property of ``node_type`` (and so its whole subtree) is denied."""
    for rule in DENYLIST:
        if rule.property == "*" and _match(node_type, rule.node_type):
            return rule.reason
    return None


def deny_property_reason(name: str) -> str | None:
    """Deny a property name by every rule's *property* pattern, whatever the node type.

    Used by the outbound transport guard, which cannot see node types (review
    N-2). Whole-type rules (property ``*``) are skipped here; the gate applies
    them with the real node and ancestor types.
    """
    for rule in DENYLIST:
        if rule.property != "*" and _match(name, rule.property):
            return f"{rule.reason} (rule {rule.node_type}.{rule.property})"
    lowered = name.lower()
    for word in DANGER_WORDS:
        if word in lowered:
            return f"property name contains danger word {word!r}"
    return None
