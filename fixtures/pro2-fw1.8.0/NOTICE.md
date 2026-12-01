# Structural fixture: Pro II full sync (firmware 1.8.0)

**Captured from the maintainer's own unit, all values zeroed.**

| File | What |
|---|---|
| `full-sync-structure.frame` | One full-sync message, `u32le body_len \| JUCE fullSync body`. sha256 in `manifest.toml`, checked by `tests/test_fixture_pro2_180.py`. |
| `manifest.toml` | Provenance, counts and the layout `discover_layout` finds. |
| `mic1-mute-press.toml` | The 32 notifications from pressing channel 1 mute twice (checklist P-H3). Paths, names and bools only. |

## How it was made

1. Yash's Pro II (firmware 1.8.0, main USB-C port) was opened read-only on
   2026-11-30 with `scripts/capture_full_sync.py`, which sends only
   session-open. It answered with one full sync in 0.40 s: 614 report-4s, no
   drops, no desyncs (checklist P-H1).
2. The raw reports were reassembled and decoded with this project's codec.
3. `rodecaster_mcp.model.sanitize.sanitize_structure` replaced **every
   property value** with a neutral value of the same type: int and int64 0,
   bool false, double 0.0, string `""`, binary and arrays empty. Node types,
   property names, property order and the tree shape are kept.
   The only values kept are `SYSTEM.boardType` (0) and
   `SYSTEM.systemFirmwareVersion` ("1.8.0"), the model and firmware constants
   model detection needs. Neither is unit-specific.
4. The tree was re-encoded and written with `scripts/make_structure_fixture.py`.

The raw capture is **not** committed: it contains the Wi-Fi password, the
SSID, IP addresses, serial numbers, UUIDs and account names.

## What the tests check

- Every value except the two above is neutral (`sanitize_structure` is a fixed
  point of the decoded file).
- Every string in the file is a node type or property name.
- With `RCD_PRIVATE_CAPTURE_PRO2=/path/to/raw-reports.bin` set, a local-only
  test also scans the file for every string and every distinctive number in
  the private capture.

## Use it for

Structure, layout and codec tests only: never for value semantics. Since every
`channelInputSource` is 0 here, every strip looks like source 0.
