"""Server tests via the MCP SDK's in-memory client session. No hardware."""

from __future__ import annotations

import json

import pytest
from mcp.client import Client

from rodecaster_mcp import __version__
from rodecaster_mcp.server import SERVER_NAME, Settings, build_server


async def _call_server_info(settings: Settings) -> tuple[list[str], dict[str, object]]:
    server = build_server(settings)
    async with Client(server) as client:
        tools = await client.list_tools()
        names = [t.name for t in tools.tools]
        result = await client.call_tool("server_info", {})
        assert not result.is_error
        if result.structured_content is not None:
            payload = dict(result.structured_content)
        else:
            text = result.content[0]
            assert text.type == "text"
            payload = json.loads(text.text)
        return names, payload


async def test_server_info_listed_and_shape() -> None:
    names, info = await _call_server_info(Settings())
    assert "server_info" in names
    assert info == {
        "name": SERVER_NAME,
        "version": __version__,
        "dry_run": True,
        "read_only": False,
        "approval": "off",
        "simulated": False,
    }


async def test_read_only_flag_reported() -> None:
    names, info = await _call_server_info(Settings(dry_run=False, read_only=True))
    assert "server_info" in names
    assert not {"mute_channel", "unmute_channel", "set_processing", "set_property"} & set(names)
    assert info["read_only"] is True
    assert info["dry_run"] is False


def test_server_name() -> None:
    assert build_server(Settings()).name == "rodecaster"


def test_settings_defaults_from_empty_env() -> None:
    assert Settings.from_env({}) == Settings(dry_run=True, read_only=False)


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"RCD_DRY_RUN": "0"}, Settings(dry_run=False, read_only=False)),
        ({"RCD_WRITE_TIER": "2"}, Settings(write_tier=2)),
        ({"RCD_WRITE_TIER": ""}, Settings(write_tier=1)),
        ({"RCD_DRY_RUN": "false"}, Settings(dry_run=False, read_only=False)),
        ({"RCD_DRY_RUN": "1"}, Settings(dry_run=True, read_only=False)),
        ({"RCD_READ_ONLY": "1"}, Settings(dry_run=True, read_only=True)),
        ({"RCD_READ_ONLY": "TRUE"}, Settings(dry_run=True, read_only=True)),
        ({"RCD_READ_ONLY": "0"}, Settings(dry_run=True, read_only=False)),
    ],
)
def test_settings_from_env(env: dict[str, str], expected: Settings) -> None:
    assert Settings.from_env(env) == expected


def test_settings_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="RCD_DRY_RUN"):
        Settings.from_env({"RCD_DRY_RUN": "maybe"})


@pytest.mark.parametrize("raw", ["0", "4", "two", "-1"])
def test_settings_rejects_bad_write_tier(raw: str) -> None:
    with pytest.raises(ValueError, match="RCD_WRITE_TIER"):
        Settings.from_env({"RCD_WRITE_TIER": raw})


def test_version() -> None:
    assert __version__ == "0.4.1"
