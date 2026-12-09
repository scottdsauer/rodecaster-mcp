"""Record a simulator session as JSON lines (#117 phase 2; ``RCD_RECORD``).

Recordings are meant to be published (the website replay), so only simulator
sessions are recorded (spec safety E). The server refuses ``RCD_RECORD``
without ``RCD_SIMULATOR``; as a second line of defense the recorder opens no
file until it sees a ``hello`` with ``simulated: true``, and stops for good on
one that isn't.

**Never overwrites.** MCP hosts restart servers routinely; if the file exists,
the session goes to ``<name>-2.jsonl``, ``-3`` and so on (``written_to``).
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import TextIO

from rodecaster_mcp.panel.hub import EventHub, Subscription

log = logging.getLogger(__name__)


def _free_path(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem}-{n}{path.suffix}")).exists():
        n += 1
    return candidate


class Recorder:
    def __init__(self, hub: EventHub, path: Path) -> None:
        self.hub = hub
        self.path = path
        self.refused = False
        self.written_to: Path | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        sub = self.hub.subscribe()
        self._thread = threading.Thread(
            target=self._run, args=(sub,), name="rodecaster-recorder", daemon=True
        )
        self._thread.start()

    def _open(self) -> TextIO:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.written_to = _free_path(self.path)
        log.info("recording the session to %s", self.written_to)
        return self.written_to.open("x", encoding="utf-8")

    def _run(self, sub: Subscription) -> None:
        buffered: list[str] = []
        f: TextIO | None = None
        try:
            while not self._stop.is_set() or not sub.queue.empty():
                event = sub.get(timeout=0.1)
                if event is None:
                    if sub.dropped.is_set():
                        log.warning("recorder fell behind and was dropped")
                        return
                    continue
                if event["type"] == "hello" and f is None:
                    if event.get("simulated") is not True:
                        self.refused = True
                        log.error("not recording: only simulator sessions are recorded")
                        return
                    f = self._open()
                    f.writelines(buffered)
                    buffered.clear()
                line = json.dumps(event, ensure_ascii=False) + "\n"
                if f is None:
                    buffered.append(line)  # activity before the console connected
                    del buffered[:-1000]
                else:
                    f.write(line)
                    f.flush()
        finally:
            self.hub.unsubscribe(sub)
            if f is not None:
                f.close()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
