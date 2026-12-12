"""Tool and resource logic, kept apart from MCP registration so it is easy to test.

Read handlers run inside :meth:`~.device.DeviceManager.read` (a consistent
tree under the session lock) and return redacted pydantic models. Write
handlers run inside :meth:`~.device.DeviceManager.write_txn`: they resolve a
path **from the live tree** (never a guessed objID, rule 2) and hand it to the
session's :class:`~.safety.SafeWriter`, the only write path, in one critical
section. Every refusal comes back as a :class:`ToolError` with a reason code.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError, ToolError

from rodecaster_mcp import __version__, voicecheck_handlers
from rodecaster_mcp.checkup import engine as checkup_engine
from rodecaster_mcp.checkup import kb
from rodecaster_mcp.checkup.profile import CheckupProfile
from rodecaster_mcp.device import DeviceManager, DeviceUnavailableError
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.domain import mute
from rodecaster_mcp.domain import pads as pad_domain
from rodecaster_mcp.model.capabilities import (
    TESTED_FIRMWARE,
    DeviceIdentity,
    detect_model,
    identity_label,
)
from rodecaster_mcp.model.layout import KNOWN_BUS_COUNTS, Layout, discover_layout
from rodecaster_mcp.model.redaction import REDACTED, is_secret
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.protocol.valuetree import Node
from rodecaster_mcp.safety.allowlist import ALLOWLIST, AllowEntry, find_entry
from rodecaster_mcp.safety.denylist import deny_node_reason, deny_reason
from rodecaster_mcp.safety.gate import WriteRefusedError, WriteRequest
from rodecaster_mcp.safety.recovery import RecoveryEvidence
from rodecaster_mcp.safety.writer import (
    REAL_WRITE_MODELS,
    ApprovalRequiredError,
    SafeWriter,
    SentUnverifiedError,
    WriteResult,
    WriteVerificationError,
)
from rodecaster_mcp.schemas import (
    AllowInfo,
    ChannelList,
    ChannelOut,
    CheckupReport,
    ChildRun,
    DeviceIdentityOut,
    LayoutSummary,
    NodeOut,
    PadEnvelopeOut,
    PadList,
    PadOut,
    PathProperty,
    PropertyOut,
    RecorderState,
    ReleaseOut,
    RoutingCellOut,
    RoutingOut,
    RoutingRowOut,
    Status,
    StepOut,
    TreeState,
    WriteOutcome,
)

Path = tuple[int, ...]

UNVERIFIED_NOTE = (
    "Channel names are strip positions in the device tree. source_hint / bus_hint labels "
    "come from prior art and are NOT hardware-verified yet (checklists H7, H8)."
)

WRITE_ATTEMPTS = 3
"""Resolve-and-write is pinned to the tree generation it resolved against. A delta
that lands between that pump and the writer's own pump refuses the write with
``stale_generation``; it is then re-resolved and retried, at most this often."""

INT32 = (-(2**31), 2**31 - 1)


# --- helpers ----------------------------------------------------------------------


def _read[T](mgr: DeviceManager, fn: Callable[[StateTree], T]) -> T:
    try:
        return mgr.read(fn)
    except DeviceUnavailableError as exc:
        raise ToolError(str(exc)) from exc


def _value(node_type: str, name: str, value: jv.Var) -> tuple[Any, bool]:
    """(JSON value, redacted?) for one property."""
    if is_secret(node_type, name):
        return REDACTED, True
    return jv.to_python(value), False


def _identity(tree: StateTree) -> DeviceIdentity:
    return detect_model(tree.root)


def _identity_out(ident: DeviceIdentity) -> DeviceIdentityOut:
    return DeviceIdentityOut.from_identity(ident)


def _singleton(tree: StateTree, node_type: str) -> Node | None:
    return next((c for c in tree.root.children if c.type == node_type), None)


def _child_runs(node: Node) -> list[ChildRun]:
    runs: list[ChildRun] = []
    for i, child in enumerate(node.children):
        if runs and runs[-1].type == child.type and runs[-1].start + runs[-1].count == i:
            runs[-1].count += 1
        else:
            runs.append(ChildRun(type=child.type, start=i, count=1))
    return runs


def _allow_info(entry: AllowEntry | None, ident: DeviceIdentity) -> AllowInfo | None:
    if entry is None:
        return None
    return AllowInfo(
        tier=int(entry.tier),
        hardware_verified=entry.verified_for(ident),
        verified_on=entry.verified_labels(),
        polarity_sensitive=entry.polarity_sensitive,
    )


def _deny(tree: StateTree, path: Path, node_type: str, name: str) -> str | None:
    if (reason := deny_reason(node_type, name)) is not None:
        return reason
    for step in tree.describe(path)[:-1]:
        if (reason := deny_node_reason(step.type)) is not None:
            return f"inside {step.type}: {reason}"
    return None


def _node(tree: StateTree, path: list[int]) -> tuple[Path, Node]:
    p = tuple(path)
    node = tree.node_at(p)
    if node is None:
        raise ToolError(f"refused [unknown_path]: no node at {list(p)} in the current tree")
    return p, node


def _resolve(tree: StateTree, channel: str | int) -> chans.Channel:
    try:
        return chans.resolve_channel(tree, channel)
    except chans.UnknownChannelError as exc:
        raise ToolError(f"refused [unknown_channel]: {exc}") from exc


# --- read tools -------------------------------------------------------------------


def _status(tree: StateTree, base: dict[str, Any]) -> Status:
    layout = discover_layout(tree)
    recorder = _singleton(tree, "RECORDER")
    rs = recorder.get("recordState") if recorder is not None else None
    show = _singleton(tree, "CURRENTSHOW")
    show_name: str | None = None
    if show is not None and isinstance(v := show.get("currentShowName"), jv.VString):
        show_name = REDACTED if is_secret("CURRENTSHOW", "currentShowName") else v.value
    return Status(
        connected=True,
        device=_identity_out(_identity(tree)),
        tree=TreeState(
            generation=tree.generation, stale=tree.stale, stale_reason=tree.stale_reason
        ),
        layout=LayoutSummary(
            channels=layout.channels,
            first_channel=layout.first_channel,
            sources=layout.sources,
            first_mix=layout.first_mix,
            buses_per_source=layout.mixes_per_source,
            reported_buses=layout.reported_buses,
            headphones=layout.headphones,
            pads=layout.pads,
        ),
        recorder=RecorderState(record_state=rs.value if isinstance(rs, jv.VInt) else None),
        current_show_name=show_name,
        **base,
    )


def get_status(mgr: DeviceManager, *, read_only: bool) -> Status:
    base: dict[str, Any] = {
        "server_version": __version__,
        "dry_run": mgr.dry_run,
        "read_only": read_only,
        "write_tier": int(mgr.write_tier),
        "simulated": mgr.simulated,
        "voice_check": (
            "available"
            if voicecheck_handlers.available()
            else f"not installed: {voicecheck_handlers.INSTALL_HINT}"
        ),
    }

    def read(tree: StateTree) -> Status:
        status = _status(tree, base)
        if status.voice_check == "available" and voicecheck_handlers.multitrack_usb_off(tree):
            status = status.model_copy(
                update={"voice_check": f"unavailable: {voicecheck_handlers.MULTITRACK_OFF}"}
            )
        return status

    try:
        status = mgr.read(read)
    except DeviceUnavailableError as exc:
        status = Status(connected=False, error=str(exc), **base)
    return status.model_copy(
        update={"reconnects": mgr.reconnects, "last_reconnect_reason": mgr.last_reconnect_reason}
    )


def channel_out(tree: StateTree, c: chans.Channel) -> ChannelOut:
    code = chans.input_source(tree, c.path)
    return ChannelOut(
        name=c.name,
        id=c.id,
        number=c.number,
        path=list(c.path),
        master=c.master,
        muted=chans.is_muted(tree, c.path),
        cue=chans.cue_enabled(tree, c.path),
        input_source=code,
        source_hint=chans.source_hint(code),
        mapping_verified=chans.SOURCE_MAPPING_VERIFIED,
        processing=chans.processing_state(tree, c.path),
    )


def list_channels(mgr: DeviceManager) -> ChannelList:
    return _read(
        mgr,
        lambda tree: ChannelList(
            stale=tree.stale,
            channels=[channel_out(tree, c) for c in chans.channels(tree)],
            note=UNVERIFIED_NOTE,
        ),
    )


PADS_NOTE = (
    "One entry per configured pad: empty slots have no record. bank/slot come from padIdx "
    "and type_hint / mixer_mode_hint from prior art; none is hardware-verified yet (H13). "
    "Read-only: pad content is denylisted, and loading sounds is not built (#85)."
)


def _pad_out(r: pad_domain.PadRecord) -> PadOut:
    env = r.envelope
    return PadOut(
        position=r.position,
        path=list(r.path),
        pad_idx=r.pad_idx,
        bank=r.bank,
        slot=r.slot,
        pad_type=r.pad_type,
        type_hint=r.type_hint,
        name=r.name,
        colour_index=r.colour_index,
        file_path=r.file_path,
        active=r.active,
        loop=r.loop,
        replay=r.replay,
        gain_db=r.gain_db,
        mixer_mode=r.mixer_mode,
        mixer_mode_hint=r.mixer_mode_hint,
        envelope=PadEnvelopeOut(
            start=env.start, fade_in=env.fade_in, fade_out=env.fade_out, stop=env.stop
        ),
    )


def _pads(tree: StateTree) -> PadList:
    t = pad_domain.pad_table(tree)
    return PadList(
        stale=tree.stale,
        model=t.model.value,
        pads_per_bank=t.pads_per_bank,
        banks=t.banks,
        slots=t.slots,
        pad_buttons=t.pad_buttons,
        selected_bank=t.selected_bank,
        soundpads_path=None if t.soundpads_path is None else list(t.soundpads_path),
        pads=[_pad_out(r) for r in t.records],
        duplicate_pad_idx=list(t.duplicate_pad_idx),
        out_of_range_pad_idx=list(t.out_of_range_pad_idx),
        mapping_verified=pad_domain.MAPPING_VERIFIED,
        note=PADS_NOTE,
    )


def list_pads(mgr: DeviceManager) -> PadList:
    return _read(mgr, _pads)


def _routing(tree: StateTree, channel: str | None, source: int | None) -> RoutingOut:
    layout = discover_layout(tree)
    by_source: dict[int, list[str]] = {}
    for c in chans.channels(tree):
        code = chans.input_source(tree, c.path)
        if code is not None:
            by_source.setdefault(code, []).append(c.name)
    wanted: int | None = source
    if channel is not None:
        code = chans.input_source(tree, _resolve(tree, channel).path)
        if code is None or code < 0:
            raise ToolError(f"refused [no_source]: {channel!r} has no input source assigned")
        wanted = code
    if wanted is not None and not 0 <= wanted < layout.sources:
        raise ToolError(
            (
                f"refused [unknown_source]: source {wanted} is outside the addressable MIX "
                f"rows (0..{layout.sources - 1}; later MIX runs are unmapped, checklist H8)"
            )
            if layout.mix_addressable
            else f"refused [unknown_source]: {_unrecognised_mix(layout)}"
        )
    rows: dict[int, RoutingRowOut] = {}
    for cell in chans.mix_cells(tree, layout):
        if wanted is not None and cell.source != wanted:
            continue
        row = rows.get(cell.source)
        if row is None:
            row = rows[cell.source] = RoutingRowOut(
                source=cell.source,
                source_hint=chans.source_hint(cell.source),
                channels=by_source.get(cell.source, []),
                cells=[],
            )
        mix_disabled = tree.get(cell.path, "mixDisabled")
        mix_link = tree.get(cell.path, "mixLink")
        row.cells.append(
            RoutingCellOut(
                bus=cell.bus,
                bus_hint=chans.bus_hint(cell.bus),
                path=list(cell.path),
                muted=chans.is_muted(tree, cell.path, "mixMute"),
                disabled=mix_disabled.value if isinstance(mix_disabled, jv.VBool) else None,
                linked=mix_link.value if isinstance(mix_link, jv.VBool) else None,
            )
        )
    return RoutingOut(
        stale=tree.stale,
        first_mix=layout.first_mix,
        sources=layout.sources,
        buses_per_source=layout.mixes_per_source,
        mapping_verified=chans.SOURCE_MAPPING_VERIFIED and chans.BUS_MAPPING_VERIFIED,
        rows=list(rows.values()),
        note=(
            (
                f"Rows are MIX sources (channelInputSource codes), columns are the "
                f"{layout.mixes_per_source} buses of the first MIX run. "
            )
            if layout.mix_addressable
            else _unrecognised_mix(layout) + " "
        )
        + UNVERIFIED_NOTE,
    )


def _unrecognised_mix(layout: Layout) -> str:
    known = ", ".join(str(n) for n in sorted(KNOWN_BUS_COUNTS))
    return (
        f"The MIX matrix layout was not recognised (the device reports "
        f"{layout.reported_buses} buses per source; trusted counts: {known}), so no mix "
        "cells are addressable."
    )


def get_routing(mgr: DeviceManager, channel: str | None, source: int | None) -> RoutingOut:
    return _read(mgr, lambda tree: _routing(tree, channel, source))


def _property_out(
    tree: StateTree, path: Path, node: Node, name: str, ident: DeviceIdentity | None = None
) -> PropertyOut:
    var = node.properties[name]
    entry = find_entry(node.type, name)
    value, redacted = _value(node.type, name, var)
    return PropertyOut(
        name=name,
        type=jv.type_name(var),
        value=value,
        redacted=redacted,
        allowlist=_allow_info(entry, ident or _identity(tree)) if entry is not None else None,
        denylisted=_deny(tree, path, node.type, name),
    )


def _node_out(tree: StateTree, path: list[int]) -> NodeOut:
    p, node = _node(tree, path)
    ident = _identity(tree)
    return NodeOut(
        path=list(p),
        node_type=node.type,
        steps=[StepOut(type=s.type, run=s.run, index=s.index) for s in tree.describe(p)],
        stale=tree.stale,
        properties=[_property_out(tree, p, node, n, ident) for n in node.properties],
        children=_child_runs(node),
    )


def list_properties(mgr: DeviceManager, path: list[int]) -> NodeOut:
    return _read(mgr, lambda tree: _node_out(tree, path))


def _get_property(tree: StateTree, path: list[int], name: str) -> PropertyOut:
    p, node = _node(tree, path)
    if name not in node.properties:
        raise ToolError(f"refused [not_on_node]: {node.type}{list(p)} has no {name!r}")
    return _property_out(tree, p, node, name)


def get_property(mgr: DeviceManager, path: list[int], name: str) -> PropertyOut:
    return _read(mgr, lambda tree: _get_property(tree, path, name))


def resync(mgr: DeviceManager) -> TreeState:
    try:
        tree = mgr.resync()
    except DeviceUnavailableError as exc:
        raise ToolError(str(exc)) from exc
    return TreeState(generation=tree.generation, stale=tree.stale, stale_reason=tree.stale_reason)


def run_checkup(
    mgr: DeviceManager, profile: CheckupProfile | None, *, read_only: bool
) -> CheckupReport:
    """Audit the console's settings (read-only). Resyncs once first if the tree is stale."""
    policy = checkup_engine.FixPolicy(
        dry_run=mgr.dry_run, read_only=read_only, write_tier=int(mgr.write_tier)
    )
    try:
        resynced = False
        if mgr.read(lambda tree: tree.stale):
            mgr.resync()  # session-open only; changes no console state
            resynced = True
        return mgr.read(
            lambda tree: checkup_engine.run_checkup(tree, profile, policy, resynced=resynced)
        )
    except DeviceUnavailableError as exc:
        raise ToolError(str(exc)) from exc
    except checkup_engine.ProfileError as exc:
        raise ToolError(f"refused [bad_profile]: {exc}") from exc


