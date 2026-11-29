"""Guards for the MCP Registry listing (server.json). No hardware.

The registry rejects a publish (as "PyPI package not found") when server.json's
version doesn't match the PyPI release, or when the PyPI README lacks the
``mcp-name:`` ownership marker. These tests catch both before a release.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from rodecaster_mcp import __version__

ROOT = Path(__file__).resolve().parent.parent
SERVER_JSON = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _pypi_package() -> dict[str, object]:
    pkgs = [p for p in SERVER_JSON["packages"] if p["registryType"] == "pypi"]
    assert len(pkgs) == 1
    return pkgs[0]


def test_versions_match_package() -> None:
    assert SERVER_JSON["version"] == __version__
    assert _pypi_package()["version"] == __version__


def test_identifier_matches_distribution_name() -> None:
    assert _pypi_package()["identifier"] == PYPROJECT["project"]["name"]


def test_readme_has_ownership_marker() -> None:
    readme = (ROOT / PYPROJECT["project"]["readme"]).read_text(encoding="utf-8")
    assert f"<!-- mcp-name: {SERVER_JSON['name']} -->" in readme


def test_description_within_registry_limit() -> None:
    assert len(SERVER_JSON["description"]) <= 100


def test_documented_env_flags_exist() -> None:
    src = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py"))
    for env in _pypi_package()["environmentVariables"]:  # type: ignore[attr-defined]
        assert env["name"] in src
