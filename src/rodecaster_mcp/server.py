"""MCP server entry point (``MCPServer``, formerly FastMCP, over stdio).

Tool registration is split into read-only and mutating groups. When
``RCD_READ_ONLY`` is set, the mutating group is never registered, so a
read-only server cannot expose a write tool even by accident. Every tool that
changes device state MUST be added in :func:`_register_mutating_tools`, and
must write only through the manager's :class:`~.safety.SafeWriter`.

The server owns one :class:`~.device.DeviceManager` (one long-lived, lazily
opened device session; see :mod:`.device` for why lazy). The lifespan runs a
poller that applies inbound notifications and publishes
``notifications/resources/updated`` events to ``subscriptions/listen``
streams for ``rodecaster://state``, ``rodecaster://protocol`` and
``rodecaster://channels/{id}``.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

import anyio
import anyio.to_thread
from mcp.server.elicitation import render_elicitation_schema
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.subscriptions import InMemorySubscriptionBus, ResourceUpdated
from mcp.types import (
    CallToolResult,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
    ToolAnnotations,
)
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt

from rodecaster_mcp import __version__, handlers, voicecheck_handlers
from rodecaster_mcp.checkup.profile import CheckupProfile
from rodecaster_mcp.config import (
    ENV_DRY_RUN,
    ENV_READ_ONLY,
    approval_from_env,
    env_flag,
    record_path_from_env,
    simulator_from_env,
    write_tier_from_env,
)
from rodecaster_mcp.device import (
    BEST_PRACTICES_URI_PREFIX,
    CHANNEL_URI_PREFIX,
    PROTOCOL_URI,
    STATE_URI,
    DeviceManager,
    DeviceUnavailableError,
    TransportFactory,
)
from rodecaster_mcp.model.capabilities import TESTED_FIRMWARE
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.panel.host import DeskHandler, PanelHost
from rodecaster_mcp.panel.hub import EventHub
from rodecaster_mcp.panel.recorder import Recorder
from rodecaster_mcp.panel.viewmodel import ConsoleView, build_view
from rodecaster_mcp.safety import approval as appr
from rodecaster_mcp.safety.writer import REAL_WRITE_MODELS
from rodecaster_mcp.schemas import (
    ChannelList,
    CheckupReport,
    EndVoiceCheckOut,
    NodeOut,
    PadList,
    PanelOut,
    PlayClipOut,
    PropertyOut,
    ReleaseOut,
    RestoreOutcomeOut,
    RestorePlanOut,
    RoutingOut,
    ServerInfo,
    SnapshotDiffOut,
    SnapshotInfo,
    SnapshotList,
    Status,
    TreeState,
    VoiceCheckOut,
    WriteOutcome,
)
from rodecaster_mcp.snapshot import handlers as snap_handlers
from rodecaster_mcp.snapshot.auto import AutoSnapshotError, AutoSnapshots
from rodecaster_mcp.snapshot.store import SnapshotStore, default_dir
from rodecaster_mcp.voicecheck_handlers import VoiceCheckState

if TYPE_CHECKING:
    from rodecaster_mcp.audiocheck.capture import AudioIO

SERVER_NAME = "rodecaster"
POLL_INTERVAL_S = 0.1
"""How often the lifespan poller applies inbound notifications."""

log = logging.getLogger(__name__)


def _instructions() -> str:
    """The text every client reads, built from the safety constants so it can't
    drift from them when a model gains tested firmware or real writes (#20 review)."""
    tested = "; ".join(
        f"{model.value}: {', '.join(sorted(fws)) or 'none yet'}"
        for model, fws in TESTED_FIRMWARE.items()
    )
    writable = ", ".join(sorted(m.value for m in REAL_WRITE_MODELS))
    return f"""\
Unofficial MCP server for RØDECaster consoles (not affiliated with RØDE).
Tested firmware: {tested}.
Start with get_status (it reports the detected model and firmware), then
list_channels. Channels are named "Channel N" by strip position; source/bus
labels are unverified hints. Writes go through a safety allowlist and are
DRY-RUN by default (nothing is sent; you get the frame that would be sent).
Real writes are only possible on: {writable}. On any other model every real
write is refused, even with approval. On those models, a real write of a
property not yet hardware-verified on this model and firmware is refused
until the console's owner approves it. If a write is refused as stale, call
resync.
RØDE's own recommendations for this console (paraphrased from its user
guides, with links) are in rodecaster://best-practices/duo and
rodecaster://best-practices/pro2. Read the one for the detected model before
advising on setup, troubleshooting or a pre-show check, and cite the entry.
For a settings audit, ask the user about their show, then call run_checkup with
that profile. It is read-only; apply a fix only after the user says yes to it.
Before any settings change (by a tool, or by the user on the console), call
take_snapshot; afterwards diff_snapshot shows exactly what changed.
To undo changes, call plan_restore, show the user the whole plan (including what must be
changed by hand), and call restore_snapshot with its plan_id only after they say yes
(restore_snapshot is not available with RCD_READ_ONLY). plan_restore(recovery=true)
also plans settings outside the allowlist (snapshot values only; the owner types a
confirmation code for each): offer it only when the user wants a full recovery.
For a voice check (record the user's voice through the console and grade it), use the
check-my-audio prompt. Ask before every recording; clips stay on this machine.
If get_status says simulated, you are driving a virtual console started with
RCD_SIMULATOR: say it is simulated whenever you report a change; nothing reaches
real hardware.
"""


INSTRUCTIONS = _instructions()

ReasonArg = Annotated[
    str | None,
    Field(
        max_length=200,
        description="Optional: why you are doing this, in a few words for the user "
        '(shown on the live panel, e.g. "cut rumble before the 2pm call")',
    ),
]

ChannelArg = Annotated[
    str,
    Field(description='Channel by strip position: "Channel 1", "channel-1" or "1" (1-based)'),
]
PathArg = Annotated[
    list[int],
    Field(description="Child-index path from the root, e.g. [26] (from list_properties)"),
]
Processor = Literal[
    "hpf", "noise_gate", "compressor", "deesser", "aphex", "eq", "bypass_processing"
]

_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
_TOGGLE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
_RAW_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True)
_SNAPSHOT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)
"""take_snapshot writes a local file; it never changes console state."""
_RECORD = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=False)
"""record_voice_check records the user's mic (with consent) into memory; it changes no
console state."""
_PANEL = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
"""open_panel starts a local, read-only web server; it never changes console state."""
_END_VOICE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)
"""end_voice_check deletes the session's clips (and with keep=true writes WAV files)."""
_RELEASE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
"""release_device changes no console state, but it does change the server's (it closes
the connection and ends change notifications until the next call), so it is not
read-only. Repeating it is harmless."""