def release_device(mgr: DeviceManager) -> ReleaseOut:
    was_open = mgr.release()
    return ReleaseOut(
        released=was_open,
        message=(
            "Released the console: the RØDECaster App / RØDE Central can use it now. "
            "The next tool or resource call reconnects."
            if was_open
            else "The console was not open; nothing to release."
        ),
    )


# --- writes -----------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class _Target:
    """What a write handler resolved from the tree, inside the write transaction."""

    path: Path
    name: str
    value: jv.Var
    semantic: str
    before: Any
    after: Any
    channel: str | None = None


class ApprovalNeededError(ToolError):
    """A real write was refused only for lack of owner approval (rule 8).

    A ToolError, so a server that does not ask for approval reports it as
    before; the server's elicitation path catches it and reads ``cause``.
    """

    def __init__(self, message: str, cause: ApprovalRequiredError) -> None:
        super().__init__(message)
        self.cause = cause


class SentNotVerifiedError(ToolError):
    """The frame was SENT but the change could not be verified (#47).

    A ToolError with the same message as before; restore uses the type to report
    the step as sent and unverified instead of "nothing was sent".
    """


def _write(
    mgr: DeviceManager,
    tool: str,
    resolve: Callable[[StateTree], _Target],
    *,
    recovery: RecoveryEvidence | None = None,
) -> WriteOutcome:
    """Resolve the target and write it in one critical section (review M2).

    ``recovery`` (restore_snapshot only) routes the gate through
    ``check_recovery``: the recovery exception to rule 2."""
    try:
        for attempt in range(WRITE_ATTEMPTS):
            with mgr.write_txn() as (tree, writer):
                target = resolve(tree)
                if (
                    not writer.dry_run
                    and mgr.before_write is not None
                    and tree.get(target.path, target.name) != target.value
                ):
                    # Same non-mutating check the writer runs, so a refused write never
                    # takes a snapshot; a refusal propagates through the handlers below.
                    try:
                        writer.gate.check(
                            tree,
                            WriteRequest(target.path, target.name, target.value, tree.generation),
                            recovery=recovery,
                        )
                    except WriteRefusedError as exc:
                        if exc.code == "stale_generation" and attempt + 1 < WRITE_ATTEMPTS:
                            continue
                        raise
                    mgr.before_write(tree, tool)  # auto snapshot; raises to refuse (#102)
                try:
                    result = writer.write(
                        target.path,
                        target.name,
                        target.value,
                        generation=tree.generation,
                        recovery=recovery,
                    )
                except WriteRefusedError as exc:
                    if exc.code == "stale_generation" and attempt + 1 < WRITE_ATTEMPTS:
                        continue  # a delta landed; re-resolve on the new tree
                    raise
                outcome = _outcome(tool, tree, writer, target, result)
                return outcome.model_copy(update={"simulated": mgr.simulated})
        raise AssertionError("unreachable")  # pragma: no cover
    except DeviceUnavailableError as exc:
        raise ToolError(str(exc)) from exc
    except WriteRefusedError as exc:
        raise ToolError(str(exc)) from exc
    except ApprovalRequiredError as exc:
        raise ApprovalNeededError(
            f"write refused [not_hardware_verified]: {exc}. Dry-run (RCD_DRY_RUN=1) shows "
            "what would be sent without asking.",
            exc,
        ) from exc
    except WriteVerificationError as exc:
        # The frame was sent (#47). The message redacts secret values (review P5-H1).
        raise SentNotVerifiedError(
            f"write SENT but not verified [verification_failed]: {exc}. {_SENT_NOTE}"
        ) from exc
    except SentUnverifiedError as exc:
        raise SentNotVerifiedError(
            f"write SENT but not verified [verify_unavailable]: {exc}. {_SENT_NOTE}"
        ) from exc


