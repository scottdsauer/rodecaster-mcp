"""Issue #10: hardware verification is per (model, firmware), never global.

A property verified on Scott's Duo (fw 1.7.7) must not count as verified on a
Pro II, or on a Duo running other firmware (CLAUDE.md rule 8). Mute polarity
(rule 4) and "tested firmware" follow the same rule. Real writes stay limited
to the models in ``REAL_WRITE_MODELS`` (the Duo) until the Pro II passes its
own discovery (PLAN.md Phase 1b) and both owners approve adding it.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from rodecaster_mcp.domain import mute
from rodecaster_mcp.model.capabilities import (
    TESTED_FIRMWARE,
    DeviceIdentity,
    DeviceModel,
    device_key,
    firmware_tested,
)
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.safety import (
    ALLOWLIST,
    AllowEntry,
    ApprovalRequiredError,
    WriteGate,
    WriteRefusedError,
)
from rodecaster_mcp.safety import writer as writer_module
from tests.test_safety_review import STRIP, allow_only, root, setup, yes

DUO = DeviceModel.DUO
PRO2 = DeviceModel.PRO2
DUO_177 = (DUO, "1.7.7")
PRO2_180 = (PRO2, "1.8.0")


def ident(model: DeviceModel, fw: str | None) -> DeviceIdentity:
    board = {DUO: 1, PRO2: 0}.get(model)
    return DeviceIdentity(model, board, None, fw, "boardType")


def verified(e: AllowEntry, *keys: tuple[DeviceModel, str]) -> AllowEntry:
    return replace(e, verified_on=frozenset(keys))


def entry(node_type: str, prop: str) -> AllowEntry:
    return next(e for e in ALLOWLIST if (e.node_type, e.property) == (node_type, prop))


# --- device keys and tested firmware ------------------------------------------------------


def test_device_key_needs_a_known_model_and_firmware() -> None:
    assert device_key(ident(DUO, "1.7.7")) == DUO_177
    assert device_key(ident(PRO2, "1.6.8")) == (PRO2, "1.6.8")
    assert device_key(ident(DUO, None)) is None
    assert device_key(ident(DeviceModel.UNKNOWN, "1.7.7")) is None


def test_tested_firmware_is_per_model() -> None:
    assert TESTED_FIRMWARE[DUO] == frozenset({"1.7.4", "1.7.7"})
    assert TESTED_FIRMWARE[PRO2] == frozenset()  # nothing tested on a Pro II yet
    assert firmware_tested(ident(DUO, "1.7.7"))
    assert not firmware_tested(ident(PRO2, "1.7.7"))  # a Duo version string is not a Pro II test
    assert not firmware_tested(ident(DUO, "1.7.8"))
    assert not firmware_tested(ident(DeviceModel.UNKNOWN, "1.7.7"))


# --- allowlist entries ------------------------------------------------------------------


def test_only_tier1_is_verified_and_only_on_duo_177() -> None:
    """Only the Tier 1 pair is verified, and only on Duo 1.7.7 (#14, 2026-11-28)."""
    verified = {(e.node_type, e.property): e.verified_on for e in ALLOWLIST if e.verified_on}
    duo177 = frozenset({(DeviceModel.DUO, "1.7.7")})
    assert verified == {
        ("CHANNEL", "channelOutputMute"): duo177,
        ("CHANNEL", "hpfOn"): duo177,
    }


def test_verification_matches_model_and_firmware_exactly() -> None:
    e = verified(entry("CHANNEL", "hpfOn"), DUO_177)
    assert e.verified_for(ident(DUO, "1.7.7"))
    assert not e.verified_for(ident(DUO, "1.7.8"))
    assert not e.verified_for(ident(DUO, "1.7.4"))
    assert not e.verified_for(ident(PRO2, "1.7.7"))
    assert not e.verified_for(ident(DUO, None))
    assert not e.verified_for(ident(DeviceModel.UNKNOWN, "1.7.7"))


def test_verified_on_labels_are_readable() -> None:
    e = verified(entry("CHANNEL", "hpfOn"), DUO_177, (PRO2, "1.6.8"))
    assert e.verified_labels() == ["RØDECaster Duo 1.7.7", "RØDECaster Pro II 1.6.8"]


def test_gate_rejects_an_entry_with_forged_verification() -> None:
    with pytest.raises(ValueError, match="allowlist"):
        WriteGate(allowlist=(verified(entry("CHANNEL", "hpfOn"), (DUO, "1.7.4")),))


# --- mute polarity ---------------------------------------------------------------------


def test_mute_polarity_verified_only_on_duo_177_and_pro2_180() -> None:
    assert set(mute.MUTE_POLARITY_VERIFIED) == {DUO_177, PRO2_180}
    assert mute.mute_polarity_verified(ident(DUO, "1.7.7"))
    assert mute.mute_polarity_verified(ident(PRO2, "1.8.0"))
    assert not mute.mute_polarity_verified(ident(DUO, "1.7.4"))
    assert not mute.mute_polarity_verified(ident(PRO2, "1.7.7"))
    assert not mute.mute_polarity_verified(ident(DUO, "1.8.0"))
    assert not mute.mute_polarity_verified(ident(PRO2, None))
    assert not mute.mute_polarity_verified(ident(DUO, None))


# --- the writer ------------------------------------------------------------------------


def test_real_writes_are_limited_to_the_duo() -> None:
    assert writer_module.REAL_WRITE_MODELS == frozenset({DUO})


def test_duo_verification_writes_without_approval_on_that_firmware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allow_only(monkeypatch, verified(entry("CHANNEL", "hpfOn"), DUO_177))
    w, _, dev = setup(root(board=1, fw="1.7.7"), gate=WriteGate())
    w.write(STRIP, "hpfOn", jv.VBool(True))
    assert dev.received[-1] == ch.PropertyChanged(STRIP, "hpfOn", jv.VBool(True))


def test_duo_verification_does_not_carry_to_other_firmware(monkeypatch: pytest.MonkeyPatch) -> None:
    allow_only(monkeypatch, verified(entry("CHANNEL", "hpfOn"), DUO_177))
    w, _, dev = setup(root(board=1, fw="1.7.8"), gate=WriteGate())
    with pytest.raises(ApprovalRequiredError, match=r"RØDECaster Duo 1\.7\.8"):
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert dev.received == []


def test_pro2_verification_does_not_unlock_a_duo(monkeypatch: pytest.MonkeyPatch) -> None:
    allow_only(monkeypatch, verified(entry("CHANNEL", "hpfOn"), (PRO2, "1.7.7")))
    w, _, dev = setup(root(board=1, fw="1.7.7"), gate=WriteGate())
    with pytest.raises(ApprovalRequiredError, match="rule 8"):
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert dev.received == []


def test_pro2_real_write_refused_even_if_verified_and_approved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allow_only(monkeypatch, verified(entry("CHANNEL", "hpfOn"), (PRO2, "1.7.7")))
    w, _, dev = setup(root(board=0, fw="1.7.7"), gate=WriteGate(), approval=yes)
    with pytest.raises(WriteRefusedError) as info:
        w.write(STRIP, "hpfOn", jv.VBool(True))
    assert info.value.code == "model"
    assert dev.received == []


def test_mute_on_untested_duo_firmware_needs_polarity_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The entry itself is verified on 1.7.4, but polarity was only checked on 1.7.7.
    allow_only(monkeypatch, verified(entry("CHANNEL", "channelOutputMute"), (DUO, "1.7.4")))
    w, _, dev = setup(root(board=1, fw="1.7.4"), gate=WriteGate())
    with pytest.raises(ApprovalRequiredError, match="polarity"):
        w.write(STRIP, "channelOutputMute", jv.VBool(True))
    assert dev.received == []


# --- PR #19 review follow-ups ---------------------------------------------------------------


def test_tested_firmware_cannot_be_changed_at_runtime() -> None:
    with pytest.raises(TypeError):
        TESTED_FIRMWARE[PRO2] = frozenset({"1.7.7"})  # type: ignore[index]


def test_polarity_map_cannot_be_changed_at_runtime() -> None:
    with pytest.raises(TypeError):
        mute.MUTE_POLARITY_VERIFIED[(PRO2, "1.7.7")] = "2026-12-01"  # type: ignore[index]


def test_approval_hook_is_told_which_device_it_approves_for() -> None:
    """A hook can approve for one (model, firmware) and refuse every other."""
    seen: list[DeviceIdentity] = []

    def only_duo_174(_approved: object, ident: DeviceIdentity) -> bool:
        seen.append(ident)
        return device_key(ident) == (DUO, "1.7.4")

    # 1.7.4 and 1.7.8: nothing is verified there, so the hook decides.
    ok, _, dev = setup(root(fw="1.7.4"), approval=only_duo_174)
    ok.write(STRIP, "hpfOn", jv.VBool(True))
    assert dev.received  # approved for Duo 1.7.7

    other, _, dev2 = setup(root(fw="1.7.8"), approval=only_duo_174)
    with pytest.raises(ApprovalRequiredError):
        other.write(STRIP, "hpfOn", jv.VBool(True))
    assert dev2.received == []
    assert [i.firmware for i in seen] == ["1.7.4", "1.7.8"]
