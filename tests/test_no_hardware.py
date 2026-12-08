"""Guard: importing the package must not load the HID binding or touch hardware."""

from __future__ import annotations

import pkgutil
import subprocess
import sys

import rodecaster_mcp


def _all_modules() -> list[str]:
    return sorted(
        m.name for m in pkgutil.walk_packages(rodecaster_mcp.__path__, prefix="rodecaster_mcp.")
    )


def test_every_module_is_covered() -> None:
    mods = _all_modules()
    for expected in (
        "rodecaster_mcp.transport.hid_transport",
        "rodecaster_mcp.safety.writer",
        "rodecaster_mcp.session",
    ):
        assert expected in mods


def test_import_does_not_load_hid() -> None:
    imports = ", ".join(["rodecaster_mcp", *_all_modules()])
    code = (
        f"import sys, {imports}; assert 'hid' not in sys.modules, 'hid was imported'; "
        "assert 'sounddevice' not in sys.modules, 'sounddevice (PortAudio) was imported'"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_every_module_imports_cold_on_its_own() -> None:
    # Catches circular imports that only bite when a module is imported first.
    for mod in _all_modules():
        subprocess.run([sys.executable, "-c", f"import {mod}"], check=True)


def test_server_does_not_load_audio_deps() -> None:
    # The voice check's numpy/pyloudnorm are an optional extra (#95): the server
    # must start on a base install that doesn't have them.
    code = (
        "import sys, rodecaster_mcp.server; "
        "assert not {'numpy', 'scipy', 'pyloudnorm', 'sounddevice'} & set(sys.modules), "
        "'audio deps imported'"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_building_the_server_does_not_load_audio_deps() -> None:
    # Registering the voice check tools checks for the extra without importing it.
    code = (
        "import sys; from rodecaster_mcp.server import Settings, build_server; "
        "build_server(Settings()); "
        "assert not {'numpy', 'scipy', 'pyloudnorm', 'sounddevice'} & set(sys.modules), "
        "'audio deps imported'"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