_SENT_NOTE = (
    "The console has probably changed: do not tell the user nothing happened. Check the "
    "current state (list_channels or get_property) before retrying."
)


def _outcome(
    tool: str, tree: StateTree, writer: SafeWriter, target: _Target, result: WriteResult
) -> WriteOutcome:
    approved = result.approved
    ident = _identity(tree)
    # A recovery write asks the owner every time, verified entry or not.
    verified_here = approved.entry.verified_for(ident) and approved.recovery is None
    expected = approved.entry.verification.expected(tree, target.path, target.value)
    if result.noop:
        message = f"Already {_describe(target.semantic, target.after)}: nothing was sent."
    elif result.dry_run:
        prefix = (
            f"DRY-RUN: nothing was sent. With RCD_DRY_RUN=0 this would send "
            f"{len(result.reports)} report(s)"
        )
        if ident.model not in REAL_WRITE_MODELS:
            message = (
                f"{prefix}; but real writes are refused on {identity_label(ident)}: this "
                "server only writes to models that have passed their owner's hardware "
                "checks, and this model has not yet. Approval at the desk does not change that."
            )
        elif verified_here:
            message = f"{prefix}."
        elif approved.recovery is not None:
            message = (
                f"{prefix}; this is a recovery write, so a real one asks for the console "
                "owner's confirmation code every time."
            )
        else:
            message = (
                f"{prefix}; but this property is not hardware-verified on "
                f"{identity_label(ident)} yet, so a real write is refused until the console's "
                "owner approves its first write at the desk (CLAUDE.md rule 8)."
            )
    else:
        message = "Sent, then verified by resync + diff."
    return WriteOutcome(
        tool=tool,
        channel=target.channel,
        path=list(target.path),
        node_type=approved.node_type,
        property=target.name,
        semantic=target.semantic,
        before=target.before,
        after=target.after,
        dry_run=result.dry_run,
        sent=result.sent,
        noop=result.noop,
        hardware_verified=verified_here,
        tier=int(approved.entry.tier),
        frame_hex=None
        if result.noop
        else ch.encode_change(ch.PropertyChanged(target.path, target.name, target.value)).hex(),
        report_count=len(result.reports),
        expected_side_effects=[PathProperty(path=list(p), property=n) for p, n, _v in expected],
        verified=None if result.verification is None else result.verification.ok,
        message=message,
    )