@dataclass(frozen=True)
class Settings:
    """Runtime flags. Read from the environment once, at server construction."""

    dry_run: bool = True  # Dry-run is the safe default.
    read_only: bool = False
    write_tier: int = 1
    approval: str = "off"
    """``off`` or ``elicit`` (``RCD_APPROVAL``); see :mod:`.safety.approval`."""
    simulator: str | None = None
    """``duo``/``pro2`` (``RCD_SIMULATOR``): drive a virtual console, never hardware (#117)."""
    record: str | None = None
    """``RCD_RECORD``: record panel events to this ``.jsonl`` file (simulator only, #117)."""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        simulator = simulator_from_env(env)
        return cls(
            # A simulated console defaults to real writes: they only change the fake.
            dry_run=env_flag(env, ENV_DRY_RUN, default=simulator is None),
            read_only=env_flag(env, ENV_READ_ONLY, default=False),
            write_tier=write_tier_from_env(env),
            approval=approval_from_env(env),
            simulator=simulator,
            record=record_path_from_env(env),
        )


def _register_read_tools(mcp: MCPServer, settings: Settings, mgr: DeviceManager) -> None:
    """Tools that never change device state. Always registered."""

    @mcp.tool(annotations=_READ)
    def server_info() -> ServerInfo:
        """Report the server version and its safety flags (dry_run, read_only, approval)."""
        return ServerInfo(
            name=SERVER_NAME,
            version=__version__,
            dry_run=settings.dry_run,
            read_only=settings.read_only,
            approval=settings.approval,
            simulated=settings.simulator is not None,
        )

    @mcp.tool(annotations=_READ)
    def get_status() -> Status:
        """Connection and device status: model, firmware, tree freshness, layout, recorder.

        Opens the console on first use; release_device hands it back. If it is
        unavailable (unplugged, or the RØDECaster App is running, which can't
        share it), connected is false and error says why.
        """
        return handlers.get_status(mgr, read_only=settings.read_only)

    @mcp.tool(annotations=_READ)
    def list_channels() -> ChannelList:
        """List every channel strip with its mute, cue, source and processing state.

        Names are strip positions ("Channel 1".."Channel N"). source_hint is a
        prior-art label for the strip's input source and is NOT hardware-verified
        (mapping_verified=false): confirm with the user before acting on it.
        """
        return handlers.list_channels(mgr)

    @mcp.tool(annotations=_READ)
    def list_pads() -> PadList:
        """List the SMART pads that are configured: slot, type, name, colour, file. Read-only.

        Empty slots have no record. bank/slot (from padIdx) and type_hint are
        prior-art labels, NOT hardware-verified (mapping_verified=false, H13).
        Loading sounds onto pads is not supported.
        """
        return handlers.list_pads(mgr)

    @mcp.tool(annotations=_READ)
    def get_routing(
        channel: Annotated[
            str | None, Field(description="Only this channel's source row (optional)")
        ] = None,
        source: Annotated[
            int | None, Field(description="Only this MIX source row index (optional)")
        ] = None,
    ) -> RoutingOut:
        """Read the mix matrix: for each source, which output buses it is muted in.

        Bus labels (Headphone 1, USB 1, ...) are unverified prior-art hints.
        """
        return handlers.get_routing(mgr, channel, source)

    @mcp.tool(annotations=_READ)
    def list_properties(
        path: Annotated[list[int], Field(description="Child-index path; [] is the root")] = [],  # noqa: B006 - pydantic copies defaults
    ) -> NodeOut:
        """Raw escape hatch: one node's properties (secrets redacted) and its child runs.

        Each property shows whether it is allowlisted (tier, hardware_verified on this
        model and firmware, verified_on) or
        permanently denylisted. Start from [] and follow child runs.
        """
        return handlers.list_properties(mgr, path)

    @mcp.tool(annotations=_READ)
    def get_property(
        path: PathArg,
        name: Annotated[str, Field(description="Property name, e.g. hpfOn")],
    ) -> PropertyOut:
        """Raw escape hatch: read one property at a path (secrets redacted)."""
        return handlers.get_property(mgr, path, name)

    @mcp.tool(annotations=_READ)
    def resync() -> TreeState:
        """Ask the console for a fresh full state sync (sends session-open only).

        Opens the console if needed. Use after a write is refused because the tree is
        stale. Changes no console state.
        """
        return handlers.resync(mgr)

    @mcp.tool(annotations=_READ)
    def run_checkup(
        profile: Annotated[
            CheckupProfile | None,
            Field(
                description="The user's setup: show type and, per channel, whether it is in "
                "use, by whom, and the mic type. Ask for it first; without it only "
                "profile-free rules run"
            ),
        ] = None,
    ) -> CheckupReport:
        """Audit the console's settings for problems and RØDE best-practice gaps. Read-only.

        Findings come blocker first, each with evidence, why, a citation and a fix:
        a tool call (with fix.status saying whether it would be sent, dry-run only,
        or need the owner's approval) or manual steps. Never apply a fix without the
        user's explicit yes to that fix. 'advice' holds RØDE recommendations the
        checkup can't verify from settings. Resyncs once first if the tree is stale.
        """
        return handlers.run_checkup(mgr, profile, read_only=settings.read_only)

    @mcp.tool(annotations=_RELEASE)
    def release_device() -> ReleaseOut:
        """Close the connection and release the console's USB control interface.

        Only one program can hold it, so call this before using the RØDECaster App /
        RØDE Central (or another Claude session). The next tool or resource call
        reconnects. Changes no console state. If a write is in progress, this waits
        for it to finish (and verify) first.
        """
        return handlers.release_device(mgr)


