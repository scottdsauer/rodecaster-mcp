"""Guard: importing the package must not load the HID binding or touch hardware."""

from __future__ import annotations

import pkgutil
import subprocess
import sys

import rodecaster_duo_mcp


def _all_modules() -> list[str]:
    return sorted(
        m.name
        for m in pkgutil.walk_packages(rodecaster_duo_mcp.__path__, prefix="rodecaster_duo_mcp.")
    )


def test_every_module_is_covered() -> None:
    mods = _all_modules()
    for expected in (
        "rodecaster_duo_mcp.transport.hid_transport",
        "rodecaster_duo_mcp.safety.writer",
        "rodecaster_duo_mcp.session",
    ):
        assert expected in mods


def test_import_does_not_load_hid() -> None:
    imports = ", ".join(["rodecaster_duo_mcp", *_all_modules()])
    code = f"import sys, {imports}; assert 'hid' not in sys.modules, 'hid was imported'"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_every_module_imports_cold_on_its_own() -> None:
    # Catches circular imports that only bite when a module is imported first.
    for mod in _all_modules():
        subprocess.run([sys.executable, "-c", f"import {mod}"], check=True)
