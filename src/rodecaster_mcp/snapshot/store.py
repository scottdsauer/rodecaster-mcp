"""Local snapshot storage (#102).

One JSON file per snapshot in a private directory (mode 0700, files 0600).
Snapshots never leave this machine and never go in the repo. The directory is
``$RCD_SNAPSHOT_DIR``, else ``$XDG_STATE_HOME/rodecaster-mcp/snapshots``, else
``~/.local/state/rodecaster-mcp/snapshots``.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from rodecaster_mcp.snapshot.capture import Snapshot

ENV_SNAPSHOT_DIR: Final = "RCD_SNAPSHOT_DIR"
_ID: Final = re.compile(r"^[0-9]{8}-[0-9]{6}(-[a-z0-9-]+)?$")


class SnapshotNotFoundError(LookupError):
    """No snapshot with that id."""


def default_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if explicit := env.get(ENV_SNAPSHOT_DIR):
        return Path(explicit)
    if state := env.get("XDG_STATE_HOME"):
        return Path(state) / "rodecaster-mcp" / "snapshots"
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    return home / ".local" / "state" / "rodecaster-mcp" / "snapshots"


class SnapshotStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _path(self, snapshot_id: str) -> Path:
        if not _ID.match(snapshot_id):
            raise SnapshotNotFoundError(f"no snapshot {snapshot_id!r}")
        return self.directory / f"{snapshot_id}.json"

    def save(self, snapshot: Snapshot) -> Path:
        """Write the snapshot; a second one in the same second gets a ``-2`` suffix."""
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        snap, n = snapshot, 1
        while self._path(snap.id).exists():
            n += 1
            snap = Snapshot(**{**snapshot.__dict__, "id": f"{snapshot.id}-{n}"})
        path = self._path(snap.id)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(snap.to_json(), f)
        os.replace(tmp, path)
        return path

    def load(self, snapshot_id: str) -> Snapshot:
        path = self._path(snapshot_id)
        try:
            return Snapshot.from_json(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError as exc:
            raise SnapshotNotFoundError(f"no snapshot {snapshot_id!r}") from exc

    def list(self) -> list[Snapshot]:
        """Every readable snapshot, newest first. Unreadable files are skipped."""
        if not self.directory.is_dir():
            return []
        out: list[Snapshot] = []
        for path in self.directory.glob("*.json"):
            try:
                out.append(Snapshot.from_json(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(out, key=lambda s: (s.taken_at, s.id), reverse=True)

    def latest(self) -> Snapshot | None:
        snaps = self.list()
        return snaps[0] if snaps else None
