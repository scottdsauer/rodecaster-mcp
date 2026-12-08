"""Record a voice check and grade it (voice check phase 2, #95).

Glue between capture, analysis and grading. The console's settings come in
as a :class:`ChannelSettings` read by the caller; nothing here talks HID.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import numpy as np

from rodecaster_mcp.audiocheck.analyze import Measurements, analyze
from rodecaster_mcp.audiocheck.capture import DUO_INPUT_DEVICE, AudioDeviceError, AudioIO
from rodecaster_mcp.audiocheck.grade import CategoryGrade, ChannelSettings, grade
from rodecaster_mcp.audiocheck.options import OptionSet, build_options
from rodecaster_mcp.audiocheck.report import format_report
from rodecaster_mcp.audiocheck.session import SessionStore, VoiceSession
from rodecaster_mcp.audiocheck.tracks import Track, strip_track
from rodecaster_mcp.model.capabilities import DeviceModel

MIN_SECONDS: Final = 3
MAX_SECONDS: Final = 30

NOTE_POST_FADER: Final = (
    "The level is measured on the channel's own USB track. If multitrack USB is "
    "set to Post-fader (Settings > Outputs > Multitrack > USB 1 Output), the "
    "channel's fader position is part of the level."
)
NOTE_VOICE_FX_UNKNOWN: Final = (
    "Voice effects (reverb, echo, robot...) can't be read for a channel yet, so "
    "effect checks use the audio only and never say an effect is switched on."
)
NOTE_DIGITAL_SILENCE: Final = (
    "The channel's track is digital silence (exactly zero). Multitrack USB may be "
    "Off (Settings > Outputs > Multitrack > USB 1 Output), or the strip has no "
    "source or is muted."
)


@dataclass(frozen=True)
class VoiceCheck:
    session: VoiceSession
    track: Track
    device: str
    measurements: Measurements
    grades: tuple[CategoryGrade, ...]
    report: str
    notes: tuple[str, ...]
    options: OptionSet


def record_voice_check(
    io: AudioIO,
    store: SessionStore,
    *,
    model: DeviceModel,
    firmware: str | None,
    channel: int,
    settings: ChannelSettings,
    seconds: float,
) -> VoiceCheck:
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise ValueError(f"seconds must be {MIN_SECONDS}-{MAX_SECONDS}, not {seconds}")
    track = strip_track(model, channel)
    device = io.find_input(DUO_INPUT_DEVICE)
    if device.channels <= track.column:
        raise AudioDeviceError(
            f"{device.name} has {device.channels} inputs, so {track.label} for "
            f"Channel {channel} isn't there. Is multitrack USB on?"
        )
    frames = io.record(device, seconds)
    clip = np.ascontiguousarray(frames[:, track.column], dtype=np.float64)
    m = analyze(clip, device.rate)
    grades = grade(m, settings)
    notes = [NOTE_POST_FADER, NOTE_VOICE_FX_UNKNOWN]
    if not np.any(clip):
        notes.insert(0, NOTE_DIGITAL_SILENCE)
    if not track.confirmed:
        notes.append(
            f"{track.label} for Channel {channel} follows the layout mapped at the "
            "desk, but this strip's track hasn't been confirmed yet."
        )
    options = build_options(clip, device.rate, m, grades, settings, model, firmware)
    clips = {"baseline": clip, **{o.id: o.samples for o in options.options}}
    session = store.create(channel, device.rate, clips)
    return VoiceCheck(
        session, track, device.name, m, grades, format_report(m, grades), tuple(notes), options
    )
