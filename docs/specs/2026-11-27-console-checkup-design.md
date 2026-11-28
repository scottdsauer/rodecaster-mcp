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
src/rodecaster_duo_mcp/checkup/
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
