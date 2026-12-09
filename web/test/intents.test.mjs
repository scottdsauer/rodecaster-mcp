import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { createEngine } = require("../engine.js");
const { parse, createAssistant, DEFAULT_CHIPS } = require("../intents.js");
const data = JSON.parse(readFileSync(new URL("../data/demo.json", import.meta.url)));

const CASES = [
  ["what's connected?", { intent: "status" }],
  ["show my channels", { intent: "channels" }],
  ["mute my mic", { intent: "mute", channel: "Channel 1" }],
  ["Unmute channel 4", { intent: "unmute", channel: "Channel 4" }],
  ["mute the wireless", { intent: "mute", channel: "Channel 2" }],
  ["mute computer audio", { intent: "mute", channel: "Channel 3" }],
  ["mute master", { intent: "mute", channel: "Channel 9" }],
  ["turn off the high-pass on my mic", { intent: "processing", channel: "Channel 1", processor: "hpf", enabled: false }],
  ["turn on the gate for channel 3", { intent: "processing", channel: "Channel 3", processor: "noise_gate", enabled: true }],
  ["take a snapshot", { intent: "snapshot" }],
  ["save this as before call", { intent: "snapshot", label: "before call" }],
  ["what changed?", { intent: "diff" }],
  ["put it back", { intent: "undo" }],
  ["undo", { intent: "undo" }],
  ["yes", { intent: "yes" }],
  ["no", { intent: "no" }],
  ["check my setup for a call", { intent: "checkup" }],
  ["turn up the call", { intent: "fader" }],
  ["set my mic to 50%", { intent: "fader" }],
  ["make me sound warmer", { intent: "unknown" }],
];
for (const [text, want] of CASES) test(`parse: ${text}`, () => assert.deepEqual(parse(text), want));

const mk = () => { const engine = createEngine(data); return { engine, a: createAssistant(engine, data) }; };

test("mute my mic: one sent mute_channel card", async () => {
  const { a } = mk();
  const r = await a.reply("mute my mic");
  assert.equal(r.cards.length, 1);
  assert.equal(r.cards[0].tool, "mute_channel");
  assert.equal(r.cards[0].outcome, "sent");
  assert.equal(r.text, "Done: Channel 1 (Mic 1) is muted.");
  const again = await a.reply("mute my mic");
  assert.equal(again.text, "Channel 1 was already muted, so I didn't send anything.");
});