def _register_snapshot_tools(
    mcp: MCPServer,
    mgr: DeviceManager,
    store: SnapshotStore,
    plans: snap_handlers.PlanRegistry,
    *,
    read_only: bool,
) -> None:
    """Configuration snapshots (#102). None of them change console state. Always registered."""

    @mcp.tool(annotations=_SNAPSHOT)
    def take_snapshot(
        label: Annotated[
            str | None,
            Field(
                description='Short name, e.g. "before show" (60 characters max; not '
                'starting with "auto: ")'
            ),
        ] = None,
        reason: ReasonArg = None,
    ) -> SnapshotInfo:
        """Save a snapshot of the console's current settings on this machine.

        Take one before changing settings (with a tool or by hand on the console),
        so diff_snapshot can show exactly what changed afterwards. Secrets (Wi-Fi
        password, serials, addresses) and volatile values (meters) are never stored.
        Reads the console only; resyncs first if the tree is stale.
        """
        return snap_handlers.take_snapshot(mgr, store, label)

    @mcp.tool(annotations=_READ)
    def list_snapshots() -> SnapshotList:
        """List saved snapshots, newest first, and where they are stored."""
        return snap_handlers.list_snapshots(store)

    @mcp.tool(annotations=_READ)
    def diff_snapshot(
        snapshot_id: Annotated[
            str | None,
            Field(
                description="From list_snapshots; default: the newest one you took "
                "(automatic snapshots only if there are no others)"
            ),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=1000, description="Max changes listed")] = 100,
    ) -> SnapshotDiffOut:
        """Compare a snapshot with the console now: every setting that differs.

        Lists changed, added and removed properties (old -> new, real units where
        verified, e.g. HPF in Hz) and nodes added or removed (pads, recordings).
        Read-only. If same_device is false, the model or firmware changed since the
        snapshot. Resyncs first if the tree is stale.
        """
        return snap_handlers.diff_snapshot(mgr, store, snapshot_id, limit)

    @mcp.tool(annotations=_READ)
    def plan_restore(
        snapshot_id: Annotated[
            str | None,
            Field(
                description="From list_snapshots; default: the newest one you took "
                "(automatic snapshots only if there are no others)"
            ),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=1000, description="Max items per list")] = 100,
        recovery: Annotated[
            bool,
            Field(
                description="Also plan settings outside the allowlist (the recovery "
                "exception): only snapshot values, same model and firmware, settings "
                "nodes only, owner's confirmation code for each. Ask the user first."
            ),
        ] = False,
    ) -> RestorePlanOut:
        """Plan putting the console back to a snapshot. Read-only.

        Lists the settings restore_snapshot would write (live -> snapshot value, and
        which will ask the owner's approval), linked mix sends that follow a strip
        mute (also when the mute itself is by hand), what must be changed by hand
        (not allowlisted, wrong tier...), and touchscreen state (selected channel,
        meter source) that restore leaves alone. Refused for a snapshot from other
        firmware, or if pads or other items were added or removed since. Show the
        user the whole plan before restoring. With recovery=true, settings the
        allowlist would refuse may be planned back too (marked recovery).
        """
        return snap_handlers.plan_restore(
            mgr, store, plans, snapshot_id, limit, read_only=read_only, recovery=recovery
        )


def _register_mutating_tools(
    mcp: MCPServer,
    settings: Settings,
    mgr: DeviceManager,
    plans: snap_handlers.PlanRegistry,
    auto: AutoSnapshots,
) -> None:
    """Tools that change device state. Never registered in read-only mode.

    Each one resolves its path from the live tree and writes only through the
    manager's SafeWriter (gate: allowlist, denylist, tier, type, validator;
    then dry-run, approval of unverified properties, send, verify).
    """

    pending = appr.PendingApprovals()

    async def run(
        ctx: Context, fn: Callable[[], WriteOutcome]
    ) -> WriteOutcome | InputRequiredResult:
        return await _write_with_approval(ctx, settings, mgr, pending, fn)

    @mcp.tool(annotations=_RAW_WRITE)
    async def restore_snapshot(
        plan_id: Annotated[str, Field(description="From plan_restore, after the user said yes")],
        ctx: Context,
        reason: ReasonArg = None,
    ) -> RestoreOutcomeOut | InputRequiredResult:
        """Write a plan_restore plan back to the console, one setting at a time.

        Each write goes through the normal safety path (gate, dry-run, owner
        approval for first-time properties, verify). Takes an automatic snapshot
        first (once per plan), stops at the first failure, and refuses a plan the
        console has moved away from. Dry-run by default. If a setting needs approval
        after others were restored, the result says so (awaiting_approval): call
        again with the same plan_id; settings already restored are skipped.
        """
        return await _write_with_approval(
            ctx,
            settings,
            mgr,
            pending,
            lambda: snap_handlers.restore_snapshot(mgr, plans, auto, plan_id).model_copy(
                update={"simulated": mgr.simulated}
            ),
        )

    @mcp.tool(annotations=_TOGGLE)
    async def mute_channel(
        channel: ChannelArg, ctx: Context, reason: ReasonArg = None
    ) -> WriteOutcome | InputRequiredResult:
        """Mute one channel strip (all of its output mixes follow).

        Dry-run by default: returns the frame that would be sent and sends nothing.
        """
        return await run(ctx, lambda: handlers.set_mute(mgr, channel, muted=True))

    @mcp.tool(annotations=_TOGGLE)
    async def unmute_channel(
        channel: ChannelArg, ctx: Context, reason: ReasonArg = None
    ) -> WriteOutcome | InputRequiredResult:
        """Unmute one channel strip. Dry-run by default."""
        return await run(ctx, lambda: handlers.set_mute(mgr, channel, muted=False))

    @mcp.tool(annotations=_TOGGLE)
    async def set_processing(
        channel: ChannelArg,
        processor: Annotated[Processor, Field(description="Which processing block")],
        enabled: Annotated[bool, Field(description="true = on, false = off")],
        ctx: Context,
        reason: ReasonArg = None,
    ) -> WriteOutcome | InputRequiredResult:
        """Turn a channel's processing block on or off (HPF, gate, compressor, ...).

        Only on/off toggles: amounts have no verified unit mapping yet. hpf is tier 1;
        the others are tier 2 and are refused unless RCD_WRITE_TIER >= 2. Dry-run
        by default.
        """
        return await run(ctx, lambda: handlers.set_processing(mgr, channel, processor, enabled))

    @mcp.tool(annotations=_RAW_WRITE)
    async def set_property(
        path: PathArg,
        name: Annotated[str, Field(description="Property name (must already exist there)")],
        value: Annotated[
            StrictBool | StrictInt | StrictFloat,
            Field(description="New value; JSON bool, integer or number matching the property"),
        ],
        ctx: Context,
        reason: ReasonArg = None,
    ) -> WriteOutcome | InputRequiredResult:
        """Raw escape hatch: write one allowlisted property at a path.

        Refused unless (node type, property) is on the allowlist at the enabled tier,
        not denylisted, already present on that node, and the value type matches.
        Mutes are refused here (use mute_channel). Fader positions are never written.
        Dry-run by default.
        """
        return await run(ctx, lambda: handlers.set_property(mgr, path, name, value))


