"""Console-state checkup rules, first set (#26).

Each rule reads the tree only. Rules that read a mute or a processing flag run
on the Duo only: mute polarity and the strip properties are hardware-verified
there (H3, H7), not yet on the Pro II (P-H3). They show up in the report's
``skipped`` list on other models. The master strip is never flagged: strip
mutes are refused on it, so a mute fix couldn't be applied anyway.
"""

from __future__ import annotations

from rodecaster_mcp.checkup.rules import (
    ALL_MODELS,
    CheckContext,
    EvidenceRef,
    ManualFix,
    RawFinding,
    Rule,
    ToolFix,
)
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain.mute import MUTE_PROPERTY
from rodecaster_mcp.model.capabilities import (
    TESTED_FIRMWARE,
    DeviceModel,
    firmware_tested,
)

DUO_ONLY = frozenset({DeviceModel.DUO})
ANY_CONSOLE = ALL_MODELS | {DeviceModel.UNKNOWN}

_MUTE = MUTE_PROPERTY


def _strips(ctx: CheckContext) -> list[chans.Channel]:
    return [c for c in ctx.channels if not c.master]


def _who(ctx: CheckContext, c: chans.Channel) -> str:
    use = ctx.use(c)
    return f" ({use.who})" if use is not None and use.who else ""


# --- in-use-channel-muted ----------------------------------------------------------------------


def _in_use_muted(ctx: CheckContext) -> list[RawFinding]:
    out = []
    for c in _strips(ctx):
        use = ctx.use(c)
        if use is not None and use.in_use and chans.is_muted(ctx.tree, c.path) is True:
            out.append(
                RawFinding(
                    evidence=(EvidenceRef(c.path, _MUTE),),
                    fix=ToolFix("unmute_channel", {"channel": c.name}),
                    title=f"{c.name}{_who(ctx, c)} is in use but muted",
                    channel=c.name,
                )
            )
    return out


IN_USE_CHANNEL_MUTED = Rule(
    id="in-use-channel-muted",
    title="A channel in use is muted",
    severity="blocker",
    models=DUO_ONLY,
    needs_profile=True,
    check=_in_use_muted,
    kb_id="L1",
)


# --- unused-channel-live -----------------------------------------------------------------------


def _unused_live(ctx: CheckContext) -> list[RawFinding]:
    out = []
    for c in _strips(ctx):
        use = ctx.use(c)
        if use is not None and not use.in_use and chans.is_muted(ctx.tree, c.path) is False:
            out.append(
                RawFinding(
                    evidence=(EvidenceRef(c.path, _MUTE),),
                    fix=ToolFix("mute_channel", {"channel": c.name}),
                    title=f"{c.name} isn't in use but is live in every mix",
                    channel=c.name,
                )
            )
    return out


UNUSED_CHANNEL_LIVE = Rule(
    id="unused-channel-live",
    title="A channel not in use is live",
    severity="warning",
    models=DUO_ONLY,
    needs_profile=True,
    check=_unused_live,
    kb_id="R1",
    why=(
        "Every output gets the main mix by default, so an unused channel that isn't muted "
        "adds its noise, or anything that gets plugged in, to the recording, the stream and "
        "every pair of headphones. Muting it removes that risk."
    ),
)


# --- strip-live-without-source -------------------------------------------------------------------


def _live_without_source(ctx: CheckContext) -> list[RawFinding]:
    out = []
    for c in _strips(ctx):
        if chans.input_source(ctx.tree, c.path) == -1 and chans.is_muted(ctx.tree, c.path) is False:
            use = ctx.use(c)
            if use is not None and use.in_use:
                continue  # the user says it's in use: leave it alone
            out.append(
                RawFinding(
                    evidence=(
                        EvidenceRef(c.path, "channelInputSource"),
                        EvidenceRef(c.path, _MUTE),
                    ),
                    fix=ToolFix("mute_channel", {"channel": c.name}),
                    title=f"{c.name} has no input assigned but isn't muted",
                    channel=c.name,
                )
            )
    return out


STRIP_LIVE_WITHOUT_SOURCE = Rule(
    id="strip-live-without-source",
    title="A strip with no input assigned isn't muted",
    severity="warning",
    models=DUO_ONLY,
    needs_profile=False,
    check=_live_without_source,
    source="console behaviour: docs/DUO-PROTOCOL.md §8.1 (channelInputSource -1 = unassigned)",
    why=(
        "The strip carries nothing now, but it is open. If a source is assigned to it later, "
        "that source goes straight into every mix without anyone deciding to bring it in."
    ),
)


