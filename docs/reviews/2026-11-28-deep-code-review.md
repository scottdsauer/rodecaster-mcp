# Deep code review of `src/` (2026-11-28)

**Status: complete.** 18 findings: 15 confirmed (most with a mock repro), 3 plausible. Findings 16–18 came from a late sweep. There is also one test flake outside `src/`. Each one is tracked as a GitHub issue. **No code was changed by the review:** the fixes come in later PRs, and the `safety/` ones need both Scott and Yash.

## Why we ran it

After the first approved hardware writes (#14), Scott asked for an honest look at
how much of this project is our own work, and whether the Python is as good as it
could be: correct, simple, efficient. The README comparison (#43) answered the
first question. This review answers the second, for the whole of `src/`, not one
PR's diff.

## What was run

- **Tool:** Claude Code `/code-review max src/`. This is the deepest local review
  level: a team of about 10 reviewer subagents, each looking at the whole source
  tree from a different angle, followed by a pass that verifies and de-duplicates
  their findings.
- **Angles:**
  - a line-by-line scan;
  - a cross-file tracer that follows callers across modules;
  - efficiency;
  - altitude: is the design at the right level;
  - CLAUDE.md conventions and safety rules;
  - others the skill assigns.
- **Scope:** `src/rodecaster_duo_mcp/`, about 6,400 lines, at `main` `170966b`. Tests (about 6,500 lines) were run as a baseline and
  passed, 717 of them, but they were not the review target.
- **Constraints given to the reviewers:**
  - review only, with no edits;
  - never open the hardware (rule 7);
  - findings that touch `safety/` or the CLAUDE.md rules get flagged separately,
    because fixes there need both Scott and Yash.

## Investment

This was a deliberate spend, beyond the usual per-PR `/code-review`:

- It ran long enough to hit the Claude usage limit **twice** on 2026-11-28. Each
  time the agents' work was saved and resumed, not restarted.
- Scott bought extra usage credits to let it finish.
- The `max` level was chosen over the cheaper `high` because this is the first
  whole-codebase review. Earlier reviews (`docs/research/REVIEW-PR1.md` and the
  per-PR reviews) each covered one PR.

The cloud multi-agent level (`/code-review ultra`) is billed separately, and only
Scott can start it. It was not used here.

## Findings

Ranked most severe first. "Write path" marks the six confirmed findings where a
real write that was already sent can be reported as refused or as not applied:
the console changed, but the AI is told it didn't.

**How they were verified:** every candidate was voted on by reading the code and
by running or writing a mock repro. That covers `MockTransport` and
`SimulatedDevice` with the sanitized fixtures, and no hardware. The verifier and
sweep agents hit the usage limit, so the review's coordinator cast those votes
and ran the sweep itself, following the skill's fallback.

| # | Sev | Verdict | Finding | Where | Issue |
|---|---|---|---|---|---|
| 1 | high | confirmed | Strip mute on a source outside the first MIX run is sent, then reported as refused | `safety/allowlist.py:145` | #45 |
| 2 | high | confirmed | Recording or pad playback makes every real write fail verification (storageVolumeState, padProgress not volatile) | `safety/verify.py:36` | #46 |
| 3 | high | confirmed | Failures after the frame is sent are reported as 'refused' / 'console not available' | `handlers.py:439` | #47 |
| 4 | high | confirmed | Rule 7: nothing detects a running RØDECaster App | `transport/hid_transport.py:202` | #32 |
| 5 | medium | confirmed | Channel name '-1' resolves to Channel 1 | `domain/channels.py:119` | #48 |
| 6 | medium | confirmed | Mute cascade ignores mixLink (rule 4) | `safety/allowlist.py:167` | #33 |
| 7 | medium | confirmed | verify_write never checks declared cascade cells that didn't change | `safety/verify.py:93` | #49 |
| 8 | medium | confirmed | resync() reconnect-once retries a SyncTimeoutError (console held elsewhere) | `device.py:238` | #50 |
| 9 | medium | plausible | session.send_approved enforces no dry-run, model or approval check | `session.py:272` | #51 |
| 10 | medium | confirmed | Changes made while released or after a reconnect are never published to subscribers | `device.py:170` | #52 |
| 11 | medium | confirmed | read() reconnect-once misses the race where the poller already dropped the session (#34 fix) | `device.py:195` | #53 |
| 12 | medium | confirmed | select_device can open the secondary-port interface (only interface 9 is safe) | `transport/hid_transport.py:108` | #54 |
| 13 | low | plausible | detect_model: unknown boardType + 'duo' in name is classified as a Duo | `model/capabilities.py:81` | #55 |
| 14 | low | plausible | Reader thread start failure leaves the HID handle open and undrained (rule 3) | `transport/hid_transport.py:220` | #56 |
| 15 | low | confirmed | Legacy-protocol approval form lacks the code and target on the field | `server.py:363` | #57 |

### Details

**1. Strip mute on a source outside the first MIX run is sent, then reported as refused** (#45, high, confirmed)

- _strip_mute admits strips whose source row is outside the addressable MIX rows, where _strip_mute_cascade declares no cascade, so a real mute or unmute is sent with no approval and then always fails verification.
- [CONFIRMED, mock repro; raised by 7 of 10 angles] On Scott's Duo fw 1.7.7, Channel 2 = CHANNEL[27] carries source 19 (Wireless), whose row lives in MIX run 380, outside the first run (layout.sources = 12). The validator only refuses `source.value < 0`, while the cascade returns () for `not 0 <= source.value < layout.sources` (line 165). channelOutputMute has been verified_on (DUO, '1.7.7') since c206727, so with RCD_DRY_RUN=0, mute_channel('Channel 2') needs no approval. The frame is sent, the console mutes the guest and cascades 12 cells in MIX[380..392], verify_write flags all 12 as unexpected, and the tool returns 'write refused [verification_failed]'. The dry run beforehand says it 'would send 1 report(s)' with expected_side_effects []. get_routing already refuses source 19 as unaddressable; the validator should apply the same check, which also covers an unrecognised MIX layout (sources == 0).

**2. Recording or pad playback makes every real write fail verification (storageVolumeState, padProgress not volatile)** (#46, high, confirmed)

- VOLATILE omits STORAGEVOLUME.storageVolumeState and PAD.padProgress, which H18 found changing on their own, so every real write made while recording or while a pad plays is sent and then fails verification.
- [CONFIRMED, mock repro] DUO-PROTOCOL §8.6/§8.7: storageVolumeState is pushed at about 2 Hz while recording and padProgress at about 20 Hz while a pad plays; the doc itself says 'L5 should treat at least padProgress and storageVolumeState as volatile'. The verification resync lands about 0.4 s after the pre-send copy, so the diff shows storageVolumeState changed. It matches no VOLATILE pattern and counts as `unexpected`. Repro: a real mute_channel('Channel 1') during a simulated recording returns 'write refused [verification_failed] ... property_changed at (13, 0) storageVolumeState' while the console's CHANNEL[26].channelOutputMute is True. Muting during a live recording, the main use case, can never verify.

**3. Failures after the frame is sent are reported as 'refused' / 'console not available'** (#47, high, confirmed)

- Failures that happen after the frame is already on the wire are reported as if nothing was sent: WriteVerificationError becomes 'write refused [verification_failed]', and a TransportError or SyncTimeoutError from the verification resync becomes 'console not available' through write_txn (device.py:224-226).
- [CONFIRMED, mock repros from 4 angles] SafeWriter raises WriteVerificationError only after `self.session.send_approved(...)` and `self.session.resync()` (writer.py:223-227), yet _write maps it to `ToolError(f"write refused [verification_failed]: {exc}")`. If the verification resync instead times out or the reader dies, write_txn's `except (TransportError, SessionNotReadyError)` drops the session and returns 'The RØDECaster console is not available: no full sync within ... Call the tool again to reconnect'. Repro: an unmute of a muted Channel 1 whose verification resync times out leaves the console at channelOutputMute=False (live mic) while the tool says the console was unavailable. Findings 1 and 2 make the 'refused' path routine. The model then tells the user the guest is still muted. There is no WriteOutcome with sent=True, verified=False.

**4. Rule 7: nothing detects a running RØDECaster App** (#32, high, confirmed)

- CLAUDE.md rule 7 is not enforced: nothing in src/ detects a running RØDECaster App, and the only 'busy' check is an OSError from open_path, which H15 showed macOS never raises.
- [CONFIRMED in code; tracked as open issue #32] CLAUDE.md rule 7: 'macOS does **not** enforce this ... never open the console while the RØDECaster App is running; detect it and stop with a clear message (#32).' `dev.open_path(info.path)` succeeds while the App holds the console, and the first get_status or list_channels (even with RCD_READ_ONLY=1) sends session-open. Per H15, the App's changes then stop reaching the console and the App hangs at 'Synchronizing device'. Three texts still assume the pre-H15 exclusivity: the module docstring ('on macOS hidapi seizes the device'), device.py:12-14, and the get_status tool text sent to the model ('held by the RØDECaster App, connected is false and error says why'). A second server process can also open the console at the same time.

**5. Channel name '-1' resolves to Channel 1** (#48, medium, confirmed)

- The channel-name regex accepts the '-' separator with no prefix, so '-1' or 'channel -1' resolves to Channel 1 instead of being refused.
- [CONFIRMED] `_NAME = re.compile(r"^(?:channel|strip|ch)?[\s_-]*(\d+)$")`: `_NAME.match('-1').group(1) == '1'`, and likewise 'channel -1' -> 1 and ' - 2 ' -> 2. Suppose an agent calls mute_channel('-1'), meaning 'last strip' or echoing list_channels' 'input_source -1 = unassigned'. That mutes Mic 1, and with RCD_DRY_RUN=0 on Duo 1.7.7 the real mute needs no approval. The separator should only be accepted after a prefix, as in 'channel-1'.

**6. Mute cascade ignores mixLink (rule 4)** (#33, medium, confirmed)

- _strip_mute_cascade declares every bus cell of the source row and never reads mixLink, contradicting rule 4's 'only the cells with mixLink: true' (#33).
- [CONFIRMED, mock repro; open issue #33] `return tuple((layout.mix_cell(source.value, bus), "mixMute", value) for bus in range(layout.mixes_per_source))`. On Scott's Duo, source 9 (Channel 5) has an unlinked bus-9 cell, MIX[181]. A real mute of that strip reports 13 expected_side_effects (handlers.py:448, 490) although the console changes 12. If the unlinked cell does change during the verify window, verify_write (verify.py:93-95) files it as `expected`, so the write verifies OK where rule 4 says it must fail. Repro with MIX[59] unlinked: verified=True, with cell 59 declared and flipped.

**7. verify_write never checks declared cascade cells that didn't change** (#49, medium, confirmed)

- verify_write checks only those declared cascade cells that appear in the diff. A declared cell that never took the declared value is never flagged, so a strip mute whose whole cascade failed still verifies.
- [CONFIRMED, mock repro] The loop `for d in diff_trees(before, after): ... if key in cascade:` inspects only cells that changed. The module docstring says cascade cells 'must take the declared value', and DUO-PROTOCOL §6 says the resync diff 'must show exactly those cells with the written value'. Repro: a SimulatedDevice that applies channelOutputMute but none of the 13 mixMute cells returns 'Sent, then verified by resync + diff', verified=True. The owners rely on this check before adding a verified_on key. The correct check is that every declared cell holds the declared value after the resync, which also passes for cells that already held it. It depends on fixing finding 6 first, or the unlinked cells would fail it falsely.

**8. resync() reconnect-once retries a SyncTimeoutError (console held elsewhere)** (#50, medium, confirmed)

- resync()'s reconnect-once (459667c) also catches SyncTimeoutError, the symptom of the console being held elsewhere, so a timed-out resync closes and reopens the HID device and sends session-open again instead of stopping.
- [CONFIRMED, mock repro] `except TransportError as exc:` also matches SyncTimeoutError (session.py:62), whose own message tells the user to check that the RØDECaster App is not running. Repro with a console that stops answering session-open: transport opens go 1 -> 2, session-opens sent go 1 -> 3, reconnects=1, and the call still ends in the same error. Before 459667c it stopped at the first timeout. With the App connected (#32, H15), every extra session-open takes the console back from it.

**9. session.send_approved enforces no dry-run, model or approval check** (#51, medium, plausible)

- send_approved, the only method that writes property frames, enforces none of dry-run, REAL_WRITE_MODELS, owner approval or verification, and DeviceSession.dry_run (line 86) is never read, so any gate-issued ApprovedWrite works as a real-send token.
- [PLAUSIBLE: no in-tree caller does this today; mock repro exists] With DeviceManager(dry_run=True), take the WriteResult.approved from a DRY-RUN write, or ApprovalRequiredError.approved from an unverified write, and pass it to the public `writer.session.send_approved(approved, writer.gate)`. It re-runs only the gate, and the gate is caller-supplied, so not even the tier is pinned. Then it sends: the SimulatedDevice received the hpfOn frame while session.dry_run was True. device.py's docstring says the outbound path is reachable only through the writer's dry-run and approval checks. scripts/desk_watch.py builds DeviceSession(transport, dry_run=True) as if that flag protected it. The first second caller (a Phase 3 script, a checkup tool) would bypass rule 8 and the Pro II block.

**10. Changes made while released or after a reconnect are never published to subscribers** (#52, medium, confirmed)

- _ensure re-baselines the subscription snapshot from the fresh tree on every (re)connect, so changes made while the console was released, or while the session was dead, are never published to resource subscribers.
- [CONFIRMED, mock repros from 2 angles] `self._snap = _Snapshot(session, tree.generation, *_fingerprint(tree))` makes the new tree the baseline. Repro: list_channels, then release_device, then Channel 1 is muted in the RØDE app. The next list_channels reconnects and shows muted=True, but poll_changes() returns [], then and on every later poll. After a #34 auto-reconnect nothing is published at all, not even STATE_URI. Related gaps: release itself publishes nothing, a poll failure publishes only STATE_URI, and a stale flip never publishes PROTOCOL_URI although _protocol includes `stale` (device.py:316). Subscribers keep showing the old mute state.

**11. read() reconnect-once misses the race where the poller already dropped the session (#34 fix)** (#53, medium, confirmed)

- read()'s reconnect-once retries only when _fail returns True, but _fail also returns False when the 100 ms poller has already dropped the dead session. So the #34 fix fails in the common race, and the reconnect counters stay at zero.
- [CONFIRMED, mock repros] `if self._session is not session: return False` covers both 'released by the user' and 'already dropped by poll_changes'. Repro, with the poller running between _ensure and the pump: 'read FAILED: The RØDECaster console is not available: this device session was closed Call the tool again to reconnect.', reconnects=0, and the next call works. When the poller wins outright, _ensure reconnects silently, so after exactly the #34 incident get_status reports reconnects=0 and last_reconnect_reason=None. write_txn's pre-send pump failure, where provably nothing was sent, is never retried either.

**12. select_device can open the secondary-port interface (only interface 9 is safe)** (#54, medium, confirmed)

- select_device accepts any single VID 0x19F7 / usage page 0xFF00 interface with 'rodecaster' in its product name. Interface 9 is only a tie-breaker, used only with two or more candidates, so on a console connected through its secondary USB port the 'mute' interface is opened and sent session-open.
- [CONFIRMED selection; effect on hardware PLAUSIBLE] Prior art O (PRIOR-ART-NOTES §1) warns that the Pro II's secondary-port PID 0x0026 exposes a second 0xFF00 interface on interface 3, with product 'RØDECaster Pro II'. X refuses it ('connect via the main USB-C port'), and the plan (PRIOR-ART-NOTES, around lines 483-485) required interface 9 and secondary-port rejection. Repro: select_device([{... 'usage': 2, 'interface_number': 3, 'product_string': 'RØDECaster Pro II', 'path': b'/dev/secondary'}]) returns /dev/secondary. DeviceSession.open then writes the report-3 session-open to an interface nobody has verified, against the spirit of rule 2. Usage is also tried before interface 9, and found.setdefault keeps only the first-enumerated collection per path, so with both ports connected the wrong interface can win.

**13. detect_model: unknown boardType + 'duo' in name is classified as a Duo** (#55, low, plausible)

- detect_model falls back to a 'duo' substring match on systemName even when boardType is present but unrecognised, so an unknown board can be classified as a Duo and inherit the Duo's verified_on keys.
- [PLAUSIBLE, latent; mock repro] With boardType=VInt(2), systemName 'RØDECaster Duo II' and firmware '1.7.7', `elif system_name is not None: ... if "duo" in lowered:` returns model DUO. REAL_WRITE_MODELS then admits it, and verified_for((DUO, '1.7.7')) is True for channelOutputMute and hpfOn. A real write therefore goes out without the default refuse_unverified hook ever being asked; the finder's repro sent hpfOn. The module itself says 'A wrong guess is worse than no guess', so an explicit but unknown boardType should give UNKNOWN.

**14. Reader thread start failure leaves the HID handle open and undrained (rule 3)** (#56, low, plausible)

- If the reader thread fails to start, open() leaves the handle open with no reader. The cleanup close() raises on thread.join() before it closes the handle, so the handle stays open and undrained for the life of the process (rule 3).
- [PLAUSIBLE, needs a thread-start failure] `self._dev = dev` and `self._reader_done = False` are set before `self._thread.start()`. Suppose start() raises RuntimeError("can't start new thread"). _ensure then calls session.close() -> HidTransport.close(), where `thread.join(timeout=...)` on the unstarted thread raises 'cannot join thread before it is started' (verified) before `dev.close()` runs, and _ensure swallows that with log.exception. The handle stays open with nothing draining reports 2/4; under rule 3 the console's controls freeze. The next open() sees `_reader_done` False and orphans that handle. Because open() checks `_orphan` only before its recovery close() (lines 189-195), not after, it then opens a second handle. The orphaned handle is never closed, and later reconnects fail with 'a previous HID handle is still held by a hung reader thread'.

**15. Legacy-protocol approval form lacks the code and target on the field** (#57, low, confirmed)

- The legacy-protocol approval path elicits with the bare ApprovalForm schema, so the confirmation code and the target are missing from the form field; only the >= 2026-07-28 path applies approval_schema().
- [CONFIRMED; fails closed] `result = await ctx.elicit(message, appr.ApprovalForm)`: the field reads only 'Type the 4-digit confirmation code shown above to send this write'. approval_summary's docstring says the code must also be on the field, because a client was seen at the desk showing the fields but not the message (7e80c7d), and the test covers only the modern path. Take a client that negotiates an older protocol and renders only the fields. The owner sees no code and no 'CHANNEL[..].prop old -> new' text, so a first real write either can never be approved or is approved without seeing the target.

### Late sweep addendum

The sweep agent reported after the main list. Its findings were re-run as mock
repros against the code as it stood after #59.

| # | Sev | Verdict | Finding | Where | Issue |
|---|---|---|---|---|---|
| 16 | medium | confirmed | Verification error can leak network addresses when child indexes shift | `safety/writer.py:115` | #63 |
| 17 | medium | confirmed | An intact full sync can be discarded after a timed-out partial (resync stalls) | `session.py:193` | #64 |
| 18 | low | confirmed | `set_property` hint sends bus mutes to `mute_channel` (mutes the whole strip) | `handlers.py:594` | #65 |
| – | – | confirmed | `test_hid_framing` round-trip property can fail at random (`bytes(251)+03 00 00 00 04`) | `tests/test_hid_framing.py:242` | #66 |

- **16.** Redaction in the "write NOT verified" message uses the node type at
  each path in the post-write tree. If a child is added during verification
  (for example, a Wi-Fi scan result), PROXY's index shifts and `proxyAddress`
  prints in clear text; NETWORK and SIP addresses can leak the same way. This is
  a hole in the earlier P5-H1 redaction fix.
- **17.** The integrity baseline is taken before a timed-out partial message is
  dropped. The next full sync is then discarded as damaged, and `resync` stalls
  for about 10 s and reconnects.
- **18.** The hint for MIX/OUTPUT mutes is misleading: `mute_channel` mutes the
  whole strip on every bus, the recording mix included.

## Fix log

| PR | Fixes | Status |
|---|---|---|
| #59 | #45, #46, #47, #48 | merged 2026-11-28 (owner merge; Yash to review post-merge) |
| #60 | #33, #49 | merged 2026-11-28 (owner merge) |
| #61 | #32 | merged 2026-11-28 (owner merge) |
| #62 | #50, #54, #55 | merged 2026-11-28 (owner merge) |
| #67 | #63 | merged 2026-11-28 (owner merge) |

### Real but lower value (no issues filed)

- `-0.0` written over `0.0` passes the gate and isn't treated as a no-op. The
  console probably ignores it, so verification fails after the approval is spent
  (tier 3 only).
- `StateTree.copy()` drops `stale_reason`. Only `scripts/desk_watch.py` calls it.
- The dry-run message re-derives the writer's approval decision without the
  polarity check. It can't disagree with the writer today.
- The outbound stager isn't reset across close and reopen, and it passes
  non-report-3 writes through unchecked. Neither can happen today.
- Overlong digit strings crash channel lookup. The clock check in
  `session.py:77` compares bound methods with `is`.
- **Efficiency:** a `rodecaster://state` read takes about 51 ms under the session
  lock, because `is_secret` isn't cached, and every real write makes a deepcopy.
  This is the only measurable speed-up the review found.
- **Duplication:** the deny walk, the frame encoding (3 copies), the env flags
  and the approval-code check.

### What it says about the code

- **The main pattern:** a mute that needs no approval on Duo 1.7.7 can be sent and
  then reported as refused. That happens on a channel whose source is outside the
  first MIX run (Scott's Channel 2, Wireless), and during any recording or pad
  playback (#45, #46, #47).
  - The console is never put at risk: the write does what was asked.
  - But the AI is told otherwise, so it tells the user the wrong thing.
  - Until these are fixed, keep `RCD_DRY_RUN=1` on the everyday server.
- **The write check can be too lenient** (#49, #33): a mute whose cascade never
  happened still verifies. Fix this before adding any more `verified_on` keys.
- **The reconnect added in #39 has two gaps:**
  - it retries when the console is held by the RØDECaster App (#50);
  - it misses a common race with the change poller (#53).
- **The framing, the lock order and the write transaction's exits were checked
  and found correct.**
- As expected, there are no large speed gains in the Python.

## What we expect, and don't

Measurements taken the same day (README, "Performance") show that the server
adds about 1 ms per tool call and takes about 17 ms to decode a full state dump.
So big speed wins from the Python are **not** expected. What a user waits for is
the model and the USB full sync. The value of this review is mainly correctness,
simplicity, and catching safety-relevant edge cases.
