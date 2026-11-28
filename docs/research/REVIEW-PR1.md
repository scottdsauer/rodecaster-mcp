# Independent review: rodecaster-duo-mcp PR #1 (`phase-2-core-library` vs `main`)

Reviewer: independent agent. I did not write this code. No device was opened, `hid` was never imported, and nothing was pushed or commented.
Scope: the full diff `main...phase-2-core-library` (48 files). I read every changed source file in full, plus CLAUDE.md and PRIOR-ART-NOTES §1–§12.

## Test / lint results

| Check | Result |
|---|---|
| `uv run pytest` | **344 passed** in 5.5 s (one pytest-asyncio deprecation warning about `asyncio_default_fixture_loop_scope`) |
| `uv run ruff check` | All checks passed |
| `uv run ruff format --check` | 53 files already formatted |
| `uv run mypy src` | Success: no issues in 31 source files |

I also ran three throwaway scripts against the library, using the mock transport and a fake `hid` module that I wrote. They are in my scratchpad, not the repo. They confirm the findings marked "verified by script" below.

## Summary

| Severity | Count |
|---|---|
| HIGH | 2 |
| MEDIUM | 7 |
| LOW | 11 |

What holds up well:
- **Report 1.** Every path I traced can only emit the constant `MODE_APP_REPORT` on report 1, including the error, retry, resync and close paths. `check_outbound_report` (hid_framing.py:49-74) compares against the constant byte for byte, and `Transport.write` (base.py:39-44) always calls it. Session code never builds report-1 bytes. I found no 0x4D or 0x55 path.
- **The dry-run path never sends.** writer.py:98-104 returns before `send_approved`.
- **The gate's name checks are exact.** Exact dict-key and allowlist matching means that case tricks, Unicode lookalikes and duplicate names cannot reach an allowlisted entry.
- **Mute polarity** is in one function and marked unverified.
- **The 1 MiB cap and `MAX_DEPTH` are enforced.** The fixture round-trips byte for byte.

---

## HIGH

### H-1. Lost, corrupt or undecodable inbound reports never mark the tree stale, so the gate approves writes through a desynced layout (rule 2 bypass)
**Where:** session.py:105-127 (`_handle`), hid_framing.py:179-192 (Reassembler), hid_transport.py:185-187 (`dropped`), gate.py:73-74.

**What happens:** The gate's only protection against a shifted layout is `tree.stale`. That flag is set only when a structural frame is decoded and applied, or a delta's path is missing. Nothing marks the tree stale when any of these happens:
- the transport queue drops reports (`HidTransport.dropped`, hid_transport.py:185-186), or hidapi's own macOS queue drops them, which is invisible to us (notes §4: 30 reports, drop-oldest);
- the Reassembler desyncs (`desyncs`, hid_framing.py:181-183);
- a message fails to decode (`decode_errors`, session.py:114-117: log and `continue`).

The reassembler has no timeout and never checks continuations. If one continuation report is lost, the next message's head (for example a `ChildRemoved`) is silently glued into the previous message as a continuation.

**Verified by script:** I lost one continuation of a 2-report delta, and the device's next message was `ChildRemoved((), 0)`. The result was `stale=False`, `decode_errors=0` (the glued blob even decoded as a delta and was applied), and `SafeWriter.write((2,), "hpfOn", True)` was **approved**. On the device, index 2 is now a different node. If that node lacks `hpfOn`, the firmware creates the property, which is permanent pollution (rule 2; notes §7, "writes … through a stale layout"). Verification afterwards cannot undo it.

**Fix:**
- Mark the tree stale (and refuse writes until a fresh full sync) whenever any of these happens:
  - `transport.dropped` increases;
  - `reassembler.desyncs` or `ignored` increases while a message is in progress;
  - a decode error occurs.
- Make `SafeWriter.write` refuse when any of those counters moved since the last full sync.
- Add a reassembly inactivity timeout (for example, a partial message older than 500 ms leads to reset and stale).
- Consider a sanity check that a head report's declared length is plausible for a delta (most deltas are under 1 report). A head declaring more than about 4 KB outside a requested resync is suspicious.

### H-2. The reader thread can die while the handle stays open, and writes are still accepted (rule 3 freeze risk)
**Where:** hid_transport.py:173-188 (`_reader`), 141-143 (`is_open`), 150-152 (`open` early return), base.py:39-44.

**What happens:**
- `_reader` catches only `OSError`/`ValueError` and then `return`s. Any other exception (`RuntimeError`, `TypeError`, `MemoryError`, a binding bug) kills the thread with only a stderr traceback. `_reader_error` stays `None`, so `read()` returns `None` forever and gives no signal.
- In both cases `self._dev` is still set, so `is_open` is True. `Transport.write` (which checks only `is_open`) still sends.
- `open()` returns early because `is_open` is True, so a reopen cannot recover.

A `session_open` written in this state makes the device push a ~613-report full sync into a handle nobody reads. That is exactly the blocking-write freeze in CLAUDE.md rule 3 and notes §8.

**Verified by script** (fake `hid` module, `read` raising on its 3rd call):
- `RuntimeError`: thread dead, `is_open=True`, `read -> None` (silent), write accepted.
- `OSError`: thread dead, `is_open=True`, `read` raises `TransportError`, write accepted.

**Fix:**
- Catch `Exception` (or `BaseException`, then re-raise) in the loop.
- Retry transient read errors with a short backoff instead of exiting.
- On a fatal error, close the hid handle from the reader thread, so the device is not left subscribed and undrained, and set `_reader_error`.
- Make `is_open` (and therefore `write`) require `self._thread.is_alive()` and `_reader_error is None`.
- Add tests with a fake `hid` module for: the reader starting before `open()` returns, continuous draining, drop-oldest counting, the reader dying (writes refused), and close order.

---

## MEDIUM

### M-1. `ApprovedWrite` is forgeable, `send_approved` does not re-run the gate, and report-3 contents are never checked
**Where:**
- session.py:152-167: only the type and the generation/stale state are checked;
- gate.py:43-51: a plain public frozen dataclass;
- hid_framing.py:70-73: report 3 is checked only for length 256.

**What happens:** The docstring says only `WriteGate.check` produces an `ApprovedWrite`, but anyone can construct one. tests/test_session.py:109 does exactly that with a hand-built `AllowEntry`, and it is sent. Separately, `session.transport.write(<any 256-byte report 3>)` puts arbitrary change frames on the wire, including childAdded, childRemoved and propertyRemoved (notes §7.1 "STRUCTURAL from host: never"). Phase 4 tool code written later can bypass the whole gate without touching anything named `_private`.

**Fix:**
- In `send_approved`, re-run `WriteGate.check` against the current tree (it is cheap), or have the gate issue an unforgeable token (a private sentinel or an HMAC over the request and generation).
- Add an outbound message check in `Transport.write`: reassemble the outbound report-3 stream and refuse anything other than `SESSION_OPEN_BODY` or a decodable `PropertyChanged`.
- As defence in depth, call `check_outbound_report` again inside `HidTransport._write_report`.

### M-2. Allowlisted node types match at any depth: EFFECTS_PARAMETERS inside PADEFFECTS (pad configuration) passes the gate
**Where:** allowlist.py:68-71 (`_first_run`), 221; gate.py:85 (denylist checked on the target node type only); denylist.py:86.

**Verified by script** on the Duo fixture with tier 3: all 7 `EFFECTS_PARAMETERS` nodes at paths `(364, k)` under `PADEFFECTS` pass the gate for reverbOn, echoOn, pitchShiftOn, distortionOn, robotOn and voiceDisguiseOn. `_first_run` passes because each step is run 0 of its own parent. The notes deny pad content and configuration in v1 (SOUNDPADS/PAD), but `PADEFFECTS` is not on the denylist, and ancestors are never checked. The same structural weakness would let a future firmware's nested CHANNEL (for example, inside a SHOW snapshot) through the type-level SHOW deny.

**Fix:**
- Give each `AllowEntry` the parent chain it expects (for example `()` for root-level CHANNEL, `("PHYSICALINTERFACE",)` for PADBUTTON), and refuse other depths.
- Run `deny_reason` on every ancestor type.
- Add `PADEFFECTS` to the denylist.

### M-3. `PADBUTTON.padButtonPressed` (tier 2) has no slot, bank or padType validation, and all 48 PADBUTTONs pass
**Where:** allowlist.py:207-214.

**What happens:** Notes §7.2 asks for:
- only pads whose PAD has a non-empty `padType`;
- always sending the release;
- (§6.3) slot relative to the current bank, 6 per bank.

Notes §5.2 also says "Why there are 48 PADBUTTONs is unknown". The validator is only `_first_run`, so all 48 pass (verified by script). Combined with M-4, a press can be left latched.

**Fix:** Restrict the slot to `0..5` of the current bank. Require the corresponding `SOUNDPADS/PAD.padType` to be non-empty. Do not allow `padButtonPressed` through the generic `SafeWriter.write` at all: it needs a dedicated press-and-release primitive (see M-4).

### M-4. Synchronous resync-and-verify is incompatible with the momentary and trigger entries on the allowlist
**Where:** writer.py:112-118; allowlist.py:198-214.