test("mute the wireless: refused, press the button", async () => {
  const r = await mk().a.reply("mute the wireless");
  assert.equal(r.cards[0].outcome, "refused");
  assert.match(r.text, /press its mute button/);
  assert.match(r.text, /Wireless mic's mix sends/);
});

test("mute master refused", async () => {
  const r = await mk().a.reply("mute master");
  assert.match(r.text, /can't mute the master strip/);
});

test("processing: hpf sent, eq refused", async () => {
  const { a } = mk();
  assert.equal((await a.reply("turn off the high-pass on my mic")).text, "High-pass filter off on Channel 1.");
  const r = await a.reply("turn on eq on my mic");
  assert.equal(r.cards[0].outcome, "refused");
  assert.match(r.text, /only the high-pass filter is verified/);
});

test("every tool call carries a reason", async () => {
  const evs = [];
  const { engine, a } = mk();
  engine.subscribe((e) => evs.push(e));
  await a.reply("mute my mic");
  assert.equal(evs.find((e) => e.type === "activity" && e.phase === "start").reason, "mute my mic");
});

test("status and channels", async () => {
  const { a } = mk();
  const s = await a.reply("what's connected?");
  assert.match(s.text, /^Connected to a simulated RØDECaster Duo \(firmware \d/);
  const c = await a.reply("show my channels");
  const lines = c.text.split("\n");
  assert.equal(lines.length, 5);
  assert.equal(lines[0], "Channel 1 · Mic 1 · live · HPF, gate, compressor, de-esser");
  assert.match(lines[1], /^Channel 2 · Wireless · muted/);
});

test("undo without snapshot offers one", async () => {
  const r = await mk().a.reply("undo");
  assert.ok(!r.cards.some((c) => c.tool === "restore_snapshot"));
  assert.equal(r.text, "There's no snapshot yet. Want me to take one?");
  assert.deepEqual(r.chips, ["Take a snapshot"]);
});

test("snapshot, hand change, diff, undo, yes", async () => {
  const { engine, a } = mk();
  assert.match((await a.reply("take a snapshot")).text, /Saved a snapshot/);
  assert.match((await a.reply("what changed?")).text, /Nothing has changed/);
  engine.desk({ action: "mute", fader: 2 });
  await a.reply("mute my mic");
  const d = await a.reply("what changed?");
  assert.match(d.text, /Channel 2: muted -> live \(by hand\)/);
  assert.match(d.text, /Channel 1: live -> muted/);
  assert.ok(!/Channel 1: live -> muted \(by hand\)/.test(d.text));
  const u = await a.reply("undo");
  assert.match(u.text, /Go ahead\?$/);
  assert.deepEqual(u.chips, ["Yes", "No"]);
  const y = await a.reply("yes");
  assert.equal(y.cards[0].tool, "restore_snapshot");
  assert.equal(y.cards[0].outcome, "sent");
  assert.match(y.text, /^Restored\. 1 setting put back\./);
  assert.match(y.text, /Channel 2/);
});

test("hand tracking resets on new snapshot and on reset()", async () => {
  const { engine, a } = mk();
  await a.reply("take a snapshot");
  engine.desk({ action: "mute", fader: 2 });
  await a.reply("take a snapshot");
  engine.desk({ action: "mute", fader: 3 });
  assert.ok(!/Channel 2.*by hand/.test((await a.reply("what changed?")).text));
  a.reset(); engine.reset();
  await a.reply("take a snapshot");
  assert.match((await a.reply("what changed?")).text, /Nothing has changed/);
});

test("no declines; yes with nothing pending is help", async () => {
  const { a } = mk();
  await a.reply("take a snapshot");
  await a.reply("mute my mic");
  await a.reply("undo");
  assert.equal((await a.reply("no")).text, "OK, nothing changed.");
  const y = await a.reply("yes");
  assert.deepEqual(y.chips, DEFAULT_CHIPS);
  assert.equal(y.cards.length, 0);
});

test("fader and unknown make no tool calls", async () => {
  const { a } = mk();
  const f = await a.reply("set my mic to 50%");
  assert.equal(f.cards.length, 0);
  assert.match(f.text, /aren't motorised/);
  const u = await a.reply("make me sound warmer");
  assert.equal(u.cards.length, 0);
  assert.deepEqual(u.chips, DEFAULT_CHIPS);
  assert.match(u.text, /^I'm a scripted preview/);
});

test("checkup findings become chips that round-trip through parse", async () => {
  const { engine, a } = mk();
  const clean = await a.reply("check my setup for a call");
  assert.equal(clean.cards[0].tool, "run_checkup");
  assert.match(clean.text, /^I checked it as a call setup/);
    assert.ok(clean.chips.length > 0);
  for (const chip of clean.chips) {
    const p = parse(chip);
    assert.ok(["mute", "unmute", "processing"].includes(p.intent), chip);
    assert.ok(p.channel, chip);
  }
  const chip = clean.chips.find((c) => /Channel 5/.test(c));
  assert.equal(chip, "Mute Channel 5");
  assert.deepEqual(parse(chip), { intent: "mute", channel: "Channel 5" });
  const fixed = await a.reply(chip);
  assert.equal(fixed.cards[0].outcome, "sent");
  await a.reply("Mute Channel 6"); await a.reply("Mute Channel 7");
  // bypass fix chip
  engine.desk({ action: "processing", channel: "Channel 1", processor: "bypass_processing", enabled: true });
  const again = await a.reply("check my setup for a call");
  const bp = again.chips.find((c) => /bypass/i.test(c));
  assert.ok(bp, again.chips.join("|"));
  assert.deepEqual(parse(bp), { intent: "processing", channel: "Channel 1", processor: "bypass_processing", enabled: false });
  assert.equal((await a.reply(bp)).cards[0].outcome, "refused"); // tier 2: the real server refuses it too
  engine.desk({ action: "processing", channel: "Channel 1", processor: "bypass_processing", enabled: false });
  await a.reply("Mute Channel 5");
  assert.match((await a.reply("check my setup for a call")).text, /No problems found\./);
});

test("intents.js has no network APIs", () => {
  const src = readFileSync(new URL("../intents.js", import.meta.url), "utf8");
  for (const w of ["fetch", "XMLHttpRequest", "EventSource", "WebSocket", "sendBeacon"]) assert.ok(!src.includes(w), w);
});
