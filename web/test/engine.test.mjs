import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { createEngine } = require("../engine.js");
const data = JSON.parse(readFileSync(new URL("../data/demo.json", import.meta.url)));

function rec(engine) { const evs = []; engine.subscribe((e) => evs.push(e)); return evs; }
const ch = (e, name) => e.channels().find((c) => c.name === name);

test("subscribe sends hello then state", () => {
  const evs = rec(createEngine(data));
  assert.deepEqual(evs.map((e) => e.type), ["hello", "state"]);
  assert.equal(evs[1].channels.length, data.channels.length);
  assert.ok(evs.every((e) => e.v === 1 && typeof e.t === "number"));
});

test("mute Channel 1: activity start, end sent, then change caused by it", async () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  const r = await e.call("mute_channel", { channel: "Channel 1", reason: "test" });
  assert.equal(r.outcome, "sent");
  assert.deepEqual(evs.map((x) => [x.type, x.phase ?? x.field]), [["activity", "start"], ["activity", "end"], ["change", "muted"]]);
  assert.equal(evs[0].reason, "test");
  assert.equal(evs[2].cause, evs[0].id);
  assert.equal(ch(e, "Channel 1").muted, true);
});

test("second mute is a noop with no change", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "1" });
  const evs = rec(e); evs.length = 0;
  const r = await e.call("mute_channel", { channel: "channel-1" });
  assert.equal(r.outcome, "noop");
  assert.equal(r.detail, data.messages.noop_mute);
  assert.ok(!evs.some((x) => x.type === "change"));
});

test("master and Wireless mutes are refused with the real texts", async () => {
  const e = createEngine(data);
  assert.equal((await e.call("mute_channel", { channel: "Channel 9" })).detail, data.refusals.master);
  const r = await e.call("mute_channel", { channel: "Channel 2" });
  assert.equal(r.outcome, "refused");
  assert.equal(r.detail, data.refusals.unmapped_mute["Channel 2"]);
});

test("tier 2 processing is refused, hpf is sent", async () => {
  const e = createEngine(data);
  const eq = await e.call("set_processing", { channel: "Channel 1", processor: "eq", enabled: true });
  assert.equal(eq.outcome, "refused");
  assert.match(eq.detail, /^write refused \[tier\]: CHANNEL\.eqOn is tier 2$/);
  assert.equal(eq.detail, data.refusals.tier);
  const hpf = await e.call("set_processing", { channel: "Channel 1", processor: "hpf", enabled: false });
  assert.equal(hpf.outcome, "sent");
  assert.equal(ch(e, "Channel 1").processing.hpf, false);
});

test("unknown channel is refused", async () => {
  const r = await createEngine(data).call("mute_channel", { channel: "Channel 42" });
  assert.equal(r.outcome, "refused");
  assert.equal(r.detail, "unknown channel: Channel 42");
});

test("get_status and list_channels are ok reads", async () => {
  const e = createEngine(data);
  const s = await e.call("get_status", {});
  assert.equal(s.outcome, "ok");
  assert.equal(s.result.simulated, true);
  assert.equal(s.result.layout.channels, data.channels.length);
  const l = await e.call("list_channels", {});
  assert.equal(l.result.channels.length, data.channels.length);
  assert.equal(l.result.channels[0].name, "Channel 1");
});

test("activity ids increment and reset", async () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  await e.call("get_status", {}); await e.call("get_status", {});
  assert.deepEqual(evs.filter((x) => x.phase === "start").map((x) => x.id), ["a1", "a2"]);
  e.reset(); evs.length = 0; await e.call("get_status", {});
  assert.equal(evs[0].id, "a1");
});

test("desk: hand mute on Wireless works and is uncaused", () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  assert.deepEqual(e.desk({ action: "mute", fader: 2 }), { ok: true, status: 200, data: { muted: false } });
  assert.deepEqual(evs.map((x) => [x.type, x.channel, x.cause]), [["change", "Channel 2", null]]);
});

test("desk: fader quantizes to 7 bits", () => {
  const e = createEngine(data);
  assert.deepEqual(e.desk({ action: "fader", fader: 4, level: 0.85 }).data, { position: 108 });
  assert.equal(ch(e, "Channel 4").level, 0.85);
});

