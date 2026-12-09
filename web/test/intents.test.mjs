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
  assert.equal(evs.find((e) => e.type === "activity" && e.phase === "start").reason, 'You asked: "mute my mic"');
  evs.length = 0;
  await a.reply("please unmute my mic " + "now ".repeat(30));
  const r = evs.find((e) => e.type === "activity" && e.phase === "start").reason;
  assert.match(r, /^You asked: "please unmute my mic now .*…"$/);
  assert.equal(r.length, 'You asked: ""'.length + 60);
});

test("unassigned strip: honest refusal; unknown channel is not a safety refusal", async () => {
  const { a } = mk();
  const r = await a.reply("mute channel 5");
  assert.equal(r.cards[0].outcome, "refused");
  assert.equal(r.text, "The safety layer refused that: Channel 5 has no input assigned, so the server won't change its mute.");
  const u = await a.reply("mute channel 12");
  assert.equal(u.cards[0].outcome, "refused");
  assert.equal(u.text, "There's no Channel 12 on this console. It has Channel 1 to Channel 9.");
});

test("what changed? with only the automatic snapshot", async () => {
  const { a } = mk();
  assert.match((await a.reply("what changed?")).text, /no snapshot yet/);
  await a.reply("mute my mic");
  const d = await a.reply("what changed?");
  assert.equal(d.cards[0].result.snapshot_label, "auto: before mute_channel");
  assert.match(d.text, /^Since the automatic snapshot taken before the first change:\n- Channel 1: live -> muted/);
  const u = await a.reply("undo");
  assert.match(u.text, /^Going back to the automatic snapshot/);
  assert.match(u.text, /- Channel 1: muted -> live/);
  assert.match((await a.reply("yes")).text, /^Restored\. 1 setting put back\./);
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

test("checkup: chips only for fixes the server would apply; they round-trip through parse", async () => {
  const { engine, a } = mk();
  const first = await a.reply("check my setup for a call");
  assert.equal(first.cards[0].tool, "run_checkup");
  assert.match(first.text, /^I checked it as a call setup/);
  // Channels 5-7: the checkup suggests muting them, but the safety layer refuses that
  assert.match(first.text, /Channel 5 has no input assigned.*I can't fix this from here: the server won't change the mute/);
  assert.deepEqual(first.chips, []); // the chat falls back to its default chips
  engine.desk({ action: "mute", fader: 1 }); // the host's mic muted by hand
  engine.desk({ action: "mute", fader: 2 }); // Wireless live: its mute fix is refused (unmapped)
  engine.desk({ action: "processing", channel: "Channel 1", processor: "bypass_processing", enabled: true }); // tier 2
  const again = await a.reply("check my setup for a call");
  assert.deepEqual(again.chips, ["Unmute Channel 1"]);
  assert.match(again.text, /mix sends aren't mapped yet/);
  assert.match(again.text, /only the high-pass filter is verified/);
  assert.deepEqual(parse(again.chips[0]), { intent: "unmute", channel: "Channel 1" });
  assert.equal((await a.reply(again.chips[0])).cards[0].outcome, "sent");
  assert.ok(!/in use but muted/.test((await a.reply("check my setup for a call")).text));
});

test("intents.js has no network APIs", () => {
  const src = readFileSync(new URL("../intents.js", import.meta.url), "utf8");
  for (const w of ["fetch", "XMLHttpRequest", "EventSource", "WebSocket", "sendBeacon"]) assert.ok(!src.includes(w), w);
});
