# Console checkup: design

Status: proposed (2026-11-27). Phase 4c in PLAN.md. Owner: Scott; rule
citations and Pro II rule tests can be shared with Yash.

## Goal

When someone connects this MCP server to their RØDECaster, the assistant can
examine how the console is configured, flag problems and best-practice gaps
for *their* setup, and help fix them, one confirmed change at a time.

## Decisions

1. **Audit, then confirm each fix.** The checkup itself is read-only. A fix is
   applied only after the user agrees in chat, one at a time or an explicit
   list ("apply 2 and 4"). There is no batch auto-tune.
2. **Rules in code, plus labeled assistant tips.** Findings come from a
   versioned, tested rule set; each rule cites its source. The assistant may
   add its own suggestions, but must label them as its opinion, not as
   checkup findings.
3. **A short setup profile, never stored.** The assistant asks for (or is
   given) the show type and per-channel use; it is passed with each checkup
   call.
4. **No new write path.** A fix is either a call to an existing write tool
   (`mute_channel`, `unmute_channel`, `set_processing`, `resync`) or manual
   instructions. All existing safety applies unchanged: allowlist, dry-run
   default, per-(model, firmware) verification and owner approval (CLAUDE.md
   rule 8), post-write resync + diff.

## MCP surface

### Tool `run_checkup` (read-only)

Input: `profile: CheckupProfile` (optional; without it only profile-free rules
run, and the report says which rules were skipped and why).

Output: `CheckupReport`:

| Field | Meaning |
|---|---|
| `device` | model, firmware, firmware_tested (as in `get_status`) |
| `stale` | whether the tree was stale (the engine resyncs first if it can) |
| `profile_used` | echo of the profile, or null |
| `findings` | list of `Finding`, ordered blocker → warning → tip |
| `skipped` | rules not run, each with the reason (no profile, wrong model, pending a hardware check) |
| `rules_version` | rule-set version string, so reports can be compared |

`Finding`:

| Field | Meaning |
|---|---|
| `id` | stable finding id within the report, e.g. `F1` |
| `rule` | rule id, e.g. `in-use-channel-muted` |
| `severity` | `blocker` (will ruin a recording), `warning`, `tip` |
| `title` | one line, user-facing |
| `evidence` | the settings that triggered it: `[{path, node_type, property, value}]`, secrets redacted as elsewhere |
| `why` | plain-language reason |
| `source` | citation (document + section, or "console behaviour: H3") |
| `fix` | `{kind: "tool", tool, args}` or `{kind: "manual", steps: [...]}` |
| `fix_status` | for tool fixes: `live` (verified on this model + firmware), `dry_run_only` (server in dry-run), or `needs_owner_approval` (not yet verified here) |

`fix_status` is computed from the same checks the writer uses
(`AllowEntry.verified_for`, dry-run setting), so the report never promises a
change the server would refuse.

### Prompt `console-checkup`

Guides the assistant:

1. If no profile was given, ask: show type, which channels are in use and by
   whom, mic type per channel (dynamic / condenser / other / unknown).
2. Call `run_checkup`. If not connected, report and stop.
3. Present findings grouped by severity, with `why`, `source` and `fix_status`.
   Label any extra suggestions of your own as opinion.
4. For each tool fix the user approves, call the named tool with the given
   args, then report the outcome (sent and verified, dry-run, or refused and
   why). Never apply a fix without an explicit yes. For manual fixes, give the
   steps.
5. Offer to re-run the checkup at the end.

## Setup profile

```
CheckupProfile:
  show_type: solo | interview | call_in | streaming | other
  channels: [ChannelUse]        # channels not listed are "unknown", not "unused"
ChannelUse:
  channel: "Channel N"          # same naming as list_channels
  in_use: bool
  who: str | null               # free text, for the report only
  mic_type: dynamic | condenser | other | unknown
```

"Not listed" means unknown, so profile-dependent rules never fire on a
channel the user didn't describe.

## Code layout

```
src/rodecaster_mcp/checkup/
  profile.py   CheckupProfile / ChannelUse (pydantic)
  rules.py     Rule dataclass + the rule functions
  engine.py    run_checkup(tree, profile, writer_settings) -> CheckupReport
```

A rule:

```python
@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: Severity
    why: str
    source: str              # required, non-empty: no rule merges without it
    models: frozenset[DeviceModel]   # where it may run
    needs_profile: bool
    pending: str | None      # e.g. "H8": rule is defined but skipped until the check passes
    check: Callable[[CheckContext], list[RawFinding]]
```

