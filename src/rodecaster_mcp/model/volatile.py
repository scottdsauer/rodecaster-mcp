"""Properties the console streams on its own: noise, not state changes.

Shared by write verification (:mod:`rodecaster_mcp.safety.verify` ignores them
in the before/after diff) and resource subscriptions (a change to only these
publishes nothing, review L5).
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Final

VOLATILE: Final[tuple[tuple[str, str], ...]] = (
    ("METER", "*"),
    ("*", "meterLevel*"),
    ("*", "meterPeak*"),
    ("*", "mixLevelWithAnchor"),
    ("RECORDER", "recordTimeMs"),
    ("RECORDER", "recordBytesPerSecond"),
    # H18 (Duo 1.7.7, DUO-PROTOCOL §8.7): stream on their own (#46).
    ("STORAGEVOLUME", "storageVolumeState"),  # about 2 Hz while recording
    ("PAD", "padProgress"),  # about 20 Hz while a pad plays
)
"""(node type, property) fnmatch patterns. The last two are hardware-confirmed
(H18); the rest are from prior art.

Anchored on purpose (review L-4): ``GUI.metering`` is a setting, not a meter."""


def matches(node_type: str, name: str, patterns: tuple[tuple[str, str], ...]) -> bool:
    return any(fnmatchcase(node_type, t) and fnmatchcase(name, p) for t, p in patterns)


def is_volatile(node_type: str, name: str) -> bool:
    return matches(node_type, name, VOLATILE)
