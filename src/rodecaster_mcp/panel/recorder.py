"""Record a simulator session as JSON lines (#117 phase 2; ``RCD_RECORD``).

Recordings are meant to be published (the website replay), so only simulator
sessions are recorded (spec safety E). The server refuses ``RCD_RECORD``
without ``RCD_SIMULATOR``; as a second line of defense the recorder writes
nothing until it sees a ``hello`` with ``simulated: true``, and stops for good
on one that isn't.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from rodecaster_mcp.panel.hub import EventHub

log = logging.getLogger(__name__)


class Recorder:
    def __init__(self, hub: EventHub, path: Path) -> None:
        self.hub = hub
        self.path = path
        self.refused = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        sub = self.hub.subscribe()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(
            target=self._run, args=(sub,), name="rodecaster-recorder", daemon=True
        )
        self._thread.start()

    def _run(self, sub: object) -> None:
        from rodecaster_mcp.panel.hub import Subscription

        assert isinstance(sub, Subscription)
        buffered: list[str] = []
        allowed = False
        try:
            with self.path.open("w", encoding="utf-8") as f:
                while not self._stop.is_set() or not sub.queue.empty():
                    event = sub.get(timeout=0.1)
                    if event is None:
                        if sub.dropped.is_set():
                            log.warning("recorder fell behind and was dropped")
                            return
                        continue
                    if event["type"] == "hello":
                        if event.get("simulated") is not True:
                            self.refused = True
                            log.error("not recording: only simulator sessions are recorded")
                            return
                        allowed = True
                        for line in buffered:
                            f.write(line)
                        buffered.clear()
                    line = json.dumps(event, ensure_ascii=False) + "\n"
                    if allowed:
                        f.write(line)
                        f.flush()
                    else:
                        buffered.append(line)  # activity before the console connected
        finally:
            self.hub.unsubscribe(sub)
            if self.refused:
                self.path.unlink(missing_ok=True)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