Rules only read the tree (via `StateTree`, `discover_layout`, `domain`
helpers such as `wire_is_muted`). They never call the writer.

## First rule set

| Rule id | Sev | Needs profile | Fix |
|---|---|---|---|
| `in-use-channel-muted` | blocker | yes | `unmute_channel` |
| `strip-live-without-source` | warning | no | `mute_channel` |
| `unused-channel-live` | warning | yes | `mute_channel` |
| `processing-bypassed` (blocks enabled but `channelBypassProcessing` on) | warning | no | `set_processing(bypass_processing, off)` |
| `firmware-untested` | warning | no | manual (note in report) |
| `tree-stale` | warning | no | `resync` |
| `voice-mic-hpf-off` | tip | yes | `set_processing(hpf, on)` |
| `voice-effect-on-in-use-channel` (robot, pitch shift, distortion) | tip | yes | manual (effects writes are tier 3) |
| `in-use-source-muted-in-recording-mix` | blocker | yes | pending H7/H8 (bus labels unverified) |

Rules with an audio-practice claim (`voice-mic-hpf-off`) need a citation from
RØDE documentation before merge; rules about console state cite the hardware
check or protocol doc that established the behaviour.

## Error handling

- Not connected: the tool raises the usual "console is not available" error;
  the prompt reports it and stops.
- Unknown model: run only model-independent rules; list the rest in `skipped`.
- Stale tree: resync once; if still stale, return findings with `stale: true`.
- A rule that raises is reported in `skipped` with the error, never aborts the
  checkup.

## Testing

