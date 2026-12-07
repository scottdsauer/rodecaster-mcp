# Snapshot restore and automatic snapshots: design

Status: proposed (2026-12-07), **waiting for Scott's review**. Issue #102.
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
