"""Live state model.

- :mod:`.tree`: :class:`~.tree.StateTree`, built from a full sync and kept
  current by deltas; path lookup by node type/index; JSON export.
- :mod:`.diff`: positional tree diff, used for re-sync write verification.
- :mod:`.layout`: counts and bases of the node families (first-run rule).
- :mod:`.capabilities`: model detection from ``SYSTEM.boardType`` / ``systemName``.
- :mod:`.redaction`: which properties are secrets.

The tree is the source of truth for which ``(path, property)`` pairs exist on
this device and firmware; the safety layer refuses writes to anything else.
"""
