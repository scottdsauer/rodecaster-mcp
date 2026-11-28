# Mission and design goals

## Mission

**Make the RØDECaster Pro II (RPII) and RØDECaster Duo simple to use, by
letting you understand, fix and adjust your console in plain language through
Claude Code, over a connection that is secure and stable by design.**

You shouldn't need to remember which menu holds a setting, which fader is
mapped to which input, or why your guest can't hear you. Connect the console,
let the server discover how it is set up, then ask.

## What it does for you

1. **Discover your setup.** When you first connect, the server prompts you to
   run a *discovery* of your local console over USB (TCP/IP may come later).
   Discovery maps what you actually have: which input is on which fader, what
   is muted, what is routed where, what processing is on, and what firmware
   you're running. Everything else builds on this map.
2. **Troubleshoot.** "Why can't my Zoom guest hear me?" "Why is Mic 2 silent?"
   Claude reads the live console state, compares it with what you expect, and
   explains the cause in your terms, not protocol terms.
3. **Adjust settings on the fly.** Mute and unmute, toggle processing, move a
   source to a different fader, without touching the console's screen. You
   approve every change before it happens.
4. **Get your levels right.** Bring gain and levels to sensible settings for
   good audio, using rules that cite where they come from (RØDE guidance,
   measured values), with Claude's own tips clearly labelled as opinion.
5. **Act on events.** Start or stop a recording, drop a marker, or fire a
   pad when something happens, for example when a meeting starts or a
   guest joins.

These are examples, not limits. The aim is a dependable interface to the
console that many other uses can build on.

## Design goals

1. **Safe before capable.** The server would rather refuse than guess. It
   writes only allowlisted properties, never writes guessed paths, and never
   sends anything that can put the console into firmware mode. Every write is
   dry-run until its owner has approved it at the desk, then verified by
   reading the console back. A feature waits until it can be done safely.
2. **You stay in control.** Claude proposes; you approve. No silent changes,
   and no batch "auto-tune" that rewrites your console without asking. A
   checkup audits first, then offers each fix on its own.
3. **Stable on a live show.** One long-lived connection that is always
   drained, so the console never freezes. Reconnects are clean, and a stale
   view of the console blocks writes until it's fresh again. The server must
   not break the console or the RØDECaster App. Today that means it detects a
   running app and steps aside, because they can't share the console (#32).
4. **Discovery first, then trust what's verified.** Behaviour is checked per
   model and per firmware, on real hardware, by that console's owner. Anything
   unverified is labelled as such (`mapping_verified: false`) and never used
   for a write.
5. **Honest about what it knows.** It says "unknown" rather than inventing a
   mapping. It doesn't show dB where it only knows a raw fader position. It
   never claims a change worked without reading it back.
6. **Local and private.** It talks to the console over USB on your machine,
   with no cloud service. Wi-Fi passwords, serial numbers and account details
   in the console's state are redacted from every tool result, log and
   resource.
7. **One server for both consoles.** RPII and Duo share one code path; the
   differences live in a per-model capability table, not in forks.
8. **Built in the open, on others' work.** The protocol was reverse-engineered
   by others; we credit them precisely ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md))
   and publish what we learn ([docs/DUO-PROTOCOL.md](docs/DUO-PROTOCOL.md)).

## Non-goals

- Replacing the RØDECaster App or the console's own screen.
- Firmware updates, factory resets or anything else that can brick the console.
- Writing to settings nobody has verified on that model and firmware.
- Running in the cloud or sending console data anywhere.

## Where we are (2026-11-27)

| Use case | Status |
|---|---|
| Discovery | **Partly built.** The server reads the full state and maps faders, sources and layout (`get_status`, `list_channels`, `rodecaster://protocol`). Not yet: a guided discovery prompt on connect, and the Pro II discovery (Phase 1b) |
| Troubleshoot | **Started.** `troubleshoot-audio` and `podcast-preflight` prompts exist; the console checkup is designed (spec PR #22, issues #25–#27) |
| Adjust settings | **Dry-run only.** Mute, unmute and processing toggles exist, but no write has been approved on hardware yet. The first one is Mic 1 mute on the Duo (#14) |
| Levels | **Blocked on mapping.** Fader positions are known (0–127) but not their dB values (H12) |
| Recording on events | **Mapped, not built.** Recorder codes were confirmed on the Duo (H14); the recorder write is not on the allowlist yet |
| TCP/IP | **Future.** Prior art has a TCP bridge format; the server is USB only |
