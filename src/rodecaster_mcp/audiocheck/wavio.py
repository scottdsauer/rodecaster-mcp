"""Read and write PCM WAV files as mono float64 samples in [-1, 1].

Standard library ``wave`` only supports integer PCM, which is all we need:
8-bit (unsigned), 16-, 24- and 32-bit (signed). Mono files are returned as is
and stereo files are averaged. Files with more than two channels are never
averaged: pick one track with ``channel`` (1-based).
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

Samples = NDArray[np.float64]


def read_wav(path: str | Path, channel: int | None = None) -> tuple[Samples, int]:
    """Return ``(mono samples, sample rate)``.

    ``channel`` (1-based) picks one track. Without it, mono is returned as is,
    stereo is averaged, and more than two channels is a ``ValueError``.
    Raises ``ValueError`` on unreadable, empty or non-PCM files.
    """
    try:
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate()
            channels = w.getnchannels()
            width = w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError(f"{path}: not a readable PCM WAV file ({exc})") from exc
    if channel is not None:
        if not 1 <= channel <= channels:
            raise ValueError(f"{path}: no channel {channel}; the file has {channels} channel(s)")
    elif channels > 2:
        raise ValueError(f"{path}: {channels}-channel file; pick one track with --channel")
    data = _decode(raw, width)
    if channels > 1:
        frames = data[: data.size // channels * channels].reshape(-1, channels)
        data = frames[:, channel - 1] if channel is not None else frames.mean(axis=1)
    return data, rate


def write_wav(path: str | Path, samples: Samples, rate: int) -> None:
    """Write mono 16-bit PCM. Samples outside [-1, 1] are clipped."""
    pcm = np.round(np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def _decode(raw: bytes, width: int) -> Samples:
    if width == 1:
        return (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    if width == 2:
        return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v >= 1 << 23, v - (1 << 24), v)
        return v.astype(np.float64) / float(1 << 23)
    if width == 4:
        return np.frombuffer(raw, dtype="<i4").astype(np.float64) / float(1 << 31)
    raise ValueError(f"unsupported sample width: {width} bytes")
