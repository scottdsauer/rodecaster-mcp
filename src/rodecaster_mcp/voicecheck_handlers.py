"""Voice check tools (#95, phase 2): record, play back, end.

The server imports this module on every install, so ``audiocheck`` (numpy,
pyloudnorm, sounddevice) is imported only inside the calls. Tools are
registered only when the ``audio`` extra is installed (:func:`available`).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mcp.server.mcpserver.exceptions import ToolError

from rodecaster_mcp.device import DeviceManager, DeviceUnavailableError
from rodecaster_mcp.domain import channels as chans
from rodecaster_mcp.model.capabilities import DeviceIdentity, detect_model
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.schemas import (
    ConsoleChangeOut,
    EndVoiceCheckOut,
    PlayClipOut,
    VoiceCheckCategoryOut,
    VoiceCheckItemOut,
    VoiceCheckOptionOut,
    VoiceCheckOut,
)

if TYPE_CHECKING:
    from rodecaster_mcp.audiocheck.capture import AudioIO
    from rodecaster_mcp.audiocheck.session import SessionStore

AUDIO_MODULES: Final = ("numpy", "scipy", "pyloudnorm", "sounddevice")
INSTALL_HINT: Final = "pip install 'rodecaster-mcp[audio]'"
VALUE_PROPS: Final = ("hpfFrequency", "compressorGain")
"""Amounts the options engine reads (stored 0-1 values)."""
MULTITRACK_PROP: Final = "outputMultiMode"
"""OUTPUT setting for Settings > Outputs > Multitrack > USB 1 Output. 0 = Off
(#131: Windows then shows only "Main Stereo", 2 inputs); 2 = Post-fader."""
MULTITRACK_OFF: Final = (
    "Multitrack USB is off on the console, so the computer gets only the stereo "
    "mix, not one track per channel. On the console: Settings > Outputs > "
    "Multitrack > USB 1 Output, choose Post-fader (or Pre-fader). The console "
    "reconnects over USB; then try again"
)


def note_into_console() -> str:
    from rodecaster_mcp.audiocheck.capture import sound_settings

    return (
        " That output is the console itself, so the clip went into its mix through "
        "that USB return strip, and into any bus it is routed to (Recording, "
        "streams, calls). Tell the user; to listen privately, pick the computer's "
        f"speakers or headphones in {sound_settings()}."
    )


def output_name() -> str:
    from rodecaster_mcp.audiocheck.capture import default_output_name

    return default_output_name()


def multitrack_usb_off(tree: StateTree) -> bool:
    """True only when the console says Multitrack USB is Off; False if on or unknown."""
    for node in tree.root.children:
        if node.type == "OUTPUT":
            v = node.get(MULTITRACK_PROP)
            if isinstance(v, jv.VInt):
                return v.value == 0
    return False


def available() -> bool:
    """Whether the audio extra is installed (checked without importing it)."""
    return all(importlib.util.find_spec(m) is not None for m in AUDIO_MODULES)


class VoiceCheckState:
    """The server's voice check sessions and audio I/O, created on first use."""

    def __init__(self, io: AudioIO | None = None) -> None:
        self._io = io
        self._store: SessionStore | None = None

    @property
    def io(self) -> AudioIO:
        if self._io is None:
            from rodecaster_mcp.audiocheck.capture import SoundDeviceIO

            self._io = SoundDeviceIO()
        return self._io

    @property
    def store(self) -> SessionStore:
        if self._store is None:
            from rodecaster_mcp.audiocheck.session import SessionStore

            self._store = SessionStore()
        return self._store

    def close(self) -> None:
        if self._store is not None:
            self._store.clear()


def record_voice_check(
    mgr: DeviceManager, state: VoiceCheckState, channel: str, seconds: float, consent: bool
) -> VoiceCheckOut:
    if mgr.simulated:
        raise ToolError(
            "not available in the simulator yet: a virtual console has no microphone "
            "(planned, #117 phase 3). Nothing was recorded."
        )
    if not consent:
        raise ToolError(
            "refused [no_consent]: ask the user first, every time: say which channel "
            "and for how long, and that the clip stays on this machine. Call again "
            "with consent=true only after they say yes. Nothing was recorded."
        )
    from rodecaster_mcp.audiocheck.analyze import ClipTooShortError
    from rodecaster_mcp.audiocheck.capture import AudioDeviceError
    from rodecaster_mcp.audiocheck.grade import ChannelSettings
    from rodecaster_mcp.audiocheck.service import record_voice_check as record
    from rodecaster_mcp.audiocheck.tracks import TrackNotMappedError

    try:
        ident, strip, processing, values, multi_off = mgr.read(
            lambda tree: (*_channel(tree, channel), multitrack_usb_off(tree))
        )
    except DeviceUnavailableError as exc:
        raise ToolError(f"refused [device_unavailable]: {exc}") from exc
    if multi_off:
        raise ToolError(f"refused [multitrack_off]: {MULTITRACK_OFF}. Nothing was recorded.")
    try:
        vc = record(
            state.io,
            state.store,
            model=ident.model,
            firmware=ident.firmware,
            channel=strip.number,
            settings=ChannelSettings(processing=processing, values=values),
            seconds=seconds,
        )
    except TrackNotMappedError as exc:
        raise ToolError(f"refused [track_not_mapped]: {exc}. Nothing was recorded.") from exc
    except AudioDeviceError as exc:
        raise ToolError(f"refused [audio_device]: {exc}") from exc
    except (ClipTooShortError, ValueError) as exc:
        raise ToolError(f"refused [bad_request]: {exc}. Nothing was kept.") from exc
    m = vc.measurements
    return VoiceCheckOut(
        session_id=vc.session.id,
        channel=strip.name,
        track=vc.track.label,
        device=vc.device,
        seconds=round(m.duration_s, 2),
        integrated_lufs=None if m.integrated_lufs is None else round(m.integrated_lufs, 1),
        true_peak_dbtp=round(m.true_peak_dbtp, 1),
        processing=processing,
        grades=[
            VoiceCheckCategoryOut(
                category=cat.category,
                grade=cat.grade,
                checks=[
                    VoiceCheckItemOut(
                        id=c.id,
                        grade=c.grade,
                        value=None if c.value is None else round(c.value, 1),
                        unit=c.unit,
                        target=c.target,
                        message=c.message,
                        blame=list(c.blame),
                    )
                    for c in cat.checks
                ],
            )
            for cat in vc.grades
        ],
        report=vc.report,
        notes=list(vc.notes),
        options=[
            VoiceCheckOptionOut(
                id=o.id,
                kind=o.kind,
                summary=o.summary,
                console_changes=[
                    ConsoleChangeOut(
                        property=c.property,
                        unit=c.unit,
                        from_value=None if c.from_screen is None else round(c.from_screen, 1),
                        to_value=round(c.to_screen, 1),
                        to_stored=c.to_stored,
                        map_status=c.status,
                        turn_on=c.turn_on,
                        screen_label=c.screen,
                    )
                    for c in o.console_changes
                ],
                by_hand=list(o.by_hand),
                grades_after=dict(o.grades_after),
                capped=o.capped,
            )
            for o in vc.options.options
        ],
        by_hand_only=list(vc.options.by_hand_only),
        no_options_reason=vc.options.no_options_reason,
        message=(
            f"Recorded {m.duration_s:.0f} s from {strip.name} ({vc.track.label}) and built "
            f"{len(vc.options.options)} option(s). The clips stay in memory on this machine. "
            f"play_clip plays baseline or an option id on {output_name()}; "
            "end_voice_check deletes them."
        ),
    )


def _channel(
    tree: StateTree, channel: str
) -> tuple[DeviceIdentity, chans.Channel, dict[str, bool | None], dict[str, float | None]]:
    try:
        strip = chans.resolve_channel(tree, channel)
    except chans.UnknownChannelError as exc:
        raise ToolError(f"refused [unknown_channel]: {exc}") from exc
    values: dict[str, float | None] = {}
    for prop in VALUE_PROPS:
        v = tree.get(strip.path, prop)
        values[prop] = v.value if isinstance(v, jv.VDouble) else None
    return (
        detect_model(tree.root),
        strip,
        chans.processing_state(tree, strip.path),
        values,
    )


def play_clip(state: VoiceCheckState, session_id: str, clip: str) -> PlayClipOut:
    from rodecaster_mcp.audiocheck.capture import AudioDeviceError
    from rodecaster_mcp.audiocheck.session import UnknownSessionError

    try:
        s = state.store.get(session_id)
    except UnknownSessionError as exc:
        raise ToolError(f"refused [unknown_session]: {exc}") from exc
    samples = s.clips.get(clip)
    if samples is None:
        raise ToolError(f"refused [unknown_clip]: this session has {', '.join(s.clips)}")
    try:
        output = state.io.play(samples, s.rate)
    except AudioDeviceError as exc:
        raise ToolError(f"refused [audio_device]: {exc}") from exc
    seconds = round(len(samples) / s.rate, 2)
    into_console = "rodecaster" in output.lower()
    message = f"Played the {clip} clip ({seconds:.0f} s) on {output} ({output_name()})."
    if into_console:
        message += note_into_console()
    return PlayClipOut(
        session_id=session_id,
        clip=clip,
        seconds=seconds,
        output=output,
        into_console=into_console,
        message=message,
    )


def end_voice_check(
    state: VoiceCheckState, session_id: str, keep: bool, folder: str | None
) -> EndVoiceCheckOut:
    from rodecaster_mcp.audiocheck.session import UnknownSessionError

    keep_dir: Path | None = None
    if keep:
        if not folder:
            raise ToolError(
                "refused [no_folder]: keep=true needs the folder the user named. "
                "Nothing was saved or deleted."
            )
        keep_dir = Path(folder).expanduser()
        if not keep_dir.is_dir():
            raise ToolError(
                f"refused [no_folder]: {keep_dir} is not an existing folder. "
                "Nothing was saved or deleted."
            )
    try:
        saved = state.store.end(session_id, keep_dir)
    except UnknownSessionError as exc:
        raise ToolError(f"refused [unknown_session]: {exc}") from exc
    except OSError as exc:  # FileExistsError, permissions
        raise ToolError(f"refused [save_failed]: {exc}. The session was kept.") from exc
    where = f" Saved: {', '.join(str(p) for p in saved)}." if saved else ""
    return EndVoiceCheckOut(
        session_id=session_id,
        saved=[str(p) for p in saved],
        message=f"Ended {session_id}; its clips were deleted from memory.{where}",
    )
