"""The registered checkup rule set, in report order within a severity."""

from __future__ import annotations

from rodecaster_mcp.checkup import console_rules
from rodecaster_mcp.checkup.rules import Rule

RULES: tuple[Rule, ...] = console_rules.RULES
"""Console-state rules (#26). Audio-practice rules (#23) join here."""
