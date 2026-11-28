Closes #

## What changed

## Devices
- [ ] No hardware involved (mock transport and fixtures only)
- [ ] Duo, run by Scott: firmware ____
- [ ] Pro II, run by Yash: firmware ____

## Safety checklist
- [ ] No report-1 writes; no writes to guessed objIDs or paths
- [ ] Any real write was a first write approved at the desk by that device's owner, or an already-approved property
- [ ] No raw captures committed; new fixtures are sanitized and in `fixtures/<model>-fw<version>/`
- [ ] Touches CLAUDE.md safety rules or `safety/`? Then both Scott and Yash must approve

## Checks
- [ ] `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src` pass
- [ ] Findings written into the repo (protocol docs, PLAN §7 or STATUS.md), not only in a chat
- [ ] Reviewed in my own Claude session (`/code-review`) before asking for review
