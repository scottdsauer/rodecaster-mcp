"""Secret / identity redaction for exports, logs and MCP resources (H20, fw 1.7.7)."""

from __future__ import annotations

import pytest

from rodecaster_duo_mcp.model.redaction import REDACTED, is_secret
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from tests import fixture_data as fx

SECRET = [
    # credentials (already covered before H20)
    ("NETWORK", "wifiPSK"),
    ("PROXY", "proxyPassword"),
    ("SIPADVANCED", "sipAccountPassword"),
    ("SIPADVANCED", "icecastPassword"),
    ("OAUTH", "verificationURL"),
    # SSIDs, including scan results (neighbours' networks)
    ("NETWORK", "wifiSSID"),
    ("WIFISCANRESULT", "wifiScanResultSSID"),
    ("NETWORK", "wifiScan1"),
    ("NETWORK", "wifiScan10"),
    # IP addresses and other network addressing
    ("NETWORK", "ipAddress"),
    ("NETWORK", "wifiIpAddress"),
    ("NETWORK", "cellIpAddress"),
    ("NETWORK", "gateway"),
    ("NETWORK", "wifiGateway"),
    ("NETWORK", "cellGateway"),
    ("NETWORK", "primaryDns"),
    ("NETWORK", "secondaryDns"),
    ("NETWORK", "subnetMask"),
    ("PROXY", "proxyAddress"),
    ("SIPADVANCED", "icecastAddress"),
    ("SIPADVANCED", "sipAccountProxyAddress"),
    ("SIPADVANCED", "sipNATTraversalServer"),
    ("SIPCALLSLOTS", "sipSlotCallAddress"),
    ("SIPADVANCED", "sipAccountDomain"),
    # serial numbers and radio IDs
    ("SYSTEM", "systemSerialNumber"),
    ("RADIOTX", "txDeviceSN"),
    ("INPUTSOURCE", "inputWirelessSN"),
    ("RADIORX", "rxRadioId"),
    # Bluetooth addresses, pairing and scan results
    ("NETWORK", "btConnectedAddress"),
    ("NETWORK", "btPairedNumber1"),
    ("NETWORK", "btPairedNumber5"),
    ("NETWORK", "btScan1"),
    ("NETWORK", "btScan10"),
    ("NETWORK", "btPairCode"),
    ("NETWORK", "btDoConnect"),
    ("NETWORK", "btDoDisconnect"),
    ("NETWORK", "btDoPair"),
    ("NETWORK", "btDoUnPair"),
    # usernames and account codes
    ("PROXY", "proxyUsername"),
    ("SIPADVANCED", "icecastUsername"),
    ("SIPADVANCED", "sipAccountUsername"),
    ("SIPADVANCED", "sipAccountAuthUsername"),
    ("SIPADVANCED", "sipNATTraversalUsername"),
    ("OAUTH", "userName"),
    ("OAUTH", "userCode"),
    ("SIPCALLING", "sipRodeCode"),
    # UUIDs and content that embeds them; call details
    ("CURRENTSHOW", "currentShowUUID"),
    ("SIPCALLSLOTS", "sipSlotCallUUID"),
    ("RECORDING", "recordingContent"),
    ("SIPCALLING", "sipIncomingCallDetails"),
    ("SIPCALLING", "sipOutgoingCallDetails"),
    ("SIPREGISTRATION", "sipRegistrationDetails"),
    # MAC addresses (any node)
    ("ANY", "ethMacAddress"),
]

NOT_SECRET = [
    ("CHANNEL", "channelOutputMute"),
    ("CHANNEL", "channelInputSource"),
    ("MIX", "mixMute"),
    ("NETWORK", "wifi"),
    ("NETWORK", "wifiScan"),
    ("NETWORK", "wifiDHCP"),
    ("NETWORK", "staticIpSet"),
    ("NETWORK", "btVisible"),
    ("NETWORK", "btDoScan"),
    ("NETWORK", "btConnectedType"),
    ("NETWORK", "wiredConnected"),
    ("SYSTEM", "boardType"),
    ("SYSTEM", "systemName"),
    ("SYSTEM", "systemFirmwareVersion"),
    ("INPUTSOURCE", "inputId"),
    ("INPUTSOURCE", "inputType"),
    ("CURRENTSHOW", "currentShowName"),
    ("GUI", "selectedBank"),
    ("SIPADVANCED", "icecastPort"),
    ("RADIOTX", "txBatteryLevel"),
    ("RECORDING", "recordingUID"),
    # "Address" only counts on network-ish nodes
    ("CHANNEL", "someAddressLike"),
]


@pytest.mark.parametrize(("node_type", "name"), SECRET)
def test_secret(node_type: str, name: str) -> None:
    assert is_secret(node_type, name)


@pytest.mark.parametrize(("node_type", "name"), NOT_SECRET)
def test_not_secret(node_type: str, name: str) -> None:
    assert not is_secret(node_type, name)


