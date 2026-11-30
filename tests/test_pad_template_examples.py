"""The example pad templates in docs/specs/pad-templates/ keep the CC0-only policy (#85).

They are documentation, not package data, but they make licence claims, so a
test holds them to the spec: every shareable sound is CC0 with a Freesound
source page, or it is an explicit placeholder.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

TEMPLATES = Path(__file__).resolve().parent.parent / "docs/specs/pad-templates"
FILES = sorted(TEMPLATES.glob("*.yaml"))
CC0_URL = "http://creativecommons.org/publicdomain/zero/1.0/"
FREESOUND_PAGE = re.compile(r"^https://freesound\.org/people/[^/]+/sounds/\d+/$")
MIXER_MODES = {"censor", "trash_talk", "fade_in_out", "back_channel", "ducking"}


def load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


def test_there_are_five_examples() -> None:
    assert len(FILES) == 5


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_template_shape(path: Path) -> None:
    t = load(path)
    assert t["format"] == "rodecaster-pad-template" and t["format_version"] == 0
    assert t["id"] == path.stem or "snapshot" in path.stem
    assert set(t["models"]) <= {"duo", "pro2"}
    pads = t["pads"]
    slots = [p["pad"] for p in pads]
    assert len(slots) == len(set(slots)), "one entry per pad"
    assert all(1 <= s <= 6 for s in slots), "fits one Duo bank (6 pads)"
    for p in pads:
        assert p["type"] in {"sound", "mixer", "unsupported"}
        if "colour_index" in p:
            assert 0 <= p["colour_index"] <= 11
        if p["type"] == "mixer":
            assert p["mixer_mode"] in MIXER_MODES
            assert p["trigger"] in {"momentary", "latching"}
            assert "sound" not in p, "a Mixer pad needs no file"


@pytest.mark.parametrize(
    "path", [p for p in FILES if "snapshot" not in p.stem], ids=lambda p: p.stem
)
def test_shareable_sounds_are_cc0_or_placeholders(path: Path) -> None:
    for p in load(path)["pads"]:
        if p["type"] != "sound":
            continue
        s = p["sound"]
        if s.get("placeholder"):
            assert s["want"] and "source_url" not in s and "license" not in s
            continue
        assert FREESOUND_PAGE.match(s["source_url"]), s["source_url"]
        assert s["license"] == "CC0-1.0" and s["license_url"] == CC0_URL
        assert str(s["license_checked"]) == "2026-11-29"
        assert s["author"] and s["title"]
        assert s["format"] in {"wav", "mp3"}
        assert s["sha256"] is None, "pinned only from a real download"


def test_snapshot_is_not_shareable() -> None:
    snap = load(TEMPLATES / "snapshot-your-own.yaml")
    assert snap["shareable"] is False
    for p in snap["pads"]:
        if p["type"] == "sound":
            assert p["sound"]["license"] != "CC0-1.0"
