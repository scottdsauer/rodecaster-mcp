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
  assert.equal(r.detail, `refused [unknown_channel]: no channel 42. Valid names: ${data.channels.map((c) => c.name).join(", ")}`);
  const w = await createEngine(data).call("mute_channel", { channel: "Mic 1" });
  assert.match(w.detail, /^refused \[unknown_channel\]: unknown channel 'Mic 1'\. Valid names: Channel 1, /);
});

test("unassigned strips: mute and unmute are refused with the real text", async () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  for (const tool of ["mute_channel", "unmute_channel"]) {
    const r = await e.call(tool, { channel: "Channel 5" });
    assert.equal(r.outcome, "refused");
    assert.equal(r.detail, data.refusals.unassigned_mute);
  }
  assert.match(data.refusals.unassigned_mute, /no input source assigned/);
  assert.ok(!evs.some((x) => x.type === "change"));
  assert.equal(e.refusal("mute_channel", { channel: "Channel 5" }), data.refusals.unassigned_mute);
  assert.equal(e.refusal("mute_channel", { channel: "Channel 2" }), data.refusals.unmapped_mute["Channel 2"]);
  assert.equal(e.refusal("unmute_channel", { channel: "Channel 1" }), null);
  assert.equal(e.refusal("take_snapshot", {}), null);
  assert.equal(ch(e, "Channel 1").muted, false); // refusal() keeps nothing
});

test("activity args are the panel's: no reason, no objects, strings cut to 200", async () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  await e.call("run_checkup", { profile: data.checkup.profile, reason: "why" });
  await e.call("take_snapshot", { label: "x".repeat(300), n: 3, ok: true, none: null, ids: Array.from({ length: 20 }, (_, i) => i), mixed: [1, "a"] });
  const starts = evs.filter((x) => x.phase === "start");
  assert.deepEqual(starts[0].args, {});
  assert.equal(starts[0].reason, "why");
  assert.deepEqual(starts[1].args, { label: "x".repeat(200), n: 3, ok: true, none: null, ids: Array.from({ length: 16 }, (_, i) => i) });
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

test("snapshot, hand change, diff lists it", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", { label: "before" });
  e.desk({ action: "mute", fader: 2 });
  const d = await e.call("diff_snapshot", {});
  assert.deepEqual(d.result.changes.map((c) => [c.where, c.field, c.before, c.after]), [["Channel 2", "muted", true, false]]);
});

test("diff with no snapshot is refused; snapshot emits taken event", async () => {
  const e = createEngine(data);
  const r = await e.call("diff_snapshot", {});
  assert.equal(r.outcome, "refused");
  assert.equal(r.detail, "refused [no_snapshot]: no snapshots yet; call take_snapshot first");
  const evs = rec(e); evs.length = 0;
  const s = await e.call("take_snapshot", { label: "Pre Show" });
  assert.equal(s.result.id, "snap-1-pre-show");
  assert.deepEqual(evs.map((x) => x.type), ["activity", "activity", "snapshot"]);
  assert.deepEqual([evs[2].action, evs[2].id, evs[2].label], ["taken", "snap-1-pre-show", "Pre Show"]);
});

test("plan splits writes from by-hand steps; restore applies writes", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", {});
  await e.call("mute_channel", { channel: "1" });
  e.desk({ action: "mute", fader: 2 });
  e.desk({ action: "fader", fader: 4, level: 0.85 });
  const p = await e.call("plan_restore", {});
  assert.equal(p.result.write_count, 1);
  assert.equal(p.result.by_hand_count, 2);
  assert.ok(p.result.by_hand.some((s) => /Channel 2: press its mute button/.test(JSON.stringify(s))));
  const r = await e.call("restore_snapshot", { plan_id: p.result.plan_id });
  assert.equal(r.outcome, "sent");
  assert.equal(ch(e, "Channel 1").muted, false);
  assert.equal((await e.call("restore_snapshot", { plan_id: p.result.plan_id })).outcome, "refused");
});

test("golden scenario plan: 2 writes, 2 by hand; restore event order", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", {});
  await e.call("mute_channel", { channel: "1" });
  await e.call("set_processing", { channel: "1", processor: "hpf", enabled: false });
  e.desk({ action: "mute", fader: 2 });
  e.desk({ action: "fader", fader: 4, level: 0.85 });
  const p = await e.call("plan_restore", {});
  assert.equal(p.result.write_count, 2);
  assert.equal(p.result.by_hand_count, 2);
  const evs = rec(e); evs.length = 0;
  await e.call("restore_snapshot", { plan_id: p.result.plan_id });
  assert.deepEqual(evs.map((x) => [x.type, x.phase ?? x.action ?? x.field]),
    [["activity", "start"], ["activity", "end"], ["snapshot", "restored"], ["change", "muted"], ["change", "processing.hpf"]]);
  assert.equal(evs[2].id, p.result.plan_id);
  assert.equal(evs[3].cause, evs[0].id);
});