- Each rule: a small hand-built tree that triggers it and one that doesn't.
- Engine: both fixtures (`duo-fw1.7.7`, and `pro2-fw*` once #8 lands) produce
  a stable report (snapshot of rule ids + severities).
- `fix_status` matches the writer: a tool fix marked `live` is accepted by the
  writer with the default approval hook; `needs_owner_approval` is refused.
- MCP: `run_checkup` and `console-checkup` listed; prompt text references
  explicit confirmation before each fix.
- No test touches hardware (rule unchanged).

## Out of scope (for now)

- Batch apply, saved profiles, scheduled checkups.
- Level, gain or fader recommendations (faders and gain knobs are physical).
- Settings outside the allowlist (phantom power, routing writes): manual
  instructions only.
- Pro II-specific rules until the Pro II fixture and P-H3 land.

## Implementation notes (2026-11-29, #25)

Where the engine differs from the text above:

- `fix_status` has a fourth value, `unavailable`, with `status_reason`: the
  server is read-only, the property isn't allowlisted or is above
  `RCD_WRITE_TIER`, or the model refuses real writes. The other three values
  are as specified.
- The report adds `resynced` (the checkup resynced a stale tree first) and
  `rules_run`, so an empty `findings` list can't be mistaken for a clean bill
  of health when few rules ran.
- `Rule.source` is split: `kb_id` (a best-practice entry, which supplies `why`
  and the citation) or `source` plus `why` for console-behaviour rules. A
  finding's `source` is `{kind, citation, kb_id, url}`.
- Evidence values of mute bools read `muted` / `unmuted` (rule 4).
- A rule runs on an unidentified console only if its `models` include
  `DeviceModel.UNKNOWN`.
- `advice` (addendum, decision 7) ships with the engine: entries for the model
  and show type whose rule didn't run.

## Addendum (2026-11-29): RØDE best-practice knowledge base and advisories

Status: proposed. Builds on
[RODE-MANUAL-BEST-PRACTICES.md](../research/RODE-MANUAL-BEST-PRACTICES.md),
the research notes on the RØDECaster Pro II and Duo user guides.

### Goal

Users get RØDE's recommendations automatically: in the checkup report and
when a command would create a problem. They shouldn't depend on the
assistant remembering or finding a document.

### Decisions

5. **One knowledge base, shipped as data.** The guides' recommendations live in
   `src/rodecaster_mcp/checkup/best_practices.yaml`. The research markdown is the
   human-readable view of the same entries, under the same IDs (G1, M1, R2…).
6. **Rules cite entries by ID.** A rule's `source` is a knowledge-base ID, not
   free text. The engine fills `why` and the citation from the entry, so each
   finding carries RØDE's reasoning with no extra call. This replaces the
   free-text `source` on the `Rule` dataclass and meets the citation requirement
   in #23.
7. **The checkup also returns advice it can't check.** Entries with no rule
   (start headphones low, media rated at least 100 MB/s, etc.) come back in a
   new `advice` list on `CheckupReport`, filtered by model and profile.
8. **Write-time advisories, never blocks.** Before a mutating tool sends (or
   dry-runs) a write, the engine runs the rules against the projected tree, which
   is the current tree with the write applied in memory. Any finding that isn't
   also present in the current tree is returned as `advisories` in the tool
   result. Advisories never refuse a write; safety stays in `safety/`, unchanged.
9. **Paraphrase only.** The knowledge base holds our own summaries plus links to
   RØDE's pages, never copied manual text.

### Knowledge-base entry

```yaml
- id: R2
  title: Use mix-minus on any USB or Bluetooth output used for a call
  summary: >-
    Callers hear everything except their own input, so they don't hear a
    delayed echo of themselves. On by default for USB Chat and USB 2, not USB 1.
  severity: warning            # blocker | warning | tip | info
  models: [duo, pro2]          # where the advice applies
  profile: {show_type: [call_in, interview, streaming]}   # omit = always
  source:
    guide: pro2                # pro2 | duo | both
    page: Setting Up USB Connections
    heading: Mix-minus for the USB Outputs
    url: https://rode.com/en-us/user-guides/rodecaster-pro-ii/a-guide-to-setting-up-usb-connections-on-the-rodecaster-pro-ii
  rule: call-output-not-mix-minus    # null = advice only
  pending: null                # e.g. "Q1" while an open question blocks the rule
```

Loaded once at import into frozen pydantic models; a malformed file fails at
startup and in tests, not mid-checkup.

### MCP surface changes

| Where | Change |
|---|---|
| `Finding` | add `kb_id`; `source` becomes `{guide, page, heading, url}` (or a hardware check id for console-behaviour rules) |
| `CheckupReport` | add `advice: [{kb_id, title, summary, source}]` and `kb_version` |
| Mutating tool results | add `advisories: [Finding]` (empty when nothing new) |
| Resource `rodecaster://best-practices/{model}` | the entries that apply to that model, as JSON |
| Server instructions | one line: findings and advisories cite RØDE's guides; the resource lists all entries |
| Prompt `console-checkup` | present `advice` after findings; relay `advisories` before asking the user to confirm a write |
| Prompt `podcast-preflight` | call `run_checkup` (show-type profile) instead of hand-walking the tree |

### Projected-tree check

- `StateTree.with_write(path, prop, value)` returns a copy with that write
  applied, plus any documented side effects, for example the linked-cell
  `mixMute` cascade of a strip mute (rule 4, #33). It never touches the device.
- Advisories = `rules(projected) − rules(current)`, matched by `(rule, evidence paths)`.
- Rules that need a profile only run when the tool call passes one; most writes
  won't, so mostly profile-free rules fire at write time. That's intended: no
  guessing about the user's setup.
- Cost: one in-memory rules pass per write; the rule set is small and the tree
  is already loaded.

### Code layout

```
src/rodecaster_mcp/checkup/
  best_practices.yaml   knowledge base (data)
  kb.py                 load + validate; KbEntry models; kb_version
  advisories.py         projected-tree diff for mutating tools
```

### Testing

- Each knowledge-base entry: valid schema, a reachable `url` format, `models`
  non-empty. Every `rule:` names a registered rule, and every registered
  rule with an audio-practice claim names an entry (no orphans either way).
- The research markdown and YAML list the same IDs (a test compares them), so
  the two can't drift.
- `advice` filtering: per model and per profile, snapshot on both fixtures.
- Advisories: a hand-built tree where a write introduces a finding (e.g.
  enabling the gate on the pads strip once Q1 is resolved), one where it doesn't,
  and one where the write *clears* a finding (no advisory).
- Mutating tools return `advisories` in dry-run and live mode alike; the
  writer's accept/refuse decision is identical with and without the advisory
  pass.
- No hardware (rule unchanged).

### Rollout

1. KB file, loader, ID-sync test, resource. Can land before the engine (#25).
   **Done** (`scott/best-practices-kb`): `url` is optional and defaults to the
   asked model's guide front page; `kb_version` is a content hash; until the
   engine exists, `rule:` names are checked against the research doc's mapping
   table instead of a rule registry.
2. Rules cite KB IDs; `advice` in the report (with #25, #23, #26).
3. Write-time advisories on `mute_channel`, `unmute_channel`, `set_processing`.
4. Prompt updates (#27).

Open questions Q1–Q5 in the research doc gate the matching rules via
`pending`; the entries still ship as advice.
