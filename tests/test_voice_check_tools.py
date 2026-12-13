"""Voice check phase 2 (#95): record_voice_check, play_clip, end_voice_check.

No hardware: a fake AudioIO stands in for Core Audio, and the console is the
mock transport.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mcp.client import Client

from rodecaster_mcp import voicecheck_handlers
from rodecaster_mcp.audiocheck import capture
from rodecaster_mcp.audiocheck.capture import (
    AudioDeviceError,
    InputDevice,
    pick_input,
    to_output_channels,
)
from rodecaster_mcp.audiocheck.session import IDLE_TIMEOUT_S, SessionStore
from rodecaster_mcp.audiocheck.tracks import TrackNotMappedError, strip_track
from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.model.capabilities import DeviceModel
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.server import Settings, build_server
from tests import audio_fixtures as af
from tests.test_mcp_server import Rig, call, call_error

DUO = InputDevice(0, "RODECaster Duo Main Multitrack", 20, af.RATE)


class FakeAudio:
    """Channel 1's track (input 3) gets ``voice``; the mix gets loud other noise."""

    def __init__(self, voice: Any = None, device: InputDevice = DUO) -> None:
        self.voice = af.good() if voice is None else voice
        self.device = device
        self.recorded: list[float] = []
        self.played: list[tuple[Any, int]] = []
        self.fail: str | None = None

    def find_input(self, name: str) -> InputDevice:
        if self.fail == "missing":
            raise AudioDeviceError(f"no audio input named {name!r}")
        return self.device

    def record(self, device: InputDevice, seconds: float) -> Any:
        self.recorded.append(seconds)
        n = round(seconds * device.rate)
        frames = np.zeros((n, device.channels))
        frames[:, 0] = frames[:, 1] = af.speech_like(seconds, seed=9, level_dbfs=-3.0)
        if device.channels > 3:
            v = np.resize(self.voice, n)
            frames[:, 2] = frames[:, 3] = v
        return frames

    output = "MacBook Pro Speakers"

    def play(self, samples: Any, rate: int) -> str:
        self.played.append((samples, rate))
        return self.output


def set_multitrack(rig: Rig, mode: int) -> Rig:
    """Set Settings > Outputs > Multitrack > USB 1 Output (the fixture zeroes it: Off)."""
    [node] = [n for n in rig.root.children if "outputMultiMode" in n.properties]
    node.properties["outputMultiMode"] = jv.VInt(mode)
    return rig


def server(rig: Rig, audio: FakeAudio, *, multitrack: int = 2) -> Any:
    """``multitrack`` 2 = Post-fader, as on Scott's Duo; 0 = Off."""
    set_multitrack(rig, multitrack)
    s = Settings()
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    return build_server(s, manager=mgr, audio_io=audio)


async def record(c: Client, **args: Any) -> dict[str, Any]:
    return await call(c, "record_voice_check", {"channel": "Channel 1", "consent": True, **args})


# --- the tools ------------------------------------------------------------------------


async def test_record_grades_the_channels_own_track() -> None:
    audio = FakeAudio()
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=8)
    assert audio.recorded == [8]
    assert out["track"] == "USB input 3" and out["channel"] == "Channel 1"
    # The good clip, not the -3 dBFS mix: every category passes.
    assert {g["category"]: g["grade"] for g in out["grades"]} == {
        "level": "pass",
        "noise": "pass",
        "tone": "pass",
        "effects": "pass",
    }
    assert out["integrated_lufs"] is not None and -19 < out["integrated_lufs"] < -13
    assert out["session_id"].startswith("vc-")
    assert "| Category |" in out["report"]
    assert any("Post-fader" in n for n in out["notes"])
    assert set(out["processing"]) >= {"hpf", "compressor", "eq"}


async def test_record_refuses_without_consent() -> None:
    audio = FakeAudio()
    async with Client(server(Rig(), audio)) as c:
        err = await call_error(c, "record_voice_check", {"channel": "Channel 1", "consent": False})
    assert "no_consent" in err
    assert audio.recorded == []


async def test_seconds_are_bounded() -> None:
    async with Client(server(Rig(), FakeAudio())) as c:
        result = await c.call_tool(
            "record_voice_check", {"channel": "1", "consent": True, "seconds": 60}
        )
    assert result.is_error


async def test_unknown_channel_records_nothing() -> None:
    audio = FakeAudio()
    async with Client(server(Rig(), audio)) as c:
        err = await call_error(c, "record_voice_check", {"channel": "Channel 42", "consent": True})
    assert "unknown_channel" in err
    assert audio.recorded == []


