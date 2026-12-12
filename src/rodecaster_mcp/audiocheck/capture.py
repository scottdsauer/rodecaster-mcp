"""Record from the console and play clips back, over the OS audio stack (voice check, #95).

The only ``audiocheck`` module that touches hardware, like ``transport/`` for
HID. ``sounddevice`` (PortAudio) is imported inside the calls, so importing
this module loads nothing. Tests use a fake :class:`AudioIO`.

Audio goes through the OS audio stack (Core Audio on macOS), not the vendor
HID interface, so recording does not count as opening the device (rule 7).

Desk facts (H21, Duo fw 1.7.7, ``docs/DUO-PROTOCOL.md`` §9):

* macOS sees **RODECaster Duo Main Multitrack** (20 in / 2 out, 48 kHz);
* with multitrack USB on, inputs 1-2 are the stereo mix and each strip then
  has a pair, in strip order (Channel 1 = inputs 3-4, mono on both);
* there is no private headphone-only playback path, so clips play on the
  Mac's **default output** (Scott, 2026-12-07). That output can itself be the
  console (e.g. **RODECaster Duo Chat**, desk test 2026-12-07); the caller is
  told the device name so it can warn that the clip goes into the mix.
* Clips are mono; they are copied to every output channel (a 1-D array plays
  on the left channel only).

Windows (#131, SirColeslaw, Duo fw 1.7.7, Windows 11): PortAudio lists the
device once per host API. Only **WDM-KS** (20 in, 48 kHz) carries the full
layout; DirectSound also claims 20 inputs (at 44.1 kHz) but only inputs 1-2
carry audio, WASAPI offers 2, and MME cuts the name to 31 characters. So
:func:`pick_input` prefers the most inputs, then 48 kHz, then the host API
order in :data:`HOSTAPI_PREFERENCE`. PortAudio also reads the device list only
once, so :meth:`SoundDeviceIO.find_input` rescans when the console is missing
(it re-enumerates when Multitrack USB is switched on).
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    Frames = NDArray[np.float64]
    """frames x channels"""

log = logging.getLogger(__name__)

DUO_INPUT_DEVICE: Final = "RODECaster Duo Main Multitrack"
PREFERRED_RATE: Final = 48_000
"""The console's native rate; another rate means an OS resampler is in the path."""
HOSTAPI_PREFERENCE: Final = ("core audio", "wdm-ks", "wasapi", "directsound", "mme")
"""Tie-break between entries for the same device (lowercase substrings of the
PortAudio host API name), best first. Unknown APIs rank after these."""


class AudioDeviceError(RuntimeError):
    """The console's audio device is missing, busy, or macOS refused access."""


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    channels: int
    rate: int
    hostapi: str = ""


def _hostapi_rank(hostapi: str) -> int:
    name = hostapi.lower()
    for rank, pref in enumerate(HOSTAPI_PREFERENCE):
        if pref in name:
            return rank
    return len(HOSTAPI_PREFERENCE)


def pick_input(candidates: Iterable[InputDevice]) -> InputDevice | None:
    """The best of several entries for the same device: most inputs, then the
    console's native rate, then :data:`HOSTAPI_PREFERENCE`, then list order."""
    ranked = sorted(
        (c for c in candidates if c.channels > 0),
        key=lambda c: (-c.channels, c.rate != PREFERRED_RATE, _hostapi_rank(c.hostapi)),
    )
    return ranked[0] if ranked else None


def _platform() -> str:
    return sys.platform


def sound_settings(section: str = "") -> str:
    """Where this OS's sound settings are, e.g. ``sound_settings("Input")``."""
    plat = _platform()
    if plat == "darwin":
        base = "System Settings > Sound"
    elif plat == "win32":
        base = "Settings > System > Sound"
    else:
        return "your system's sound settings"
    return f"{base} > {section}" if section else base


def default_output_name() -> str:
    """How messages name the output clips play on."""
    return "the Mac's default output" if _platform() == "darwin" else "the default output"


class AudioIO(Protocol):
    def find_input(self, name: str) -> InputDevice: ...

    def record(self, device: InputDevice, seconds: float) -> Frames: ...

    def play(self, samples: Frames, rate: int) -> str:
        """Play a mono clip on the default output; return that output's name."""
        ...


def to_output_channels(samples: Frames, channels: int) -> Frames:
    """A mono clip as frames x ``channels``, the same signal on every channel."""
    import numpy as np

    mono = np.asarray(samples, dtype=np.float64).reshape(-1)
    return np.repeat(mono[:, None], max(1, channels), axis=1)


def permission_hint() -> str:
    app = "the app that runs this server (Claude Desktop, or your terminal for Claude Code)"
    plat = _platform()
    if plat == "darwin":
        return (
            f"If macOS asked for microphone access, allow it for {app}: "
            "System Settings > Privacy & Security > Microphone."
        )
    if plat == "win32":
        return (
            f"Check that Windows lets desktop apps, including {app}, use the "
            "microphone: Settings > Privacy & security > Microphone."
        )
    return f"Check that {app} may use audio input devices."


