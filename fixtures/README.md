# fixtures/

Recorded device data for offline tests: state dumps, notification captures and
decoded JSON trees. Tests run against these via a mock transport, so no
hardware is ever in the CI loop.

Naming: `duo-fw<version>/<what>.<ext>`, e.g.
`duo-fw1.7.7/full-sync-structure.frame`. Always stamp the firmware version, and
add a `manifest.toml` (counts, sha256) and a `NOTICE.md` (provenance).

**Never commit a raw capture.** A Duo full sync contains the Wi-Fi password,
the SSID, IP addresses, serial numbers, UUIDs and account names. Commit only a
**structural** fixture: decode the capture, zero every value with
`rodecaster_mcp.model.sanitize.sanitize_structure` (see
`scripts/make_structure_fixture.py`; record the private capture with
`scripts/capture_full_sync.py`), and add a test that scans the committed
bytes for the capture's private values. Notification vectors (paths, names,
bools) are fine. The repo is private now but is planned to go public, and git
history is forever.

## Third-party fixtures

`third_party/<author>/<model>-fw<version>/` holds fixtures copied unmodified
from other MIT projects. Each directory has a `NOTICE.md` with provenance,
checksum and the upstream license text. They are already sanitized upstream.