APPROVAL_INPUT_KEY = "owner_approval"
"""The input-request key of the approval question (protocol >= 2026-07-28)."""
_INPUT_REQUIRED_VERSION = "2026-07-28"


async def _write_with_approval[T: BaseModel](
    ctx: Context,
    settings: Settings,
    mgr: DeviceManager,
    pending: appr.PendingApprovals,
    fn: Callable[[], T],
) -> T | InputRequiredResult:
    """Run a write; if it needs owner approval and ``RCD_APPROVAL=elicit``, ask for it.

    The handler runs in a worker thread, as sync tools did before (it blocks on
    the device). A refused-for-approval write sends nothing, so asking and then
    running the handler again is safe.

    * Protocol >= 2026-07-28 (what Claude Code negotiates): return an
      ``InputRequiredResult`` carrying the question; the client retries the same
      call with the answer, handled by :func:`_resume_approval`.
    * Older protocols: ask mid-call with ``ctx.elicit``.

    On approval a one-shot grant bound to that exact write (path, property,
    value, model, firmware) is created, the handler runs once more, and the
    grant is revoked afterwards whether or not it was spent.
    """
    if ctx.request_state is not None:
        return await _resume_approval(ctx, mgr, pending, fn)
    try:
        return await anyio.to_thread.run_sync(fn)
    except handlers.ApprovalNeededError as need:
        if settings.approval != appr.APPROVAL_ELICIT:
            raise
        cause = need.cause

    caps = ctx.client_capabilities
    if caps is None or caps.elicitation is None:
        raise ToolError(
            "write refused [approval_unavailable]: this write needs the console owner's "
            "approval, but the MCP client does not support elicitation prompts. Nothing "
            "was sent."
        )
    code = appr.new_confirm_code()
    message = simulator_prefix(
        simulated=mgr.simulated,
        message=appr.approval_message(
            cause.approved, cause.ident, cause.reasons, cause.reports, code
        ),
    )
    key = appr.grant_key(cause.approved, cause.ident)

    version = ctx.protocol_version
    # Revisions are ISO dates, so string order is release order.
    if version is not None and version >= _INPUT_REQUIRED_VERSION:
        token = pending.issue(key, code)
        request = ElicitRequest(
            params=ElicitRequestFormParams(
                message=message,
                requested_schema=appr.approval_schema(
                    render_elicitation_schema(appr.ApprovalForm), cause.approved, code
                ),
            )
        )
        return InputRequiredResult(
            input_requests={APPROVAL_INPUT_KEY: request}, request_state=token
        )

    # The code and target go on the field too, as on the modern path (#57).
    result = await ctx.elicit(message, appr.approval_form(cause.approved, code))
    if result.action != "accept":
        raise ToolError(f"write not approved ({result.action}): nothing was sent.")
    if result.data.confirm_code.strip() != code:
        raise ToolError(
            "write not approved: the confirmation code did not match. Nothing was sent."
        )
    return await _grant_and_run(mgr, key, fn)


async def _resume_approval[T: BaseModel](
    ctx: Context,
    mgr: DeviceManager,
    pending: appr.PendingApprovals,
    fn: Callable[[], T],
) -> T:
    state = ctx.request_state
    assert state is not None
    entry = pending.take(state)
    if entry is None:
        raise ToolError(
            "write not approved: the approval request expired or was already used. "
            "Nothing was sent; call the tool again to be asked again."
        )
    key, code = entry
    response = (ctx.input_responses or {}).get(APPROVAL_INPUT_KEY)
    if not isinstance(response, ElicitResult):
        raise ToolError("write not approved: no approval answer was returned. Nothing was sent.")
    if response.action != "accept":
        raise ToolError(f"write not approved ({response.action}): nothing was sent.")
    typed = str((response.content or {}).get("confirm_code", "")).strip()
    if typed != code:
        raise ToolError(
            "write not approved: the confirmation code did not match. Nothing was sent."
        )
    return await _grant_and_run(mgr, key, fn)


async def _grant_and_run[T: BaseModel](
    mgr: DeviceManager, key: appr.GrantKey, fn: Callable[[], T]
) -> T:
    log.warning(
        "owner approved a first write: %s.%s = %s on %s %s",
        list(key.path),
        key.name,
        key.value,
        key.model,
        key.firmware,
    )
    mgr.grants.grant(key)
    try:
        outcome = await anyio.to_thread.run_sync(fn)
    finally:
        mgr.grants.revoke(key)
    if isinstance(outcome, WriteOutcome) and outcome.sent:
        outcome = outcome.model_copy(
            update={"message": outcome.message + " Sent with the owner's approval (one time)."}
        )
    return outcome