def _describe(semantic: str, value: Any) -> str:
    if semantic == "muted":
        return "muted" if value else "unmuted"
    if semantic == "enabled":
        return "on" if value else "off"
    return f"{value!r}"


def set_mute(mgr: DeviceManager, channel: str | int, muted: bool) -> WriteOutcome:
    def resolve(tree: StateTree) -> _Target:
        c = _resolve(tree, channel)
        return _Target(
            path=c.path,
            name=mute.MUTE_PROPERTY,
            value=mute.mute_to_wire(muted),
            semantic="muted",
            before=chans.is_muted(tree, c.path),
            after=muted,
            channel=c.name,
        )

    return _write(mgr, "mute_channel" if muted else "unmute_channel", resolve)


def set_processing(
    mgr: DeviceManager, channel: str | int, processor: str, enabled: bool
) -> WriteOutcome:
    prop = chans.PROCESSORS.get(processor)
    if prop is None:
        raise ToolError(
            f"refused [unknown_processor]: {processor!r}; one of {sorted(chans.PROCESSORS)}"
        )

    def resolve(tree: StateTree) -> _Target:
        c = _resolve(tree, channel)
        current = tree.get(c.path, prop)
        return _Target(
            path=c.path,
            name=prop,
            value=jv.VBool(enabled),
            semantic="enabled",
            before=current.value if isinstance(current, jv.VBool) else None,
            after=enabled,
            channel=c.name,
        )

    return _write(mgr, "set_processing", resolve)


