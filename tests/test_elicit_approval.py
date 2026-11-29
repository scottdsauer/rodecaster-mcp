"""Owner approval of first real writes through MCP elicitation (RCD_APPROVAL=elicit).

Runs against the simulated Duo 1.7.7 from test_mcp_server; no hardware.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from mcp import types
from mcp.client import Client

from rodecaster_mcp.config import approval_from_env
from rodecaster_mcp.device import DeviceManager
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety import approval as appr
from rodecaster_mcp.server import Settings, build_server
from tests.test_mcp_server import MIC1, Rig, call, call_error

# --- unit: grants ----------------------------------------------------------------------


def _key(value: str = "bool:True", fw: str | None = "1.7.7") -> appr.GrantKey:
    return appr.GrantKey((26,), "channelOutputMute", value, "Duo", fw)


def test_grant_is_single_use() -> None:
    g = appr.OneShotGrants()
    g.grant(_key())
    assert g.consume(_key()) is True
    assert g.consume(_key()) is False


def test_grant_is_bound_to_the_exact_write() -> None:
    g = appr.OneShotGrants()
    g.grant(_key())
    assert g.consume(_key(value="bool:False")) is False
    assert g.consume(_key(fw="1.7.8")) is False
    assert g.consume(_key()) is True


def test_grant_expires() -> None:
    now = [0.0]
    g = appr.OneShotGrants(ttl_s=10, clock=lambda: now[0])
    g.grant(_key())
    now[0] = 11.0
    assert g.consume(_key()) is False
    assert len(g) == 0


def test_revoke() -> None:
    g = appr.OneShotGrants()
    g.grant(_key())
    g.revoke(_key())
    assert g.consume(_key()) is False


def test_pending_tokens_are_single_use_and_expire() -> None:
    now = [0.0]
    p = appr.PendingApprovals(ttl_s=10, clock=lambda: now[0])
    t = p.issue(_key(), "1234")
    assert p.take("forged-token") is None
    assert p.take(t) == (_key(), "1234")
    assert p.take(t) is None
    t2 = p.issue(_key(), "5678")
    now[0] = 11.0
    assert p.take(t2) is None


def test_confirm_code_is_four_digits() -> None:
    codes = {appr.new_confirm_code() for _ in range(50)}
    assert all(re.fullmatch(r"\d{4}", c) for c in codes)
    assert len(codes) > 1


def test_approval_env() -> None:
    assert approval_from_env({}) == "off"
    assert approval_from_env({"RCD_APPROVAL": " "}) == "off"
    assert approval_from_env({"RCD_APPROVAL": "ELICIT"}) == "elicit"
    with pytest.raises(ValueError):
        approval_from_env({"RCD_APPROVAL": "yes"})


# --- end to end through the MCP client --------------------------------------------------


class Owner:
    """A scripted human answering elicitation prompts."""

    def __init__(self, action: str = "accept", code: str | None = None) -> None:
        self.action = action
        self.code = code  # None: copy the code from the prompt (a correct approval)
        self.prompts: list[str] = []
        self.schemas: list[dict[str, Any]] = []

    async def __call__(self, context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        assert isinstance(params, types.ElicitRequestFormParams)
        self.prompts.append(params.message)
        self.schemas.append(dict(params.requested_schema))
        if self.action != "accept":
            return types.ElicitResult(action=self.action)  # type: ignore[arg-type]
        code = self.code
        if code is None:
            m = re.search(r"type the code (\d{4})", params.message)
            assert m, params.message
            code = m.group(1)
        return types.ElicitResult(action="accept", content={"confirm_code": code})


def make(rig: Rig, approval: str = "elicit") -> tuple[Any, DeviceManager]:
    s = Settings(dry_run=False, approval=approval)
    mgr = DeviceManager(dry_run=False, write_tier=s.write_tier, transport_factory=rig.factory)
    return build_server(s, manager=mgr), mgr


@pytest.fixture
def rig() -> Rig:
    """A Duo on firmware 1.7.4: tested, but nothing is verified on it, so every
    real write needs the owner's approval. (On 1.7.7 mute and HPF are verified
    since 2026-11-28, #14.)"""
    r = Rig()
    r.root.children[13].properties["systemFirmwareVersion"] = jv.VString("1.7.4")
    return r


MUTE = ch.PropertyChanged(MIC1, "channelOutputMute", jv.VBool(True))


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_approved_first_write_is_sent_once_and_verified(rig: Rig, mode: str) -> None:
    """auto negotiates 2026-07-28 (InputRequiredResult, what Claude Code uses);
    legacy asks mid-call with elicitation/create."""
    server, mgr = make(rig)
    owner = Owner()
    async with Client(server, elicitation_callback=owner, mode=mode) as c:
        out = await call(c, "mute_channel", {"channel": "Channel 1"})
        assert out["sent"] is True and out["verified"] is True
        assert "owner's approval" in out["message"]
    assert rig.property_writes() == [MUTE]
    assert rig.root.children[26].properties["channelOutputMute"] == jv.VBool(True)
    assert len(mgr.grants) == 0  # spent, nothing left over
    (prompt,) = owner.prompts
    assert "CHANNEL[26].channelOutputMute" in prompt
    assert "False -> True" in prompt and "report 1:" in prompt
    assert "rule 8" in prompt


