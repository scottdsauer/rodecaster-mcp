# Third-party notices

This project did not reverse-engineer the RØDECaster protocol. Other people did
that work and published it under the MIT License. Our code is a fresh Python
implementation, but several modules port the *behaviour* of the projects below
(their docstrings say so), and one fixture is their data. We include each
project's copyright notice here.

| Project | Copyright (from its LICENSE) | What we took from it | Where |
|---|---|---|---|
| [Yeradon/rodecaster-protocol](https://github.com/Yeradon/rodecaster-protocol) (Rust) | Copyright (c) 2026 Yeradon | **The reference implementation.** It identified the protocol as JUCE `ValueTreeSynchroniser`. We ported its JUCE var codec, its USB report framing and reassembly, and its layout discovery. Its Duo fw 1.7.4 full-sync capture ships here as a test fixture | `protocol/juce_var.py`, `protocol/hid_framing.py`, `protocol/tcp_frame.py`, `model/layout.py`, `fixtures/third_party/yeradon/` (has its own NOTICE) |
| [seanheiney/rodey](https://github.com/seanheiney/rodey) (Python) | Copyright (c) 2026 rodecaster contributors | The most detailed protocol write-up (PROTOCOL.md), plus property names, constants, the secret list for redaction, and the report-1 / firmware-mode hazards that shaped our safety rules. **It already ships an MCP server** for the Pro II | `protocol/constants.py`, `protocol/hid_framing.py`, `model/redaction.py`, `safety/denylist.py`, CLAUDE.md rule 1 |
| [gcdkgrnvle/companion-module-rode-rodecaster2](https://github.com/gcdkgrnvle/companion-module-rode-rodecaster2) (JS) | Copyright (c) 2022 Bitfocus AS - Open Source (module by gcdkgrnvle) | Runtime layout discovery, device matching without hard-coded product IDs, model detection from `SYSTEM.boardType` | `model/layout.py`, `model/capabilities.py`, `transport/hid_transport.py` |
| [x1h0/rcp2-cli](https://github.com/x1h0/rcp2-cli) (Rust) | Copyright (c) 2026 x1h0 | Duo and Pro II product-ID tables, and the hint that report 1 isn't needed (we then confirmed it on a Duo, H1). SMART pad facts (no code ported): pad audio lives under `pads/<padIdx + 1>/`, its upload sequence (Transfer Mode, remount, childAdded `PAD` with default properties), and how it recognises the console's storage volume ("File-Stor Gadget", skipping an empty LUN) | `transport/hid_transport.py`, `session.py`, `domain/pads.py` (docstring), `docs/specs/2026-11-29-smart-pad-templates-design.md` |
| [RitzOli/companion-module-rode-rodecaster-pro2](https://github.com/RitzOli/companion-module-rode-rodecaster-pro2) (JS) | Copyright (c) 2026 Olivier RIOU | The warning about a second 0xFF00 interface, and firmware decoded from `bcdDevice` | `transport/hid_transport.py` |
| [ernestoacostame/CasterManager](https://github.com/ernestoacostame/CasterManager) (Python) | Copyright (c) 2026 CasterManager Contributors | Device-model tables (it builds on rcp2-cli) | research only |

Not MIT, and so used for facts only: [ShaunPreece/AccessCaster](https://github.com/ShaunPreece/AccessCaster)
is GPL-3.0. We read its `docs/SOUNDPADS.md` and `docs/RODECASTER_PROTOCOL.txt`
for SMART pad *behaviour* (padType and padMixerMode codes, envelope semantics,
file-format and extension rules, Transfer Mode, effect-object orphans) and cite
it where we rely on it (`domain/pads.py`, the SMART pad design spec). No code
or text was copied. Also cited inside gcdkgrnvle's module but not reviewed by
us: rodecasterpro2-linux's `rcp2-proto`.

The full source-by-source reading notes, with file and line citations, are in
[docs/research/PRIOR-ART-NOTES.md](docs/research/PRIOR-ART-NOTES.md).

## MIT License (applies to each project above, with its own copyright line)

```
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