# --- processing-bypassed -----------------------------------------------------------------------


def _processing_bypassed(ctx: CheckContext) -> list[RawFinding]:
    out = []
    for c in _strips(ctx):
        state = chans.processing_state(ctx.tree, c.path)
        if state.pop("bypass_processing") is not True:
            continue
        use = ctx.use(c)
        if use is not None and not use.in_use:
            continue
        enabled = [chans.PROCESSORS[k] for k, on in state.items() if on is True]
        if not enabled:
            continue
        out.append(
            RawFinding(
                evidence=(
                    EvidenceRef(c.path, "channelBypassProcessing"),
                    *(EvidenceRef(c.path, p) for p in enabled),
                ),
                fix=ToolFix(
                    "set_processing",
                    {"channel": c.name, "processor": "bypass_processing", "enabled": False},
                ),
                title=f"{c.name}: processing is set up but bypassed",
                channel=c.name,
            )
        )
    return out


PROCESSING_BYPASSED = Rule(
    id="processing-bypassed",
    title="Processing is enabled but bypassed",
    severity="warning",
    models=DUO_ONLY,
    needs_profile=False,
    check=_processing_bypassed,
    kb_id="P1",
    why=(
        "Processing blocks (high-pass filter, gate, compressor, de-esser, Aphex or EQ) are "
        "switched on for this channel, but processing bypass is also on, so none of them "
        "affect the sound. If you meant to use them, turn bypass off; if the channel should "
        "stay raw (a USB music feed, say), this is fine to ignore."
    ),
)


# --- firmware-untested ---------------------------------------------------------------------------


def _system_path(ctx: CheckContext) -> tuple[int, ...] | None:
    for i, child in enumerate(ctx.tree.root.children):
        if child.type == "SYSTEM":
            return (i,)
    return None


def _firmware_untested(ctx: CheckContext) -> list[RawFinding]:
    if firmware_tested(ctx.ident):
        return []
    path = _system_path(ctx)
    evidence = (
        ()
        if path is None
        else (EvidenceRef(path, "systemFirmwareVersion"), EvidenceRef(path, "boardType"))
    )
    tested = ", ".join(sorted(TESTED_FIRMWARE.get(ctx.ident.model, frozenset()))) or "none yet"
    if ctx.ident.model is DeviceModel.UNKNOWN:
        title = "The console model couldn't be identified"
    else:
        title = f"Firmware {ctx.ident.firmware or 'unknown'} is untested with this server"
    return [
        RawFinding(
            evidence=evidence,
            fix=ManualFix(
                (
                    f"Treat this checkup as unconfirmed: tested firmware for "
                    f"{ctx.ident.model.value} is {tested}.",
                    "Check the firmware in the console's settings or the RØDECaster App. "
                    "This server never updates firmware itself.",
                )
            ),
            title=title,
        )
    ]


FIRMWARE_UNTESTED = Rule(
    id="firmware-untested",
    title="Firmware is untested with this server",
    severity="warning",
    models=ANY_CONSOLE,
    needs_profile=False,
    check=_firmware_untested,
    kb_id="F2",
    why=(
        "This server maps the console's settings from dumps of specific firmware versions. "
        "On other versions (beta firmware included) properties can move or change meaning, "
        "so findings and fixes may be wrong."
    ),
)


# --- tree-stale --------------------------------------------------------------------------------


def _tree_stale(ctx: CheckContext) -> list[RawFinding]:
    if not ctx.tree.stale:
        return []
    reason = ctx.tree.stale_reason or "unknown reason"
    return [
        RawFinding(
            evidence=(),
            fix=ToolFix("resync"),
            title=f"The server's copy of the settings is out of date ({reason})",
        )
    ]


TREE_STALE = Rule(
    id="tree-stale",
    title="Console state is out of date",
    severity="warning",
    models=ANY_CONSOLE,
    needs_profile=False,
    check=_tree_stale,
    source="console behaviour: H5 (structural changes; docs/DUO-PROTOCOL.md §8.6)",
    why=(
        "The console changed its structure (a recording was saved, say) and a resync didn't "
        "clear it. Until a full resync succeeds, findings may describe old settings and "
        "every write is refused."
    ),
)


RULES: tuple[Rule, ...] = (
    TREE_STALE,
    IN_USE_CHANNEL_MUTED,
    FIRMWARE_UNTESTED,
    UNUSED_CHANNEL_LIVE,
    STRIP_LIVE_WITHOUT_SOURCE,
    PROCESSING_BYPASSED,
)
"""Report order within a severity: state you can't trust first, then the strips."""
