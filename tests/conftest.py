"""Shared test guards. No test may ever reach the real USB HID transport."""

from __future__ import annotations

import pytest

from rodecaster_mcp import app_guard, device
from rodecaster_mcp.transport.base import Transport


def _no_hardware() -> Transport:
    raise AssertionError("a test tried to open the real HID transport; inject a MockTransport")


@pytest.fixture(autouse=True)
def _forbid_real_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device, "default_transport_factory", _no_hardware)


@pytest.fixture(autouse=True)
def _no_rode_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never depend on whether the RØDECaster App runs on the dev machine (#32)."""
    monkeypatch.setattr(app_guard, "running_conflicting_apps", lambda: [])


@pytest.fixture(autouse=True)
def _private_snapshot_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Snapshots (#102) never land in the developer's real state directory."""
    monkeypatch.setenv("RCD_SNAPSHOT_DIR", str(tmp_path_factory.mktemp("snapshots")))
