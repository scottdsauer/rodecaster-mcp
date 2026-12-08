"""One voice check's clips, held in memory only (voice check, #95).

Privacy (spec): clips are never sent anywhere and never written to disk unless
the user asks (``keep``). They are dropped by ``end``, after
:data:`IDLE_TIMEOUT_S` without use, or when the server exits.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from rodecaster_mcp.audiocheck.wavio import write_wav

IDLE_TIMEOUT_S: Final = 30 * 60
CLIPS: Final = ("baseline",)
"""Clips a session holds in phase 2. Options and previews come in phase 3."""


class UnknownSessionError(KeyError):
    def __str__(self) -> str:
        return (
            f"no voice check session {self.args[0]!r} (sessions end after 30 minutes "
            "idle, or when ended); record a new one"
        )


@dataclass
class VoiceSession:
    id: str
    channel: int
    rate: int
    clips: dict[str, NDArray[np.float64]]
    last_used: float = field(default=0.0)


class SessionStore:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: dict[str, VoiceSession] = {}

    def create(self, channel: int, rate: int, baseline: NDArray[np.float64]) -> VoiceSession:
        with self._lock:
            self._expire()
            s = VoiceSession(
                "vc-" + secrets.token_hex(4), channel, rate, {"baseline": baseline}, self._clock()
            )
            self._sessions[s.id] = s
            return s

    def get(self, session_id: str) -> VoiceSession:
        with self._lock:
            self._expire()
            s = self._sessions.get(session_id)
            if s is None:
                raise UnknownSessionError(session_id)
            s.last_used = self._clock()
            return s

    def end(self, session_id: str, keep_dir: Path | None = None) -> list[Path]:
        """Drop the session; with ``keep_dir``, first save its clips there as WAV."""
        s = self.get(session_id)
        saved: list[Path] = []
        if keep_dir is not None:
            for name in s.clips:
                path = keep_dir / f"{s.id}-channel{s.channel}-{name}.wav"
                if path.exists():
                    raise FileExistsError(f"{path} already exists; nothing was saved")
                saved.append(path)
            for path, clip in zip(saved, s.clips.values(), strict=True):
                write_wav(path, clip, s.rate)
        with self._lock:
            self._sessions.pop(session_id, None)
        return saved

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    def __len__(self) -> int:
        with self._lock:
            self._expire()
            return len(self._sessions)

    def _expire(self) -> None:
        now = self._clock()
        for sid in [k for k, s in self._sessions.items() if now - s.last_used > IDLE_TIMEOUT_S]:
            del self._sessions[sid]
