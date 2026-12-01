"""Load the third-party Duo FW 1.7.4 full-sync fixture (Yeradon, MIT)."""

from __future__ import annotations

import hashlib
import tomllib
from functools import cache
from pathlib import Path
from typing import Any

from rodecaster_mcp.protocol import tcp_frame

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures/third_party/yeradon/duo-fw1.7.4"
FRAME_PATH = FIXTURE_DIR / "full-sync.frame"


@cache
def raw_frame() -> bytes:
    return FRAME_PATH.read_bytes()


@cache
def manifest() -> dict[str, Any]:
    return tomllib.loads((FIXTURE_DIR / "manifest.toml").read_text())


def sha256() -> str:
    return hashlib.sha256(raw_frame()).hexdigest()


@cache
def full_sync_body() -> bytes:
    """The JUCE full-sync change frame (TCP wrapper removed)."""
    return tcp_frame.decode_tcp_frame(raw_frame())


# --- our own structural fixture: Scott's Duo, FW 1.7.7, all values zeroed ---------------

DUO177_DIR = Path(__file__).resolve().parent.parent / "fixtures/duo-fw1.7.7"
DUO177_FRAME = DUO177_DIR / "full-sync-structure.frame"


@cache
def duo177_raw() -> bytes:
    return DUO177_FRAME.read_bytes()


@cache
def duo177_manifest() -> dict[str, Any]:
    return tomllib.loads((DUO177_DIR / "manifest.toml").read_text())


@cache
def duo177_body() -> bytes:
    """The JUCE full-sync body (u32le length prefix checked and removed)."""
    raw = duo177_raw()
    length = int.from_bytes(raw[:4], "little")
    if length != len(raw) - 4:
        raise ValueError(f"{DUO177_FRAME.name}: length prefix {length} != {len(raw) - 4}")
    return raw[4:]


@cache
def duo177_mute_events() -> tuple[dict[str, Any], ...]:
    data = tomllib.loads((DUO177_DIR / "mic1-mute-press.toml").read_text())
    return tuple(data["event"])


# --- our own structural fixture: Yash's Pro II, FW 1.8.0, all values zeroed -------------

PRO2_180_DIR = Path(__file__).resolve().parent.parent / "fixtures/pro2-fw1.8.0"
PRO2_180_FRAME = PRO2_180_DIR / "full-sync-structure.frame"


@cache
def pro2_180_raw() -> bytes:
    return PRO2_180_FRAME.read_bytes()


@cache
def pro2_180_manifest() -> dict[str, Any]:
    return tomllib.loads((PRO2_180_DIR / "manifest.toml").read_text())


@cache
def pro2_180_body() -> bytes:
    """The JUCE full-sync body (u32le length prefix checked and removed)."""
    raw = pro2_180_raw()
    length = int.from_bytes(raw[:4], "little")
    if length != len(raw) - 4:
        raise ValueError(f"{PRO2_180_FRAME.name}: length prefix {length} != {len(raw) - 4}")
    return raw[4:]


@cache
def pro2_180_mute_events() -> tuple[dict[str, Any], ...]:
    data = tomllib.loads((PRO2_180_DIR / "mic1-mute-press.toml").read_text())
    return tuple(data["event"])
