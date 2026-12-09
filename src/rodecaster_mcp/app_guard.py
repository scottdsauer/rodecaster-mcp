"""Refuse to use the console while the RØDECaster App is running (rule 7, #32).

macOS does not make the vendor HID interface exclusive: hidapi lets this server
and the RØDECaster App open the console at the same time, but they can't share
it. At the desk on 2026-11-27 (H15, DUO-PROTOCOL §8.9), while this server was
connected, the app's changes never reached the console and the app hung at
"Synchronizing device". So the server checks for the app's process before it
opens the console, before every write, and (at most every
:data:`CHECK_INTERVAL_S`) before reads. If the app is running, it releases the
console and stops with a clear message.

The check looks for the app's executable name (``CFBundleExecutable``) with
``pgrep -x``. On Windows there is no ``pgrep``, so it asks ``tasklist`` for the
image ``<name>.exe`` instead (``RODECaster App.exe``, RODECaster App 2.0.116 on
Windows 11). If the tool is missing, or the platform has no such app, the
check reports nothing and logs that it could not check.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import Final

log = logging.getLogger(__name__)

CONFLICTING_APPS: Final[tuple[str, ...]] = ("RODECaster App",)
"""Process names that hold the console's control interface. ``RODECaster App`` is the
executable of ``/Applications/RODECaster App.app`` (bundle ``com.rode.rodecastercomp``);
on Windows the image is ``RODECaster App.exe``.
RØDE Central (``RODE Central``) is not listed: H15 tested only the RØDECaster App."""

CHECK_INTERVAL_S: Final[float] = 2.0
"""How long a "not running" answer is reused for reads. Opens and writes always re-check."""

APP_RUNNING_MESSAGE: Final[str] = (
    "The RØDECaster App is running, and it can't share the console with this server: "
    "while both are connected the app hangs at 'Synchronizing device' (CLAUDE.md rule 7, "
    "H15). This server has released the console and sent nothing. Quit the RØDECaster "
    "App, then call again."
)

_warned_unavailable = False


def _is_windows() -> bool:
    return sys.platform == "win32"


def _is_running(name: str) -> bool:
    """Whether a process with this executable name is running. Raises if it can't tell."""
    if not _is_windows():
        r = subprocess.run(["pgrep", "-x", name], capture_output=True, timeout=2.0, check=False)
        return r.returncode == 0
    image = f"{name}.exe"
    r = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
        capture_output=True,
        timeout=5.0,
        check=False,
    )
    if r.returncode != 0:
        raise subprocess.SubprocessError(f"tasklist exited with {r.returncode}")
    # tasklist exits 0 either way. A match is a CSV row that starts with the quoted
    # image name; no match is a localized message, so never compare against its text.
    row = f'"{image}",'.casefold()
    lines = r.stdout.decode("ascii", errors="replace").casefold().splitlines()
    return any(line.strip().startswith(row) for line in lines)


def running_conflicting_apps() -> list[str]:
    """Names from :data:`CONFLICTING_APPS` that have a running process."""
    global _warned_unavailable
    found: list[str] = []
    for name in CONFLICTING_APPS:
        try:
            running = _is_running(name)
        except (OSError, subprocess.SubprocessError) as exc:
            if not _warned_unavailable:
                log.warning("cannot check for the RØDECaster App (%s); rule 7 is unguarded", exc)
                _warned_unavailable = True
            return []
        if running:
            found.append(name)
    return found
