# Third-party fixture: Yeradon Duo full sync (firmware 1.7.4)

Files in this directory are copied **unmodified** from
[Yeradon/rodecaster-protocol](https://github.com/Yeradon/rodecaster-protocol),
path `tests/fixtures/duo/fw-1.7.4/`, at commit
`9373ccecb7ec9b03b398b2214515b4b2a0ef3ddb` (2026-09-11):

| File | sha256 |
|---|---|
| `full-sync.frame` | `b4f665dcace5f9d85552a940bfed655c080d441e97a4b3c9d3e043cd291a574d` (matches `manifest.toml`; checked by `tests/test_fixture_duo.py`) |
| `manifest.toml` | provenance and expected topology, as published by Yeradon |

## What it is (and is not)

- One full-sync message from a real **RØDECaster Duo on firmware 1.7.4**,
  captured 2026-07-28 from the on-device `rc_audio_mixer` service.
- **TCP-bridge capture, not USB.** The file is Yeradon's TCP transport frame:
  `u32le magic 0xF2B49E2C | u32le payload length | JUCE ValueTreeSynchroniser payload`.
  It is not a USB HID report stream. Our tests re-chunk the payload into
  report-4s to exercise the HID reassembler, but that is synthetic: no one has
  committed a real Duo USB HID capture yet.
- **Sanitized** by Yeradon's `examples/sanitize_full_sync.rs`: node and
  property names, order, value types, array/binary lengths, `boardType` and
  `systemFirmwareVersion` are preserved; identity, credential, user-content and
  state values are replaced with neutral values (strings become `<redacted>`,
  numbers are zeroed). Use it for structure and codec tests only, never for
  value semantics.
- It contains pre-existing **tree pollution** (properties on nodes that should
  not have them, e.g. `MIX[115].creenTouched`); see
  `docs/research/PRIOR-ART-NOTES.md` §5.2.

## License

Copyright (c) 2026 Yeradon. Used under the MIT License:

```
MIT License

Copyright (c) 2026 Yeradon

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
