"""The setup profile a checkup runs against (spec: "Setup profile").

The user describes the show, and the assistant passes the profile with each
``run_checkup`` call. It is never stored. A channel the profile doesn't list
is *unknown*, not unused, so a rule that depends on the profile never fires
on a channel the user didn't describe.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ShowType = Literal["solo", "interview", "call_in", "streaming", "other"]
MicType = Literal["dynamic", "condenser", "other", "unknown"]


class ChannelUse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    channel: str = Field(
        description='Strip as list_channels names it: "Channel N", "channel-N" or "N"'
    )
    in_use: bool = Field(description="Someone or something is on this channel for the show")
    who: str | None = Field(
        None, max_length=80, description="Free text for the report only, e.g. 'host'"
    )
    mic_type: MicType = Field("unknown", description="What is plugged in, if it is a mic")


class CheckupProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    show_type: ShowType = Field(description="solo, interview, call_in, streaming or other")
    channels: list[ChannelUse] = Field(
        default_factory=list,
        max_length=64,
        description="Channels the user described. Unlisted channels count as unknown, not unused",
    )
