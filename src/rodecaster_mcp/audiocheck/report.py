"""Plain-text grade table for a voice check (voice check, #95)."""

from __future__ import annotations

from collections.abc import Sequence

from rodecaster_mcp.audiocheck.analyze import Measurements
from rodecaster_mcp.audiocheck.grade import CategoryGrade

_MARK = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skipped": "----"}


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def format_report(m: Measurements, grades: Sequence[CategoryGrade]) -> str:
    lines = [
        f"Voice check: {m.duration_s:.1f} s at {m.rate} Hz",
        "",
        "| Category | Check | Grade | Value | Target | Note |",
        "|---|---|---|---|---|---|",
    ]
    for cat in grades:
        for c in cat.checks:
            value = "" if c.value is None else f"{c.value:.1f} {c.unit}".strip()
            cells = (cat.category, c.id, _MARK[c.grade], value, c.target, c.message)
            lines.append("| " + " | ".join(_cell(x) for x in cells) + " |")
    lines.append("")
    summary = ", ".join(f"{cat.category} {_MARK[cat.grade]}" for cat in grades)
    lines.append(f"Summary: {summary}")
    return "\n".join(lines)