async def test_approval_does_not_carry_over_to_the_next_write(rig: Rig) -> None:
    server, _ = make(rig)
    owner = Owner()
    async with Client(server, elicitation_callback=owner) as c:
        await call(c, "mute_channel", {"channel": "Channel 1"})
        await call(c, "unmute_channel", {"channel": "Channel 1"})
    assert len(owner.prompts) == 2  # each first-write is asked separately


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_wrong_code_sends_nothing(rig: Rig, mode: str) -> None:
    server, mgr = make(rig)
    async with Client(server, elicitation_callback=Owner(code="nope"), mode=mode) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert "did not match" in msg
    assert rig.property_writes() == []
    assert len(mgr.grants) == 0


@pytest.mark.parametrize("action", ["decline", "cancel"])
async def test_decline_or_cancel_sends_nothing(rig: Rig, action: str) -> None:
    server, _ = make(rig)
    async with Client(server, elicitation_callback=Owner(action=action)) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert action in msg and "nothing was sent" in msg
    assert rig.property_writes() == []


async def test_approval_off_keeps_refusing_without_asking(rig: Rig) -> None:
    server, _ = make(rig, approval="off")
    owner = Owner()
    async with Client(server, elicitation_callback=owner) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert "not_hardware_verified" in msg
    assert owner.prompts == []
    assert rig.property_writes() == []


async def test_client_without_elicitation_cannot_approve(rig: Rig) -> None:
    server, _ = make(rig)
    async with Client(server) as c:
        msg = await call_error(c, "mute_channel", {"channel": "Channel 1"})
    assert "approval_unavailable" in msg
    assert rig.property_writes() == []


async def test_dry_run_never_asks(rig: Rig) -> None:
    s = Settings(dry_run=True, approval="elicit")
    mgr = DeviceManager(dry_run=True, transport_factory=rig.factory)
    owner = Owner()
    async with Client(build_server(s, manager=mgr), elicitation_callback=owner) as c:
        out = await call(c, "mute_channel", {"channel": "Channel 1"})
    assert out["dry_run"] is True and out["sent"] is False
    assert owner.prompts == []


async def test_approval_never_bypasses_the_gate(rig: Rig) -> None:
    server, _ = make(rig)
    owner = Owner()
    async with Client(server, elicitation_callback=owner) as c:
        # Tier 2 processing is refused by the gate before approval is ever considered.
        args = {"channel": "Channel 1", "processor": "compressor", "enabled": True}
        msg = await call_error(c, "set_processing", args)
    assert "tier" in msg.lower()
    assert owner.prompts == []
    assert rig.property_writes() == []


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_code_and_target_are_on_the_form_field_itself(rig: Rig, mode: str) -> None:
    """Claude Code showed the field but not the message (desk, 2026-11-28): the
    owner had no code to type. The field title/description must carry both, on
    both protocol paths (#57: the legacy ctx.elicit path had a bare field)."""
    server, _ = make(rig)
    owner = Owner()
    async with Client(server, elicitation_callback=owner, mode=mode) as c:
        await call(c, "mute_channel", {"channel": "Channel 1"})
    (prompt,) = owner.prompts
    code = re.search(r"type the code (\d{4})", prompt)
    assert code
    field = owner.schemas[0]["properties"]["confirm_code"]
    assert code.group(1) in field["title"]
    assert "CHANNEL[26].channelOutputMute" in field["description"]
    assert "False -> True" in field["description"]
    assert prompt.startswith("Approve CHANNEL[26].channelOutputMute")


def test_both_paths_render_the_same_approval_field(rig: Rig) -> None:
    """approval_form (legacy) and approval_schema (modern) must not drift (#57)."""
    from mcp.server.elicitation import render_elicitation_schema

    from rodecaster_mcp.model.tree import StateTree
    from rodecaster_mcp.safety import approval as appr
    from rodecaster_mcp.safety.gate import WriteGate, WriteRequest

    tree = StateTree(rig.root)
    approved = WriteGate().check(tree, WriteRequest(MIC1, "hpfOn", jv.VBool(True)))
    legacy = render_elicitation_schema(appr.approval_form(approved, "1234"))
    modern = appr.approval_schema(render_elicitation_schema(appr.ApprovalForm), approved, "1234")
    assert legacy["properties"]["confirm_code"] == modern["properties"]["confirm_code"]
    assert legacy["required"] == modern["required"] == ["confirm_code"]
