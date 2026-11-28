"""Write verification by re-sync and diff.

The device does not echo our writes (PRIOR-ART-NOTES §4), so after a real
write we resend session-open, drain the fresh full sync and diff it against a
copy of the tree taken just before the write. The write is verified when:

* the target property changed and now holds the requested value,
* every declared cascade change holds its declared value afterwards (even if
  it already held it before: a cascade that didn't happen fails, #49), and
* nothing else changed, apart from the entry's declared side effects
  (``VerifyPolicy``: exact cascades such as a strip mute's row of ``mixMute``
  cells, which must take the declared value, and fnmatch patterns) and
  properties known to change on their own (meters, the streaming mix level,
  the recorder clock).

``SOLOMUTEBUTTON.mutePressed`` is deliberately **not** volatile: our writes
never press a button, and a physical press releases (``false``) before the
cascade settles (H3), so a press still showing in the resync means someone is
holding a button during verification. That fails, as it should.

No-op writes never get here: the writer reports them without sending (L-5).

The volatile list is a best guess from prior art; checklist H18 should
confirm which properties stream on the Duo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Final

from rodecaster_duo_mcp.model.diff import Difference, DiffKind, diff_trees
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.safety.gate import ApprovedWrite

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
"""(node type, property) fnmatch patterns ignored by the diff. The last two are
hardware-confirmed (H18); the rest are from prior art.

Anchored on purpose (review L-4): ``GUI.metering`` is a setting, not a meter."""


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    target_changed: bool
    value_matches: bool
    unexpected: list[Difference] = field(default_factory=list)
    expected: list[Difference] = field(default_factory=list)
    """Changes the entry's VerifyPolicy declared as side effects."""
    ignored: list[Difference] = field(default_factory=list)


def _matches(node_type: str, name: str, patterns: tuple[tuple[str, str], ...]) -> bool:
    return any(fnmatchcase(node_type, t) and fnmatchcase(name, p) for t, p in patterns)


def _node_type(root: Node, path: tuple[int, ...]) -> str:
    node = root
    for idx in path:
        if not 0 <= idx < len(node.children):
            return "?"
        node = node.children[idx]
    return node.type


def _get(root: Node, path: tuple[int, ...], name: str) -> jv.Var | None:
    node = root
    for idx in path:
        if not 0 <= idx < len(node.children):
            return None
        node = node.children[idx]
    return node.properties.get(name)


def verify_write(
    before: Node,
    after: Node,
    approved: ApprovedWrite,
    volatile: tuple[tuple[str, str], ...] = VOLATILE,
) -> VerificationResult:
    req = approved.request
    target_changed = False
    unexpected: list[Difference] = []
    expected: list[Difference] = []
    ignored: list[Difference] = []
    policy = approved.entry.verification
    side_effects = policy.side_effects
    cascade = {(p, n): v for p, n, v in policy.expected(StateTree(before), req.path, req.value)}
    for d in diff_trees(before, after):
        if d.path == req.path and d.name == req.name and d.kind is DiffKind.PROPERTY_CHANGED:
            target_changed = True
            continue
        node_type = _node_type(after, d.path)
        key = (d.path, d.name)
        if key in cascade:
            if d.kind is DiffKind.PROPERTY_CHANGED and d.after == cascade[key]:
                expected.append(d)
            else:
                unexpected.append(d)
        elif d.name is not None and _matches(node_type, d.name, side_effects):
            expected.append(d)
        elif d.name is not None and _matches(node_type, d.name, volatile):
            ignored.append(d)
        else:
            unexpected.append(d)
    # #49: every declared cascade cell must hold its declared value afterwards,
    # not just "the ones that changed were right".
    for (path, name), want in cascade.items():
        got = _get(after, path, name)
        if got != want:
            unexpected.append(
                Difference(DiffKind.EXPECTED_CHANGE_MISSING, path, name, before=got, after=want)
            )
    node = after
    for idx in req.path:
        node = node.children[idx] if 0 <= idx < len(node.children) else Node("?")
    value_matches = node.properties.get(req.name) == req.value
    return VerificationResult(
        ok=value_matches and target_changed and not unexpected,
        target_changed=target_changed,
        value_matches=value_matches,
        unexpected=unexpected,
        expected=expected,
        ignored=ignored,
    )