test("desk: processing toggles", () => {
  const e = createEngine(data);
  const r = e.desk({ action: "processing", channel: "Channel 1", processor: "eq", enabled: true });
  assert.deepEqual(r.data, { enabled: true });
  assert.equal(ch(e, "Channel 1").processing.eq, true);
});

test("desk: bad body is a 400", () => {
  const e = createEngine(data);
  assert.equal(e.desk({ action: "wiggle" }).status, 400);
  assert.equal(e.desk({ action: "wiggle" }).data.error, "action must be 'mute', 'fader' or 'processing'");
  assert.match(e.desk({ action: "mute", fader: 9 }).data.error, /^no fader 9/);
  assert.equal(e.desk({ action: "fader", fader: 1, level: 2 }).status, 400);
});

test("a thrown error leaves state untouched, ends with error, emits no change, clears the flag", async () => {
  const e = createEngine(data);
  const before = JSON.stringify(e.channels());
  const evs = rec(e); evs.length = 0;
  e._failNext = true; // test hook: the next tool throws after computing its copy
  const r = await e.call("mute_channel", { channel: "Channel 1" });
  assert.equal(r.outcome, "error");
  assert.match(r.detail, /^Something broke in the preview: /);
  assert.equal(JSON.stringify(e.channels()), before);
  const end = evs.find((x) => x.type === "activity" && x.phase === "end");
  assert.equal(end.outcome, "error");
  assert.ok(!evs.some((x) => x.type === "change"));
  const again = await e.call("mute_channel", { channel: "Channel 1" });
  assert.equal(again.outcome, "sent");
  assert.equal(ch(e, "Channel 1").muted, true);
});

test("a throwing subscriber does not abort the call", async () => {
  const e = createEngine(data);
  const origErr = console.error; console.error = () => {};
  try {
    let boom = false;
    e.subscribe(() => { if (boom) throw new Error("bad subscriber"); });
    const evs = rec(e); evs.length = 0; boom = true;
    const r = await e.call("mute_channel", { channel: "Channel 1" });
    assert.equal(r.outcome, "sent");
    assert.equal(ch(e, "Channel 1").muted, true);
    assert.deepEqual(evs.map((x) => x.type), ["activity", "activity", "change"]);
  } finally { console.error = origErr; }
});

test("unmute succeeds; unmapped unmute is refused", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "Channel 1" });
  const r = await e.call("unmute_channel", { channel: "Channel 1" });
  assert.equal(r.outcome, "sent");
  assert.equal(r.result.property, data.props.mute);
  assert.equal(ch(e, "Channel 1").muted, false);
  const u = await e.call("unmute_channel", { channel: "Channel 2" });
  assert.equal(u.outcome, "refused");
  assert.equal(u.detail, data.refusals.unmapped_mute["Channel 2"]);
});

test("processing noop detail text; mute is not a processor", async () => {
  const e = createEngine(data);
  const r = await e.call("set_processing", { channel: "Channel 1", processor: "hpf", enabled: true });
  assert.equal(r.outcome, "noop");
  assert.equal(r.detail, "Already on: nothing was sent.");
  const m = await e.call("set_processing", { channel: "Channel 1", processor: "mute", enabled: true });
  assert.equal(m.outcome, "refused");
  assert.match(m.detail, /^unknown processor "mute"; one of /);
  assert.equal(e.desk({ action: "processing", channel: "Channel 1", processor: "mute", enabled: true }).status, 400);
});

test("unknown tool ends with an error outcome", async () => {
  const r = await createEngine(data).call("no_such_tool", {});
  assert.equal(r.outcome, "error");
  assert.match(r.detail, /unknown tool: no_such_tool/);
});

test("desk fader emits an uncaused change", () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  e.desk({ action: "fader", fader: 4, level: 0.85 });
  const c = evs.filter((x) => x.type === "change");
  assert.equal(c.length, 1);
  assert.equal(c[0].field, "level");
  assert.equal(c[0].cause, null);
});

test("reset restores the show and re-announces", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "1" });
  const evs = rec(e); evs.length = 0; e.reset();
  assert.equal(ch(e, "Channel 1").muted, false);
  assert.deepEqual(evs.map((x) => x.type), ["hello", "state"]);
});
