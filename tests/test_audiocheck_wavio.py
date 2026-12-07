"""WAV read/write for the voice check (#95)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from rodecaster_mcp.audiocheck.wavio import read_wav, write_wav


def _write_raw(path: Path, data: bytes, *, width: int, channels: int, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(data)


def test_round_trip_16_bit(tmp_path: Path) -> None:
    x = np.sin(np.linspace(0, 20, 4800)) * 0.5
    write_wav(tmp_path / "a.wav", x, 48000)
    y, rate = read_wav(tmp_path / "a.wav")
    assert rate == 48000
    assert np.max(np.abs(y - x)) < 1e-4


def test_write_clips_out_of_range(tmp_path: Path) -> None:
    write_wav(tmp_path / "a.wav", np.array([2.0, -2.0]), 8000)
    y, _ = read_wav(tmp_path / "a.wav")
    assert y[0] == pytest.approx(32767 / 32768)
    assert y[1] == pytest.approx(-32767 / 32768)


def test_24_bit_sign_extension(tmp_path: Path) -> None:
    # +half scale, -half scale, most negative
    data = bytes([0x00, 0x00, 0x40, 0x00, 0x00, 0xC0, 0x00, 0x00, 0x80])
    _write_raw(tmp_path / "a.wav", data, width=3, channels=1)
    y, _ = read_wav(tmp_path / "a.wav")
    assert list(y) == [0.5, -0.5, -1.0]


def test_8_bit_unsigned(tmp_path: Path) -> None:
    _write_raw(tmp_path / "a.wav", bytes([128, 192, 0]), width=1, channels=1)
    y, _ = read_wav(tmp_path / "a.wav")
    assert list(y) == [0.0, 0.5, -1.0]


def test_stereo_is_mixed_to_mono(tmp_path: Path) -> None:
    left_right = np.array([16384, 0, -16384, -16384], dtype="<i2").tobytes()
    _write_raw(tmp_path / "a.wav", left_right, width=2, channels=2)
    y, _ = read_wav(tmp_path / "a.wav")
    assert list(y) == [0.25, -0.5]


def test_non_pcm_is_a_value_error(tmp_path: Path) -> None:
    (tmp_path / "a.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEjunk")
    with pytest.raises(ValueError, match="PCM WAV"):
        read_wav(tmp_path / "a.wav")


def _three_channel(path: Path) -> None:
    frames = np.array(
        [[16384, 0, -16384], [8192, -8192, 0]], dtype="<i2"
    )  # two frames, three channels
    _write_raw(path, frames.tobytes(), width=2, channels=3)


def test_channel_selects_one_track(tmp_path: Path) -> None:
    _three_channel(tmp_path / "a.wav")
    y, _ = read_wav(tmp_path / "a.wav", channel=1)
    assert list(y) == [0.5, 0.25]
    y, _ = read_wav(tmp_path / "a.wav", channel=3)
    assert list(y) == [-0.5, 0.0]


def test_more_than_two_channels_needs_a_channel(tmp_path: Path) -> None:
    _three_channel(tmp_path / "a.wav")
    with pytest.raises(ValueError, match="3-channel file; pick one track with --channel"):
        read_wav(tmp_path / "a.wav")


def test_channel_out_of_range(tmp_path: Path) -> None:
    _three_channel(tmp_path / "a.wav")
    for bad in (0, 4):
        with pytest.raises(ValueError, match=r"3 channel\(s\)"):
            read_wav(tmp_path / "a.wav", channel=bad)


def test_empty_file_is_a_value_error(tmp_path: Path) -> None:
    (tmp_path / "a.wav").write_bytes(b"")
    with pytest.raises(ValueError, match="PCM WAV"):
        read_wav(tmp_path / "a.wav")
