"""Which properties are secrets or identity, for JSON export, logs and MCP resources.

Credentials come from PRIOR-ART-NOTES §7 (NETWORK.wifiPSK, proxyPassword,
SIPADVANCED sip*Password, icecastPassword, OAUTH.*). Checklist H20 on Scott's
Duo (fw 1.7.7, 2026-11-25) widened the list to identity data actually present
in a full sync:

* SSIDs (``wifiSSID``, ``wifiScanResultSSID``, the ``wifiScanN`` results);
* IP addressing (``*IpAddress*``; on NETWORK / PROXY / SIP* nodes also any
  ``*Address*``, gateways, DNS servers and subnet masks);
* serial numbers and radio IDs (``*SN``, ``*Serial*``, ``txDeviceSN``,
  ``inputWirelessSN``, ``rxRadioId``);
* Bluetooth addresses, pairings, scan results and pairing codes;
* usernames and account codes (``*Username*``, ``userName``, ``userCode``,
  ``sipRodeCode``, ``sipAccountDomain``, ``sipNATTraversalServer``);
* UUIDs (``*UUID*``), and ``recordingContent``, which embeds show UUIDs;
* SIP call / registration details.

Matching is case-insensitive. A committed fixture never relies on this list:
it is built with :mod:`.sanitize`, which zeroes every value.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Final

REDACTED: Final[str] = "<redacted>"

SECRET_NODE_TYPES: Final[frozenset[str]] = frozenset({"OAUTH"})

SECRET_NAME_PATTERNS: Final[tuple[str, ...]] = (
    # credentials
    "*password*",
    "*psk*",
    "*secret*",
    "*token*",
    "*apikey*",
    "*credential*",
    # SSIDs
    "*ssid*",
    # IP and MAC addresses
    "*ipaddress*",
    "*macaddress*",
    # serial numbers and radio IDs
    "*serial*",
    "*sn",
    "*wirelesssn*",
    "*radioid*",
    # Bluetooth
    "bt*address*",
    "btpaired*",
    "btscan?*",
    "btpaircode",
    "btdo*connect",
    "btdo*pair",
    # usernames and account identity
    "*username*",
    "usercode",
    "siprodecode",
    "sipaccountdomain",
    "sipnattraversalserver",
    # UUIDs and content that embeds them
    "*uuid*",
    "recordingcontent",
    # SIP call and registration details
    "*calldetails",
    "sipregistrationdetails",
)
"""Lower-case fnmatch patterns matched against the property name on any node."""

SECRET_SCOPED_PATTERNS: Final[tuple[tuple[str, str], ...]] = (
    ("NETWORK", "*address*"),
    ("NETWORK", "*gateway*"),
    ("NETWORK", "*dns*"),
    ("NETWORK", "*subnetmask*"),
    ("NETWORK", "wifiscan?*"),
    ("PROXY", "*address*"),
    ("SIP*", "*address*"),
)
"""(node type, lower-case property) patterns that only apply on those nodes."""


def is_secret_on_any_node(name: str) -> bool:
    """Conservative check when the node type is unknown: a scoped pattern counts
    on every node (over-redacting is harmless; leaking is not)."""
    lowered = name.lower()
    return any(fnmatchcase(lowered, p) for p in SECRET_NAME_PATTERNS) or any(
        fnmatchcase(lowered, p) for _t, p in SECRET_SCOPED_PATTERNS
    )


def is_secret(node_type: str, name: str) -> bool:
    if node_type in SECRET_NODE_TYPES:
        return True
    lowered = name.lower()
    if any(fnmatchcase(lowered, p) for p in SECRET_NAME_PATTERNS):
        return True
    upper_type = node_type.upper()
    return any(
        fnmatchcase(upper_type, t) and fnmatchcase(lowered, p) for t, p in SECRET_SCOPED_PATTERNS
    )