**What happens:** Every real write blocks on a full resync (about 613 reports) before it returns, and then demands that nothing else changed.
- **`padButtonPressed`:** the 50–100 ms press/release window is unachievable. The pad stays "pressed" for the whole resync. If verification raises `WriteVerificationError`, a caller that treats the error as fatal never sends the release.
- **`requestRecordState`:** the side effect `RECORDER.recordState` changes, and notes §4 says request properties may be reset by the device ("Commands assert Press, and the device resets…"). The write is reported as failed (`unexpected` is non-empty, and/or `value_matches` is false) even when it worked.

**Fix:** Give each `AllowEntry` a verification policy:
- `exact`: today's behaviour;
- `side_effects=[(type, prop)]`: an expected-change list;
- `momentary`: press and release sent back to back, then verify the released state.

Mark trigger entries so the verifier checks the side-effect property instead of the request property.

### M-5. Report 1 is sent by default, against the research recommendation
**Where:** config.py:47-48 (`default=True`), session.py:77-80.

**What happens:** Notes §11.1 says "Never call report 1 unless H1 proves it necessary". PLAN.md:58 says "we never send report 1 at all" if H1 passes. With the current default, the first hardware run sends report 1 unless someone remembers `RCD_SEND_MODE_APP=0`, and it is sent even with `RCD_DRY_RUN=1`. It is 0x4E, so this does not break rule 1. But it is avoidable exposure on the one report ID that can brick the device.

**Fix:** Default `RCD_SEND_MODE_APP` to off. Make H1 try session-open alone first, and turn report 1 on only if the full sync does not arrive.

### M-6. DeviceSession, Reassembler and SafeWriter have no locking; the gate's check-then-act assumes a single thread
**Where:** session.py (whole class), writer.py:92-114.

**What happens:** `pump`, `resync`, `_handle` and the tree mutation are unsynchronised. If Phase 4 calls tools from worker threads, or adds a background pump (which H-1 effectively needs), a concurrent `pump()` can:
- mutate or replace `tree.root` between `gate.check` and `send_approved`. A PropertyChanged delta does not bump the generation, so for example `channelInputSource → -1` after the check is not caught;
- interleave two Reassembler pushes, corrupting framing.

**Fix:** Put one `RLock` on the session that covers pump, resync, gate, send and verify. Document the session as single-owner, or enforce it with a thread-identity assertion.

### M-7. The safety-critical transport behaviour is untested, and one test makes a false claim
**Where:**
- tests/test_transport.py:1-5 ("none starts the reader thread");
- STATUS.md ("reader/write/close paths are untested by design");
- tests/test_juce_var.py:216-220 and tests/test_valuetree_change.py:184-187.

**What is missing:**
- **Rule 3 (always drain) has no test.** Nothing covers: the reader running before `open()` returns, continuous draining while nobody calls `read`, drop-oldest counting, reader death, or the close order.
  - All of these can be tested with a fake `hid` module, as my script showed. "By design" is not a reason to skip them.
- **No test covers desync or drop leading to stale**, because that behaviour does not exist (H-1).
- **The decoder fuzz tests claim** "arbitrary bytes either decode or raise DecodeError; nothing else". The inputs are capped at 64 and 80 bytes, which cannot reach the recursion bug (L-1), so the claim is false for larger inputs.

**Fix:** Add fake-`hid` threaded tests and a stale-on-desync test. Fuzz the decoder with a large-input strategy, or add explicit deep-nesting cases.

---

## LOW

- **L-1. Deep nested arrays raise `RecursionError`, which is not a `DecodeError`.**
  - Where: juce_var.py:288-291 (recursive `r.var()`, no depth cap). `_interpret` (269) and session.py:114 catch only `DecodeError`.
  - Verified by script: a 1.7 KB propertyChanged with 300 nested arrays raises `RecursionError` out of `DeviceSession.pump()`, and `decode_errors` stays 0.
  - Impact: the reader thread is unaffected, so this is not a freeze. But any `SafeWriter.write` or `resync` in progress aborts.
  - Also: hid_framing.py:176-177 raises `DecodeError` for over-long reports outside session.py's `try` (session.py:108).
  - Fix: cap var nesting (for example 16) and raise `DecodeError`. Wrap `reassembler.push` in the same handling, which with H-1's fix marks the tree stale.
- **L-2. `HidTransport.close()` does not take `_write_lock`, and `_write_report` reads `self._dev` without a lock** (hid_transport.py:201-215).
  - A concurrent close can turn a write into `AttributeError`, or close the hidapi handle in the middle of a write (a native use-after-free).
  - If `join(timeout=2.0)` expires, `dev.close()` runs while the reader is inside `dev.read`.
  - Fix: take `_write_lock` in close, and skip `dev.close()` (log loudly) if the thread is still alive.
- **L-3. `pump()` is unbounded** (session.py:129-136). Under a sustained notification stream that arrives faster than decoding, it never returns, and `SafeWriter.write` calls it first. Fix: cap the number of reports or the time per call.
- **L-4. The volatile pattern `("*", "meter*")` also matches `GUI.metering`** (verify.py:27). `GUI.metering` is a UI setting that is present in the fixture per notes §4, not a streaming meter. Fix: scope the pattern to `METER`/`meterLevel*`/`meterPeak*`.
- **L-5. A no-op write verifies as success.** If the target already held the value (verify.py:77-79, `ok` does not require `target_changed`), verification cannot tell "applied" from "the device ignored us" (for example, the session was not open). Fix: have the gate refuse no-op writes, or report them as `noop`.
- **L-6. Denylist `fnmatchcase` patterns are case-sensitive, and the danger-word list has gaps** (denylist.py:99, 156-178).
  - For example, `*Password*` misses `icecastpassword`.
  - Missing danger words: `update`, `restart`, `shutdown`, `wipe`, `clear`, `ota`, `dfu`, `beta`, `boot`, `unpair`.
  - Not exploitable today, because the allowlist is exact. It only matters once the allowlist grows. Fix: lowercase both sides and add the words.
- **L-7. `MUTE_POLARITY_HARDWARE_VERIFIED` is never consulted, and `RCD_MUTE_POLARITY` creates a second, silent source of truth** (mute.py:33, 58-66).
  - The gate accepts a raw `VBool` for `channelOutputMute`. Nothing forces callers through `domain.mute`, so that is Phase 4's responsibility.
  - Fix: a typed wrapper or a gate check, and log loudly whenever the environment override is in effect.
- **L-8. Nothing checks model or firmware before a write.** `select_device` matches any "RODECaster" product (Pro II, Streamer X), and the gate never consults `detect_model`. Notes §11.1 says "Cache nothing across firmware versions". Fix: have `SafeWriter` refuse unless the model is `DUO` and the firmware is on a tested list.
- **L-9. The compressed-int decoder accepts non-canonical encodings in paths, counts and indexes** (juce_var.py:222-235): `01 00`, `80` (which reads as -0), `02 05 00`. So the "lossless" claim holds only for vars. This is harmless on the host side, because the encoder is canonical.
- **L-10. A short report-4 head is zero-padded into a fabricated message** (hid_framing.py:178; test_hid_framing.py:200-203): a 2-byte read becomes a 5-byte zero body. Fix: treat a head shorter than 5 bytes as a desync.
- **L-11. The report-1 hypothesis test is close to tautological** (test_hid_framing.py:76-89). Random 1–300-byte inputs essentially never produce the exact 64-byte constant, and the assertions restate the implementation. That is harmless, but it is not evidence beyond the parametrised tests. The gate property test (test_safety.py:264-287) is a reasonable invariant check, but it would not catch M-2, because those writes are "allowed by design".

## Checklist answers (brief)

1. **Bricking and flash paths:** I found no path to a non-0x4E report 1. The write paths that can reach the device without the gate are a forged `ApprovedWrite` and raw report-3 writes through `session.transport` (M-1), plus the stale-layout approvals in H-1.
2. **Write-gate holes:**
   - Case, Unicode and duplicate-name tricks fail: lookups are exact.
   - Indexes of 256 or more encode correctly (`02 lo hi`), and out-of-range paths are refused.
   - Type checks are strict.
   - The holes are stale-layout approval (H-1), nested types (M-2) and forgeable approval (M-1).
   - The danger-word filter is sensible, with gaps (L-6).
   - Risky allowlist entries: PADBUTTON (M-3) and pad effects (M-2).
3. **Freeze:** draining continues through the handshake, the 200 ms pause, resync and verification, because the reader is a separate thread with a 64k drop-oldest queue. Reader death is the gap (H-2). Close order (stop, join, close) is reasonable apart from L-2.
4. **Codec:**
   - Compressed ints are correct for negative and 4-byte values.
   - Bool markers are 02 = true and 03 = false.
   - Exact multiples of the payload size work, and zero length is treated as a desync.
   - The 1 MiB cap is enforced.
   - Recursion is not bounded for arrays (L-1), and there is no continuation sanity check or timeout (H-1).
5. **Verification:** I found no false success for the wrong target: a positional diff catches layout shifts, but only after the write has happened. Exceptions:
   - no-op writes (L-5);
   - over-broad `meter*` (L-4);
   - false failures for trigger and momentary properties (M-4).
