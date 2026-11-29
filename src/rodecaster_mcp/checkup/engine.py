"""Run the checkup rules on a state tree and build the report (#25).

Pure: takes a tree and settings, returns a :class:`~..schemas.CheckupReport`.
It never opens the device or calls the writer; the handler does the one
resync a stale tree gets, then calls :func:`run_checkup` under the read lock.

``fix_status`` repeats the writer's own decisions, in the writer's order
(:mod:`..safety.writer`): read-only server, allowlist and tier, dry-run,
real-write models, then verification on this model and firmware. So the
report never promises a change the server would refuse.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from rodecaster_mcp.checkup import kb
from rodecaster_mcp.checkup import rules as registry
from rodecaster_mcp.checkup.profile import ChannelUse, CheckupProfile
from rodecaster_mcp.checkup.rules import (
    SEVERITY_ORDER,
    CheckContext,
    EvidenceRef,
    ManualFix,
    RawFinding,
    Rule,
    ToolFix,
    rules_version,
)
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import mute
from rodecaster_mcp.domain.mute import mute_polarity_verified
from rodecaster_mcp.model.capabilities import DeviceIdentity, DeviceModel, detect_model
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.redaction import REDACTED, is_secret
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety.allowlist import find_entry
from rodecaster_mcp.safety.writer import REAL_WRITE_MODELS
from rodecaster_mcp.schemas import (
    AdviceOut,
    CheckupReport,
    CitationOut,
    DeviceIdentityOut,
    EvidenceOut,
    FindingOut,
    FixOut,
    SkippedRule,
)

log = logging.getLogger(__name__)

Path = tuple[int, ...]

NOTE = (
    "Read-only: the checkup changed nothing. Apply a tool fix only after the user says "
    "yes to that fix, then report what the tool returned. Label suggestions of your own "
    "as your opinion, not checkup findings. 'advice' lists RØDE recommendations the "
    "checkup can't verify from the console's settings."
)


class ProfileError(ValueError):
    """The profile names a channel that doesn't exist, or names one twice."""


@dataclass(frozen=True)
class FixPolicy:
    """The server settings that decide what a fix call would do."""

    dry_run: bool
    read_only: bool
    write_tier: int


def fix_status(fix: ToolFix, ident: DeviceIdentity, policy: FixPolicy) -> tuple[str, str | None]:
    """``(status, reason)`` for a tool fix, following the writer's checks in order."""
    if policy.read_only:
        return "unavailable", "the server is read-only (RCD_READ_ONLY): write tools are off"
    target = fix.target()
    if target is None:
        return "live", None  # resync: sends session-open only, changes no console state
    entry = find_entry(*target)
    if entry is None:
        return "unavailable", f"{target[0]}.{target[1]} is not on the write allowlist"
    if int(entry.tier) > policy.write_tier:
        return "unavailable", (
            f"{target[0]}.{target[1]} is tier {int(entry.tier)}; the server allows tier "
            f"{policy.write_tier} (RCD_WRITE_TIER)"
        )
    if policy.dry_run:
        return "dry_run_only", "the server is in dry-run mode: the tool reports, sends nothing"
    if ident.model not in REAL_WRITE_MODELS:
        return "unavailable", f"real writes are refused on {ident.model.value}"
    reasons = []
    if not entry.verified_for(ident):
        reasons.append("first real write of this property on this model and firmware")
    if entry.polarity_sensitive and not mute_polarity_verified(ident):
        reasons.append("mute polarity unverified on this model and firmware")
    if reasons:
        return "needs_owner_approval", "; ".join(reasons)
    return "live", None


def _uses(tree: StateTree, profile: CheckupProfile | None) -> dict[Path, ChannelUse]:
    uses: dict[Path, ChannelUse] = {}
    if profile is None:
        return uses
    for use in profile.channels:
        try:
            strip = chans.resolve_channel(tree, use.channel)
        except chans.UnknownChannelError as exc:
            raise ProfileError(f"profile channel {use.channel!r}: {exc}") from exc
        if strip.path in uses:
            raise ProfileError(f"profile lists {strip.name} twice")
        uses[strip.path] = use.model_copy(update={"channel": strip.name})
    return uses


def _evidence(tree: StateTree, ref: EvidenceRef) -> EvidenceOut:
    node = tree.node_at(ref.path)
    node_type = None if node is None else node.type
    raw = None if node is None else node.get(ref.property)
    value: Any
    if raw is None or node_type is None:
        value = None
    elif is_secret(node_type, ref.property):
        value = REDACTED
    elif (
        (entry := find_entry(node_type, ref.property)) is not None
        and entry.polarity_sensitive
        and isinstance(raw, jv.VBool)
    ):
        value = "muted" if mute.wire_is_muted(raw) else "unmuted"  # CLAUDE.md rule 4
    else:
        value = jv.to_python(raw)
    return EvidenceOut(path=list(ref.path), node_type=node_type, property=ref.property, value=value)


