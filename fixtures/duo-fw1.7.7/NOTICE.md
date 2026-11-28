# Structural fixture: Duo full sync (firmware 1.7.7)

**Captured from the maintainer's own unit, all values zeroed.**

| File | What |
|---|---|
| `full-sync-structure.frame` | One full-sync message, `u32le body_len \| JUCE fullSync body`. sha256 in `manifest.toml`, checked by `tests/test_fixture_duo177.py`. |
| `manifest.toml` | Provenance, counts and the layout `discover_layout` finds. |
| `mic1-mute-press.toml` | The 32 notifications from pressing Mic 1 mute twice (checklist H3). Paths, names and bools only. |

## How it was made

1. Scott's Duo (firmware 1.7.7) was opened read-only on 2026-11-25 and sent
   only session-open. It answered with one full sync: 584 report-4s, no drops.
2. The raw reports were reassembled and decoded with this project's codec.
3. `rodecaster_duo_mcp.model.sanitize.sanitize_structure` replaced **every
   property value** with a neutral value of the same type: int and int64 0,
   bool false, double 0.0, string `""`, binary and arrays empty. Node types,
   property names, property order and the tree shape are kept.
   The only values kept are `SYSTEM.boardType` (1) and
   `SYSTEM.systemFirmwareVersion` ("1.7.7"), the model and firmware constants
   model detection needs, as in Yeradon's 1.7.4 fixture. Neither is
   unit-specific.
4. The tree was re-encoded and written with `scripts/make_structure_fixture.py`.

The raw capture is **not** committed: it contains the Wi-Fi password, the
SSID, IP addresses, serial numbers, UUIDs and account names.

## What the tests check

- Every value except the two above is neutral (`sanitize_structure` is a fixed
  point of the decoded file).
- Every string in the file is a node type or property name.
- With `RCD_PRIVATE_CAPTURE=/path/to/raw-reports.bin` set, a local-only test
  also scans the file for every string and every distinctive number in the
  private capture.

## Use it for

Structure, layout and codec tests only: never for value semantics. Since every
`channelInputSource` is 0 here, every strip looks like source 0.
