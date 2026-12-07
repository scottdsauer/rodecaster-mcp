# Snapshot restore and automatic snapshots: design

Status: approved by Scott (2026-12-07). Questions 1–3: the recommendations. Question 4: sections 1–3 first (shipped, #106); the recovery exception (section 5) is its own rule-change PR for Scott + Yash, built 2026-12-07 with the narrowings listed at the end of section 5 (not yet approved by Yash). Issue #102.
Owner: Scott. Builds on the read-only snapshot tools (#103, #104).

## Goal

Return the console to a saved snapshot: put back every setting the server is
allowed to write, and tell the user exactly which others to change by hand.
Also take a snapshot automatically before the server changes anything, so
there is always a "before" to go back to.

## What restore can do today (the honest limit)

Restore writes only through `SafeWriter`, so it can put back **only
allowlisted properties**. On the Duo 1.7.7 that is 44 properties, 2 of them
hardware-verified (`channelOutputMute`, `hpfOn`). Every other allowlisted
property needs Scott's approval at the desk the first time it is written
(rule 8), exactly as with `set_property` today.

Many real-life changes are **not** on the allowlist. The H21 desk check
changed three things by hand: Channel 1 HPF frequency (allowlisted, tier 3,
unverified), USB 1 Output Post-fader → Pre-fader and Bypass processing (both
not allowlisted). A restore of the pre-H21 snapshot would put back the HPF
(after approval) and list the other two as "change by hand", with the path
on the console screen when known (Settings → Outputs → Multitrack → USB 1
Output). That is the design, not a gap to paper over: no new properties are
allowlisted by this work.

## Design

### 1. `plan_restore(snapshot_id=None)`: read-only

Diffs the snapshot against the live console and sorts every change into:

* **will restore:** a `changed` property on the allowlist whose snapshot value
  passes the gate. Shows `Channel 1 hpfFrequency: 100.1 Hz -> 70.0 Hz`,
  whether it is hardware-verified, and so whether it will ask for approval.
* **follows another restore:** `mixMute` cells that a strip mute in the plan
  will move by itself (the linked cells, rule 4). They are not written
  separately; the strip mute's verification already expects them.
* **change by hand:** anything else: not allowlisted, denylisted, a property
  added or removed, an unmapped MIX run, added or removed nodes (pads,
  recordings). Each with its friendly label and current -> wanted value.
* **refused outright:** a snapshot from a different model, or a diff with
  `structure_changed` (positions may have shifted; restoring by path could hit
  the wrong strip or pad). The plan says why and restores nothing.

Returns a `plan_id`: a hash of (snapshot id, live tree generation, the list
of writes). Read-only; no console writes.

### 2. `restore_snapshot(plan_id)`: mutating

* Registered in `_register_mutating_tools` (skipped under `RCD_READ_ONLY`).
* Refuses if the plan is stale (the console changed since `plan_restore`;
  generation or the recomputed plan differs). The user re-plans.
* Takes an automatic snapshot first (`auto: before restore`), so a restore
  can itself be undone.
* Writes one property at a time through the same path as `set_property`
  (gate, dry-run, approval, send, verify). Order: strip mutes, then strip
  toggles (`*On`), then levels and amounts, then everything else.
* **Stops at the first failure** and reports: done (verified), failed (with
  the SafeWriter message, including "SENT but not verified"), not attempted.
* Dry-run (default) returns the frames that would be sent and changes
  nothing, like every other write.
* One "yes" from the user covers the plan. Per-property owner approval for
  unverified properties still comes from the existing approval hook; restore
  does not weaken rule 8.

### 3. Automatic snapshots before writes

* Before the first real (not dry-run) write in a burst, the server saves a
  snapshot labelled `auto: before <tool>`. A burst ends after 10 minutes with
  no writes, so a session of tweaks gets one snapshot, not twenty.
* Always before `restore_snapshot`.
* Auto snapshots are pruned to the newest 20; labelled snapshots the user
  took are never pruned.
* A failed auto snapshot (disk full, permissions) **blocks the write** with a
  clear message: the whole point is that a "before" always exists.
* Lives in the handlers' write path (`handlers._write`), not in `safety/`,
  so no change to the safety package.

### 4. What does not change

* No new allowlist entries; no change to `safety/` or the safety rules.
* `take_snapshot` / `diff_snapshot` stay read-only.

### 5. Option B: a recovery exception (Scott's proposal, needs Scott + Yash)

Scott (2026-12-07): "If this is a restore, it should be able to break the
rules because you are trying to recover from some type of event."

The strongest form of that argument: rule 2 exists to stop writes to
**guessed** paths and values. A snapshot value is not a guess. The console
itself reported that value, at that path, on this model and firmware. Putting
it back is far closer to undoing a change than to exploring. Limiting
recovery to 44 allowlisted properties makes restore weakest exactly when it's
needed most (after a bad session, a factory reset, a mystery change).

A recovery exception that keeps the rules that prevent damage:

* **Still absolute:** the denylist (reset, erase, firmware, flash, show,
  storage, every `*Request` command property, `systemChannelSelected`), no
  report 1, faders refused, one process at a time. These guard against
  bricking and side effects, and a snapshot value doesn't make them safer.
* **Relaxed for restore only:** a property not on the allowlist may be
  written if (a) it exists at that path in **both** the snapshot and the live
  dump (never creates a property: that is what polluted a tree before),
  (b) the snapshot and the console are the same model **and** firmware,
  (c) the diff has no `structure_changed`, (d) the value has the same type as
  the live one, and (e) it is not a tree-structure or link property (`*Link*`,
  anything that adds or removes nodes).
* **Verified after every write** with the same resync-and-diff check: only the
  target changes, or the write is reported and restore stops.
* **The owner says yes to the recovery list**, which shows every
  non-allowlisted property by name, before anything is sent. A
  non-allowlisted write is still never automatic.
* Dry-run stays the default.

What it still won't do: restore across a firmware update (paths and
meanings can move), or restore pads and recordings that were added or
removed.

**This changes CLAUDE.md rule 2 and `safety/`**, so it needs a PR approved by
both Scott and Yash. Proposal: ship sections 1–3 first (works within the
current rules), and open the rule change as its own PR for Yash.

**As built (2026-12-07), narrower than the list above:**
* Recovery is opt-in per plan (`plan_restore(recovery=true)`); the plan marks
  every recovery write, and the plan id covers that choice.
* Only settings nodes: CHANNEL, MASTERCHANNEL, EFFECTS_PARAMETERS, OUTPUT,
  HEADPHONE, INPUTSOURCE, GUI, MIX. Never SYSTEM (status flags such as
  `usb1Connected`, `badPadDetected`), PLAYER (transport state), RECORDER
  (`requestRecordState` would start a recording) or PHYSICALINTERFACE
  (`onOffSw`). Names matching link, request, state, active, detected,
  connected, progress, position, serial, id, or meters are refused too.
* The owner's approval is the existing 4-digit confirmation code, **once per
  recovery write, every time** (the synthetic entry is never verified). One
  code for the whole list is a possible follow-up.
* Allowlisted properties in a recovery skip the write tier but keep their
  validators (Channel 2's mute, an unmapped source, is still refused).
* The transport's outbound guard (allowlisted names only) gets a single-use
  pass for the exact encoded frame, armed by the session while it holds the
  clearance; the name rules are checked again there.

## Testing

* Unit tests on the mock transport: plan classification (each bucket),
  cascade cells folded into their strip mute, stale-plan refusal, stop at
  first failure, dry-run frames, auto-snapshot timing and pruning, blocked
  write when the auto snapshot can't be saved.
* Desk check on the Duo (Scott): dry-run restore of a real change first;
  then a real restore of Channel 2 mute (already verified); then HPF
  frequency 100 Hz -> 70 Hz as its first real write (rule 8 approval).

## Open questions for Scott

1. **Auto-snapshot cadence:** once per burst (10 minutes idle), as above, or
   before every single write? Recommendation: per burst.
2. **Partial restore:** restore everything the plan lists, or allow picking
   items (`only=[...]`)? Recommendation: everything in v1; picking later if
   wanted.
3. **`structure_changed` diffs:** refuse restore entirely (above), or restore
   only properties on nodes outside the shifted runs? Recommendation: refuse
   in v1.
4. **Recovery exception (section 5):** take it to Yash as a separate
   rule-change PR, after sections 1–3 ship?
