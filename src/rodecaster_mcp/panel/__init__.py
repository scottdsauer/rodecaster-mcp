"""The live panel (#117 phase 2): a read-only view of the console and of what
Claude did and why, for a simulated or a real console.

- :mod:`.viewmodel`: the only data the panel ever sees (explicitly mapped fields).
- :mod:`.hub`: thread-safe event hub (state, changes, activity, snapshots, approvals).
- :mod:`.recorder`: saves a simulator session as JSON lines (``RCD_RECORD``).
- :mod:`.host`: local HTTP + SSE server for the panel (127.0.0.1, token, read-only).

Event contract: ``docs/panel-events.md``.
"""
