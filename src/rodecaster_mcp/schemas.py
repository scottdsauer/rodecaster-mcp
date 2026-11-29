"""Pydantic output schemas for the MCP tools.

Every model here is JSON-safe and redacted: values that
:func:`~.model.redaction.is_secret` flags are replaced with ``"<redacted>"``
before they reach a model. Task-level schemas speak in ``muted`` / ``enabled``
terms and never carry the raw mute bool (CLAUDE.md rule 4).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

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


class DeviceIdentityOut(BaseModel):
    model: str
    board_type: int | None
    system_name: str | None
    firmware: str | None
    firmware_tested: bool = Field(description="True for firmware this server was tested on")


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


class Status(BaseModel):
    server_version: str
    dry_run: bool
    read_only: bool
    write_tier: int
    connected: bool
    error: str | None = Field(None, description="Why the device is not available, if it is not")
    reconnects: int = Field(
        0, description="Automatic reconnects after the connection died under a read (issue #34)"
    )
    last_reconnect_reason: str | None = Field(
        None, description="What caused the most recent automatic reconnect"
    )
    device: DeviceIdentityOut | None = None
    tree: TreeState | None = None
    layout: LayoutSummary | None = None
    recorder: RecorderState | None = None
    current_show_name: str | None = None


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