test("checkup on the demo show flags Channels 5-7", async () => {
  const r = await createEngine(data).call("run_checkup", { profile: data.checkup.profile });
  assert.equal(r.outcome, "ok");
  assert.deepEqual(r.result.findings.map((f) => [f.rule, f.channel]),
    [["strip-live-without-source", "Channel 5"], ["strip-live-without-source", "Channel 6"], ["strip-live-without-source", "Channel 7"]]);
  assert.equal(r.result.findings[0].id, "F1");
  assert.equal(r.result.findings[0].citation, data.checkup.rules["strip-live-without-source"].citation);
  assert.deepEqual(r.result.advice, data.checkup.advice);
});

test("checkup sees an in-use mic muted, ordered blocker first", async () => {
  const e = createEngine(data); await e.call("mute_channel", { channel: "1" });
  const r = await e.call("run_checkup", { profile: data.checkup.profile });
  const f = r.result.findings.find((x) => x.rule === "in-use-channel-muted");
  assert.equal(f.title, "Channel 1 (host) is in use but muted");
  assert.equal(r.result.findings[0].id, "F1");
  assert.equal(r.result.findings[0].rule, "in-use-channel-muted");
  assert.equal(f.severity, "blocker");
  assert.deepEqual(f.fix, { tool: "unmute_channel", args: { channel: "Channel 1" } });
});

test("checkup: unused live and bypassed processing", async () => {
  const e = createEngine(data);
  e.desk({ action: "mute", fader: 2 }); // Channel 2 unmuted, profile says unused
  e.desk({ action: "processing", channel: "Channel 3", processor: "hpf", enabled: true });
  e.desk({ action: "processing", channel: "Channel 3", processor: "bypass_processing", enabled: true });
  const r = await e.call("run_checkup", { profile: data.checkup.profile });
  const by = Object.fromEntries(r.result.findings.map((f) => [f.rule + ":" + f.channel, f]));
  assert.equal(by["unused-channel-live:Channel 2"].title, "Channel 2 isn't in use but is live in every mix");
  assert.equal(by["processing-bypassed:Channel 3"].title, "Channel 3: processing is set up but bypassed");
  assert.deepEqual(by["processing-bypassed:Channel 3"].fix,
    { tool: "set_processing", args: { channel: "Channel 3", processor: "bypass_processing", enabled: false } });
});

test("plan write summaries read live -> snapshot value", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", {});
  await e.call("mute_channel", { channel: "Channel 1" });
  await e.call("set_processing", { channel: "Channel 1", processor: "hpf", enabled: false });
  const p = await e.call("plan_restore", {});
  assert.deepEqual(p.result.writes.map((w) => w.summary), ["Channel 1: muted -> live", "Channel 1: high-pass filter off -> on"]);
});

test("first real write takes an automatic snapshot that diff and plan fall back to", async () => {
  const e = createEngine(data); const evs = rec(e); evs.length = 0;
  await e.call("mute_channel", { channel: "Channel 5" }); // refused: no snapshot
  await e.call("mute_channel", { channel: "Channel 1" }); // sent: takes the automatic snapshot
  await e.call("mute_channel", { channel: "Channel 1" }); // noop
  await e.call("set_processing", { channel: "Channel 1", processor: "hpf", enabled: false }); // same burst
  assert.ok(!evs.some((x) => x.type === "snapshot"), "auto snapshots publish no panel event");
  const d = await e.call("diff_snapshot", {});
  assert.equal(d.outcome, "ok");
  assert.equal(d.result.snapshot_label, "auto: before mute_channel");
  assert.equal(d.result.auto, true);
  assert.deepEqual(d.result.changes.map((c) => c.field), ["muted", "processing.hpf"]);
  const p = await e.call("plan_restore", {});
  assert.equal(p.result.write_count, 2);
  // a user snapshot wins over a newer automatic one
  await e.call("take_snapshot", { label: "mine" });
  await e.call("unmute_channel", { channel: "Channel 1" });
  assert.equal((await e.call("diff_snapshot", {})).result.snapshot_label, "mine");
});

test("no automatic snapshot for refused or noop writes; reset clears the burst", async () => {
  const e = createEngine(data);
  await e.call("mute_channel", { channel: "Channel 9" });
  await e.call("unmute_channel", { channel: "Channel 1" });
  assert.equal((await e.call("diff_snapshot", {})).outcome, "refused");
  await e.call("mute_channel", { channel: "Channel 1" });
  e.reset();
  assert.equal((await e.call("diff_snapshot", {})).outcome, "refused");
});

test("a noop restore emits no snapshot restored event", async () => {
  const e = createEngine(data);
  await e.call("take_snapshot", {});
  await e.call("mute_channel", { channel: "Channel 1" });
  const p = await e.call("plan_restore", {});
  e.desk({ action: "mute", fader: 1 }); // hand unmutes it: the write is now a noop
  const evs = rec(e); evs.length = 0;
  const r = await e.call("restore_snapshot", { plan_id: p.result.plan_id });
  assert.equal(r.outcome, "noop");
  assert.ok(!evs.some((x) => x.type === "snapshot"));
});