def _coerce(current: jv.Var, value: bool | int | float) -> jv.Var:
    match current:
        case jv.VBool():
            if isinstance(value, bool):
                return jv.VBool(value)
        case jv.VInt():
            if isinstance(value, int) and not isinstance(value, bool):
                if not INT32[0] <= value <= INT32[1]:
                    raise ToolError(f"write refused [invalid_value]: {value} is outside int32")
                return jv.VInt(value)
        case jv.VDouble():
            if isinstance(value, int | float) and not isinstance(value, bool):
                try:
                    return jv.VDouble.of(float(value))
                except OverflowError:
                    raise ToolError(
                        f"write refused [invalid_value]: {value} does not fit a double"
                    ) from None
    raise ToolError(
        f"write refused [type_mismatch]: the property is {jv.type_name(current)}, "
        f"got {type(value).__name__} {value!r}"
    )


_STRIP_MUTE = ("CHANNEL", mute.MUTE_PROPERTY)
"""The one raw mute that has a task tool (mute_channel / unmute_channel)."""


def _mute_refusal(node_type: str, name: str, tier: int) -> str:
    """The refusal for a raw mute write. Only the strip mute has a task tool; for
    a bus-send or monitor mute, pointing at mute_channel would silence the whole
    strip on every bus, the recording mix included (#65)."""
    head = f"{node_type}.{name} is a mute (tier {tier}); raw mute writes are refused because "
    head += "the domain layer owns mute polarity."
    if (node_type, name) == _STRIP_MUTE:
        return f"write refused [use_task_tool]: {head} Use mute_channel / unmute_channel instead."
    return (
        f"write refused [no_task_tool]: {head} There is no task tool for this mute yet. "
        "Do not substitute mute_channel: it mutes the whole channel strip on every bus, "
        "the recording mix included. Tell the user this change isn't supported yet."
    )