def _register_voice_check_tools(mcp: MCPServer, mgr: DeviceManager, state: VoiceCheckState) -> None:
    """Voice check (#95, phase 2). Registered only with the audio extra installed.
    They record and play audio over Core Audio and never change console state."""

    @mcp.tool(annotations=_RECORD)
    def record_voice_check(
        channel: ChannelArg,
        consent: Annotated[
            bool,
            Field(
                description="True only after the user said yes to this recording. Ask "
                "every time: which channel, how long, and that the clip stays on this machine"
            ),
        ],
        seconds: Annotated[
            float, Field(ge=3, le=30, description="How long to record; 10 s is plenty")
        ] = 10,
    ) -> VoiceCheckOut:
        """Record the user's voice from one channel and grade it. Records audio only.

        Records the channel's own multitrack USB track (Duo; the Pro II isn't mapped
        yet), measures it and grades level, noise, tone and effects as pass/warn/fail,
        each with value, target and the settings most likely to blame. Refused unless
        consent=true, and while Multitrack USB is off on the console (get_status
        says so in voice_check). Show the report and pass on the notes.

        Also returns up to three options (settings to try), each with a preview
        rendered from the recording and the grades measured on it; play_clip plays
        the baseline or an option id. Nothing is written to the console. The clips
        stay in memory until end_voice_check (or 30 minutes idle); they are never
        sent anywhere.
        """
        return voicecheck_handlers.record_voice_check(mgr, state, channel, seconds, consent)

    @mcp.tool(annotations=_RECORD)
    def play_clip(
        session_id: Annotated[str, Field(description="From record_voice_check")],
        clip: Annotated[
            str,
            Field(description="baseline (the recording) or an option id from record_voice_check"),
        ] = "baseline",
    ) -> PlayClipOut:
        """Play a voice check clip (baseline or an option's preview) on the default output.

        It plays on both channels.

        Tell the user what is about to play first. Blocks until it has played.
        If into_console is true, the default output is the console itself, so the
        clip went into its mix: tell the user (see the message).
        """
        return voicecheck_handlers.play_clip(state, session_id, clip)

    @mcp.tool(annotations=_END_VOICE)
    def end_voice_check(
        session_id: Annotated[str, Field(description="From record_voice_check")],
        keep: Annotated[
            bool, Field(description="Save the clips as WAV files first (only if asked)")
        ] = False,
        folder: Annotated[
            str | None, Field(description="With keep=true: an existing folder the user named")
        ] = None,
    ) -> EndVoiceCheckOut:
        """End a voice check: delete its clips from memory (optionally saving them first)."""
        return voicecheck_handlers.end_voice_check(state, session_id, keep, folder)


def _register_resources(mcp: MCPServer, mgr: DeviceManager) -> None:
    @mcp.resource(
        STATE_URI,
        name="state",
        description="The console's full state tree as JSON (secrets redacted).",
        mime_type="application/json",
    )
    def state() -> str:
        return handlers.state_json(mgr)

    @mcp.resource(
        CHANNEL_URI_PREFIX + "{name}",
        name="channel",
        description=(
            'One channel strip as JSON. Read it as "channel-N" (or "N"); change '
            'notifications are published only for the canonical "channel-N" URI.'
        ),
        mime_type="application/json",
    )
    def channel(name: str) -> str:
        return handlers.channel_json(mgr, name)

    @mcp.resource(
        PROTOCOL_URI,
        name="protocol",
        description="The discovered layout map for this device and firmware, and the allowlist.",
        mime_type="application/json",
    )
    def protocol() -> str:
        return handlers.protocol_json(mgr)

    @mcp.resource(
        BEST_PRACTICES_URI_PREFIX + "{model}",
        name="best-practices",
        description=(
            'RØDE\'s user-guide recommendations for a model ("duo" or "pro2"), most '
            "severe first, each with a citation. Static: never opens the device."
        ),
        mime_type="application/json",
    )
    def best_practices(model: str) -> str:
        return handlers.best_practices_json(model)


