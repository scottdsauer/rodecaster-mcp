"""``python -m rodecaster_mcp.audiocheck`` and the report table (#95)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from rodecaster_mcp.audiocheck.__main__ import main
from rodecaster_mcp.audiocheck.wavio import write_wav
from tests import audio_fixtures as af


def test_grades_a_wav_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "voice.wav"
    write_wav(path, af.add_hum(af.good()), af.RATE)
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Voice check: 8.0 s at 48000 Hz")
    assert "| noise | hum | FAIL |" in out
    assert "| level | loudness | PASS |" in out
    assert "Summary: level PASS, noise FAIL, tone PASS, effects PASS" in out


def test_short_file_is_a_clean_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "short.wav"
    write_wav(path, af.good()[: af.RATE // 4], af.RATE)
    assert main([str(path)]) == 2
    assert "need at least" in capsys.readouterr().err


def test_missing_file_is_a_clean_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "nope.wav")]) == 2
    assert "error:" in capsys.readouterr().err


def test_channel_flag_grades_that_track(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "multi.wav"
    voice = np.round(af.good() * 32767.0).astype("<i2")
    frames = np.zeros((voice.size, 3), dtype="<i2")
    frames[:, 1] = voice
    with wave.open(str(path), "wb") as w:
        w.setnchannels(3)
        w.setsampwidth(2)
        w.setframerate(af.RATE)
        w.writeframes(frames.tobytes())
    assert main([str(path)]) == 2
    assert "--channel" in capsys.readouterr().err
    assert main([str(path), "--channel", "2"]) == 0
    assert "| level | loudness | PASS |" in capsys.readouterr().out