def set_property(
    mgr: DeviceManager, path: list[int], name: str, value: bool | int | float
) -> WriteOutcome:
    p = tuple(path)

    def resolve(tree: StateTree) -> _Target:
        node = tree.node_at(p)
        current = node.properties.get(name) if node is not None else None
        if node is not None:
            entry = find_entry(node.type, name)
            if entry is not None and entry.polarity_sensitive:
                raise ToolError(_mute_refusal(node.type, name, int(entry.tier)))
        if node is None or current is None:
            # Let the gate produce the authoritative refusal (unknown_path, not_on_node...).
            var: jv.Var = jv.VBool(value) if isinstance(value, bool) else jv.VUndefined()
            before = None
        else:
            var = _coerce(current, value)
            before = _value(node.type, name, current)[0]
        return _Target(
            path=p, name=name, value=var, semantic="raw", before=before, after=jv.to_python(var)
        )

    return _write(mgr, "set_property", resolve)


def restore_property(
    mgr: DeviceManager,
    path: tuple[int, ...],
    name: str,
    target: Any,
    recovery: RecoveryEvidence | None = None,
) -> WriteOutcome:
    """Write one snapshot value back (restore_snapshot, #102), through the normal path.

    Mutes are shown as muted / unmuted via ``domain.mute``; the value written is
    the exact one the console reported when the snapshot was taken.
    """
    if not isinstance(target, bool | int | float):
        raise ToolError(f"refused [type_mismatch]: {target!r} is not a bool or number")

    def resolve(tree: StateTree) -> _Target:
        node = tree.node_at(path)
        current = node.properties.get(name) if node is not None else None
        if node is None or current is None:
            raise ToolError(f"refused [unknown_path]: {list(path)}.{name} is not in the tree")
        var = _coerce(current, target)
        if (node.type, name) in mute.MUTE_PROPERTIES:
            return _Target(
                path=path,
                name=name,
                value=var,
                semantic="muted",
                before=mute.wire_is_muted(current),
                after=mute.wire_is_muted(var),
            )
        return _Target(
            path=path,
            name=name,
            value=var,
            semantic="raw",
            before=_value(node.type, name, current)[0],
            after=jv.to_python(var),
        )

    return _write(mgr, "restore_snapshot", resolve, recovery=recovery)