def _register_prompts(mcp: MCPServer, settings: Settings, *, voice_check: bool = False) -> None:
    if voice_check:
        _register_voice_check_prompt(mcp)

    @mcp.prompt(name="podcast-preflight", title="Podcast preflight check")
    def podcast_preflight(
        guests: Annotated[
            str, Field(description="Who is on which mic, e.g. 'host on Mic 1, guest on Mic 2'")
        ] = "",
    ) -> str:
        """Check the console is ready to record: connected, mics unmuted, routing, recorder."""
        who = f" The session plan: {guests}." if guests else ""
        return (
            "Run a pre-recording check on the RØDECaster console." + who + "\n"
            "1. Call get_status. If connected is false, report the error and stop. Note the "
            "model and firmware and whether it is a tested version.\n"
            "2. Call run_checkup with a profile built from the session plan: show_type "
            "(interview if there are guests, otherwise ask) and, for each channel the user "
            'named, in_use true and who. Channels are "Channel N" by strip position; '
            "source_hint labels are unverified, so confirm with the user which channel is "
            "which person before building the profile. Report the findings, blockers first, "
            "and the report's advice, citing each entry's kb_id. Both come from "
            "rodecaster://best-practices/<duo|pro2>; read it only if you need more detail.\n"
            "3. Call get_routing for the channels in use and flag any bus where a used "
            "source is muted or disabled (bus labels are unverified hints; the checkup does "
            "not cover the recording mix yet).\n"
            "4. Report the recorder's raw record_state (its meaning is not mapped yet).\n"
            + (
                "5. The server is read-only: report what should change and tell the user "
                "to make it on the console.\n"
                if settings.read_only
                else "5. Propose, but do not make, each fix. Apply one only after the user "
                "says yes to that fix, using the tool and args the finding gives, and report "
                "whether it was a dry run (the server is in "
                f"{'dry-run' if settings.dry_run else 'live'} mode).\n"
            )
            + "Finish with a short go / no-go checklist."
        )

    @mcp.prompt(name="console-checkup", title="Console checkup")
    def console_checkup(
        show_type: Annotated[
            str,
            Field(description="solo, interview, call_in, streaming or other; blank = ask"),
        ] = "",
        channels: Annotated[
            str,
            Field(
                description="Who is on which channel and the mic type, e.g. 'host on "
                "Channel 1 (dynamic), guest on Channel 2 (condenser)'; blank = ask"
            ),
        ] = "",
    ) -> str:
        """Audit the console's settings against RØDE's guidance, then fix with your OK."""
        given = []
        if show_type:
            given.append(f"show type: {show_type}")
        if channels:
            given.append(f"channels: {channels}")
        plan = (" The user said: " + "; ".join(given) + ".") if given else ""
        if settings.read_only:
            fixing = (
                "4. The server is read-only, so nothing can be changed from here. For each "
                "finding, give the user the steps to make the change on the console.\n"
            )
        else:
            mode = "dry-run (nothing is sent)" if settings.dry_run else "live"
            fixing = (
                "4. Offer the fixes one at a time. Never apply a fix without the user's "
                "explicit yes to that specific fix, and never batch them. On a yes, call the "
                "finding's fix.tool with exactly its fix.args, then report the outcome: sent "
                "and verified, dry run, or refused (give the refusal code and what it means). "
                "Fix statuses: live = the server will send and verify it; dry_run_only = "
                "nothing is sent; needs_owner_approval = the first real write of this "
                "property on this model and firmware, so the console's owner must approve "
                "it; unavailable = it can't be done from here (status_reason says why), so "
                "give manual steps instead. For manual fixes, give the steps. "
                f"The server is in {mode} mode.\n"
            )
        return (
            "Run a settings checkup on the RØDECaster console." + plan + "\n"
            "1. Build the setup profile. If the user hasn't said, ask: the show type (solo, "
            "interview, call_in, streaming or other); which channels are in use and by whom; "
            "and the mic type per channel (dynamic, condenser, other or unknown). Channels "
            'are "Channel N" by strip position (list_channels shows them; source_hint '
            "labels are unverified). Leave out channels the user didn't describe: unlisted "
            "means unknown, not unused.\n"
            "2. Call run_checkup with that profile. If the console is not available, report "
            "the error and stop. Note the model and firmware it reports.\n"
            "3. Present the findings grouped by severity (blockers, then warnings, then "
            "tips). For each one give the title, the why, the source (cite the kb_id and "
            "guide page when there is one) and the fix with its fix.status. Then list the "
            "report's advice (from rodecaster://best-practices/<duo|pro2>): RØDE "
            "recommendations the checkup can't verify from settings. "
            "Say how many rules ran and which were skipped, so an empty report isn't taken "
            "for a clean bill of health. If you add suggestions of your own, label them as "
            "your opinion, not RØDE's.\n"
            + fixing
            + "5. When you're done, offer to run the checkup again to confirm."
        )

    @mcp.prompt(name="troubleshoot-audio", title="Troubleshoot audio")
    def troubleshoot_audio(
        symptom: Annotated[
            str, Field(description="What is wrong, e.g. 'guest can't hear me in headphones'")
        ],
    ) -> str:
        """Walk through the console state to find why audio is missing or wrong."""
        return (
            f"Troubleshoot this RØDECaster problem: {symptom}\n"
            "Use only read tools first:\n"
            "1. get_status: is the console connected, which model and firmware, is the "
            "firmware tested, is the tree fresh?\n"
            "2. list_channels: is the affected strip muted, cued, bypassed, or unassigned "
            "(input_source -1)?\n"
            "3. get_routing for that channel: is its source muted or disabled in the bus "
            "the listener uses (headphones, USB, Bluetooth)? Labels are unverified hints.\n"
            "4. If needed, inspect raw nodes with list_properties / get_property.\n"
            "5. Read rodecaster://best-practices/<duo|pro2> for the detected model: many "
            "symptoms have a known cause there (mix-minus off, a muted or soloed channel, "
            "phone volume, output delay, the playback screen). Cite the entry you rely on.\n"
            "Explain the most likely cause and the fix. Do not write anything without the "
            "user's go-ahead; writes are dry-run unless the server says otherwise, and "
            "physical faders and gain knobs cannot be changed from here."
        )


def auto_hook(auto: AutoSnapshots) -> Callable[[StateTree, str], None]:
    """``DeviceManager.before_write``: an auto snapshot, or refuse the write (#102)."""

    def hook(tree: StateTree, tool: str) -> None:
        try:
            auto.before_write(tree, tool)
        except AutoSnapshotError as exc:
            raise ToolError(
                f"write refused [auto_snapshot_failed]: {exc}. Nothing was sent."
            ) from exc

    return hook