PA_INVALID_DEVICE: Final = -9996
"""``paInvalidDevice``. On Windows WDM-KS it also means another program holds the
input: WDM-KS needs the device to itself, and an idle capture session (NVIDIA
Broadcast following the default input, Discord) is enough to block it (#132,
SirColeslaw, Duo fw 1.7.7, Windows 11)."""


def _is_invalid_device(exc: BaseException) -> bool:
    return PA_INVALID_DEVICE in exc.args or str(PA_INVALID_DEVICE) in str(exc)


def device_busy_hint() -> str:
    """What to say when the console's input can't be opened (paInvalidDevice)."""
    if _platform() == "win32":
        return (
            "Another program is probably using the console's input: Windows lets only "
            "one program open it this way. Close apps that use the microphone (Discord, "
            "NVIDIA Broadcast, OBS, Teams), even if they're idle, and try again. Apps "
            "that follow the default input hold the console while it is the default: "
            f"choose another default in {sound_settings('Input')}. If no other app is "
            f"open: {permission_hint()}"
        )
    return f"Another program may be using the console's input. {permission_hint()}"


class SoundDeviceIO:
    """:class:`AudioIO` on the real audio devices, through ``sounddevice``."""

    def _sd(self) -> Any:
        try:
            import sounddevice
        except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
            raise AudioDeviceError(
                f"audio capture is unavailable ({exc}); install the audio extra: "
                "pip install 'rodecaster-mcp[audio]'"
            ) from exc
        return sounddevice

    @staticmethod
    def _matches(sd: Any, name: str) -> list[InputDevice]:
        apis = [str(api["name"]) for api in sd.query_hostapis()]
        found = []
        for index, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] > 0 and name.lower() in str(dev["name"]).lower():
                api = int(dev["hostapi"])
                found.append(
                    InputDevice(
                        index,
                        str(dev["name"]),
                        int(dev["max_input_channels"]),
                        int(dev["default_samplerate"]),
                        apis[api] if 0 <= api < len(apis) else "",
                    )
                )
        return found

    @staticmethod
    def _rescan(sd: Any) -> None:
        """Make PortAudio list the devices again; it reads them once, at start.

        Uses sounddevice's private ``_terminate``/``_initialize`` (the usual way to
        do this). Called only when the console is missing, so no stream is open."""
        terminate = getattr(sd, "_terminate", None)
        initialize = getattr(sd, "_initialize", None)
        if terminate is not None and initialize is not None:
            terminate()
            initialize()

    def find_input(self, name: str) -> InputDevice:
        sd = self._sd()
        device = pick_input(self._matches(sd, name))
        if device is None:
            try:
                self._rescan(sd)
            except sd.PortAudioError as exc:
                raise AudioDeviceError(f"couldn't rescan audio devices: {exc}") from exc
            device = pick_input(self._matches(sd, name))
        if device is None:
            raise AudioDeviceError(
                f"no audio input named {name!r}. Is the console connected by USB and "
                f"turned on? It should appear in {sound_settings('Input')}."
            )
        return device

    @staticmethod
    def _rec(sd: Any, device: InputDevice, seconds: float) -> Frames:
        import numpy as np

        data = sd.rec(
            round(seconds * device.rate),
            samplerate=device.rate,
            channels=device.channels,
            device=device.index,
            dtype="float32",
        )
        sd.wait()
        return np.asarray(data, dtype=np.float64)

    def record(self, device: InputDevice, seconds: float) -> Frames:
        sd = self._sd()
        try:
            return self._rec(sd, device, seconds)
        except sd.PortAudioError as exc:
            if not _is_invalid_device(exc):
                raise AudioDeviceError(f"recording failed: {exc}. {permission_hint()}") from exc
            failure: BaseException = exc
        # The list may be stale: the console re-enumerates when Multitrack USB is
        # switched, and the old index no longer opens. Rescan once (no stream is open)
        # and retry only on an entry of the same shape, so the caller's track column
        # and rate still hold.
        try:
            self._rescan(sd)
            fresh = pick_input(self._matches(sd, device.name))
            if fresh is not None and (fresh.channels, fresh.rate) == (device.channels, device.rate):
                log.warning(
                    "input %d (%s) no longer opens; rescanned and retrying on input %d",
                    device.index,
                    device.name,
                    fresh.index,
                )
                return self._rec(sd, fresh, seconds)
            log.warning(
                "input %d (%s) no longer opens; rescanned, no entry with %d channels "
                "at %d Hz, not retrying",
                device.index,
                device.name,
                device.channels,
                device.rate,
            )
        except sd.PortAudioError as exc:
            failure = exc
        raise AudioDeviceError(f"recording failed: {failure}. {device_busy_hint()}") from failure

    def play(self, samples: Frames, rate: int) -> str:
        sd = self._sd()
        try:
            out = sd.query_devices(kind="output")  # the default output
            frames = to_output_channels(samples, min(2, int(out["max_output_channels"])))
            sd.play(frames, samplerate=rate)
            sd.wait()
        except sd.PortAudioError as exc:
            raise AudioDeviceError(f"playback failed: {exc}") from exc
        return str(out["name"])
