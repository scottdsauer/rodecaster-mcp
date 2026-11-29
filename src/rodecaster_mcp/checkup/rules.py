"""Checkup rules: the :class:`Rule` type, what a rule sees, and the registry.

A rule only reads the tree (through :class:`CheckContext`, ``discover_layout``
and the ``domain`` helpers). It never calls the writer. A fix it proposes is a
call to an existing write tool or manual steps; the engine works out whether
the server would accept that call (``fix_status``).

Every rule cites where its claim comes from:

* ``kb_id``: a RØDE best-practice entry (``best_practices.yaml``). The engine
  fills the finding's ``why`` and citation from it. Rules with an
  audio-practice claim must use this (#23).
* ``source``: a hardware check or protocol doc ("console behaviour: H3"), for
  rules about how the console itself behaves.

The rules themselves land in #26 (console state) and #23 (audio practice).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from rodecaster_mcp.checkup import kb
from rodecaster_mcp.checkup.profile import ChannelUse, CheckupProfile
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.capabilities import DeviceIdentity, DeviceModel
from rodecaster_mcp.model.layout import Layout
from rodecaster_mcp.model.tree import StateTree

Path = tuple[int, ...]
FindingSeverity = Literal["blocker", "warning", "tip"]

SEVERITY_ORDER: Final[dict[str, int]] = {"blocker": 0, "warning": 1, "tip": 2}

ALL_MODELS: Final[frozenset[DeviceModel]] = frozenset({DeviceModel.DUO, DeviceModel.PRO2})
"""Both known models. A rule that is also safe on an unidentified console adds
``DeviceModel.UNKNOWN`` explicitly."""

FixTool = Literal["mute_channel", "unmute_channel", "set_processing", "resync"]

_RULE_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@dataclass(frozen=True)
class ToolFix:
    """Fix by calling an existing write tool with these arguments."""

    tool: FixTool
    args: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.tool in ("mute_channel", "unmute_channel"):
            if set(self.args) != {"channel"}:
                raise ValueError(f"{self.tool} fix takes exactly 'channel', got {self.args}")
        elif self.tool == "set_processing":
            if set(self.args) != {"channel", "processor", "enabled"}:
                raise ValueError(f"set_processing fix needs channel/processor/enabled: {self.args}")
            if self.args["processor"] not in chans.PROCESSORS:
                raise ValueError(f"unknown processor {self.args['processor']!r}")
        elif self.args:
            raise ValueError(f"{self.tool} fix takes no arguments, got {self.args}")

    def target(self) -> tuple[str, str] | None:
        """``(node type, property)`` the tool would write, or None (resync writes nothing)."""
        if self.tool in ("mute_channel", "unmute_channel"):
            return ("CHANNEL", "channelOutputMute")
        if self.tool == "set_processing":
            return ("CHANNEL", chans.PROCESSORS[self.args["processor"]])
        return None


@dataclass(frozen=True)
class ManualFix:
    """Fix by hand on the console (or anywhere the server can't reach)."""

    steps: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.steps or not all(s.strip() for s in self.steps):
            raise ValueError("a manual fix needs at least one non-empty step")


Fix = ToolFix | ManualFix


@dataclass(frozen=True)
class EvidenceRef:
    """A setting that triggered a finding. The engine reads its value (redacted)."""

    path: Path
    property: str


@dataclass(frozen=True)
class RawFinding:
    """What a rule returns; the engine adds ids, severity, why, source and fix status."""

    evidence: tuple[EvidenceRef, ...]
    fix: Fix | None = None
    title: str | None = None
    """Overrides the rule's title, e.g. to name the channel."""
    channel: str | None = None


@dataclass(frozen=True)
class CheckContext:
    """Everything a rule may look at. Read-only by convention: never mutate ``tree``."""

    tree: StateTree
    ident: DeviceIdentity
    layout: Layout
    profile: CheckupProfile | None
    channels: tuple[chans.Channel, ...]
    uses: dict[Path, ChannelUse]
    """Profile entries keyed by the strip path they resolved to."""

    def use(self, channel: chans.Channel) -> ChannelUse | None:
        """What the profile says about ``channel``; None means unknown (not unused)."""
        return self.uses.get(channel.path)


Check = Callable[[CheckContext], list[RawFinding]]


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: FindingSeverity
    models: frozenset[DeviceModel]
    needs_profile: bool
    check: Check
    kb_id: str | None = None
    source: str | None = None
    """Console-behaviour citation, e.g. "console behaviour: H3" (when there's no kb_id)."""
    why: str | None = None
    """Plain-language reason. Defaults to the knowledge-base entry's summary."""
    pending: str | None = None
    """Open check that keeps the rule from running yet, e.g. "H8" or "Q1"."""

    def __post_init__(self) -> None:
        if not _RULE_ID.match(self.id):
            raise ValueError(f"rule id must be kebab-case, got {self.id!r}")
        if not self.title.strip():
            raise ValueError(f"{self.id}: empty title")
        if self.severity not in SEVERITY_ORDER:
            raise ValueError(f"{self.id}: severity must be blocker, warning or tip")
        if not self.models:
            raise ValueError(f"{self.id}: models is empty")
        if self.kb_id is None and not (self.source and self.source.strip()):
            raise ValueError(f"{self.id}: cite a knowledge-base entry (kb_id) or a source")
        if self.kb_id is not None:
            kb.KB.get(self.kb_id)  # raises KeyError for an unknown id
        if self.kb_id is None and not (self.why and self.why.strip()):
            raise ValueError(f"{self.id}: a rule without kb_id needs its own 'why'")

    @property
    def kb_entry(self) -> kb.KbEntry | None:
        return None if self.kb_id is None else kb.KB.get(self.kb_id)

    def reason(self) -> str:
        if self.why:
            return self.why
        entry = self.kb_entry
        assert entry is not None  # __post_init__ guarantees why or kb_id
        return entry.summary


RULES: tuple[Rule, ...] = ()
"""The registered rule set, in report order within a severity. Empty until the
first rules land (#26 console state, #23 audio practice)."""


def rules_version(rules: tuple[Rule, ...]) -> str:
    """Short hash of what decides a report: ids, severities, models, pending, citations."""
    parts = sorted(
        f"{r.id}|{r.severity}|{sorted(m.name for m in r.models)}|{r.needs_profile}|"
        f"{r.pending}|{r.kb_id}|{r.source}"
        for r in rules
    )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:12]
