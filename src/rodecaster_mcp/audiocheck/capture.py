"""Record from the console and play clips back, over Core Audio (voice check, #95).

The only ``audiocheck`` module that touches hardware, like ``transport/`` for
HID. ``sounddevice`` (PortAudio) is imported inside the calls, so importing
this module loads nothing. Tests use a fake :class:`AudioIO`.

Audio goes through Core Audio, not the vendor HID interface, so recording does
not count as opening the device (rule 7).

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
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    Frames = NDArray[np.float64]
    """frames x channels"""

DUO_INPUT_DEVICE: Final = "RODECaster Duo Main Multitrack"


class AudioDeviceError(RuntimeError):
    """The console's audio device is missing, busy, or macOS refused access."""


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    channels: int
    rate: int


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


_PERMISSION_HINT: Final = (
    "If macOS asked for microphone access, allow it for the app that runs this "
    "server (Claude Desktop, or your terminal for Claude Code): System Settings > "
    "Privacy & Security > Microphone."
)


class SoundDeviceIO:
    """:class:`AudioIO` on the real Core Audio devices, through ``sounddevice``."""

    def _sd(self) -> Any:
        try:
            import sounddevice
        except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
            raise AudioDeviceError(
                f"audio capture is unavailable ({exc}); install the audio extra: "
                "pip install 'rodecaster-mcp[audio]'"
            ) from exc
        return sounddevice

    def find_input(self, name: str) -> InputDevice:
        sd = self._sd()
        for index, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] > 0 and name.lower() in str(dev["name"]).lower():
                return InputDevice(
                    index,
                    str(dev["name"]),
                    int(dev["max_input_channels"]),
                    int(dev["default_samplerate"]),
                )
        raise AudioDeviceError(
            f"no audio input named {name!r}. Is the console connected by USB and "
            "turned on? It should appear in System Settings > Sound > Input."
        )

    def record(self, device: InputDevice, seconds: float) -> Frames:
        import numpy as np

        sd = self._sd()
        try:
            data = sd.rec(
                round(seconds * device.rate),
                samplerate=device.rate,
                channels=device.channels,
                device=device.index,
                dtype="float32",
            )
            sd.wait()
        except sd.PortAudioError as exc:
            raise AudioDeviceError(f"recording failed: {exc}. {_PERMISSION_HINT}") from exc
        return np.asarray(data, dtype=np.float64)

    def play(self, samples: Frames, rate: int) -> str:
        sd = self._sd()
        try:
            out = sd.query_devices(kind="output")  # the Mac's default output
            frames = to_output_channels(samples, min(2, int(out["max_output_channels"])))
            sd.play(frames, samplerate=rate)
            sd.wait()
        except sd.PortAudioError as exc:
            raise AudioDeviceError(f"playback failed: {exc}") from exc
        return str(out["name"])
