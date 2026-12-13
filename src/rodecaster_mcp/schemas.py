"""Pydantic output schemas for the MCP tools.

Every model here is JSON-safe and redacted: values that
:func:`~.model.redaction.is_secret` flags are replaced with ``"<redacted>"``
before they reach a model. Task-level schemas speak in ``muted`` / ``enabled``
terms and never carry the raw mute bool (CLAUDE.md rule 4).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from rodecaster_mcp.model.capabilities import DeviceIdentity, firmware_tested

JsonValue = Any
"""A JSON-compatible value as produced by ``juce_var.to_python`` (already redacted)."""


class ServerInfo(BaseModel):
    """Result of the ``server_info`` tool."""

    name: str
    version: str
    dry_run: bool
    read_only: bool
    approval: str = "off"
    """``RCD_APPROVAL``: ``off`` or ``elicit`` (owner approves first writes in the client)."""
    simulated: bool = False
    """``RCD_SIMULATOR`` is set: a virtual console, never hardware (#117)."""


class DeviceIdentityOut(BaseModel):
    model: str
    board_type: int | None
    system_name: str | None
    firmware: str | None
    firmware_tested: bool = Field(description="True for firmware this server was tested on")

    @classmethod
    def from_identity(cls, ident: DeviceIdentity) -> DeviceIdentityOut:
        return cls(
            model=ident.model.value,
            board_type=ident.board_type,
            system_name=ident.system_name,
            firmware=ident.firmware,
            firmware_tested=firmware_tested(ident),
        )


class TreeState(BaseModel):
    generation: int
    stale: bool
    stale_reason: str | None = Field(description="Why writes are refused until a resync, if stale")


class LayoutSummary(BaseModel):
    channels: int
    first_channel: int | None
    sources: int
    first_mix: int | None
    buses_per_source: int
    reported_buses: int = Field(
        description="Buses per source as the device reports them (MIXMINUSES), trusted or "
        "not; buses_per_source is 0 when this count is not trusted"
    )
    headphones: int
    pads: int


class RecorderState(BaseModel):
    record_state: int | None = Field(description="Raw RECORDER.recordState code")
    mapping_verified: bool = Field(
        default=False, description="Whether recordState codes are mapped (checklist H14)"
    )


class PanelOut(BaseModel):
    """Result of ``open_panel`` (#117)."""

    url: str = Field(description="Open this in a browser on this Mac; it holds a private token")
    simulated: bool
    connected: bool = Field(description="Whether the console is connected right now")
    note: str


class Status(BaseModel):
    server_version: str
    dry_run: bool
    read_only: bool
    write_tier: int
    connected: bool
    simulated: bool = Field(
        default=False,
        description="A virtual console (RCD_SIMULATOR), not hardware; say so to the user",
    )
    error: str | None = Field(None, description="Why the device is not available, if it is not")
    reconnects: int = Field(
        0,
        description="Automatic reconnects after the connection died (#34, #53)",
    )
    last_reconnect_reason: str | None = Field(
        None, description="What caused the most recent automatic reconnect"
    )
    device: DeviceIdentityOut | None = None
    tree: TreeState | None = None
    layout: LayoutSummary | None = None
    recorder: RecorderState | None = None
    current_show_name: str | None = None
    voice_check: str | None = Field(
        None,
        description=(
            "'available'; 'not installed: ...' with how to install the audio extra; "
            "or 'unavailable: ...' with what to change on the console (e.g. "
            "Multitrack USB is off)"
        ),
    )


class ChannelOut(BaseModel):
    name: str = Field(description='Friendly name, e.g. "Channel 1" (position in the strip run)')
    id: str = Field(description='URI-safe id, e.g. "channel-1" (rodecaster://channels/{id})')
    number: int = Field(description="1-based strip position")
    path: list[int]
    master: bool = Field(description="Treated as the master strip; strip mutes are refused on it")
    muted: bool | None
    cue: bool | None = Field(description="Listen / cue (channelCueEnable)")
    input_source: int | None = Field(description="Raw channelInputSource code (-1 = unassigned)")
    source_hint: str | None = Field(description="Prior-art label for the source code. UNVERIFIED")
    mapping_verified: bool = Field(
        description="Whether source_hint is hardware-verified (checklist H7)"
    )
    processing: dict[str, bool | None] = Field(description="Processing toggles: enabled or not")


class ChannelList(BaseModel):
    stale: bool
    channels: list[ChannelOut]
    note: str


class PadEnvelopeOut(BaseModel):
    start: float | None = Field(description="padEnvStart: where playback begins, 0..1 of the file")
    fade_in: float | None = Field(description="padEnvFadeIn: where the fade-up ends, 0..1")
    fade_out: float | None = Field(description="padEnvFadeOut: where the fade-down begins, 0..1")
    stop: float | None = Field(description="padEnvStop: where playback ends, 0..1")


class PadOut(BaseModel):
    position: int = Field(description="Record position under SOUNDPADS (stream order)")
    path: list[int]
    pad_idx: int | None = Field(description="Raw padIdx: which slot this record fills")
    bank: int | None = Field(description="1-based bank derived from pad_idx. A HINT (H13)")
    slot: int | None = Field(
        description="1-based pad within the bank in padIdx order, which may not be the "
        "physical position (prior art: Duo display order [0,3,1,4,2,5]). A HINT (H13)"
    )
    pad_type: int | None = Field(description="Raw padType code")
    type_hint: str | None = Field(description="Prior-art label for padType. UNVERIFIED")
    name: str | None
    colour_index: int | None
    file_path: str | None = Field(description="padFilePath on the console's pad storage")
    active: bool | None = Field(description="padActive: playing / engaged right now")
    loop: bool | None
    replay: bool | None
    gain_db: float | None = Field(description="padGain (dB, per prior art)")
    mixer_mode: int | None = Field(description="Raw padMixerMode, Mixer pads only")
    mixer_mode_hint: str | None = Field(description="Prior-art label for mixer_mode. UNVERIFIED")
    envelope: PadEnvelopeOut


class PadList(BaseModel):
    stale: bool
    model: str
    pads_per_bank: int | None = Field(description="Duo: 6, Pro II: 8; None for an unknown model")
    banks: int
    slots: int | None
    pad_buttons: int = Field(description="PADBUTTON nodes under PHYSICALINTERFACE")
    selected_bank: int | None = Field(description="Raw GUI.selectedBank")
    soundpads_path: list[int] | None
    pads: list[PadOut] = Field(description="One entry per configured pad; empty slots have none")
    duplicate_pad_idx: list[int] = Field(
        description="padIdx values held by more than one record (polluted table, or a "
        "sanitized fixture)"
    )
    out_of_range_pad_idx: list[int]
    mapping_verified: bool = Field(
        description="Whether bank/slot and the type labels are hardware-verified (H13)"
    )
    note: str


class RoutingCellOut(BaseModel):
    bus: int
    bus_hint: str | None = Field(description="Prior-art output label. UNVERIFIED (H8)")
    path: list[int]
    muted: bool | None
    disabled: bool | None
    linked: bool | None


class RoutingRowOut(BaseModel):
    source: int
    source_hint: str | None
    channels: list[str] = Field(description="Strips whose input_source is this source")
    cells: list[RoutingCellOut]


class RoutingOut(BaseModel):
    stale: bool
    first_mix: int | None
    sources: int
    buses_per_source: int
    mapping_verified: bool = Field(description="Whether source/bus labels are hardware-verified")
    rows: list[RoutingRowOut]
    note: str


class AllowInfo(BaseModel):
    tier: int
    hardware_verified: bool = Field(
        description="First real write approved and verified on THIS model and firmware"
    )
    verified_on: list[str] = Field(
        description='Every model and firmware it is verified on, e.g. "RØDECaster Duo 1.7.7"'
    )
    polarity_sensitive: bool


class PropertyOut(BaseModel):
    name: str
    type: str
    value: JsonValue
    redacted: bool
    allowlist: AllowInfo | None = Field(description="Allowlist entry for (node type, property)")
    denylisted: str | None = Field(description="Why this property can never be written, if so")


class StepOut(BaseModel):
    type: str
    run: int
    index: int


class ChildRun(BaseModel):
    type: str
    start: int
    count: int


class NodeOut(BaseModel):
    path: list[int]
    node_type: str
    steps: list[StepOut]
    stale: bool
    properties: list[PropertyOut]
    children: list[ChildRun]


class PathProperty(BaseModel):
    path: list[int]
    property: str


class WriteOutcome(BaseModel):
    """What a mutating tool did (or, in dry-run, would do)."""

    tool: str
    channel: str | None = None
    path: list[int]
    node_type: str
    property: str
    semantic: str = Field(
        description='What before/after mean: "muted", "enabled", or "raw" (the wire value)'
    )
    before: JsonValue
    after: JsonValue
    dry_run: bool
    sent: bool
    noop: bool = Field(description="Already in that state: nothing encoded or sent")
    hardware_verified: bool = Field(
        description="The entry's first real write is done on this model and firmware"
    )
    tier: int
    simulated: bool = Field(default=False, description="Written to a virtual console, not hardware")
    frame_hex: str | None = Field(
        None, description="The encoded propertyChanged body (dry-run: what would be sent)"
    )
    report_count: int = 0
    expected_side_effects: list[PathProperty] = Field(
        default_factory=list, description="Declared side effects write verification allows"
    )
    verified: bool | None = Field(None, description="Resync + diff verification (real writes)")
    message: str


class ReleaseOut(BaseModel):
    """Result of ``release_device``."""

    released: bool = Field(description="True if an open connection was closed")
    message: str


# --- checkup (#25) ------------------------------------------------------------------


class EvidenceOut(BaseModel):
    path: list[int]
    node_type: str | None
    property: str
    value: JsonValue = Field(
        description='The setting\'s value (redacted). Mute bools read "muted"/"unmuted", '
        "never the raw wire bool"
    )


class CitationOut(BaseModel):
    kind: str = Field(description='"rode_guide" (a best-practice entry) or "console_behaviour"')
    citation: str = Field(description="Where the claim comes from, e.g. a guide page > heading")
    kb_id: str | None = Field(default=None, description="Best-practice entry id, e.g. L1")
    url: str | None = None


class FixOut(BaseModel):
    kind: str = Field(description='"tool" (call the named tool) or "manual" (steps for the user)')
    tool: str | None = None
    args: dict[str, JsonValue] | None = None
    steps: list[str] | None = None
    status: str | None = Field(
        default=None,
        description="For tool fixes, what the server would do with the call now: live "
        "(sent and verified), dry_run_only (nothing sent), needs_owner_approval (first real "
        "write on this model and firmware), or unavailable (status_reason says why)",
    )
    status_reason: str | None = None


class FindingOut(BaseModel):
    id: str = Field(description="Finding id within this report, e.g. F1")
    rule: str
    severity: str = Field(description="blocker, warning or tip")
    title: str
    channel: str | None = None
    evidence: list[EvidenceOut]
    why: str
    source: CitationOut
    fix: FixOut | None = None


class SkippedRule(BaseModel):
    rule: str
    reason: str = Field(description="no_profile, wrong_model, pending or error")
    detail: str


class AdviceOut(BaseModel):
    kb_id: str
    title: str
    summary: str
    severity: str
    citation: str
    url: str


class CheckupReport(BaseModel):
    """Result of ``run_checkup``: read-only; nothing was changed on the console."""

    device: DeviceIdentityOut
    stale: bool = Field(description="The tree was still stale after one resync attempt")
    resynced: bool = Field(description="The checkup resynced first because the tree was stale")
    profile_used: dict[str, JsonValue] | None
    findings: list[FindingOut] = Field(description="Ordered blocker, then warning, then tip")
    skipped: list[SkippedRule]
    rules_run: list[str]
    rules_version: str
    advice: list[AdviceOut] = Field(
        description="RØDE recommendations the checkup can't verify from settings, for this "
        "model and show type, most severe first"
    )
    kb_version: str
    note: str


# --- configuration snapshots (#102) ----------------------------------------------------


class SnapshotInfo(BaseModel):
    """One stored snapshot (secrets and volatile properties were never stored)."""

    id: str
    simulated: bool = Field(default=False, description="Taken from a virtual console (#117)")
    label: str | None
    taken_at: str = Field(description="ISO 8601, with time zone")
    model: str
    firmware: str | None
    nodes: int
    properties: int


class SnapshotList(BaseModel):
    directory: str = Field(description="Where snapshots live on this machine (never uploaded)")
    snapshots: list[SnapshotInfo] = Field(description="Newest first")


class PropertyChangeOut(BaseModel):
    where: str = Field(description='"Channel N" for channel strips, else TYPE[path]')
    path: list[int]
    node_type: str
    name: str
    kind: str = Field(description="changed | added | removed")
    before: JsonValue
    after: JsonValue
    summary: str = Field(description="One line; real units where verified (e.g. HPF in Hz)")


class NodeChangeOut(BaseModel):
    path: list[int]
    node_type: str


class RestoreItemOut(BaseModel):
    summary: str = Field(description="What changes: live value -> snapshot value")
    path: list[int]
    node_type: str
    property: str
    tier: int | None = None
    hardware_verified: bool | None = Field(
        None, description="False: the first real write asks the owner for approval"
    )
    reason: str | None = Field(None, description="Why it must be changed by hand")
    recovery: bool = Field(
        False,
        description="Written only under the recovery exception (not allowlisted, or above "
        "the write tier); asks the owner's confirmation code every time",
    )
    allowlisted: bool | None = Field(None, description="False: not on the allowlist at all")


class RestorePlanOut(BaseModel):
    snapshot: SnapshotInfo
    plan_id: str | None = Field(
        description="Pass to restore_snapshot after the user says yes; null if nothing to write"
    )
    refused: str | None = Field(description="Why this snapshot can't be restored at all")
    simulated: bool = Field(default=False, description="Planned against a virtual console")
    dry_run: bool
    resynced: bool
    write_count: int
    writes: list[RestoreItemOut]
    needs_approval: int = Field(description="Writes that will ask the owner's approval")
    follow_count: int
    follows: list[RestoreItemOut] = Field(
        description="Linked mix-send mutes that follow a strip mute by themselves"
    )
    by_hand_count: int
    by_hand: list[RestoreItemOut]
    screen_count: int = 0
    screen: list[RestoreItemOut] = Field(
        default_factory=list,
        description="Console screen state (selected channel, meter source), not audio "
        "settings; restore leaves these alone",
    )
    truncated: bool
    message: str


class RestoreStepOut(BaseModel):
    summary: str
    sent: bool = False
    noop: bool = False
    dry_run: bool = False
    verified: bool | None = None
    owner_approved: bool = Field(
        default=False, description="Sent with the owner's approval (not yet hardware-verified)"
    )
    message: str


class RestoreOutcomeOut(BaseModel):
    plan_id: str
    dry_run: bool
    simulated: bool = Field(default=False, description="Restored onto a virtual console")
    auto_snapshot: str | None = Field(
        description="Id of the snapshot taken before restoring (the same on every call for a plan)"
    )
    done: list[RestoreStepOut]
    failed: RestoreStepOut | None
    awaiting_approval: RestoreStepOut | None = Field(
        default=None,
        description="Stopped here: this setting needs the owner's approval. Call "
        "restore_snapshot again with the same plan_id (restored items are skipped)",
    )
    not_attempted: list[str]
    message: str


class SnapshotDiffOut(BaseModel):
    snapshot: SnapshotInfo
    live_model: str
    live_firmware: str | None
    same_device: bool = Field(
        description="False when model or firmware differ from the snapshot's: read with care"
    )
    resynced: bool = Field(description="True if the tree was stale and was resynced first")
    change_count: int
    changes: list[PropertyChangeOut]
    float_jitter_count: int = Field(
        description="Values that differ only by float noise (the same screen value stored "
        "as a slightly different number). Not changes and not listed; no need to mention"
    )
    truncated: bool = Field(description="True if any list below was cut at `limit`")
    structure_changed: bool = Field(
        description="Nodes were added or removed. Nodes are matched by position, so "
        "property changes after an insert or removal under the same parent may be the "
        "same settings shifted by one, not edits: say so when reporting"
    )
    added_node_count: int
    removed_node_count: int
    added_nodes: list[NodeChangeOut]
    removed_nodes: list[NodeChangeOut]


# --- voice check (#95, phase 2) ---------------------------------------------------


class VoiceCheckItemOut(BaseModel):
    id: str = Field(description="e.g. loudness, true_peak, noise_floor, hum, low_end, highs")
    grade: Literal["pass", "warn", "fail", "skipped"]
    value: float | None
    unit: str
    target: str
    message: str
    blame: list[str] = Field(
        description="Likely settings: CHANNEL.<prop> / EFFECTS_PARAMETERS.<prop>, or "
        "manual:<what> for things only the user can change"
    )


class VoiceCheckCategoryOut(BaseModel):
    category: Literal["level", "noise", "tone", "effects"]
    grade: Literal["pass", "warn", "fail", "skipped"]
    checks: list[VoiceCheckItemOut]


class ConsoleChangeOut(BaseModel):
    property: str = Field(description="CHANNEL property, e.g. hpfFrequency")
    unit: str
    from_value: float | None = Field(description="Current screen value (None if unknown)")
    to_value: float = Field(description="Screen value to set")
    to_stored: float = Field(description="The stored 0-1 value for that screen value")
    map_status: Literal["verified", "fit"] = Field(
        description="verified: unit map checked on the console; fit: fits one desk point"
    )
    turn_on: str | None = Field(description="A switch that must be on first, e.g. hpfOn")
    screen_label: str | None = Field(
        description="Where it is on the console screen, e.g. 'COMPELLOR > Gain'"
    )


class VoiceCheckOptionOut(BaseModel):
    id: str = Field(description="option-1..option-3; pass to play_clip")
    kind: Literal["smallest", "fuller", "style"]
    summary: str
    console_changes: list[ConsoleChangeOut] = Field(
        description="Changes on the console with known values (nothing is applied)"
    )
    by_hand: list[str] = Field(description="Changes the user makes by hand")
    grades_after: dict[str, str] = Field(
        description="Grades measured on the rendered preview, per category"
    )
    capped: bool = Field(description="The preview's gain was held to keep peaks under -1 dBTP")


class VoiceCheckOut(BaseModel):
    session_id: str = Field(description="For play_clip and end_voice_check")
    channel: str
    track: str = Field(description="The USB multitrack input that was graded")
    device: str
    seconds: float
    integrated_lufs: float | None
    true_peak_dbtp: float
    processing: dict[str, bool | None] = Field(
        description="The channel's processing on/off states when it was recorded"
    )
    grades: list[VoiceCheckCategoryOut]
    report: str = Field(description="The grade table as Markdown, ready to show")
    notes: list[str] = Field(description="Caveats to pass on to the user")
    options: list[VoiceCheckOptionOut] = Field(
        description="Up to three options, each with a preview play_clip can play"
    )
    by_hand_only: list[str] = Field(description="Advice no option can preview (noise, hum, room)")
    no_options_reason: str | None
    message: str


class PlayClipOut(BaseModel):
    session_id: str
    clip: str
    seconds: float
    output: str
    into_console: bool
    message: str


class EndVoiceCheckOut(BaseModel):
    session_id: str
    saved: list[str] = Field(description="WAV files written (only with keep=true)")
    message: str