async def test_missing_audio_device_is_explained() -> None:
    audio = FakeAudio()
    audio.fail = "missing"
    async with Client(server(Rig(), audio)) as c:
        err = await call_error(c, "record_voice_check", {"channel": "1", "consent": True})
    assert "audio_device" in err and "Duo Main Multitrack" in err


async def test_multitrack_off_device_without_the_track() -> None:
    audio = FakeAudio(device=InputDevice(0, "RODECaster Duo Main Multitrack", 2, af.RATE))
    async with Client(server(Rig(), audio)) as c:
        err = await call_error(c, "record_voice_check", {"channel": "1", "consent": True})
    assert "audio_device" in err and "multitrack" in err.lower()
    assert audio.recorded == []


async def test_multitrack_usb_off_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """#131: with USB 1 Output Off the OS shows only "Main Stereo"; say what to change."""
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: True)  # FakeAudio, no extra
    audio = FakeAudio()
    async with Client(server(Rig(), audio, multitrack=0)) as c:
        err = await call_error(c, "record_voice_check", {"channel": "1", "consent": True})
        status = await call(c, "get_status")
    assert "multitrack_off" in err and "USB 1 Output" in err and "Post-fader" in err
    assert audio.recorded == []
    assert status["voice_check"].startswith("unavailable:")
    assert "USB 1 Output" in status["voice_check"]


async def test_status_says_available_with_multitrack_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: True)  # FakeAudio, no extra
    async with Client(server(Rig(), FakeAudio())) as c:
        status = await call(c, "get_status")
    assert status["voice_check"] == "available"


async def test_channel_6_track_is_confirmed() -> None:
    """#131: SirColeslaw heard Mic 1 on strip 6 on inputs 13-14."""
    track = strip_track(DeviceModel.DUO, 6)
    assert track.label == "USB input 13" and track.confirmed


async def test_digital_silence_says_why() -> None:
    audio = FakeAudio(voice=np.zeros(8 * af.RATE))
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=5)
    assert "digital silence" in out["notes"][0]
    assert {g["category"]: g["grade"] for g in out["grades"]}["level"] == "fail"


async def test_play_baseline_on_the_default_output() -> None:
    audio = FakeAudio()
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=4)
        played = await call(c, "play_clip", {"session_id": out["session_id"]})
    assert played["clip"] == "baseline" and played["seconds"] == 4.0
    assert played["output"] == "MacBook Pro Speakers" and not played["into_console"]
    assert "default output" in played["message"]
    samples, rate = audio.played[0]
    assert rate == af.RATE and samples.ndim == 1 and len(samples) == 4 * af.RATE


async def test_playing_into_the_console_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Desk test 2026-12-07: the Mac's default output was RODECaster Duo Chat."""
    monkeypatch.setattr(capture, "_platform", lambda: "darwin")
    audio = FakeAudio()
    audio.output = "RODECaster Duo Chat"
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=4)
        played = await call(c, "play_clip", {"session_id": out["session_id"]})
    assert played["into_console"]
    assert "into its mix" in played["message"] and "System Settings > Sound" in played["message"]


def test_mono_clip_goes_to_every_output_channel() -> None:
    """Desk test 2026-12-07: a 1-D clip played on the left speaker only."""
    mono = np.arange(5, dtype=np.float64)
    stereo = to_output_channels(mono, 2)
    assert stereo.shape == (5, 2)
    assert (stereo[:, 0] == mono).all() and (stereo[:, 1] == mono).all()
    assert to_output_channels(mono, 1).shape == (5, 1)


async def test_end_deletes_the_clips() -> None:
    audio = FakeAudio()
    async with Client(server(Rig(), audio)) as c:
        sid = (await record(c, seconds=4))["session_id"]
        ended = await call(c, "end_voice_check", {"session_id": sid})
        err = await call_error(c, "play_clip", {"session_id": sid})
    assert ended["saved"] == []
    assert "unknown_session" in err
    assert audio.played == []


async def test_keep_saves_wav_to_the_named_folder(tmp_path: Path) -> None:
    async with Client(server(Rig(), FakeAudio())) as c:
        sid = (await record(c, seconds=4))["session_id"]
        ended = await call(
            c, "end_voice_check", {"session_id": sid, "keep": True, "folder": str(tmp_path)}
        )
    [saved] = [p for p in ended["saved"] if p.endswith("-channel1-baseline.wav")]
    assert Path(saved).parent == tmp_path
    assert Path(saved).stat().st_size > 4 * af.RATE


