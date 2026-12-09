import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { createEngine } = require("../engine.js");
const data = JSON.parse(readFileSync(new URL("../data/demo.json", import.meta.url)));
const golden = readFileSync(new URL("./golden.jsonl", import.meta.url), "utf8")
  .trim().split("\n").map((l) => JSON.parse(l));
// SCENARIO in scripts/web_golden.py is the single source; it writes this file.
const SCENARIO = JSON.parse(readFileSync(new URL("./scenario.json", import.meta.url), "utf8"));

// engine summaries are friendly ("muted -> live", "on -> off"); compare their values
const WORD = { muted: true, live: false, on: true, off: false };
const fromTo = (summary) => {
  const m = /(\S+) -> (\S+)$/.exec(summary);
  return { from: WORD[m[1]], to: WORD[m[2]] };
};
// the real diff's strip-level fields the view model maps (no fader levels)
const mapped = (field) => field === "muted" || field.startsWith("processing.");

test("engine matches the real simulator on the golden scenario", async () => {
  const e = createEngine(data);
  const out = [];
  const starts = new Map();
  let lastPlan = null;
  e.subscribe((ev) => {
    if (ev.type === "activity" && ev.phase === "start") starts.set(ev.id, ev);
    else if (ev.type === "activity" && ev.phase === "end") {
      const args = {};
      for (const [k, v] of Object.entries(starts.get(ev.id).args)) args[k] = k === "plan_id" ? "@last_plan" : v;
      const line = { type: "activity", tool: ev.tool, args, outcome: ev.outcome };
      if (ev.outcome === "refused") line.detail = ev.detail;
      out.push(line);
    } else if (ev.type === "change") out.push({ type: "change", channel: ev.channel, field: ev.field, from: ev.from, to: ev.to, by: ev.cause ? "claude" : "hand" });
    else if (ev.type === "snapshot") out.push({ type: "snapshot", action: ev.action });
  });
  for (const [tool, raw] of SCENARIO) {
    if (tool === "@desk") { e.desk(raw); continue; }
    const args = { ...raw };
    if (args.profile === "@profile") args.profile = data.checkup.profile;
    if (args.plan_id === "@last_plan") args.plan_id = lastPlan;
    const r = await e.call(tool, args);
    if (tool === "plan_restore") {
      lastPlan = r.result.plan_id;
      out.push({
        type: "result", tool, write_count: r.result.write_count, by_hand_count: r.result.by_hand_count,
        writes: r.result.writes.map((w) => Object.assign({ channel: w.channel, field: w.field }, fromTo(w.summary))),
      });
    }
    if (tool === "diff_snapshot") {
      out.push({
        type: "result", tool, snapshot: r.result.snapshot_label,
        changes: r.result.changes.filter((c) => mapped(c.field)).map((c) => [c.where, c.field]).sort(),
      });
    }
    if (tool === "run_checkup") out.push({ type: "result", tool, findings: r.result.findings.map((f) => [f.rule, f.channel]).sort() });
  }
  assert.deepEqual(out, golden);
});