def _citation(rule: Rule, model: kb.KbModel | None) -> CitationOut:
    entry = rule.kb_entry
    if entry is None:
        assert rule.source is not None
        return CitationOut(kind="console_behaviour", citation=rule.source)
    return CitationOut(
        kind="rode_guide",
        citation=entry.source.citation(),
        kb_id=entry.id,
        url=entry.source.url_for(model or "pro2"),
    )


def _fix_out(
    fix: ToolFix | ManualFix | None, ident: DeviceIdentity, policy: FixPolicy
) -> FixOut | None:
    if fix is None:
        return None
    if isinstance(fix, ManualFix):
        return FixOut(kind="manual", steps=list(fix.steps))
    status, reason = fix_status(fix, ident, policy)
    return FixOut(
        kind="tool", tool=fix.tool, args=dict(fix.args), status=status, status_reason=reason
    )


def _skip_reason(
    rule: Rule, ident: DeviceIdentity, profile: CheckupProfile | None
) -> SkippedRule | None:
    if ident.model not in rule.models:
        return SkippedRule(
            rule=rule.id,
            reason="wrong_model",
            detail=f"runs on {', '.join(sorted(m.value for m in rule.models))}, "
            f"not {ident.model.value}",
        )
    if rule.pending is not None:
        return SkippedRule(rule=rule.id, reason="pending", detail=f"waiting on {rule.pending}")
    if rule.needs_profile and profile is None:
        return SkippedRule(
            rule=rule.id, reason="no_profile", detail="needs a setup profile (show type, channels)"
        )
    return None


def _advice(
    model: kb.KbModel | None, profile: CheckupProfile | None, ran: set[str]
) -> list[AdviceOut]:
    show = None if profile is None else profile.show_type
    if model is None:
        # Unidentified console: only advice that holds on every model.
        entries = [
            e for e in kb.KB.for_model("pro2", show) if set(e.models) == set(kb.MODEL_KEYS.values())
        ]
    else:
        entries = kb.KB.for_model(model, show)
    return [
        AdviceOut(
            kb_id=e.id,
            title=e.title,
            summary=e.summary,
            severity=e.severity,
            citation=e.source.citation(),
            url=e.source.url_for(model or "pro2"),
        )
        for e in entries
        if e.rule is None or e.rule not in ran
    ]


def run_checkup(
    tree: StateTree,
    profile: CheckupProfile | None,
    policy: FixPolicy,
    *,
    rules: tuple[Rule, ...] | None = None,
    resynced: bool = False,
) -> CheckupReport:
    """Run ``rules`` (default: the registry) on ``tree``.

    A rule that raises is reported in ``skipped``; it never aborts the checkup.
    """
    if rules is None:
        rules = registry.RULES
    ident = detect_model(tree.root)
    model = kb.MODEL_KEYS.get(ident.model) if ident.model is not DeviceModel.UNKNOWN else None
    ctx = CheckContext(
        tree=tree,
        ident=ident,
        layout=discover_layout(tree),
        profile=profile,
        channels=tuple(chans.channels(tree)),
        uses=_uses(tree, profile),
    )

    found: list[tuple[Rule, RawFinding]] = []
    skipped: list[SkippedRule] = []
    ran: list[str] = []
    for rule in rules:
        if (skip := _skip_reason(rule, ident, profile)) is not None:
            skipped.append(skip)
            continue
        try:
            raw = rule.check(ctx)
        except Exception as exc:  # a broken rule must not abort the checkup (spec)
            log.exception("checkup rule %s raised", rule.id)
            skipped.append(
                SkippedRule(rule=rule.id, reason="error", detail=f"{type(exc).__name__}: {exc}")
            )
            continue
        ran.append(rule.id)
        found.extend((rule, f) for f in raw)

    order = {r.id: i for i, r in enumerate(rules)}
    found.sort(key=lambda rf: (SEVERITY_ORDER[rf[0].severity], order[rf[0].id]))
    findings = [
        FindingOut(
            id=f"F{n}",
            rule=rule.id,
            severity=rule.severity,
            title=raw.title or rule.title,
            channel=raw.channel,
            evidence=[_evidence(tree, ref) for ref in raw.evidence],
            why=rule.reason(),
            source=_citation(rule, model),
            fix=_fix_out(raw.fix, ident, policy),
        )
        for n, (rule, raw) in enumerate(found, start=1)
    ]
    return CheckupReport(
        device=DeviceIdentityOut.from_identity(ident),
        stale=tree.stale,
        resynced=resynced,
        profile_used=None if profile is None else profile.model_dump(),
        findings=findings,
        skipped=skipped,
        rules_run=ran,
        rules_version=rules_version(rules),
        advice=_advice(model, profile, set(ran)),
        kb_version=kb.KB.version,
        note=NOTE,
    )