async def test_keep_needs_an_existing_folder(tmp_path: Path) -> None:
    async with Client(server(Rig(), FakeAudio())) as c:
        sid = (await record(c, seconds=4))["session_id"]
        err = await call_error(
            c,
            "end_voice_check",
            {"session_id": sid, "keep": True, "folder": str(tmp_path / "nope")},
        )
        still = await call(c, "play_clip", {"session_id": sid})  # nothing was deleted
    assert "no_folder" in err and still["clip"] == "baseline"


async def test_tools_are_absent_without_the_audio_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voicecheck_handlers, "available", lambda: False)
    mgr = DeviceManager(dry_run=True, transport_factory=Rig().factory)
    async with Client(build_server(Settings(), manager=mgr)) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        prompts = {p.name for p in (await c.list_prompts()).prompts}
        status = await call(c, "get_status")
    assert not names & {"record_voice_check", "play_clip", "end_voice_check"}
    assert "check-my-audio" not in prompts
    assert status["voice_check"].startswith("not installed")


async def test_tools_and_prompt_are_listed_with_the_extra() -> None:
    async with Client(server(Rig(), FakeAudio())) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        prompt = await c.get_prompt("check-my-audio", {"channel": "Channel 1"})
    assert {"record_voice_check", "play_clip", "end_voice_check"} <= names
    text = prompt.messages[0].content.text  # type: ignore[union-attr]
    assert "consent=true" in text and "Channel 1" in text and "end_voice_check" in text
    assert "option" in text


async def test_read_only_still_has_the_voice_check() -> None:
    """Recording changes no console state, so RCD_READ_ONLY keeps it."""
    mgr = DeviceManager(dry_run=True, transport_factory=Rig().factory)
    srv = build_server(Settings(read_only=True), manager=mgr, audio_io=FakeAudio())
    async with Client(srv) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert "record_voice_check" in names


# --- pieces ------------------------------------------------------------------------------


def _win(index: int, api: str, channels: int, rate: int) -> InputDevice:
    return InputDevice(index, "Mikrofon (RODECaster Duo Main Multitrack)", channels, rate, api)


def test_windows_picks_wdm_ks_over_directsound() -> None:
    """#131: one entry per host API; DirectSound comes first but carries only 2 live
    inputs (at 44.1 kHz); WDM-KS has all 20 at 48 kHz."""
    entries = [
        _win(1, "Windows DirectSound", 20, 44100),
        _win(2, "Windows WASAPI", 2, 48000),
        _win(3, "Windows WDM-KS", 20, 48000),
    ]
    picked = pick_input(entries)
    assert picked is not None and picked.hostapi == "Windows WDM-KS"


def test_more_inputs_beat_host_api_preference() -> None:
    picked = pick_input([_win(1, "Windows WASAPI", 2, 48000), _win(2, "MME", 20, 48000)])
    assert picked is not None and picked.index == 2


def test_host_api_breaks_a_full_tie() -> None:
    picked = pick_input([_win(1, "MME", 20, 48000), _win(2, "Windows WASAPI", 20, 48000)])
    assert picked is not None and picked.index == 2


def test_mac_single_entry_is_kept() -> None:
    mac = InputDevice(4, "RODECaster Duo Main Multitrack", 20, 48000, "Core Audio")
    assert pick_input([mac]) == mac
    assert pick_input([]) is None


class FakeSounddevice:
    """Just enough of ``sounddevice`` for find_input: a device list that changes
    only when PortAudio is re-initialized (#131)."""

    class PortAudioError(Exception):
        pass

    def __init__(self, before: list[dict[str, Any]], after: list[dict[str, Any]]) -> None:
        self.devices = before
        self.after = after
        self.rescans = 0

    def query_hostapis(self) -> list[dict[str, Any]]:
        return [{"name": "Core Audio"}]

    def query_devices(self) -> list[dict[str, Any]]:
        return self.devices

    def _terminate(self) -> None:
        pass

    def _initialize(self) -> None:
        self.rescans += 1
        self.devices = self.after


def _dev(name: str, inputs: int) -> dict[str, Any]:
    return {"name": name, "max_input_channels": inputs, "default_samplerate": 48000, "hostapi": 0}


def test_find_input_rescans_when_the_console_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """#131: after Multitrack USB is switched on the console re-enumerates; the
    running server must see the new device without a restart."""
    sd = FakeSounddevice(
        before=[_dev("RODECaster Duo Main Stereo", 2)],
        after=[_dev("RODECaster Duo Main Multitrack", 20)],
    )
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    found = io.find_input(capture.DUO_INPUT_DEVICE)
    assert found.channels == 20 and sd.rescans == 1


