# One Week, Two Consoles, Zero Bricked Devices: Building an MCP Server for the RØDECaster

*Rough draft — Scott Sauer & Yash Khemani — December 2026*

<!--
DRAFT NOTES
- [YASH] markers = spots that need Yash's own words. Don't fill these in for him.
- Facts below are from git history, PRs, and STATUS.md as of 2026-12-01. Re-check numbers before publishing.
- Target length after edits: ~1,500 words. Currently long on purpose; cut freely.
-->

## The itch

I have a RØDECaster Duo on my desk. Yash has a RØDECaster Pro II. Both are great podcast consoles, and both have the same problem for someone who lives in a terminal: everything is knobs, a touchscreen, and a companion app. There's no official API and no developer key. If you want software to talk to it, the only sanctioned route is MIDI mode.

I wanted to learn the Model Context Protocol by building something real, not another weather-API demo. "Let an AI assistant read my podcast console, and with my approval, change it" seemed like the right size: real hardware, real stakes, small enough to finish.

The rule from day one: **agents do most of the work, but the hardware has guardrails no agent can talk its way around.**

## Standing on other people's reverse engineering

We didn't start from zero, and I want to say that plainly up front. The RØDECaster speaks a vendor USB HID protocol that other people have already mapped out:

- **Yeradon/rodecaster-protocol** figured out that the console's state is a JUCE ValueTree, synced with JUCE's `ValueTreeSynchroniser`. That one insight explains most of the wire format.
- **seanheiney/rodey** is a Python implementation for the Pro II, and it already ships its own MCP server.
- **rcp2-cli** and others filled in more of the details.

At one point a few days in, I stopped and asked:

> "I feel like we just copied someone else's repo and called it my own. Have you done anything different yet in terms of building the MCP server?"

Fair question. At that point the honest answer was "not much." The protocol knowledge belonged to others. We'd sent zero real writes. We'd never driven the server end to end from Claude on actual hardware. We had plenty of PRs, issues and specs, and not much working output to show for them.

So we did two things. First, credit: a `THIRD_PARTY_NOTICES.md` with every MIT copyright line, a README credits section that says rodey already ships an MCP server, and a standing rule that any new port from prior art gets its notice in the same PR. Second, a litmus test for "this is actually ours": **Claude, through our server, reads the Duo and performs one owner-approved, verified write.** More on how that went below.

## What we actually built

`rodecaster-mcp` is an open-source Python MCP server. It talks to the console over USB, locally, with no cloud involved. Today it:

- **Reads everything:** connection, model, firmware, every channel strip, the full 13-bus mix matrix, SMART pad config, and raw properties when you need them.
- **Writes a small, allowlisted set:** channel mute/unmute and processing toggles (HPF, gate, compressor, de-esser, APHEX, EQ).
- **Audits your setup.** `run_checkup` takes a short profile of your show and returns findings with evidence, a citation to RØDE's own user guide, and a fix the server can apply only after you say yes.

The demo that sold me: one sentence to Claude, "run a health check on my RØDECaster Duo," turned into 26 read calls, 0 writes and six findings. The full trail is in `docs/examples/duo-health-check/`.

<!-- IMAGE: docs/examples/duo-health-check/health-check-summary.svg -->

## Safety: the part we spent the most time on

When the device under your AI agent is a $500 console with a firmware-flash mode one byte away, you design for safety first. Some of the hard rules in `CLAUDE.md`:

1. **Report 1 is never sent.** On this protocol, mode byte `0x4D` means flash mode and `0x55` means firmware flash. The encoder can't produce them, and tests prove it.
2. **Never write to a guessed object ID.** A bad write permanently pollutes the console's state tree.
3. **Always drain input reports**, or the console freezes.
4. **Dry-run by default.** Every write returns the exact frame it *would* send, and sends nothing.
5. **Per-device, per-firmware verification.** The first real write of each property on each model and firmware needs that console's owner at the desk to approve it. The Duo is mine; the Pro II is Yash's. A property verified on Duo 1.7.7 is still unverified on Duo 1.7.4.

That last rule needed a way to approve a write *through* MCP. We used MCP elicitation: the server pops a form showing the target, the change, the reason and the exact report bytes, plus a 4-digit code you type back. Approving gives you a one-shot, two-minute grant tied to that path, property, value, model and firmware. Nothing more.

There was a fun protocol wrinkle here. Claude Code negotiates the 2026-07-28 MCP spec with our server, and that version forbids server-to-client requests in the middle of a call. So the usual `ctx.elicit` just raised an error. We had to rebuild approval around `InputRequiredResult` plus a server-side single-use token. We also learned that Claude Code's elicitation form shows the field title and description but *not* the message, so anything the owner has to see goes on the field itself.