def _register_voice_check_prompt(mcp: MCPServer) -> None:
    @mcp.prompt(name="check-my-audio", title="Check my audio (voice check)")
    def check_my_audio(
        channel: Annotated[
            str, Field(description='The user\'s channel, e.g. "Channel 1"; blank = ask')
        ] = "",
    ) -> str:
        """Record the user's voice through the console, grade it and explain the result."""
        which = f" The user said they are on {channel}." if channel else ""
        return (
            "Run a voice check: record the user's voice through the RØDECaster and grade "
            "it." + which + "\n"
            "1. Baseline. If you don't know the channel, ask which one they speak into "
            '("Channel N" by strip position; list_channels shows them). Then call '
            "run_checkup with a profile that marks that channel in use, and give a short "
            "readout of any findings for it.\n"
            "2. Consent. Say exactly what will happen, for example: \"I'll record about "
            "10 seconds from Channel 1. Speak normally, at your usual distance, as if "
            'you were on a show. The clip stays on this machine." Wait for a clear yes. '
            "Ask again before every recording.\n"
            "3. Record. Call record_voice_check with consent=true only after that yes. "
            "Show its report table, then explain each warn and fail in plain words with "
            "its likely cause (the blame list: CHANNEL.* and EFFECTS_PARAMETERS.* are "
            "console settings, manual:* are things the user changes, such as the gain "
            "knob, mic distance or the room). Pass on every note. Cite RØDE's guidance "
            "from rodecaster://best-practices/<duo|pro2> where it fits.\n"
            "4. Listen. Offer play_clip (it plays on the computer's default output, which "
            "may be the console itself, e.g. its Chat return), and say so before it "
            "plays. If the result says into_console, pass that warning on.\n"
            "5. Options. record_voice_check returns up to three options. Give one line "
            "each: its summary and the grades measured on its preview (grades_after). "
            "If an option is capped, say its level stops short because louder peaks "
            "would pass -1 dBTP, and pass on its peak-control step. Offer to play each "
            "one and the baseline with "
            'play_clip, and say which is playing ("baseline... now option 1"). Pass on '
            "by_hand_only and no_options_reason.\n"
            "6. Choose, don't change. The user keeps the baseline or picks an option. "
            "For a pick, list its console_changes (where on the screen: screen_label, "
            "from -> to) and its by_hand steps for the user to do, using the console's "
            "labels; nothing is applied by this tool. If a change has "
            "turn_on set, say to switch that on first. map_status fit means the value is "
            "approximate (fitted to one desk reading). Offer another "
            "recording afterwards to compare (with consent again).\n"
            "7. Clean up. Call end_voice_check when done. Use keep=true only if the user "
            "asks to save the clips, with a folder they name."
        )


_ARG_TEXT_MAX = 200


def _panel_args(arguments: dict[str, Any]) -> dict[str, Any]:
    """A tool call's arguments as the panel shows them: small JSON values only."""
    out: dict[str, Any] = {}
    for key, value in arguments.items():
        if key == "reason":
            continue
        if isinstance(value, str):
            out[key] = value[:_ARG_TEXT_MAX]
        elif value is None or isinstance(value, bool | int | float):
            out[key] = value
        elif isinstance(value, list) and all(isinstance(v, int) for v in value):
            out[key] = value[:16]
    return out


def _outcome(result: Any) -> tuple[str, str | None]:
    if isinstance(result, InputRequiredResult):
        return "approval_needed", "waiting for the console owner's approval"
    if getattr(result, "is_error", False):
        return "refused", _first_text(result)
    data = getattr(result, "structured_content", None) or {}
    detail = data.get("message") if isinstance(data.get("message"), str) else None
    if "not_attempted" in data:  # restore_snapshot: it can stop partway
        sent_any = any(step.get("sent") for step in data.get("done") or [])
        if data.get("awaiting_approval"):
            return "approval_needed", detail
        if data.get("failed"):
            return ("partial" if sent_any else "refused"), detail
        if data.get("dry_run"):
            return "dry_run", detail
        return ("sent" if sent_any else "noop"), detail
    if data.get("noop") is True:
        return "noop", detail
    if data.get("sent") is True:
        return "sent", detail
    if data.get("dry_run") is True and "sent" in data:
        return "dry_run", detail
    return "ok", detail


_MCP_ERROR_PREFIX = re.compile(r"^Error executing tool \S+: ")


def _first_text(result: Any) -> str | None:
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            return _MCP_ERROR_PREFIX.sub("", text)[:300]
    return None


_CONSOLE_WRITERS = frozenset(
    {"mute_channel", "unmute_channel", "set_processing", "set_property", "restore_snapshot"}
)
"""Tools whose real (non-dry-run) calls can change the console: the only ones a
change is ever attributed to."""


class _PanelServer(MCPServer):
    """MCPServer that tells the panel's hub about every tool call (#117 phase 2)."""

    hub: EventHub
    dry_run: bool = True

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Any = None
    ) -> CallToolResult | InputRequiredResult:
        reason = arguments.get("reason")
        aid = self.hub.activity_start(
            name,
            _panel_args(arguments),
            reason if isinstance(reason, str) else None,
            causal=name in _CONSOLE_WRITERS and not self.dry_run,
        )
        try:
            result = await super().call_tool(name, arguments, context)
        except ToolError as exc:
            self.hub.activity_end(aid, name, "refused", _MCP_ERROR_PREFIX.sub("", str(exc))[:300])
            raise
        except BaseException as exc:
            self.hub.activity_end(aid, name, "error", type(exc).__name__)
            raise
        outcome, detail = _outcome(result)
        self.hub.activity_end(aid, name, outcome, detail)
        data = getattr(result, "structured_content", None) or {}
        if outcome == "approval_needed":
            self.hub.publish("approval", state="pending", tool=name)
        elif name == "take_snapshot" and outcome == "ok":
            self.hub.publish("snapshot", action="taken", id=data.get("id"), label=data.get("label"))
        elif name == "restore_snapshot" and outcome == "sent":
            self.hub.publish("snapshot", action="restored", id=data.get("plan_id"))
        return result


def _register_panel_tool(mcp: MCPServer, mgr: DeviceManager, host: PanelHost) -> None:
    """The live panel (#117 phase 2). Always registered: it only reads."""

    @mcp.tool(annotations=_PANEL)
    def open_panel() -> PanelOut:
        """Start the live panel and return its URL: a read-only page on this Mac that
        shows the console and every tool call, with your reasons, as it happens.

        Give the user the URL to open in a browser. Pass a short reason on the
        tools that change things, so the panel can show the user why. The page
        binds to 127.0.0.1 only, needs the private token in the URL, and cannot
        change anything.
        """
        host.start()
        try:
            mgr.read(lambda tree: None)  # connect, so the panel has a console to show
            connected = True
        except DeviceUnavailableError:
            connected = False
        note = (
            "Open the URL in a browser on this Mac. It shows the console live, "
            "and every tool call with its reason."
        )
        if not connected:
            note += " The console isn't connected yet; the panel fills in once it is."
        return PanelOut(url=host.url, simulated=mgr.simulated, connected=connected, note=note)