# --- resources ----------------------------------------------------------------------


def _resource(mgr: DeviceManager, fn: Callable[[StateTree], str]) -> str:
    try:
        return mgr.read(fn)
    except DeviceUnavailableError as exc:
        raise ResourceError(str(exc)) from exc


def _state(tree: StateTree) -> str:
    ident = _identity_out(_identity(tree))
    doc = {"device": ident.model_dump(), "tree": tree.to_json(redact=True)}
    return json.dumps(doc, ensure_ascii=False)


def state_json(mgr: DeviceManager) -> str:
    return _resource(mgr, _state)


def _channel(tree: StateTree, name: str) -> str:
    from urllib.parse import unquote

    try:
        c = chans.resolve_channel(tree, unquote(name))
    except chans.UnknownChannelError as exc:
        raise ResourceNotFoundError(str(exc)) from exc
    doc = channel_out(tree, c).model_dump()
    doc["stale"] = tree.stale
    return json.dumps(doc, ensure_ascii=False)


def channel_json(mgr: DeviceManager, name: str) -> str:
    return _resource(mgr, lambda tree: _channel(tree, name))


def _protocol(tree: StateTree) -> str:
    layout = discover_layout(tree)
    ident = _identity(tree)
    doc = {
        "device": _identity_out(ident).model_dump(),
        "tested_firmware": {m.value: sorted(fw) for m, fw in TESTED_FIRMWARE.items()},
        "stale": tree.stale,
        "layout": dataclasses.asdict(layout),
        "root_runs": [r.model_dump() for r in _child_runs(tree.root)],
        "addressing": {
            "channel_strip": "root[first_channel + i], first CHANNEL run only",
            "mix_cell": (
                f"root[first_mix + {layout.mixes_per_source}*source + bus], first MIX run only (H8)"
            )
            if layout.mix_addressable
            else "not addressable: " + _unrecognised_mix(layout),
            "mute_polarity": "domain-handled; hardware-verified on "
            + mute.polarity_verified_summary()
            + "; unverified elsewhere"
            + ("" if mute.mute_polarity_verified(ident) else ", including this device"),
            "source_mapping_verified": chans.SOURCE_MAPPING_VERIFIED,
            "bus_mapping_verified": chans.BUS_MAPPING_VERIFIED,
        },
        "source_hints": {str(k): v for k, v in chans.SOURCE_HINTS.items()},
        "bus_hints": list(chans.BUS_HINTS),
        "allowlist": [
            {
                "node_type": e.node_type,
                "property": e.property,
                "tier": int(e.tier),
                "hardware_verified": e.verified_for(ident),
                "verified_on": e.verified_labels(),
            }
            for e in ALLOWLIST
        ],
    }
    return json.dumps(doc, ensure_ascii=False)


def protocol_json(mgr: DeviceManager) -> str:
    return _resource(mgr, _protocol)


def best_practices_json(model: str) -> str:
    """RØDE's guide advice that applies to ``model`` ("duo" or "pro2"), most severe first.

    Static data: never opens the device, so it works with the console unplugged
    or held by the RØDECaster App.
    """
    try:
        key = kb.model_key(model)
    except ValueError as exc:
        raise ResourceNotFoundError(str(exc)) from exc
    return json.dumps(
        {
            "model": key,
            "kb_version": kb.KB.version,
            "note": (
                "Paraphrased from RØDE's user guides; check the linked guide before "
                "quoting it. Advice only: it never unlocks a write."
            ),
            "entries": [e.to_json(key) for e in kb.KB.for_model(key)],
        },
        indent=2,
        ensure_ascii=False,
    )