6. **Mute polarity:** lives in one place (`domain/mute.py::_apply_polarity`), is AST-tested, and is marked unverified. The flag is unused and the environment can override it (L-7).
7. **Tests:** see M-7 and L-11. The suite passes: 344 tests, ruff, format and mypy all clean.
8. **General:** thread safety (M-6), the report-1 default (M-5), no model gate (L-8).

---

# Re-review (commit 5ae3aa4)

Same rules as the first pass: no device access, `hid` never imported, nothing pushed or commented, and no repo edits. I read every changed source file in full: hid_transport, base, outbound, session, hid_framing, juce_var, tree, gate, writer, allowlist, denylist, verify, config and mute. I re-ran my original repro scripts and wrote new ones in my scratchpad, using the mock transport and a fake `hid` module.

**Checks:**

| Check | Result |
|---|---|
| `uv run pytest` | **414 passed** (was 344) |
| `uv run ruff check` | clean |
| `uv run ruff format --check` | clean |
| `uv run mypy src` | clean (32 files) |

## Status of the original HIGH and MEDIUM findings

| ID | Status | Evidence |
|---|---|---|
| **H-1** stale layout after loss | **PARTIAL (acceptable for merge; see below)** | My original repro (`stale.py`: a lost continuation, then `ChildRemoved`) is now refused with `stale_tree`. Drops, desyncs, decode errors, transport failure, reassembly timeouts and lost-continuation head lookalikes all mark the tree stale (session.py:139-195). A message that spans an event is discarded. A full sync clears staleness. |
| **H-2** reader death | **FIXED** | My original repro, re-run (`reader2.py`). For both `RuntimeError` and persistent `OSError`: thread dead, `is_open=False`, write raises `TransportClosedError`, read raises `TransportError`, and the reader closed the handle itself. A single transient `OSError` is retried and the transport stays open. `open()` recovers from the failed state. New tests are in tests/test_hid_reader.py. |
| **M-1** forgeable approval / raw report 3 | **PARTIAL** | Constructing `ApprovedWrite` directly now raises `TypeError`. `send_approved` re-runs the gate with the generation pinned. The outbound stager refuses structural frames (verified), non-canonical frames, root writes and name-level denylisted properties. Residual: see N-1 and N-2. |
| **M-2** nested node types | **FIXED** | `AllowEntry.parents` must equal the ancestor chain (gate.py:134). Every ancestor is checked against whole-type deny rules. `PADEFFECTS` and `FXPRESET(S)` are now denylisted. Re-running `nest.py` on the Duo fixture: 0 approvals under 364. |
| **M-3** PADBUTTON | **FIXED** (by removal) | The entry was removed and deferred to Phase 4. |
| **M-4** momentary/trigger vs verification | **FIXED** | `padButtonPressed` and `requestRecordState` were removed. `VerifyPolicy.side_effects` was added. `ok` now also requires `target_changed`. |
| **M-5** report 1 by default | **FIXED** | Report 1 is off by default (config.py:49) and never sent in dry-run (session.py:107-113). The timeout message points at H1. |
| **M-6** no locking | **FIXED** | One session `RLock` covers pump, resync and send. `SafeWriter` holds it from pump to verification. Every delta bumps the generation. I traced the lock order and found no deadlock (see "Deadlock analysis" below). |
| **M-7** transport tests | **FIXED** | A fake-`hid` reader suite covers: drain without a consumer, drop-oldest counting, death (closes the handle and refuses writes), transient and persistent errors, close order, close waiting for an in-flight write, the second guard check inside `HidTransport`, and reopen. Integrity tests cover stale-on-drop/desync/decode/timeout. Explicit deep-nesting tests replace the false fuzz claim (the fuzz test is still 64 bytes, but it no longer carries the burden). |

Original LOWs, spot-checked:
- L-1 fixed: `rec.py` now gives `DecodeError` at depth 17+, `pump` survives and the tree goes stale.
- L-4, L-5, L-6, L-8, L-9 and L-10 fixed. L-7 is improved: polarity-sensitive entries now need approval while H3 is open, and the env override logs a warning.
- L-2 is mostly fixed: close takes the write lock. The remaining hung-reader case is N-3.

## The two deliberately partial fixes

### H-1: continuation check without sequence numbers. Verdict: acceptable for merge, with one cheap addition before the first real write
Residual hole, **verified by script** (`h1c.py`): the sequence is
1. a continuation is lost;
2. the device's next message is a multi-report frame (for example `ChildAdded` with a subtree);
3. that frame's second report happens to start with a plausible length (≤ 1 MiB, nonzero, and not a complete one-report lookalike).

