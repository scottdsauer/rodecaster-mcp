"""Safety layer: the single gate every outbound property write passes.

- :mod:`.denylist`: permanent denylist (firmware/update/reset, SD erase, shows,
  ``systemChannelSelected``, faders, ...). Beats the allowlist, always.
- :mod:`.allowlist`: tiered allowlist; verification per (model, firmware) in
  ``verified_on``, empty for every entry so far.
- :mod:`.gate`: path must exist in the current tree, property must already be
  on the node, allowlisted at the enabled tier, not denylisted, right type,
  valid value. Fader writes refused.
- :mod:`.recovery`: the recovery exception to rule 2 (restore of snapshot
  values outside the allowlist; owner approval every time).
- :mod:`.verify`: verification by resync + diff (the device does not echo).
- :mod:`.writer`: :class:`SafeWriter`: dry-run (``RCD_DRY_RUN``, default on),
  approval hook (default: refuse unverified), send, verify.

Report 1 is guarded separately, in ``protocol.hid_framing.check_outbound_report``,
which every transport runs on every write.
"""

from rodecaster_mcp.safety.allowlist import (
    ALLOWLIST,
    AllowEntry,
    Tier,
    VerifyPolicy,
    find_entry,
)
from rodecaster_mcp.safety.denylist import (
    DANGER_WORDS,
    DENYLIST,
    DenyRule,
    deny_node_reason,
    deny_reason,
)
from rodecaster_mcp.safety.gate import ApprovedWrite, WriteGate, WriteRefusedError, WriteRequest
from rodecaster_mcp.safety.verify import VOLATILE, VerificationResult, verify_write
from rodecaster_mcp.safety.writer import (
    ApprovalHook,
    ApprovalRequiredError,
    DryRunRecord,
    SafeWriter,
    SentUnverifiedError,
    WriteResult,
    WriteVerificationError,
    refuse_unverified,
)

__all__ = [
    "ALLOWLIST",
    "DANGER_WORDS",
    "DENYLIST",
    "VOLATILE",
    "AllowEntry",
    "ApprovalHook",
    "ApprovalRequiredError",
    "ApprovedWrite",
    "DenyRule",
    "DryRunRecord",
    "SafeWriter",
    "SentUnverifiedError",
    "Tier",
    "VerificationResult",
    "VerifyPolicy",
    "WriteGate",
    "WriteRefusedError",
    "WriteRequest",
    "WriteResult",
    "WriteVerificationError",
    "deny_node_reason",
    "deny_reason",
    "find_entry",
    "refuse_unverified",
    "verify_write",
]