def test_find_input_does_not_rescan_when_found(monkeypatch: pytest.MonkeyPatch) -> None:
    sd = FakeSounddevice(before=[_dev("RODECaster Duo Main Multitrack", 20)], after=[])
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    assert io.find_input(capture.DUO_INPUT_DEVICE).channels == 20
    assert sd.rescans == 0


@pytest.mark.parametrize(
    ("platform", "where"),
    [
        ("darwin", "System Settings > Sound > Input"),
        ("win32", "Settings > System > Sound > Input"),
        ("linux", "your system's sound settings"),
    ],
)
def test_missing_device_names_this_os_settings(
    monkeypatch: pytest.MonkeyPatch, platform: str, where: str
) -> None:
    monkeypatch.setattr(capture, "_platform", lambda: platform)
    sd = FakeSounddevice(before=[], after=[])
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    with pytest.raises(AudioDeviceError, match=re.escape(where)):
        io.find_input(capture.DUO_INPUT_DEVICE)
    assert sd.rescans == 1


class RecordingSounddevice(FakeSounddevice):
    """FakeSounddevice that can record: ``fail_on`` lists device indexes whose
    stream won't open (paInvalidDevice), as with a stale index or a busy WDM-KS
    input (#132)."""

    def __init__(
        self, before: list[dict[str, Any]], after: list[dict[str, Any]], fail_on: set[int]
    ) -> None:
        super().__init__(before, after)
        self.fail_on = fail_on
        self.opened: list[int] = []

    def rec(self, frames: int, *, samplerate: int, channels: int, device: int, dtype: str) -> Any:
        import numpy as np

        self.opened.append(device)
        if device in self.fail_on:
            raise self.PortAudioError(
                "Error opening InputStream: Invalid device [PaErrorCode -9996]", -9996
            )
        return np.zeros((frames, channels), dtype=np.float32)

    def wait(self) -> None:
        pass


MULTI = "RODECaster Duo Main Multitrack"


def test_stale_index_is_rescanned_and_retried(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The console re-enumerated (Multitrack Off, then Post-fader): the old index
    no longer opens, the same device now has another index."""
    sd = RecordingSounddevice(
        before=[_dev(MULTI, 20)], after=[_dev("Speakers", 0), _dev(MULTI, 20)], fail_on={0}
    )
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    device = io.find_input(capture.DUO_INPUT_DEVICE)
    frames = io.record(device, 0.01)
    assert frames.shape[1] == 20
    assert sd.opened == [0, 1] and sd.rescans == 1
    assert "retrying on input 1" in caplog.text


def test_busy_input_on_windows_names_the_other_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """#132: NVIDIA Broadcast held the WDM-KS input; the hint used to point at
    microphone privacy instead."""
    monkeypatch.setattr(capture, "_platform", lambda: "win32")
    sd = RecordingSounddevice(before=[_dev(MULTI, 20)], after=[_dev(MULTI, 20)], fail_on={0})
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    device = io.find_input(capture.DUO_INPUT_DEVICE)
    with pytest.raises(AudioDeviceError) as err:
        io.record(device, 0.01)
    text = str(err.value)
    assert "-9996" in text
    assert "Another program is probably using the console's input" in text
    assert "NVIDIA Broadcast" in text and "Settings > System > Sound > Input" in text
    assert sd.opened == [0, 0] and sd.rescans == 1


def test_no_retry_on_a_differently_shaped_entry(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The caller already chose the track column and rate from the first entry."""
    monkeypatch.setattr(capture, "_platform", lambda: "darwin")
    sd = RecordingSounddevice(before=[_dev(MULTI, 20)], after=[_dev(MULTI, 2)], fail_on={0})
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    device = io.find_input(capture.DUO_INPUT_DEVICE)
    with pytest.raises(AudioDeviceError, match="Another program may be using"):
        io.record(device, 0.01)
    assert sd.opened == [0]
    assert "not retrying" in caplog.text


def test_other_errors_keep_the_permission_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "_platform", lambda: "darwin")

    class Denied(RecordingSounddevice):
        def rec(self, *a: Any, **k: Any) -> Any:
            raise self.PortAudioError("Internal PortAudio error [PaErrorCode -9986]", -9986)

    sd = Denied(before=[_dev(MULTI, 20)], after=[], fail_on=set())
    io = capture.SoundDeviceIO()
    monkeypatch.setattr(io, "_sd", lambda: sd)
    device = io.find_input(capture.DUO_INPUT_DEVICE)
    with pytest.raises(AudioDeviceError, match="Privacy & Security > Microphone"):
        io.record(device, 0.01)
    assert sd.rescans == 0