The reassembler then swallows reports as a new "message" and raises no integrity event until the 0.5 s partial timeout. A `SafeWriter.write` inside that window was **approved** (`stale=False`, `in_progress=True`), and the tree went stale only on a pump 1 s later. 2 of the 4 byte alignments I tried hit this. A whole message lost cleanly at report boundaries (hidapi's macOS drop-oldest) remains undetectable by construction.

Why it is acceptable now:
- dry-run is the default;
- every allowlist entry needs Scott's approval;
- there are no MCP tools;
- the reader drains into a 64k queue, so upstream drops should be rare;
- H4 and H16 will measure drop behaviour on the real device.

Fix before the first real write (Phase 3). It is about 5 lines:
- **Never gate a write while `reassembler.in_progress`.** In `SafeWriter._write_locked`, pump until the partial completes, or until it times out (which marks the tree stale).
- Optionally, treat an unsolicited head declaring more than about 4 KB, when no resync is pending, as suspicious, and mark the tree stale.

### M-1: thread-local "issuing" flag. Verdict: acceptable; the flag is not the weak point
`gate._ISSUING.active = True` forges a token, as expected. But a determined caller does not need to:
- they can pass a custom gate (N-1);
- or they can write raw reports to `session.transport` (N-2).

So the token protects against accidents, not against bypass. That matches the threat model before Phase 4: agent-written tool code making a mistake, not malice. The real requirement for Phase 4 is that MCP tools receive only a `SafeWriter`, never a transport, session or gate.

## New findings introduced by the fixes

### N-1 (MEDIUM): `WriteGate(allowlist=...)` makes the "explicit allowlist" a constructor argument
**Where:** gate.py:97-101.

**What happens:** This parameter is new in this commit and is used only by tests. **Verified:** `SafeWriter(session, gate=WriteGate(allowlist=(AllowEntry("CHANNEL", "channelPanR", T1, "double"),)))` approved a write to a property that is not on the allowlist. Add `approval=lambda _: True`, which is also a public parameter, and the write is real. Rule 2 says writes are permitted only on "the explicit allowlist".

**Fix:** In `WriteGate.__init__`, assert that every supplied entry is a member of `ALLOWLIST`, so a custom list can only narrow it. Alternatively, accept tests' custom lists only through a private or test-only factory.

### N-2 (MEDIUM): the outbound message guard ignores type-scoped deny rules, and lets guessed properties through
**Where:** transport/outbound.py:49 (`deny_reason("", frame.name)`).

**What happens:** The docstring says the guard refuses names "denylisted on any node". Because the node type is `""`, rules scoped to a type (`OUTPUT.outputMultiMode` and the other OUTPUT rules, `INPUTSOURCE.inputPower` and the other input-hardware rules) never match. **Verified:** raw `transport.write` sent `outputMultiMode` (which re-enumerates USB) and `inputPower` (48 V), while it refused `systemChannelSelected` and `updateInitiateRequested`.

The guard also does not check allowlist membership or whether the property exists. Raw writes of `inventedProp`, and of `channelOutputMute` to path `(700,)`, went out, and the simulated device **created** both properties. That is rule-2 pollution through the public `session.transport`. The gate is still the primary check, so this is a defence-in-depth gap, not a gate bypass. But the layer is weaker than its documentation says.

**Fix:**
- In `check_outbound_message`, refuse when the name matches the property pattern of *any* deny rule, regardless of node type.
- Optionally, refuse names that are not on the allowlist, since the host never needs to send anything else.
- Make the session's transport private (`_transport`) so tool code cannot reach it.

### N-3 (LOW): close() with a hung reader leaves the handle open and undrained for the life of the process
**Where:** hid_transport.py:206-222.

**What happens:** If the reader does not stop within 2 s, close() deliberately skips `dev.close()` (to avoid a use-after-free) and sets `_dev=None`. When the stuck read finally returns, the reader exits normally and **nobody closes the handle**. **Verified:** `handle closed False`, both right after close and 1.5 s later. The device stays subscribed with nobody reading it, which is a rule 3 freeze until the process exits. This needs hidapi to block for more than 2 s with a timeout of 1 s or less, which is pathological, hence LOW.

**Fix:** Set an `abandoned` flag in close(). In the reader's normal exit path, close the handle when that flag is set.

### N-4 (LOW): the partial-message timeout is measured at consumption time, not arrival time
**Where:** hid_framing.py:220-224 and 244-246; session.py:200.

**What happens:** `_last` is stamped when the *session* pushes a report. If a pump ends between a head and its continuation, and the next pump happens more than 0.5 s later (normal for an idle MCP server), `poll()` abandons a healthy message whose continuation has been waiting in the queue. **Verified** (`h1b.py` case C): the tree goes stale. That is the safe direction, but it makes the next write fail with `stale_tree`, and `SafeWriter` does not auto-resync.

**Fix:** Have the transport timestamp reports on arrival (the reader thread), or run the timeout only when the transport queue is empty. Optionally, have `SafeWriter` resync once when the tree is stale for integrity reasons, rather than refusing.

### N-5 (LOW): a failed `_write_report` partway through a multi-report message leaves the device mid-message
**Where:** base.py:72-73.

**What happens:** If the second report of a staged message fails, the device has a partial message, and the next host report (for example a session-open) is glued onto it on the device side. All current allowlist writes fit in one report, so this is theoretical today.

**Fix:** Refuse multi-report outbound messages entirely (`MAX_OUTBOUND_MESSAGE` = 251). Or, on failure, mark the transport failed and require a reopen.

### Deadlock analysis (no issue found)
- **Lock order:** the session `RLock`, then `HidTransport._cond` (in `read`, which waits with a timeout), or the session `RLock`, then `_write_lock` (in `_write_report`).
- **The reader thread** never takes the session lock. Its death path takes `_cond` and then `_write_lock` one after the other, never nested.
- **`close()`** joins the reader while holding no transport lock, and takes `_write_lock` only after the join. A `close()` from another thread while a `SafeWriter` holds the session lock waits at most for one write. It can block indefinitely only if `dev.write` itself hangs. That is the same hung-hidapi class as N-3.
- **The reader closing the handle itself** under `_write_lock` is safe: it never overlaps a read, because it is the reader, and a writer sees `_dev is None` or `_failure` and raises.

## Merge recommendation
**Merge.** No new HIGH was found.
- Report 1 stays pinned to 0x4E on every path, and is now off by default and never sent in dry-run.
- The reader cannot die silently.
- Structural host frames are refused at the transport.
- Gate holes M-2, M-3 and M-4 are closed.

N-1 and N-2 are one-line to few-line fixes. I would fold them into this PR if convenient. Otherwise they must land before Phase 4 adds MCP tools.

The H-1 `in_progress` write guard (above) and N-3 must land before the first real write in Phase 3. H4 and H16 on hardware should measure whether drops happen at all.

---

# PR #2 review (`phase-2b-review-followups`, commit 82a3f0e)

Same rules as before: no device access, `hid` never imported, nothing pushed, commented or committed. The only file I wrote in the repo is this one, uncommitted.

I read the full source diff: hid_framing, denylist, gate, writer, session, transport base, hid_transport, mock and outbound. I re-ran my repro scripts, adapted to the renamed `_transport` and the shared clock, and added new ones for the orphan-close race, the clock assumption and legitimate outbound writes.

**Checks:**

| Check | Result |
|---|---|
| `uv run pytest` | **433 passed** |
| `uv run ruff check` | clean |
| `uv run ruff format --check` | clean |
| `uv run mypy src` | clean (32 files) |

## Status of each item

| Item | Status | Evidence |
|---|---|---|
| **H-1 follow-up** (no write while a partial inbound message is in progress) | **FIXED** | The re-review's gap repro (lost continuation, then a multi-report `ChildAdded` whose 2nd report reads as a plausible length, at alignments `00050000` and `00000500`) is now refused with `partial_inbound`. Before, it was approved. The writer waits up to 10 × 50 ms pumps for a healthy partial to finish. `send_approved` re-checks with the same flag. The original `ChildRemoved` repro still gives `stale_tree`. Losing a whole message cleanly at report boundaries is still undetectable by construction; that is accepted and should be measured on hardware by H4/H16. |
| **N-1** custom allowlist | **FIXED** | `WriteGate(allowlist=...)` now accepts only entries equal to a built-in entry. A new entry (`channelPanR`), `hpfOn` with `hardware_verified=True`, and `deesserOn` relabelled tier 1 are each refused with `ValueError`. A plain subset is accepted. |
| **N-2** outbound guard | **FIXED** | Raw report-3 writes of `channelPanR`, an invented property, `outputMultiMode` and `inputPower` are now all refused. `deny_property_reason` applies every deny rule's property pattern whatever the node type, and the name must be on the allowlist. The session's transport is now private (`_transport`; `hasattr(session, "transport")` is False). See the legitimate-writes check below. |
| **N-3** orphaned handle on a hung close | **PARTIAL** | The normal path works (verified). close() marks the transport failed, `open()` is refused while the orphan exists, the reader closes the handle when its read returns, and reopening then succeeds. There is a race, though; see P2-1. |
| **N-4** arrival-time stamps | **FIXED** (one LOW caveat, P2-2) | Reports are now timestamped when they arrive, both in the reader thread and in the mock. The partial-message timeout compares arrival gaps, and the drained-queue check runs only once the queue is empty. Verified with a shared fake clock:<br>• a continuation that arrived promptly but was pumped 1 s late is **not** marked stale (the re-review's false positive is gone);<br>• a continuation that arrives 1 s late is marked stale;<br>• a continuation that never arrives is marked stale on the drained poll. |
| **N-5** partial multi-report send | **FIXED** | A failure on report index ≥ 1 sets `_send_failure`, so the transport is no longer open and reads raise, which makes the session's tree stale. `open()` clears the failure. While failed, the HID reader keeps draining, so this is not a freeze risk. |

## Do the stricter N-2 guard and the H-1 guard block legitimate writes?
No. Script `n2.py`:
- `SESSION_OPEN_BODY` returns before any of the new checks, and `OutboundStager` passes the 256-byte session-open report through unchanged.
- **All 45 allowlist entries** pass `check_outbound_message` with a correctly typed value at a depth-2 path. None matches any deny rule's property pattern or danger word, including the new words (`update`, `boot`, `clear`, `beta`, …).
- A path index ≥ 256 (`mixMute` at 400) passes.

The H-1 guard blocks a write only while a multi-report inbound message is half-received at the moment of the check. Notifications are almost always single-report, and the writer waits about 0.5 s first. So a steady stream of single-report deltas (such as `mixLevelWithAnchor`) does not starve writes. Worth confirming once on hardware with metering on (H18).

## New findings

### P2-1 (LOW, should fix before Phase 3): race in the N-3 orphan-close path leaves the handle open and blocks reopening for the life of the process
**Where:** hid_transport.py, `close()` (the `thread.is_alive()` check under `_write_lock`) and the reader's `finally` block.

**What happens:** close() decides "orphan" with `thread.is_alive()`. The reader decides "close the orphan" in its `finally`, under the same lock. A thread is still `is_alive()` for a short time after it releases the lock at the end of its `finally`, while it tears down. This interleaving loses the handle:
1. the hung read returns just after `join(close_timeout)` times out;
2. the reader runs its `finally`, sees `_orphan is None`, and releases the lock;
3. close() takes the lock, sees the thread still alive, and sets `_orphan = dev`.

**Result:** nobody ever closes the handle, which leaves the device subscribed and undrained (the rule 3 freeze, until the process exits). `open()` also refuses for good with "a previous HID handle is still held…". **Verified** (`n3.py` case 2): I widened the window with a lock wrapper that sleeps after the reader's last release. The result was `handle closed False`, `orphan stuck True`, `reader alive False`, and reopen refused.

**Likelihood:** low. It needs a hidapi read hung longer than `close_timeout_s` (2 s, with a read timeout of 1 s or less), and the read must return inside a window of microseconds. Hence LOW. But the failure mode is permanent and silent.

**Fix:** decide with a flag set under the lock instead of `is_alive()`. The reader sets `self._reader_done = True` in its `finally`, while holding `_write_lock`. close() orphans only if `not self._reader_done`. Optionally, `open()` could also clear an orphan whose thread is dead and close it.

### P2-2 (LOW): the timeout silently assumes the session clock and the transport clock are the same
**Where:** session.py, the drained-queue `poll()`; hid_framing.py `poll` and `push(at=)`.

**What happens:** Arrival gaps in `push` are compared using transport timestamps only, which is consistent. But `poll()` compares the **session** clock with the last **transport** timestamp. `HidTransport` always stamps with `time.monotonic()`, while the session clock can be injected. **Verified:** with a fake session clock and real transport stamps, a continuation that never arrives was never timed out after a simulated 100 s (`stale=False`, `partial_inbound=True`).

**Impact:** safety holds, because the `partial_inbound` guard still refuses writes. But the session cannot recover until a full sync arrives, and that resync then relies on the push arrival-gap check. Production uses `time.monotonic` on both sides, so this matters only for tests and for a future injected clock.

**Fix:** have the transport expose its clock (`transport.clock`) and have the reassembler use it for `poll()`. Or pass the session's clock to `HidTransport`, as `MockTransport` already takes one. Or assert at construction that the two are the same.

### P2-3 (LOW, by design): the transport guard cannot check paths
An allowlisted name sent to a wrong path still passes the outbound guard. For example, `channelOutputMute` to `(700,)`, or `hpfOn` to OUTPUT `(13,)`, go through and the simulated device creates them. Node types are unknown at the transport layer, so this is inherent. The real check is the gate, which tests presence and parent chain, and the transport is now private. Note it in Phase 4: tools must receive only a `SafeWriter`.

No new HIGH or MEDIUM. **Deadlock check:** the reader's `finally` now takes `_write_lock`. That can wait behind an in-flight `dev.write`, but close() takes `_write_lock` only after its join, so the two never wait on each other. A write that hangs inside hidapi is the only blocking case, the same class as before.

## Merge recommendation
**Merge PR #2.**
- Every item is FIXED except N-3, which is PARTIAL. Its normal hung-close path works. The residual race (P2-1) is a narrow, pathological window, and the fix is about 3 lines.
- Before the first real write in Phase 3, fix P2-1 (decide orphaning with a flag held under the lock, not `is_alive()`).
- P2-2 (share the clock) can land with it.
- No change blocks a legitimate write or the session-open.

---

# PR #5 review (`phase-4-mcp-server`, commit 1a1af03)

Reviewer: independent agent. I did not write this code. No device was opened, `hid` was never imported, and no `HidTransport` was built against real hardware (only `FakeHid` in throwaway tests).
Scope: `git diff origin/main...origin/phase-4-mcp-server` (13 files, +2464/−47): `device.py`, `handlers.py`, `schemas.py`, `server.py`, `domain/channels.py`, `config.py`, the tests, and the docs. I also read the safety layer that the new code calls (`session.py`, `safety/*`, `model/diff.py`, `model/redaction.py`, `transport/{base,hid_transport,mock}.py`) and the SDK (`mcp` 2.3.0) code paths for sync tools and `subscriptions/listen`.

## Test / lint results

| Check | Result |
|---|---|
| `uv run pytest` | **635 passed, 1 skipped** (the private-capture test) in 16.9 s |
| `uv run ruff check` | All checks passed |
| `uv run ruff format --check` | 74 files already formatted |
| `uv run mypy src` | Success: no issues in 37 source files |

The reproducer scripts are in my scratchpad, not the repo. Findings marked "verified by script" were confirmed with them.

## Summary

| Severity | Count |
|---|---|
| HIGH | 1 (latent: reachable only once an entry is `hardware_verified`) |
| MEDIUM | 3 |
| LOW | 10 |
| NIT | 6 |

What holds up well:
- **No safety bypass found.** Every mutating tool (`mute_channel`, `unmute_channel`, `set_processing`, `set_property`) ends in `DeviceManager.writer().write(...)` (handlers.py:329-331), which is `SafeWriter` → gate → (dry-run | model check → approval → `send_approved`, which re-runs the gate → transport message guard). Handlers never see the transport: `DeviceManager` has no transport attribute and `session._transport` is only read by the session itself. No handler builds report bytes.
- **Report 1 is unreachable.** No new code writes to a transport. The only outbound frames are session-open (`session.resync`) and gate-approved `PropertyChanged`, and `Transport.write` refuses every report-1 byte anyway.
- **`resync` sends only session-open.** handlers.resync → `DeviceManager.resync` → `DeviceSession.resync` → `transport.write(hf.session_open_report())`, then it only reads.
- **Mute polarity.** `set_mute` uses `mute.mute_to_wire`; reads use `chans.is_muted` → `mute.wire_is_muted`. `set_property` refuses all three polarity-sensitive entries (`channelOutputMute`, `mixMute`, `outputMonMute`) via `find_entry(...).polarity_sensitive`, whatever the tier (handlers.py:460-466).
- **Rule 2.** Task tools take paths only from `chans.channels(tree)` (first CHANNEL run of the live tree). `set_property` takes a caller path, but the gate still requires presence, the property already on the node, the allowlist entry, the exact parent chain and the validator. With tier 3 I could not get a write through to a path or property outside the allowlist (child paths, `systemChannelSelected`, faders, `channelInputSource`, string properties).
- **`RCD_WRITE_TIER`** is parsed strictly (`int()` of the stripped value, then `in (1, 2, 3)`; empty means 1). It only raises `WriteGate.max_tier`. Tier 3 adds only allowlisted, validated entries, and the polarity-sensitive ones stay blocked in `set_property`. Denylist, dry-run and the approval hook are untouched.
- **`RCD_READ_ONLY`** really omits all four mutating tools (tested over the MCP client; calling one gives "unknown tool").
- **Dry-run defaults** hold at every layer: `Settings.dry_run=True`, `dry_run_from_env` defaults on, `DeviceManager(dry_run=...)` is keyword-required, and `build_server` refuses a manager whose `dry_run` differs from the settings.
- The refusal tests run end to end through `mcp.client.Client`, and they assert on what the simulated device actually received (`rig.property_writes()`), not on handler internals. That is the right oracle.

---

## HIGH

### P5-H1 (latent). A failed write verification echoes unredacted secrets (SSID, IP, ...) into the tool error and the server log
**Where:** safety/writer.py:54-57 (`WriteVerificationError` message), model/diff.py:37-38 (`Difference.__str__` prints raw `before -> after`), handlers.py:341-342 (the message is passed into `ToolError`). The SDK also logs it to stderr ("Tool 'mute_channel' failed: ...").

**Scenario:** verification diffs the **whole tree** and lists every unexpected change in the exception text. If anything unrelated changes during the verification window, its raw value goes to the model: a Wi-Fi roam, a DHCP renewal, a BT pairing, a scan result, a show UUID or the recording content. Every one of these is a property that `is_secret` would redact anywhere else. That window is 0.4 s or more on every real write.

**Verified by script** (`verify_leak.py`): I flipped `channelOutputMute` to `hardware_verified` (as Phase 3 will) and used `dry_run=False`. A side effect on the simulated console changed `NETWORK.wifiSSID` and `ipAddress` during the write. The `mute_channel` result was:
`write refused [verification_failed]: ... property_changed at (14,) ipAddress: VString(value='') -> VString(value='192.168.77.123'); property_changed at (14,) wifiSSID: VString(value='') -> VString(value='SauerHome-SSID-sentinel')`.

**Why only latent:** today every allowlist entry is `hardware_verified=False`, so real writes stop at `ApprovalRequiredError` first. The leak becomes live with the first entry Phase 3 flips, which is exactly when Scott is testing real writes. `test_no_secret_leaks_through_tools_or_resources` covers only read tools, so it would not catch this.

**Fix:** redact when the message is rendered, not at the call site.
- Give `Difference` a `describe(node_type)` (or a `redacted_str(root)`) that prints `<redacted>` when `is_secret(node_type, name)` is true. Use it in `WriteVerificationError`.
- Keep the raw `Difference` objects on `.result` for code, never in `str()`.
- Extend the sentinel redaction test with a real-write verification failure that changes a secret, so this stays covered.

The fix is about 10 lines. I would land it in this PR, because nothing else stands between Phase 3 and the leak.

---

## MEDIUM

### P5-M1. Tool and resource reads walk the live tree without the session lock while the 100 ms poller mutates it
**Where:** device.py:138-146 (`tree()` pumps under `session.lock`, then returns the live `StateTree` after releasing it); every read handler (handlers.py:205-211, 214-269, 285-303, 496-547) and `device._changed_uris` (device.py:206-222) then iterate `node.properties` / `children` with no lock held. MCPServer runs sync tools and resources in worker threads (`anyio.to_thread.run_sync`, mcp/server/mcpserver/utilities/func_metadata.py:164), so this is real concurrency: the poller thread, a write's verification resync, and parallel tool calls.

**Scenario:** the console sends a delta that adds or removes a property (JUCE appends new names), or a structural change. It lands while `state_json` / `list_properties` / `list_channels` is iterating. The result is `RuntimeError: dictionary changed size during iteration`, which surfaces as an unexplained tool or resource error. A structural change can also give a torn read, mixing pre- and post-shift indexes in one response, such as `list_channels` paths that are wrong for the `muted` values next to them.

**Verified by script** (`torn_read.py`): a thread called `poll_changes()` while the console added and removed a property on NETWORK. A concurrent `tree.to_json(redact=True)` (what `state_json` does) raised `RuntimeError('dictionary changed size during iteration')`.

**Safety:** not affected, because writes re-resolve through the gate under the lock. This is a correctness and robustness bug in the read surface.

**Fix:** do reads under the lock. Add `DeviceManager.read(fn)`, which pumps and then runs `fn(tree)` while holding `session.lock` (it is an RLock, so this is cheap). Route every read handler and `_changed_uris` through it. The alternative is to return `tree.copy()` from `tree()`, but a full-tree copy per call at 10 Hz is wasteful, and the lock is simpler.

### P5-M2. The channel → path resolution and the write are not atomic (TOCTOU across a resync)
**Where:** handlers.py:396-409 (`set_mute`) and 412-433 (`set_processing`): `_tree(mgr)` → `_resolve(...)` → later `mgr.writer().write(c.path, ...)` with no `generation=`, and outside `session.lock`.

**Scenario:**
1. Call A resolves "Channel 1" to `(26,)`.
2. Before A's write takes the lock, the console sends a structural change, and call B (or the user) runs `resync`. The tree is now fresh, so it is not stale, but the CHANNEL run has shifted.
3. A writes `(26,)`. The gate re-validates `(26,)` against the new tree, but it cannot know that A meant a different strip. If `(26,)` is still a first-run, non-master CHANNEL, the mute lands on a different person's strip.

This is not a rule 2 violation: the path exists and is allowlisted. It is the "wrong label mutes the wrong person" class that `channels.py` takes care to prevent elsewhere. The window is narrow, but the fix is trivial.

**Why not just pass `generation=`:** every delta bumps the generation, so with streaming meters (H18) that would make writes fail with `stale_generation` most of the time.

**Fix:** resolve inside the write's critical section. Have the handler take `session.lock` (an RLock, which `SafeWriter.write` re-enters) around resolve + `write`. Or give `SafeWriter.write` a `resolve: Callable[[StateTree], Path]` that it calls after its own pump, under the lock. Then a test: queue `ChildAdded((), 0, ...)` + a full sync between resolve and write, and expect a refusal or the correct new path.

### P5-M3. The exclusive HID handle can be held, or leak, when it shouldn't be
Three related lifecycle gaps. Each is small; together they decide whether Scott can get the RØDE app back without killing Claude.

1. **No way to release the console** (device.py:108-136; README "keeps that one connection until it exits"). One `get_status`, even in `RCD_READ_ONLY`, seizes the handle for the life of the Claude Code / Desktop session. Until then the RØDECaster App / RØDE Central cannot connect, and the only remedy is restarting the MCP server. Rule 7 covers us not fighting the app; the reverse is not covered.
   **Fix:** a `disconnect` tool (read-only group: it only closes) and/or an idle timeout, for example closing after N minutes with no tool, resource or listen activity. The next call reconnects lazily, as it does today.
2. **An unexpected exception during open leaks a live, exclusive handle** (device.py:118-126). Only `TransportError`/`OSError` close the half-open session. Anything else raised inside `session.open()` after `transport.open()` leaves the transport open, draining and unreferenced. Examples: an `ImportError` from a broken hidapi build is raised before the open, so it is harmless; an unexpected exception from tree construction on a malformed full sync is the real case. Every later attempt then reports "busy, quit the RØDECaster App", which is misleading, for the life of the process.
   **Fix:** `except BaseException: session.close(); raise`, keeping the friendly `DeviceUnavailableError` mapping for the expected types. Also map `ImportError` from `import hid` to a clear "hidapi not installed" `DeviceUnavailableError`, so that `get_status` reports it instead of crashing.
3. **The lifespan skips `mgr.close()` on cancellation** (server.py:334-342). The `await anyio.to_thread.run_sync(mgr.close)` sits after the task group, not in a `finally`, and it is not shielded. **Verified by script** (`lifespan_cancel.py`): when the task running the lifespan is cancelled, `close called: False`, `transport open: True`. In the stdio process the OS reclaims the handle at exit, but in-process hosts and tests keep it.
   **Fix:** `try: yield ... finally: with anyio.CancelScope(shield=True): await anyio.to_thread.run_sync(mgr.close)`.

---

## LOW

### P5-L1. `DeviceManager._fail` drops whatever session is current, not the one that failed
**Where:** device.py:144-146, 178-182, 198-200; handlers.py:343-345 (`mgr.close()` on a write's `TransportError`).

**Verified by script** (`fail_drops_wrong_session.py`):
1. Tool A holds a reference to session S1.
2. The poller sees S1 die and drops it, and tool B reconnects as S2.
3. A's pump on S1 then fails, and `_fail` closes the **healthy S2** (`S2 open after: False`).

The result is a spurious error, a needless reconnect plus full sync, and a lost subscription baseline. There is no deadlock (lock order is always manager → session) and no write is interrupted (`session.close` waits for `session.lock`).

**Fix:** `_fail(exc, session)` drops only `if self._session is session`. The same applies in `_write`'s `TransportError` branch.

### P5-L2. `writer()` can hand back no writer, or the writer of a different session than the tree the handler read
**Where:** device.py:148-153. `self.session()` and the `assert self._writer is not None` take the lock separately. A poller `_drop` in between gives an `AssertionError`, which the SDK reports as a bare "Error executing tool". It can also return S2's writer for a path resolved on S1 (still re-gated, see P5-M2).

**Fix:** return `self._writer` from inside the same `with self._lock` as the `session()` call, and raise `DeviceUnavailableError` rather than asserting.

### P5-L3. A real write that was sent but then failed verification for transport reasons is reported as "write failed"
**Where:** handlers.py:343-348.
- If the verification `resync()` times out (`SyncTimeoutError` is a `TransportError`) after `send_approved`, the user sees `write failed [transport]`, but the frame **was sent** and may have taken effect.
- Similarly, `_tree(mgr)` at handlers.py:348 runs after a successful real write. If it fails, the tool returns an error for a write that happened.

**Fix:**
- Have `SafeWriter` raise a distinct `WriteSentUnverifiedError` (sent=True) when anything fails after `send_approved`, and report it as "SENT but NOT verified: check the console".
- Compute `expected` from the pre-write tree, or catch the failure and still return the `WriteOutcome`.

### P5-L4. The subscription baseline is taken lazily on the first poll, so early changes are lost (and two tests depend on a 0.25 s sleep)
**Where:** device.py:206-222 (`first = snap.generation < 0` → no URIs); `_drop` resets the snapshot (device.py:176).
- Any notification that arrives between connect and the poller's first tick is folded into the baseline and never published.
- After a reconnect, subscribers get one `rodecaster://state` from `_fail` but no `channels/*` or `protocol` update, although everything may have changed while the console was gone.
- `test_inbound_notification_publishes_resource_updated` (tests/test_mcp_server.py:666) and `test_structural_change_publishes_protocol_update` (:686) only pass because `await anyio.sleep(0.25)` lets the poller take its baseline first. On a slow runner where the first post-connect tick lands after `queue_message`, they time out. They passed 8/8 under `taskpolicy -c background`, so this is a latent flake, not an observed one.

**Fix:**
- Take the snapshot in `session()` right after a successful open.
- On (re)connect, publish `state`, `protocol` and every `channels/*` URI.
- The tests then need no sleep: `get_status` sets the baseline deterministically.

### P5-L5. Subscriptions will spam if meters stream (H18): `state` at 10 Hz and every channel whose meter moved
**Where:** device.py:209-221, 225-230. Any generation change publishes `rodecaster://state`. The channel fingerprint hashes **all** properties, including `meterLevel*` / `meterPeak*`, which `verify.VOLATILE` already treats as noise. If H18 shows streaming meters, a listener gets about 10 + 9 events/s. The SDK ends a listen stream whose backlog reaches 1024 (`ListenHandler.max_buffered_events`), so a slow client is cut off in under a minute.

**Fix:**
- Exclude `VOLATILE` matches from the channel fingerprint and from the `state` decision (keep a non-volatile generation, or fingerprint the non-volatile properties).
- Optionally coalesce `state` to at most 1 Hz.

### P5-L6. The channel resource accepts aliases that subscriptions never fire for
**Where:** handlers.py:503-515 vs device.py:220. `rodecaster://channels/3`, `channels/Channel%203` and `channels/channel-3` all read the same strip. But `ResourceUpdated` is published only for the canonical `channel-N`, and the SDK matches subscription URIs exactly. A client that subscribes to the alias it read never hears anything.

**Fix:** document `channel-N` as the only subscribable form (template description + README). Better: canonicalise the URI in the read handler, or reject non-canonical subscriptions.

### P5-L7. `resources.subscribe: true` is advertised, but legacy `resources/subscribe` returns "Method not found"
**Verified by script** (`caps.py`): `ResourcesCapability(subscribe=True, ...)`; `client.subscribe_resource("rodecaster://state")` gave `MCPError Method not found`. STATUS lists legacy subscribe as deferred, which is fine. But a pre-2026-07-28 client is told it can subscribe and then fails. This is probably SDK behaviour once `subscriptions=` is passed.

**Fix:** record it in STATUS/README as a known SDK limitation, and check what Claude Desktop / Claude Code actually negotiate before Phase 5.

### P5-L8. A reconnect builds a new `HidTransport`, so the per-instance orphan guard (N-3/P2-1) no longer applies across sessions
**Where:** device.py:60-64, 113-114. If the old transport's close orphaned a hung handle, the new instance knows nothing about it. It calls `open_path`, gets an exclusive-open failure, and tells the user to "quit the RØDECaster App" while our own orphan holds the device. The orphan does close itself when its read returns, so this recovers, but the message is wrong.

**Fix:** reuse one `HidTransport` for the manager's lifetime (it supports reopen), or keep the orphan in module-level state.

### P5-L9. `RCD_DRY_RUN=""` (and `RCD_READ_ONLY=""`) mean *off* (pre-existing, but Phase 4 is where it bites)
**Where:** config.py:35 (`_FALSE` contains `""`). This predates this PR (Phase 1). An empty value in a Desktop `env` block or a `-e RCD_DRY_RUN=` turns dry-run **off**, so empty fails unsafe. Real writes are still stopped by the approval hook today, so it is LOW.

**Fix:** treat an empty value as "unset → default" for both flags, as `write_tier_from_env` already does.

### P5-L10. The raw-wire guarantee is not asserted at the MCP layer
The transport guard makes report 1 impossible. Still, no Phase 4 test checks that a whole MCP session only ever put report-3 bytes on the wire, and only session-open or `PropertyChanged`. `rig.property_writes()` checks only decoded frames.

**Fix:** an autouse wrapper on the `Rig` transport's `_write_report` that asserts `report[0] == 3`, plus a check that every message is session-open or a `PropertyChanged` that the test expected. That costs almost nothing and pins the property permanently.

---

## NIT

- **N1. `set_property`'s `bool | int | float` union is lax** (server.py:222-224). Pydantic coerces strings: `"1"`, `"true"` and `"off"` become bools, and `"0.5"` becomes a float. Verified: `"1"` for the int `selectedBank` arrived as `True` (then refused `type_mismatch`), and `"0.5"` for `hpfFrequency` was accepted. This is safe because the gate type-checks, but it is surprising. Use `StrictBool | StrictInt | StrictFloat`.
- **N2. `_coerce` lets `OverflowError` escape** (handlers.py:445-446). Verified: `value: 10**400` on a double gives a bare "Error executing tool set_property". Catch it, and `refuse("invalid_value")`.
- **N3. `frame_hex` in task-tool output encodes the raw mute bool** (handlers.py:378-380). It is opaque hex and is the point of dry-run. But strictly, rule 4's "never expose raw polarity in task-level tools" is broader than the key-name test `test_mute_output_never_exposes_raw_polarity`. Consider omitting `frame_hex` for polarity-sensitive entries unless asked, or say in the rule's comment that hex is acceptable.
- **N4. The `podcast-preflight` prompt tells the model to use `mute_channel`/`unmute_channel` in `RCD_READ_ONLY`**, where they do not exist (server.py:285-287). Branch on `settings.read_only`.
- **N5. HID paths in user-facing errors** (hid_transport.py:204-209, 113-116 → `Status.error`). On macOS and Linux they are registry IDs or bus topology, which is harmless. On Windows the instance path can embed a USB instance ID. Consider dropping `info.path` from messages that reach the model.
- **N6. `get_status` and `resync` are annotated `read_only_hint=True`.** They do not change console state, but they do seize the exclusive handle, and `resync` writes session-open. That is fine; maybe say "opens the device" in the descriptions. Also, the PR edits CLAUDE.md, in the Layout section only (outside SAFETY RULES), which is fine. Noting it for Scott since CLAUDE.md is his file.

---

## The flaky test: `tests/test_phase2c.py::test_reader_finishing_just_before_close_check_still_closes_handle`

**Cause:** the test depends on a 50 ms timing margin. The fake read hangs `time.sleep(0.1)`, and `close()` joins with `close_timeout_s=0.15`. The reader must finish its `finally` (which sets `_reader_done` under `_write_lock`) within that 50 ms. Otherwise close() takes the lock first, sees `_reader_done=False` and orphans, and `assert dev.closed` fails. macOS timer coalescing on loaded CI runners easily overshoots a 100 ms sleep by 50 ms.

**Verified:** I ran it under `taskpolicy -c background`, which coalesces timers the way a loaded macOS runner does. The **current test failed 25/25**; the deterministic version below **passed 25/25** (and passes normally). In 8 background-QoS runs of `test_mcp_server.py`, `test_phase2b.py`, `test_hid_reader.py` and `test_phase2c.py` (100 tests), this was the only test that failed.

**Deterministic fix** (no sleeps; events only). The read blocks until released, and the reader thread parks after its last lock release until the test frees it. That gives exactly the P2-1 window (thread alive after its final release) for as long as the test needs:

```python
class BlockingDevice(FakeDevice):
    def __init__(self) -> None:
        super().__init__()
        self.block = False
        self.blocked = threading.Event()
        self.release = threading.Event()

    def read(self, size: int, timeout_ms: int) -> list[int]:
        if self.block:
            self.block = False
            self.blocked.set()
            self.release.wait()
        return super().read(size, timeout_ms)


class LingeringLock:
    """After the reader thread's release: signal, then park until the test says go."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reader_released = threading.Event()
        self.linger = threading.Event()
    def __enter__(self) -> "LingeringLock":
        self._lock.acquire()
        return self
    def __exit__(self, *exc: object) -> None:
        self._lock.release()
        if threading.current_thread().name == "rcd-hid-reader":
            self.reader_released.set()
            self.linger.wait()


def test_reader_finishing_just_before_close_check_still_closes_handle() -> None:
    dev = BlockingDevice()
    t = HidTransport(hid_module=FakeHid(dev), read_timeout_ms=5, close_timeout_s=0.05)
    lock = LingeringLock()
    t._write_lock = lock  # type: ignore[assignment]
    t.open()
    dev.block = True
    assert dev.blocked.wait(5)
    t._stop.set()                        # leave the loop once the read returns
    dev.release.set()
    assert lock.reader_released.wait(5)  # finally ran: _reader_done is True...
    assert t.reader_alive                # ...yet the thread is still alive
    t.close()                            # join times out; decision must use the flag
    assert dev.closed and t._orphan is None
    lock.linger.set()
    assert wait_for(lambda: not t.reader_alive, timeout=5)
    dev.closed = False
    t.open()
    try:
        assert t.is_open
    finally:
        t.close()
```

The same pattern (an `Event` instead of `hang_s` sleeps) would harden `test_genuinely_hung_reader_still_orphans_then_closes` and tests/test_phase2b.py:230, which have wider margins (50 ms vs 300–400 ms) but the same shape.

## Checklist answers (brief)

| Question | Answer |
|---|---|
| Any MCP path to the transport or a raw write that skips SafeWriter → gate → deny/allow → approval? | **No.** Traced all four mutating tools, `resync`, every resource and both prompts. |
| `set_property` raw | Gate-only, polarity-sensitive entries refused first, value coerced to the current var type. N1/N2 are input-hygiene nits. |
| `set_processing` | Fixed `Literal` → `PROCESSORS` map → `CHANNEL` path from the live tree; tier 2 for everything but HPF. |
| Mute | Polarity only via `domain/mute.py`; no raw mute writable through `set_property`. |
| `resync` | Session-open only. |
| `RCD_WRITE_TIER` | Strictly parsed; widens only within the allowlist. |
| `RCD_READ_ONLY` | Mutating tools absent (tested). The SafeWriter is still built but unreachable; it could also refuse as defence in depth (optional). |
| Dry-run default | On at every layer. See P5-L9 for the empty-string case. |
| Report 1 | Unreachable. |
| Rule 2 | Holds. P5-M2 is a same-strip TOCTOU, not a guessed path. |
| Privacy | Read tools and resources are clean (sentinel test passes). **P5-H1** leaks through write-verification errors. |
| Concurrency | No deadlock (lock order is always manager → session). P5-M1 (unlocked reads), P5-L1/L2 (session-identity races). |
| Rule 3 (draining) | Holds: the HID reader thread drains independently of the poller, and a dropped session closes its transport (reader stopped *and* handle closed together). |

## Merge recommendation

**Merge after P5-H1 is fixed** (a small change: redact `Difference` text in `WriteVerificationError`, plus a test). It is latent today, but it goes live the moment Phase 3 flips the first entry, and nothing else would catch it.

- P5-M1 (read under the lock) and P5-M3 item 3 (shielded close) are cheap and worth taking in the same PR.
- P5-M2, the rest of P5-M3, and the LOWs can follow in a Phase 4b, but P5-M2 and P5-M3.1 should land before Phase 5 real-world use.
- Replace the flaky P2-1 test with the deterministic version above, so macOS CI stops flaking.

No safety-rule bypass was found.

---

# PR #5 re-review (commit c08eee3)

Scope: the `ce54951..c08eee3` delta (15 files). I re-ran every reproducer from the first pass and wrote two new ones. No hardware; `hid` was never imported.

| Check | Result |
|---|---|
| `uv run pytest` | **660 passed, 1 skipped** |
| `uv run ruff check` / `ruff format --check` | clean / 65 files formatted |
| `uv run mypy src` | clean (37 files) |

## Status of the first-pass findings

| Item | Status | Evidence |
|---|---|---|
| **P5-H1** secrets in verification errors | **FIXED** | `verify_leak.py` now prints `ipAddress: <redacted> -> <redacted>; wifiSSID: <redacted> -> <redacted>`. The writer passes `after.root`, so node-scoped patterns apply. Property diffs only ever occur on paths present in both trees, so the conservative `node_type=None` branch is effectively unreachable from the writer. I found no other path that renders tree values into a refusal: `ApprovedWrite.__str__` carries only allowlisted values, and validators echo only the caller's input. |
| **M1** unlocked reads | **FIXED** | Every read handler and resource now runs inside `mgr.read()` under `session.lock`. `torn_read2.py` (concurrent `state_json` + `list_properties` while the poller adds and removes properties): no errors in 1500 iterations. `_changed_uris` also runs under the session lock. |
| **M2** resolve/write TOCTOU | **FIXED** | Resolve and write happen in one `write_txn` with the session lock held, pinned to `tree.generation`. **The retry cannot mute a different strip than the one named.** Each attempt re-resolves the user's *name* on the tree that the gate then checks at the same generation. Any change between resolution and the gate check, including a FullSync, bumps the generation and refuses that attempt. A retry is a fresh name → path lookup, never a reuse of the old path. Remaining nit: see R-L2. |
| **M3.1** no release | **FIXED** | `release_device` is in the read group, so it is available under `RCD_READ_ONLY`. That is correct, since it changes no console state. But see **R-H1**. |
| **M3.2** half-open handle on unexpected error | **FIXED** | `except BaseException`: close, then re-raise. `ImportError` now becomes a clear `DeviceUnavailableError`. |
| **M3.3** close skipped on cancel | **FIXED** | `lifespan_cancel.py`: `close called on cancel: True`, `transport open: False`. |
| L1 `_fail` drops the wrong session | **FIXED** | `fail_drops2.py`: a late failure from S1 leaves S2 current and connected. |
| L2 `writer()` race | **FIXED** | `_ensure` returns the session and writer from one lock hold. |
| L7 subscribe capability | **FIXED (claim verified)** | The SDK negotiates by protocol era. `test_subscribe_capability_matches_the_protocol_era` shows `subscribe=False` for `Client(mode="legacy")` and `True` on 2026-07-28, where `listen` is honoured. My first-pass `caps.py` called the removed legacy method on a modern-era session, so that "Method not found" was expected. Withdrawn. |
| L8 per-instance orphan guard | **FIXED, but it introduced R-H1** | One transport is kept for the manager's lifetime. |
| L9 empty flags | **FIXED** | Empty means default for both flags. |
| L10, N1, N2, N4, N6 | **FIXED** | `values.py`: `"1"`, `"true"` and `"0.5"` are now rejected by strict types, and `10**400` gives `invalid_value`. |
| L3, the rest of L4, L5, the rest of L6, N3 | Deferred | As stated. They are fine to defer; L3 and L5 should land before Phase 5. |

## New findings

### R-H1 (HIGH). The shared transport lets a dropped session come back to life and write through its pre-release cache (rule 2)
**Where:** device.py `_ensure` (one `self._transport` reused by every `DeviceSession`), `read`/`write_txn`/`poll_changes` (session taken from `_ensure` or `self._session`, then `with session.lock` *after* the manager lock is released), session.py `close()` (closes the transport but leaves the session usable).

**Scenario:**
1. Thread A gets `(S1, W1)` from `_ensure()`. It is then waiting for `S1.lock`, for example behind a long verified write.
2. `release_device` (or a `_fail`) drops S1. The user changes the show in the RØDE app, so the layout shifts.
3. Another call reconnects. `_ensure` builds S2 and **reopens the same transport object**.
4. A now gets `S1.lock`. `S1.pump()` succeeds, because the transport is open again. S1's tree is the cache from before the release, and it is **not stale**: `close()` sets no failure flag, so the integrity counters never move.
5. `W1.write` passes the gate against that old tree and sends on the shared transport.

Before c08eee3, S1 owned its own, permanently closed transport, so step 4 raised `TransportClosedError`. This is a regression introduced by the L8 fix.

**Verified by script** (`zombie_write_shifted.py`, mock transport, a `channelOutputMute` entry flipped to verified, `dry_run=False`): I inserted a node at the front of the root while released, which made device node 26 a `STREAMERXMIXPRESET`. The S1 cache still said `CHANNEL`, `stale: False`. The write was **sent** to `(26,)`, and the simulated console **created `channelOutputMute` on the STREAMERXMIXPRESET**. That is the permanent-pollution case rule 2 exists to prevent. `zombie_session.py` shows the plain case: with no layout change, a dropped session's write is sent and the manager's current S2 never learns about it.

There is also a read-side variant. The poller grabs `self._session`, then waits for `session.lock`. If a release and reconnect slip in between, it pumps S1 on the reopened transport and **steals S2's input reports**, possibly including part of S2's full sync. Safety holds there (S2 desyncs, goes stale or times out), but it produces spurious "not available" errors.

**Likelihood:** low. It needs a call to be parked between `_ensure()` and `session.lock` across a full release and reconnect, which concurrent tool calls plus the 100 ms poller make possible. But the consequence is the one the project treats as unrecoverable, and the fix is small.

**Fix (any one; the first is simplest):**
- In `DeviceSession.close()`, under `self.lock`, set `self._closed = True` and `tree.mark_stale("session closed")`. Make `pump`, `resync`, `send_approved` (and `require_tree`) raise `TransportClosedError` once closed. A zombie then fails at its first operation, whatever the transport does afterwards.
- Alternatively, have the transport keep an `open_epoch` counter; the session records it at `open()` and refuses every I/O when it differs.
- Add a regression test from `zombie_write_shifted.py`: release, change the layout, reconnect, then use the old (session, writer) pair. The expected result is a refusal and `property_writes() == []`.

### R-L1 (LOW). `release_device` blocks every other call while a write finishes
`release()` holds the manager lock while `_drop` waits for `session.lock`. In practice that means for up to the length of an in-flight write's verification resync. That is correct (it never closes under a write, which I checked), but every other call, the poller included, queues behind it. Acceptable; mention it in the tool description.

### R-L2 (LOW). The M2 retry can starve under streaming deltas (H18)
`write_txn` pumps, then `SafeWriter.write` pumps again on the same thread. If reports arrive in that gap three times running, the write fails with `stale_generation`. That's harmless today. If H18 shows meters streaming, pin the generation only on non-volatile changes, or let the resolver run *after* the writer's pump: a `resolve` callback inside `SafeWriter.write` removes the gap entirely.

## Merge recommendation (re-review)

**Not yet: fix R-H1 first.** It is a 10–15 line change in `DeviceSession` plus one regression test. Every first-pass HIGH and MEDIUM is otherwise closed and verified, including the M2 "cannot hit a different strip" property and the L7 claim. With R-H1 fixed and its test green, I would merge.

---

# PR #5 final check (commit 9fdbf38)

Scope: the `c41fe38..9fdbf38` delta (`session.py`, `device.py`, `transport/{base,mock,hid_transport}.py`, 4 tests). HidTransport was read only, never instantiated. No hardware.

| Check | Result |
|---|---|
| `uv run pytest` | **664 passed, 1 skipped** |
| `uv run ruff check` / `ruff format --check` / `mypy src` | clean |

**R-H1: FIXED.**
- **`zombie_write_shifted.py` and `zombie_session.py`:** the old session's first `pump()` now raises `TransportClosedError("this device session was closed")`. No frame reaches the device.
- **The epoch guard alone holds:** `epoch_only.py` forces the `_closed` flag back to `False`. `pump`, `resync` and `SafeWriter.write` on the old session are all still refused ("the transport was reopened by another session"). The epoch was 1 for S1 and 2 for S2, nothing was written, and S2 kept working.
- **In the MCP path:** the refusal surfaces through `write_txn` / `read`. `_fail(S1)` is a no-op because S1 is no longer current, and the caller gets "not available … call the tool again".

**Epoch ordering:**
- **No bump on a failed open:** `HidTransport.open` bumps only after `open_path` has succeeded and the reader thread has started. Enumeration, busy and `open_path` failures raise first. The early return for an already-open transport does not bump. The mock bumps only on a closed → open transition.
- **No bump before the handle is open:** the bump comes after the handle opens and draining has started. The session reads `open_epoch` right after `transport.open()` returns.
- **No other open can slip in between:** every open runs inside `_ensure` under the manager lock, with the session's own lock held.
- **No off-by-one:** a session records the epoch it opened against, and any later reopen moves it.

One case worth spelling out: could an old session be mid-I/O while its successor reopens the transport? No. `_drop` → `close()` needs the old session's lock, so the close (and therefore the reopen) waits until any in-flight pump or write on it has finished.

**Deadlocks and refusal storms:** none found.
- `_check_alive` takes no lock, and the poller's closed checks happen inside locks it already takes. Lock order is unchanged.
- In normal use the current session's epoch never moves. Only dropped sessions are refused, and the manager never keeps a closed session as current: `_drop` clears it, and a failed open is never stored.
- The poller's closed check before and after taking the lock means it never pumps a dropped session. That also closes the report-theft variant.

**R-L1 kept: I agree.** `close()` must wait for the session lock anyway; it never closes under a verifying write. Holding the manager lock while it waits only stops a successor from opening the shared transport while that write is still running, so queueing behind it is the safer trade-off. The tool description now says so.

**NIT:** `open_epoch += 1` is unsynchronised. That is fine while every open is serialised by the manager lock, so it is worth a one-line comment saying it relies on that.

## Final recommendation

**Merge PR #5.**
- Every first-pass and re-review HIGH and MEDIUM is fixed and verified by reproducer.
- No open HIGH or MEDIUM remains.
- The deferred LOWs (L3, the rest of L4, L5, the rest of L6, N3, R-L2) should be tracked for Phase 4b / before Phase 5. L3 and L5 should land before the first live show.
