# Runbook: first real write on the Duo, approved in Claude Code (issue #14)

**Who:** Scott, at the desk, with the Duo connected over USB.
**Time:** about 15 minutes.
**Result:** Claude, through this MCP server, mutes and unmutes Mic 1 on the Duo after
you approve each write in Claude Code. The server verifies each write by resyncing
and diffing the state tree.

Nothing in this runbook changes the safety rules. Rule 8 still holds: every first write
needs your explicit approval. This runbook is how you give it.

## How approval works (`RCD_APPROVAL=elicit`)

1. Claude calls `mute_channel("Channel 1")`.
2. The SafeWriter refuses it: `channelOutputMute` is not yet verified on Duo 1.7.7 (rule 8).
   Nothing is sent.
3. The server asks *you* through MCP elicitation. Claude Code shows a form with:
   - the device and firmware,
   - the exact target (`CHANNEL[26].channelOutputMute`, `False -> True`),
   - why it needs approval,
   - the exact report bytes,
   - a random 4-digit code.
4. Type the code and accept. Decline or cancel sends nothing, and so does a wrong code.
5. The server creates a one-shot grant bound to exactly that write (path, property, value,
   model, firmware), retries once, sends, then resyncs and diffs. The grant is revoked
   whether or not it was used, and expires after 2 minutes. The next write asks again.

Claude Code negotiates MCP protocol 2026-07-28. In that version the question arrives as an
`InputRequiredResult`, and Claude Code re-calls the tool with your answer. Older clients get
a mid-call `elicitation/create` request instead. Both are tested.

## Steps

1. **Quit the RØDECaster App.** It holds the USB control interface (rule 7, issue #32).
2. **Register a live server from this branch,** separate from your everyday dry-run one:

   ```sh
   claude mcp add rodecaster-live -s user \
     -e RCD_DRY_RUN=0 -e RCD_APPROVAL=elicit -e RCD_READ_ONLY=0 \
     -- uv run --directory ~/Projects/rcd-approval rodecaster-duo-mcp
   ```

   Disable the everyday `rodecaster-duo` server for this session, because only one process
   can hold the device (rule 7).
3. Start a new Claude Code session and ask: *"Call server_info and get_status on
   rodecaster-live."* Check:
   - `dry_run: false` and `approval: "elicit"`
   - model `Duo`, firmware `1.7.7`, `connected: true`
4. Ask: *"List channels and confirm Channel 1 is Mic 1 and unmuted."* Confirm it on the desk.
5. Ask: *"Mute Channel 1."* An approval form appears.
   - Check the target is `CHANNEL[26].channelOutputMute`, `False -> True`.
   - The bytes should be `01 01 01 01 1a ... 01 01 02` (byte 5 is the node index, 26 = 0x1a;
     the last byte 02 = true).
   - Type the code and accept.
6. **Watch the desk:** the Mic 1 mute button lights. The tool result should say `sent: true`,
   `verified: true`, plus "Sent with the owner's approval (one time)."
7. Ask: *"Unmute Channel 1."* Approve the new form (it has a new code). The mute light goes off.
8. Optional, the second #14 item: *"Turn HPF on for Channel 1"*, approve, then turn it off and
   approve again.
9. Ask Claude to call `release_device`. Then remove the live server:
   `claude mcp remove rodecaster-live -s user`. Re-enable `rodecaster-duo`.

## Afterwards

- Paste the tool results into issue #14.
- A follow-up PR adds `(DeviceModel.DUO, "1.7.7")` to `verified_on` for each property you
  approved and that verified, so future writes of those properties on this console don't
  ask. Approval alone never marks a property verified.

## If something goes wrong

- **"approval_unavailable":** the client didn't declare elicitation support. Use Claude Code
  2.x.
- **"verification_failed":** the write went out but the resync diff didn't match. Stop. Paste
  the result into #14; don't retry.
- **The desk controls freeze:** unplug and replug USB (rule 3). Report it in #34.