def _props(node: Node) -> set[tuple[str, str]]:
    out = {(node.type, n) for n in node.properties}
    for child in node.children:
        out |= _props(child)
    return out


def test_where_the_177_capture_held_private_values_is_redacted() -> None:
    # The properties that held the SSID, the IP, the TX serial and show UUIDs in
    # the private 1.7.7 capture (checked while building the fixture).
    held = {
        ("NETWORK", "wifiSSID"),
        ("NETWORK", "wifiIpAddress"),
        ("CURRENTSHOW", "currentShowUUID"),
        ("RECORDING", "recordingContent"),
        ("RADIOTX", "txDeviceSN"),
        ("INPUTSOURCE", "inputWirelessSN"),
    }
    props = _props(StateTree.from_full_sync_body(fx.duo177_body()).root)
    assert held <= props
    assert all(is_secret(t, n) for t, n in held)


REDACTED_ON_177 = {
    *(("NETWORK", f"btPairedNumber{i}") for i in range(1, 6)),
    *(("NETWORK", f"btScan{i}") for i in range(1, 11)),
    *(("NETWORK", f"wifiScan{i}") for i in range(1, 11)),
    ("NETWORK", "btConnectedAddress"), ("NETWORK", "btDoConnect"),
    ("NETWORK", "btDoDisconnect"), ("NETWORK", "btDoPair"), ("NETWORK", "btDoUnPair"),
    ("NETWORK", "btPairCode"), ("NETWORK", "cellGateway"), ("NETWORK", "cellIpAddress"),
    ("NETWORK", "cellSubnetMask"), ("NETWORK", "gateway"), ("NETWORK", "ipAddress"),
    ("NETWORK", "primaryDns"), ("NETWORK", "secondaryDns"), ("NETWORK", "subnetMask"),
    ("NETWORK", "wifiGateway"), ("NETWORK", "wifiIncorrectPSK"), ("NETWORK", "wifiIpAddress"),
    ("NETWORK", "wifiPSK"), ("NETWORK", "wifiSSID"), ("NETWORK", "wifiSubnetMask"),
    ("WIFISCANRESULT", "wifiScanResultSSID"),
    ("PROXY", "proxyAddress"), ("PROXY", "proxyPassword"), ("PROXY", "proxyUsername"),
    ("SIPADVANCED", "icecastAddress"), ("SIPADVANCED", "icecastPassword"),
    ("SIPADVANCED", "icecastUsername"), ("SIPADVANCED", "sipAccountAuthUsername"),
    ("SIPADVANCED", "sipAccountDomain"), ("SIPADVANCED", "sipAccountPassword"),
    ("SIPADVANCED", "sipAccountProxyAddress"), ("SIPADVANCED", "sipAccountUsername"),
    ("SIPADVANCED", "sipNATTraversalPassword"), ("SIPADVANCED", "sipNATTraversalServer"),
    ("SIPADVANCED", "sipNATTraversalUsername"), ("SIPADVANCED", "sipWebPassword"),
    ("SIPCALLING", "sipIncomingCallDetails"), ("SIPCALLING", "sipOutgoingCallDetails"),
    ("SIPCALLING", "sipRodeCode"), ("SIPCALLSLOTS", "sipSlotCallAddress"),
    ("SIPCALLSLOTS", "sipSlotCallUUID"), ("SIPREGISTRATION", "sipRegistrationDetails"),
    ("SYSTEM", "systemSerialNumber"), ("RADIOTX", "txDeviceSN"), ("RADIORX", "rxRadioId"),
    ("INPUTSOURCE", "inputWirelessSN"), ("CURRENTSHOW", "currentShowUUID"),
    ("RECORDING", "recordingContent"),
}  # fmt: skip
"""Every non-OAUTH property redacted on the 1.7.7 tree. A pattern change that hides
ordinary state (or stops hiding identity) shows up here."""


def test_redaction_set_on_the_177_tree_is_exactly_the_reviewed_list() -> None:
    props = _props(StateTree.from_full_sync_body(fx.duo177_body()).root)
    redacted = {(t, n) for t, n in props if is_secret(t, n) and t != "OAUTH"}
    assert redacted == REDACTED_ON_177
    assert {(t, n) for t, n in props if t == "OAUTH"} and all(
        is_secret(t, n) for t, n in props if t == "OAUTH"
    )


def test_json_export_redacts_planted_values() -> None:
    tree = StateTree.from_full_sync_body(fx.duo177_body())
    plants = {
        (14,): ("wifiSSID", "example-ssid"),
        (242,): ("currentShowUUID", "0123456789abcdef"),
    }
    for (i,), (name, value) in plants.items():
        tree.root.children[i].properties[name] = jv.VString(value)
    out = tree.to_json()["root"]["children"]
    for (i,), (name, value) in plants.items():
        assert out[i]["properties"][name] == REDACTED
        assert tree.to_json(redact=False)["root"]["children"][i]["properties"][name] == value
