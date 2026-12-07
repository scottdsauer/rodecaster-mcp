"""Direct tests of the report table (#95)."""

from __future__ import annotations

from rodecaster_mcp.audiocheck.analyze import analyze
from rodecaster_mcp.audiocheck.grade import CategoryGrade, Check
from rodecaster_mcp.audiocheck.report import format_report
from tests import audio_fixtures as af


def _grades(*checks: Check) -> tuple[CategoryGrade, ...]:
    return (CategoryGrade("level", checks),)


def test_pipes_and_newlines_stay_in_one_cell() -> None:
    m = analyze(af.good(), af.RATE)
    check = Check("a|b", "warn", -20.0, "LUFS", "x | y", "one | two\nthree")
    out = format_report(m, _grades(check))
    row = next(line for line in out.splitlines() if "WARN" in line and "level" in line)
    assert "a\\|b" in row and "x \\| y" in row and "one \\| two three" in row
    assert row.replace("\\|", "").count("|") == 7
    assert "WARN" in row


def test_skipped_renders_as_dashes() -> None:
    m = analyze(af.good(), af.RATE)
    out = format_report(m, _grades(Check("echo", "skipped", None, "", "n/a", "Skipped.")))
    assert "| ---- |" in out