def test_duo_track_layout() -> None:
    assert strip_track(DeviceModel.DUO, 1).column == 2
    assert strip_track(DeviceModel.DUO, 1).confirmed
    assert strip_track(DeviceModel.DUO, 9).column == 18
    assert not strip_track(DeviceModel.DUO, 2).confirmed


@pytest.mark.parametrize(("model", "channel"), [(DeviceModel.PRO2, 1), (DeviceModel.DUO, 10)])
def test_unmapped_tracks_are_refused(model: DeviceModel, channel: int) -> None:
    with pytest.raises(TrackNotMappedError):
        strip_track(model, channel)


def test_sessions_expire_when_idle() -> None:
    now = [0.0]
    store = SessionStore(clock=lambda: now[0])
    store.create(1, af.RATE, {"baseline": np.zeros(10)})
    now[0] = IDLE_TIMEOUT_S - 1
    assert len(store) == 1
    now[0] = 2 * IDLE_TIMEOUT_S
    assert len(store) == 0


def test_channel_reads_firmware_and_mapped_values() -> None:
    from rodecaster_mcp.protocol import juce_var as jv

    rig = Rig()
    rig.root.children[26].properties["hpfFrequency"] = jv.VDouble.of(0.527046)
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    ident, strip, processing, values = mgr.read(
        lambda tree: voicecheck_handlers._channel(tree, "Channel 1")
    )
    assert (ident.model, ident.firmware, strip.number) == (DeviceModel.DUO, "1.7.7", 1)
    assert values["hpfFrequency"] == pytest.approx(0.527046)
    assert values["compressorGain"] == 0.0
    assert "compressor" in processing


async def test_record_returns_options_and_previews_play() -> None:
    quiet = af.speech_like(level_dbfs=-30.0, low_boost_db=8.0)
    audio = FakeAudio(voice=quiet)
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=8)
        ids = [o["id"] for o in out["options"]]
        played = await call(c, "play_clip", {"session_id": out["session_id"], "clip": ids[0]})
        err = await call_error(
            c, "play_clip", {"session_id": out["session_id"], "clip": "option-9"}
        )
    assert ids[:2] == ["option-1", "option-2"] and out["options"][0]["kind"] == "smallest"
    one = out["options"][0]
    assert {"level", "noise", "tone", "effects"} <= set(one["grades_after"])
    assert any(h.startswith("Input gain") for h in one["by_hand"])
    assert out["no_options_reason"] is None
    assert played["clip"] == "option-1"
    samples, _ = audio.played[0]
    assert not np.array_equal(samples, np.resize(quiet, len(samples)))  # the preview, not the take
    assert "unknown_clip" in err and "baseline" in err and "option-1" in err


async def test_silence_gives_no_options() -> None:
    audio = FakeAudio(voice=np.zeros(8 * af.RATE))
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=5)
    assert out["options"] == [] and "no measurable speech" in out["no_options_reason"]


async def test_keep_saves_every_clip(tmp_path: Path) -> None:
    audio = FakeAudio(voice=af.speech_like(level_dbfs=-30.0, low_boost_db=8.0))
    async with Client(server(Rig(), audio)) as c:
        out = await record(c, seconds=4)
        ended = await call(
            c,
            "end_voice_check",
            {"session_id": out["session_id"], "keep": True, "folder": str(tmp_path)},
        )
    names = sorted(Path(p).name.split("-channel1-")[1] for p in ended["saved"])
    assert names == sorted(["baseline.wav"] + [f"{o['id']}.wav" for o in out["options"]])


async def test_prompt_relays_turn_on_and_map_status() -> None:
    async with Client(server(Rig(), FakeAudio())) as c:
        prompt = await c.get_prompt("check-my-audio", {})
        tools = {t.name: t for t in (await c.list_tools()).tools}
    text = prompt.messages[0].content.text  # type: ignore[union-attr]
    assert "turn_on" in text and "map_status" in text and "fit" in text
    doc = tools["record_voice_check"].description or ""
    assert "three options" in doc and "play_clip" in doc


def test_audio_extra_check_includes_scipy() -> None:
    assert "scipy" in voicecheck_handlers.AUDIO_MODULES
