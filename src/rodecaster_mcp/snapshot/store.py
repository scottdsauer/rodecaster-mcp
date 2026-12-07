"""Local snapshot storage (#102).

One JSON file per snapshot in a private directory (mode 0700, files 0600).
Snapshots never leave this machine and never go in the repo. The directory is
``$RCD_SNAPSHOT_DIR``, else ``$XDG_STATE_HOME/rodecaster-mcp/snapshots``, else
``~/.local/state/rodecaster-mcp/snapshots``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from rodecaster_mcp.snapshot.capture import AUTO_PREFIX, Snapshot

ENV_SNAPSHOT_DIR: Final = "RCD_SNAPSHOT_DIR"
_ID: Final = re.compile(r"^[0-9]{8}-[0-9]{6}(-[a-z0-9-]+)?$")


class SnapshotNotFoundError(LookupError):
    """No snapshot with that id."""


class SnapshotUnreadableError(ValueError):
    """The snapshot file exists but can't be parsed."""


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
        if not _ID.fullmatch(snapshot_id):
            raise SnapshotNotFoundError(f"no snapshot {snapshot_id!r}")
        return self.directory / f"{snapshot_id}.json"

    def save(self, snapshot: Snapshot) -> Path:
        """Write the snapshot; a second one with the same id gets a ``-2`` suffix.

        The file is written to a private temp file, then published with a hard
        link, which fails instead of overwriting if another save won the race.
        The directory is made private (0700) only if this call created it.
        """
        created = not self.directory.exists()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if created:
            os.chmod(self.directory, 0o700)
        fd, tmp = tempfile.mkstemp(dir=self.directory, prefix=".snapshot-", suffix=".tmp")
        try:
            n = 1
            while True:
                snap = (
                    snapshot
                    if n == 1
                    else Snapshot(**{**snapshot.__dict__, "id": f"{snapshot.id}-{n}"})
                )
                with open(fd, "w", encoding="utf-8", closefd=False) as f:
                    f.seek(0)
                    f.truncate()
                    json.dump(snap.to_json(), f)
                path = self._path(snap.id)
                try:
                    os.link(tmp, path)
                except FileExistsError:
                    n += 1
                    continue
                return path
        finally:
            os.close(fd)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)

    def load(self, snapshot_id: str) -> Snapshot:
        path = self._path(snapshot_id)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise SnapshotNotFoundError(f"no snapshot {snapshot_id!r}") from exc
        try:
            return Snapshot.from_json(json.loads(text))
        except (ValueError, KeyError, TypeError) as exc:
            raise SnapshotUnreadableError(f"snapshot {snapshot_id!r} is unreadable: {exc}") from exc

    def list(self) -> list[Snapshot]:
        """Every readable snapshot, newest first. Unreadable files are skipped."""
        if not self.directory.is_dir():
            return []
        out: list[Snapshot] = []
        for path in self.directory.glob("*.json"):
            try:
                snap = self.load(path.stem)
            except (OSError, LookupError, ValueError):
                continue
            if snap.id == path.stem:  # a renamed file would list an id load() can't find
                out.append(snap)
        return sorted(out, key=lambda s: (s.taken_at, s.id), reverse=True)

    def latest(self) -> Snapshot | None:
        snaps = self.list()
        return snaps[0] if snaps else None

    def latest_user(self) -> Snapshot | None:
        """The newest snapshot the user took (not an ``auto: `` one), if any."""
        for snap in self.list():
            if not (snap.label and snap.label.startswith(AUTO_PREFIX)):
                return snap
        return None

    def prune_auto(self, keep: int) -> int:
        """Delete all but the newest ``keep`` automatic snapshots; return how many went.

        Only snapshots whose label starts with ``auto: `` are touched.
        """
        autos = [s for s in self.list() if s.label and s.label.startswith(AUTO_PREFIX)]
        gone = 0
        for snap in autos[keep:]:
            with contextlib.suppress(FileNotFoundError):
                (self.directory / f"{snap.id}.json").unlink()
                gone += 1
        return gone