## The first real write

On November 28 I sat at the desk, flipped dry-run off on a temporary server, and asked Claude to mute Mic 1.

The form came up. I checked the bytes, typed the code, and the light on the Duo went red. Then unmute. Then HPF off and back on. Each one was resync-and-diff verified, and each one is now marked verified for Duo firmware 1.7.7.

Litmus test passed. It's a small thing (a mute button), but it was the moment the project went from "a port with extra paperwork" to "ours."

<!-- [SCOTT] add a line here about how it actually felt / what you were worried about -->

## Bringing in Yash (and a second console)

On November 27 this became a two-person project. Yash, a colleague at IBM, has a Pro II, and that changed the design right away:

- The safety rules can now only change through a PR **both of us** approve. (Confession: for a just-for-fun project I've been owner-merging and letting Yash review after. The *hardware* rules haven't changed.)
- Verification moved from a single `hardware_verified` flag to a set of `(model, firmware)` pairs.
- Real writes are allowed on the Duo only, until the Pro II has its own desk checks.
- Error messages, prompts and docs say "RØDECaster console," not "Duo."

Then Yash did the Pro II desk work on firmware 1.8.0:

- **P-H1:** opening a session alone gets a full state sync: 0.40 s, 614 reports, about 156 KB, 0 drops. Unlike what rodey does, no report 1 needed. Rule 1 stands on both consoles.
- **P-H3:** mute polarity is the same as the Duo (`true` = muted), with the same 13-cell linked cascade across the mix matrix. Two differences: the Pro II applies the unmute *after* the button release (the Duo applies it before), and its mute button sits at a different tree address.

<!-- [YASH] Your take: what was it like running desk checks on the Pro II? Anything surprising? How did you split work with Claude on your side? 2–4 sentences. -->

<!-- [YASH] Why did you want in on this? -->

## How the agents worked

Most of the code was written by Claude Code agents, often running on their own while I was at the gym. A few things made that work:

- **GitHub Issues as the task list**, labeled `duo` / `pro-ii` / `software` / `safety` / `hardware-check`, so human-only tasks (pressing buttons) were obvious.
- **The orchestrator runs hardware steps itself**, because a human has to press the button. Sub-agents stayed on software.
- **Shared repo settings pin `RCD_DRY_RUN=1`**, so no agent session can send a real write by accident.
- **A whole-codebase multi-agent review before 1.0 work.** It found 15 issues (12 confirmed), including one where a Wireless-channel mute was sent to the console but reported back as *refused*. All of them are fixed.

<!-- [SCOTT] honest note on what didn't work: process ceremony early on, stacked-PR merge mess (#76 auto-closed when its base branch was deleted), etc. -->

## Shipping

- **Nov 28:** went public on a fresh history. The private repo had salted hashes we didn't want to publish, so we archived it and carried issues #1–#67 over in order, so every `#N` in the code still points to the right place.
- **Nov 29:** 0.1.0 on PyPI and the official MCP Registry. Later that day, 0.2.0, with a tag-triggered release workflow using PyPI Trusted Publishing and GitHub OIDC for the registry. No tokens in anyone's clipboard.
- **Nov 30:** Yash's Pro II verifications merged. 943 tests.

Try it:

```sh
claude mcp add rodecaster -- uvx rodecaster-mcp
```

(Quit the RØDECaster App first. The two can't share the console, and we learned that the hard way.)

## What's next

- Pro II write verification, so real writes work on Yash's console too
- Levels, routing and recorder control
- **SMART pad templates:** load CC0 sound packs onto the pads. The spec is written, and it needs two safety-rule changes we haven't made yet.
- Event-triggered recording, and possibly network control instead of USB

## Takeaways

<!-- Pick 3, cut the rest -->

- **Credit early and explicitly.** Building on reverse engineering is fine; acting like you didn't isn't.
- **Pick a litmus test for "real."** Ours was one verified write. It cut through a lot of ceremony.
- **Put the guardrails in code, not in the prompt.** The agent can't send report 1 because the encoder can't build it.
- **Per-owner, per-firmware verification scales to more people.** Adding a second console and a second person didn't loosen anything.
- **MCP elicitation is a great approval UX**, once you know which spec version you're actually on.
- [YASH] his takeaway

---

*rodecaster-mcp is unofficial and not affiliated with or endorsed by RØDE Microphones. It uses a reverse-engineered protocol; use at your own risk.*

*Repo: https://github.com/scottdsauer/rodecaster-mcp*