def simulator_prefix(*, simulated: bool, message: str) -> str:
    """Approval prompts for a simulated console say so (safety B, #117)."""
    return f"[SIMULATOR] {message}" if simulated else message


def snapshot_dir(*, simulated: bool) -> Path:
    """Simulator snapshots live in their own folder (safety D, #117)."""
    base = default_dir()
    return base / "simulated" if simulated else base


def build_server(
    settings: Settings | None = None,
    *,
    transport_factory: TransportFactory | None = None,
    manager: DeviceManager | None = None,
    snapshot_store: SnapshotStore | None = None,
    audio_io: AudioIO | None = None,
    hub: EventHub | None = None,
) -> MCPServer:
    """Construct the MCP server with tools registered according to ``settings``.

    ``transport_factory`` / ``manager`` are for tests (a MockTransport). The
    default opens the real console lazily, on the first call that needs it.
    ``audio_io`` (tests) replaces Core Audio and registers the voice check tools
    even without the audio extra's sounddevice.
    """
    settings = Settings.from_env() if settings is None else settings
    simulated = settings.simulator is not None
    if settings.record is not None and not simulated:
        # Safety E (#117): recordings are for publishing; a real console's session isn't.
        raise ValueError("RCD_RECORD is only allowed with RCD_SIMULATOR")
    desk: DeskHandler | None = None
    if settings.simulator is not None and transport_factory is None and manager is None:
        # Safety A (#117): the simulator's own factory; the USB transport is never built.
        # Imported here so a real-hardware start never loads the simulator.
        from rodecaster_mcp.simulator import SimModel, simulator_factory
        from rodecaster_mcp.simulator.desk import Desk

        factory = simulator_factory(SimModel(settings.simulator))
        transport_factory = factory
        # The desk is mapped for the Duo (H7, H12). Read-only means no hands either.
        if factory.model is SimModel.DUO and not settings.read_only:
            desk = Desk(factory.device).act
    mgr = manager or DeviceManager(
        dry_run=settings.dry_run,
        write_tier=settings.write_tier,
        transport_factory=transport_factory,
        simulated=simulated,
    )
    if mgr.dry_run != settings.dry_run:
        raise ValueError("the manager's dry_run must match the settings")
    if mgr.simulated != simulated:
        # Safety A (#117): one source of truth for "is this a virtual console".
        raise ValueError("the manager's simulated flag must match settings.simulator")
    bus = InMemorySubscriptionBus()
    events = hub or EventHub()
    events.server_version = __version__
    if settings.simulator == "duo":
        events.show = "meeting"
    voice = VoiceCheckState(audio_io)

    recorder = Recorder(events, Path(settings.record)) if settings.record else None
    panel_host = PanelHost(events, desk=desk)

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        if recorder is not None:
            recorder.start()
        try:
            async with anyio.create_task_group() as tg:
                tg.start_soon(_poll_loop, mgr, bus, events, desk is not None)
                try:
                    yield None
                finally:
                    tg.cancel_scope.cancel()
        finally:
            # Release the exclusive handle even when the host cancels us (review M3.3).
            voice.close()  # drop any recorded clips (privacy, #95)
            if recorder is not None:
                recorder.stop()
            panel_host.stop()
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(mgr.close)

    mcp = _PanelServer(
        SERVER_NAME,
        version=__version__,
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
        subscriptions=bus,
    )
    mcp.hub = events
    mcp.dry_run = mgr.dry_run
    _register_read_tools(mcp, settings, mgr)
    _register_panel_tool(mcp, mgr, panel_host)
    store = snapshot_store or SnapshotStore(snapshot_dir(simulated=mgr.simulated))
    plans = snap_handlers.PlanRegistry()
    _register_snapshot_tools(mcp, mgr, store, plans, read_only=settings.read_only)
    if not settings.read_only:
        auto = AutoSnapshots(store, simulated=mgr.simulated)
        mgr.before_write = auto_hook(auto)
        _register_mutating_tools(mcp, settings, mgr, plans, auto)
    voice_check = audio_io is not None or voicecheck_handlers.available()
    if voice_check:
        _register_voice_check_tools(mcp, mgr, voice)
    _register_resources(mcp, mgr)
    _register_prompts(mcp, settings, voice_check=voice_check)
    return mcp


_Seen = tuple[StateTree, int] | None
"""The tree object and content generation the panel last saw. The object matters:
a full sync builds a new tree whose generation starts again at 1."""


async def _poll_loop(
    mgr: DeviceManager, bus: InMemorySubscriptionBus, hub: EventHub, hands: bool = False
) -> None:
    seen: _Seen = None
    while True:
        await anyio.sleep(POLL_INTERVAL_S)
        try:
            uris = await anyio.to_thread.run_sync(mgr.poll_changes)
        except Exception:  # keep polling: a crash here would stop subscriptions
            log.exception("polling the device failed")
            uris = []
        for uri in uris:
            await bus.publish(ResourceUpdated(uri=uri))
        # Always, not only while a panel watches: a late joiner then gets the current
        # state instead of a burst of stale "changes" (cheap: only on new content).
        seen = await _feed_panel(mgr, hub, seen, hands)


async def _feed_panel(mgr: DeviceManager, hub: EventHub, seen: _Seen, hands: bool = False) -> _Seen:
    """Give the panel's hub a fresh view when the tree's content changed (#117)."""

    def look(tree: StateTree) -> tuple[_Seen, ConsoleView | None]:
        now = (tree, tree.content_generation)
        if seen is not None and seen[0] is tree and seen[1] == now[1] and hub.view is not None:
            return now, None
        return now, build_view(tree, simulated=mgr.simulated, interactive=hands)

    try:
        got = await anyio.to_thread.run_sync(mgr.peek, look)
    except Exception:  # the panel must never stop the poller
        log.exception("updating the panel failed")
        return seen
    if got is None:
        hub.update_view(None)
        return None
    gen, view = got
    if view is not None:
        hub.update_view(view)
    return gen


def main() -> None:
    """Console-script entry point: run the server over stdio."""
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
