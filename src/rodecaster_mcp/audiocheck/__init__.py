"""Voice check ("Check my audio", #95).

Record a voice clip through the console, measure it, grade it per category and
(later phases) offer setting options. Design:
``docs/specs/2026-12-07-voice-check-design.md``.

Needs the optional ``audio`` extra (``pip install rodecaster-mcp[audio]``).
Nothing outside this package imports it, so the base install never loads
numpy.
"""
