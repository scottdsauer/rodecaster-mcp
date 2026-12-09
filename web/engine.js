/* Demo engine core: the console as the panel's view model, emitting panel
 * events (schema v1, docs/panel-events.md). DOM-free and network-free. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.RodecasterDemo = Object.assign(root.RodecasterDemo || {}, api);
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const clone = (x) => JSON.parse(JSON.stringify(x));
  const round3 = (x) => Math.round(x * 1000) / 1000;
  const FADER_MAX = 127;
  // the real server's automatic snapshots (snapshot/auto.py): one before the first
  // real write of a burst; a burst ends after IDLE_S with no real write
  const AUTO_IDLE_MS = 600 * 1000;
  const AUTO_PREFIX = "auto: ";
  const ARG_TEXT_MAX = 200;
  // domain/channels.py _NAME: "Channel N", "ch-N", "strip_N", "N" (but not "-1")
  const CHANNEL_NAME = /^(?:(?:channel|strip|ch)[\s_-]*)?(\d+)$/;

  /* The real server's _panel_args (server.py): a tool call's arguments as the
   * panel shows them. Drops `reason`; strings cut to 200 chars; keeps null, bool
   * and numbers; keeps int lists (first 16); drops everything else. */
  function panelArgs(args) {
    const out = {};
    for (const [k, v] of Object.entries(args || {})) {
      if (k === "reason") continue;
      if (typeof v === "string") out[k] = v.slice(0, ARG_TEXT_MAX);
      else if (v === null || typeof v === "boolean" || typeof v === "number") out[k] = v;
      else if (Array.isArray(v) && v.every((x) => Number.isInteger(x))) out[k] = v.slice(0, 16);
    }
    return out;
  }

  class DeskError extends Error {}

  // Python's repr() of a str, as the real error texts quote names
  function pyRepr(s) {
    const q = s.includes("'") && !s.includes('"') ? '"' : "'";
    const body = s.replace(/\\/g, "\\\\").replace(new RegExp(q, "g"), "\\" + q);
    return q + body + q;
  }

  function createEngine(data, { delayMs = 0 } = {}) {
    const started = Date.now();
    const subscribers = new Set();
    let channels = clone(data.channels);
    let counter = 0;
    let snapshots = [];
    let plans = new Map();
    let planCounter = 0;
    let lastWrite = null; // Date.now() of the last real write (auto-snapshot bursts)

    const now = () => round3((Date.now() - started) / 1000);
    const emit = (ev) => {
      const full = Object.assign({ v: 1, t: now() }, ev);
      for (const fn of [...subscribers]) {
        try { fn(clone(full)); } catch (err) { console.error("subscriber failed:", err); }
      }
    };
    const helloEvent = () => Object.assign({}, clone(data.hello), { v: 1, t: now(), type: "hello" });
    const stateEvent = () => ({ type: "state", connected: true, channels: clone(channels) });
    const announce = () => { emit(helloEvent()); emit(stateEvent()); };

    function diff(before, after) {
      const out = [];
      before.forEach((b, i) => {
        const a = after[i];
        for (const f of ["muted", "level", "hpf_hz"]) {
          if (b[f] !== a[f]) out.push({ channel: a.name, field: f, from: b[f], to: a[f] });
        }
        for (const p of Object.keys(a.processing)) {
          if (b.processing[p] !== a.processing[p]) {
            out.push({ channel: a.name, field: "processing." + p, from: b.processing[p], to: a.processing[p] });
          }
        }
      });
      return out;
    }

    function commit(next, cause) {
      const changes = diff(channels, next);
      channels = next;
      for (const c of changes) emit(Object.assign({ type: "change" }, c, { cause }));
    }

    function findChannel(list, arg) {
      const s = String(arg ?? "").trim();
      const m = CHANNEL_NAME.exec(s.toLowerCase());
      if (!m) return null;
      return list.find((c) => c.number === Number(m[1])) || null;
    }

    const refuse = (detail) => ({ outcome: "refused", detail, result: { error: detail } });
    // the real handlers' unknown-channel text (domain/channels.py resolve_channel)
    function unknownChannel(arg) {
      const valid = channels.map((c) => c.name).join(", ");
      const m = CHANNEL_NAME.exec(String(arg ?? "").trim().toLowerCase());
      const why = m ? `no channel ${Number(m[1])}` : `unknown channel ${pyRepr(String(arg ?? ""))}`;
      return refuse(`refused [unknown_channel]: ${why}. Valid names: ${valid}`);
    }

    function setMute(next, args, muted) {
      const c = findChannel(next, args.channel);
      if (!c) return unknownChannel(args.channel);
      if (c.master) return refuse(data.refusals.master);
      // refused before the noop check, as the real gate does (safety/allowlist.py)
      if (data.unassigned.includes(c.name)) return refuse(data.refusals.unassigned_mute);
      const unmapped = data.refusals.unmapped_mute || {};
      if (Object.prototype.hasOwnProperty.call(unmapped, c.name)) return refuse(unmapped[c.name]);
      const tool = muted ? "mute_channel" : "unmute_channel";
      const before = c.muted;
      if (before === muted) {
        const detail = muted ? data.messages.noop_mute : data.messages.noop_unmute;
        return {
          outcome: "noop", detail,
          result: { tool, channel: c.name, property: data.props.mute, before, after: muted, sent: false, noop: true, simulated: true, message: detail },
        };
      }
      c.muted = muted;
      return {
        outcome: "sent", detail: data.messages.sent, auto: { tool },
        result: { tool, channel: c.name, property: data.props.mute, before, after: muted, sent: true, noop: false, simulated: true, message: data.messages.sent },
      };
    }

    function setProcessing(next, args) {
      const c = findChannel(next, args.channel);
      if (!c) return unknownChannel(args.channel);
      const p = args.processor;
      if (!Object.prototype.hasOwnProperty.call(data.tiers, p)) {
        return refuse(`unknown processor ${JSON.stringify(p)}; one of ${Object.keys(data.tiers).sort().join(", ")}`);
      }
      if (typeof args.enabled !== "boolean") return refuse("enabled must be true or false");
      if (data.tiers[p] > 1) return refuse(`write refused [tier]: CHANNEL.${data.props[p]} is tier 2`);
      const before = c.processing[p];
      const word = args.enabled ? "on" : "off";
      if (before === args.enabled) {
        const detail = `Already ${word}: nothing was sent.`;
        return {
          outcome: "noop", detail,
          result: { tool: "set_processing", channel: c.name, property: data.props[p], before, after: args.enabled, sent: false, noop: true, simulated: true, message: detail },
        };
      }
      c.processing[p] = args.enabled;
      return {
        outcome: "sent", detail: data.messages.sent, auto: { tool: "set_processing" },
        result: { tool: "set_processing", channel: c.name, property: data.props[p], before, after: args.enabled, sent: true, noop: false, simulated: true, message: data.messages.sent },
      };
    }

    const PROC_LABEL = {
      aphex: "Aphex", bypass_processing: "processing bypass", compressor: "compressor",
      deesser: "de-esser", eq: "EQ", hpf: "high-pass filter", noise_gate: "noise gate",
    };
    const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "snapshot";
    const onOff = (v) => (v ? "on" : "off");

    // no id: the user's newest snapshot, else the newest automatic one
    // (snapshot/handlers.py _load: store.latest_user() or store.latest())
    function findSnapshot(id) {
      if (id === undefined || id === null || id === "") {
        const user = snapshots.filter((s) => !s.auto);
        return user[user.length - 1] || snapshots[snapshots.length - 1] || null;
      }
      return snapshots.find((s) => s.id === id) || null;
    }
    // snapshot/handlers.py _load's refusal texts
    const noSnapshot = (id) => refuse(id
      ? `refused [unknown_snapshot]: no snapshot ${pyRepr(String(id))}`
      : "refused [no_snapshot]: no snapshots yet; call take_snapshot first");
    const snapId = (label) => `snap-${snapshots.length + 1}-${slug(label)}`;
    // snapshot/auto.py before_write: due on the first real write, after IDLE_S, or forced
    function autoSnapshot(tool, force) {
      const t = Date.now();
      if (force || lastWrite === null || t - lastWrite > AUTO_IDLE_MS) {
        const label = `${AUTO_PREFIX}before ${tool}`;
        snapshots.push({ id: snapId(label), label, auto: true, channels: clone(channels) });
      }
      lastWrite = t;
    }

    // view-field differences, current console vs a snapshot (snapshot is the target)
    function viewDiff(snap, current) {
      const out = [];
      for (const b of snap.channels) {
        const a = current.find((c) => c.name === b.name);
        if (!a) continue;
        if (b.muted !== a.muted) out.push({ ch: a, field: "muted", before: b.muted, after: a.muted });
        if (b.level !== a.level) out.push({ ch: a, field: "level", before: b.level, after: a.level });
        for (const p of Object.keys(a.processing)) {
          if (b.processing[p] !== a.processing[p]) out.push({ ch: a, field: "processing." + p, before: b.processing[p], after: a.processing[p] });
        }
      }
      return out;
    }

    // d.before/d.after are the snapshot/live values; restoreSummary reads live -> snapshot
    // (snapshot/compare.py PropertyChange.restore_summary)
    const restoreSummary = (d) => summarize({ ch: d.ch, field: d.field, before: d.after, after: d.before });

    function summarize(d) {
      if (d.field === "muted") return `${d.ch.name}: ${d.before ? "muted" : "live"} -> ${d.after ? "muted" : "live"}`;
      if (d.field === "level") return `${d.ch.name}: fader ${Math.round(d.before * 100)}% -> ${Math.round(d.after * 100)}%`;
      const p = d.field.slice("processing.".length);
      return `${d.ch.name}: ${PROC_LABEL[p] || p} ${onOff(d.before)} -> ${onOff(d.after)}`;
    }

    function planFor(snap) {
      const writes = [];
      const byHand = [];
      const unmapped = data.refusals.unmapped_mute || {};
      for (const d of viewDiff(snap, channels)) {
        const target = d.before; // restore = put the snapshot value back
        const name = d.ch.name;
        if (d.field === "muted") {
          if (!d.ch.master && !Object.prototype.hasOwnProperty.call(unmapped, name) && !data.unassigned.includes(name)) {
            writes.push({ channel: name, field: d.field, tool: target ? "mute_channel" : "unmute_channel", args: { channel: name }, summary: restoreSummary(d) });
          } else {
            byHand.push({ channel: name, field: d.field, step: `${name}: press its mute button` });
          }
        } else if (d.field === "level") {
          const pos = d.ch.fader != null ? `move fader ${d.ch.fader}` : "move its fader";
          byHand.push({ channel: name, field: d.field, step: `${name}: ${pos} to ${Math.round(target * 100)}%` });
        } else {
          const p = d.field.slice("processing.".length);
          if (data.tiers[p] <= 1) {
            writes.push({ channel: name, field: d.field, tool: "set_processing", args: { channel: name, processor: p, enabled: target }, summary: restoreSummary(d) });
          } else {
            byHand.push({ channel: name, field: d.field, step: `${name}: turn ${PROC_LABEL[p] || p} ${onOff(target)} on the touchscreen` });
          }
        }
      }
      return { writes, byHand };
    }

    function ruleOf(id) {
      const r = data.checkup.rules[id];
      return { severity: r.severity, why: r.why, citation: r.citation, url: r.url };
    }

    const SEVERITY_ORDER = { blocker: 0, warning: 1, tip: 2 };
    const RULE_ORDER = ["in-use-channel-muted", "unused-channel-live", "strip-live-without-source", "processing-bypassed"];

    function checkup(profile) {
      const uses = new Map(((profile && profile.channels) || []).map((u) => [u.channel, u]));
      const found = [];
      const add = (rule, c, title, fix) => found.push({ rule, channel: c.name, title, fix });
      for (const c of channels.filter((x) => !x.master)) {
        const use = uses.get(c.name);
        const who = use && use.who ? ` (${use.who})` : "";
        if (use && use.in_use && c.muted === true) {
          add("in-use-channel-muted", c, `${c.name}${who} is in use but muted`, { tool: "unmute_channel", args: { channel: c.name } });
        }
        if (use && !use.in_use && c.muted === false) {
          add("unused-channel-live", c, `${c.name} isn't in use but is live in every mix`, { tool: "mute_channel", args: { channel: c.name } });
        }
        if (data.unassigned.includes(c.name) && c.muted === false && !(use && use.in_use)) {
          add("strip-live-without-source", c, `${c.name} has no input assigned but isn't muted`, { tool: "mute_channel", args: { channel: c.name } });
        }
        if (c.processing.bypass_processing === true && !(use && !use.in_use)
            && Object.keys(c.processing).some((p) => p !== "bypass_processing" && c.processing[p] === true)) {
          add("processing-bypassed", c, `${c.name}: processing is set up but bypassed`,
            { tool: "set_processing", args: { channel: c.name, processor: "bypass_processing", enabled: false } });
        }
      }
      found.forEach((f, i) => { f.i = i; });
      found.sort((a, b) => (SEVERITY_ORDER[data.checkup.rules[a.rule].severity] - SEVERITY_ORDER[data.checkup.rules[b.rule].severity])
        || (RULE_ORDER.indexOf(a.rule) - RULE_ORDER.indexOf(b.rule)) || (a.i - b.i));
      return found.map((f, n) => Object.assign({ id: "F" + (n + 1), rule: f.rule }, ruleOf(f.rule),
        { title: f.title, channel: f.channel, fix: f.fix }));
    }

    const TOOLS = {
      take_snapshot(next, args) {
        const label = args.label !== undefined && args.label !== null && String(args.label) !== "" ? String(args.label) : "snapshot";
        const id = snapId(label);
        const snap = { id, label, auto: false, channels: clone(channels) };
        return {
          outcome: "ok", result: { id, label, simulated: true },
          apply: () => { snapshots.push(snap); },
          events: [{ type: "snapshot", action: "taken", id, label }],
        };
      },
      diff_snapshot(next, args) {
        const snap = findSnapshot(args.snapshot_id);
        if (!snap) return noSnapshot(args.snapshot_id);
        const changes = viewDiff(snap, channels).map((d) => ({
          where: d.ch.name, field: d.field, before: d.before, after: d.after, summary: summarize(d),
        }));
        return {
          outcome: "ok",
          result: { snapshot: snap.id, snapshot_label: snap.label, auto: snap.auto, change_count: changes.length, changes },
        };
      },
      plan_restore(next, args) {
        const snap = findSnapshot(args.snapshot_id);
        if (!snap) return noSnapshot(args.snapshot_id);
        const { writes, byHand } = planFor(snap);
        const planId = `plan-${planCounter + 1}`;
        const message = writes.length + byHand.length === 0
          ? "Nothing to restore: the console already matches the snapshot."
          : `${writes.length} change(s) can be written now; ${byHand.length} must be changed by hand.`;
        return {
          outcome: "ok",
          result: {
            plan_id: planId, snapshot: snap.id, snapshot_label: snap.label, auto: snap.auto,
            writes, by_hand: byHand, write_count: writes.length, by_hand_count: byHand.length, message,
          },
          apply: () => { planCounter += 1; plans.set(planId, { snapshot: snap.id, writes, byHand }); },
        };
      },
      restore_snapshot(next, args) {
        const plan = plans.get(args.plan_id);
        if (!plan) return refuse(`refused [unknown_plan]: no plan ${pyRepr(String(args.plan_id ?? ""))} (plans last 15 minutes); call plan_restore first. Nothing was sent.`);
        const applied = [];
        for (const w of plan.writes) {
          const r = w.tool === "set_processing"
            ? setProcessing(next, w.args)
            : setMute(next, w.args, w.tool === "mute_channel");
          applied.push({ channel: w.channel, field: w.field, outcome: r.outcome });
        }
        const sent = applied.some((a) => a.outcome === "sent");
        const message = `Restored ${applied.filter((a) => a.outcome === "sent").length} change(s); ${plan.byHand.length} still need to be changed by hand.`;
        return {
          outcome: sent ? "sent" : "noop", detail: message,
          result: { plan_id: args.plan_id, applied, by_hand: plan.byHand, by_hand_count: plan.byHand.length, simulated: true, message },
          // the real restore always takes a forced automatic snapshot first
          auto: { tool: "restore_snapshot", force: true },
          apply: () => { plans.delete(args.plan_id); },
          // the real server publishes "snapshot restored" only when something was sent
          events: sent ? [{ type: "snapshot", action: "restored", id: args.plan_id }] : [],
        };
      },
      run_checkup(next, args) {
        return { outcome: "ok", result: { findings: checkup(args.profile), advice: clone(data.checkup.advice) } };
      },
      get_status() {
        return {
          outcome: "ok",
          result: {
            simulated: true, connected: true, dry_run: false,
            device: { model: data.hello.model, firmware: data.hello.firmware, firmware_tested: true },
            layout: { channels: channels.length },
          },
        };
      },
      list_channels() {
        return {
          outcome: "ok",
          result: {
            channels: channels.map((c) => ({
              name: c.name, number: c.number, master: c.master, muted: c.muted, label: c.label, processing: clone(c.processing),
            })),
          },
        };
      },
      mute_channel: (next, args) => setMute(next, args, true),
      unmute_channel: (next, args) => setMute(next, args, false),
      set_processing: (next, args) => setProcessing(next, args),
    };

    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    const engine = {
      subscribe(fn) {
        subscribers.add(fn);
        fn(clone(helloEvent()));
        fn(clone(Object.assign({ v: 1, t: now() }, stateEvent())));
        return () => subscribers.delete(fn);
      },

      async call(tool, args = {}) {
        const id = "a" + ++counter;
        const reason = (args || {}).reason;
        const start = { type: "activity", phase: "start", id, tool, args: panelArgs(args) };
        if (typeof reason === "string") start.reason = reason;
        emit(start);
        if (delayMs > 0) await sleep(delayMs); else await Promise.resolve();
        let res, next = null;
        try {
          const fn = TOOLS[tool];
          if (!fn) throw new Error(`unknown tool: ${tool}`);
          next = clone(channels);
          res = fn(next, args || {});
          // test-only hook: set by tests to force a throw after the tool ran
          if (engine._failNext) { engine._failNext = false; throw new Error("simulated failure"); }
          if (res.apply) res.apply();
          // before the write lands: channels still hold the pre-write console
          if (res.auto && (res.outcome === "sent" || res.auto.force)) autoSnapshot(res.auto.tool, !!res.auto.force);
        } catch (err) {
          engine._failNext = false;
          next = null;
          const detail = "Something broke in the preview: " + (err && err.message ? err.message : String(err));
          res = { outcome: "error", detail, result: { error: detail } };
        }
        const end = { type: "activity", phase: "end", id, tool, outcome: res.outcome };
        if (res.detail !== undefined) end.detail = res.outcome === "refused" ? String(res.detail).slice(0, 300) : res.detail;
        emit(end);
        for (const ev of res.events || []) emit(ev);
        if (res.outcome === "sent" && next) commit(next, id);
        return { id, tool, outcome: res.outcome, detail: res.detail, result: res.result };
      },

      desk(body) {
        try {
          const next = clone(channels);
          const out = deskAct(next, body || {});
          commit(next, null);
          return { ok: true, status: 200, data: out };
        } catch (err) {
          if (err instanceof DeskError) return { ok: false, status: 400, data: { error: err.message } };
          throw err;
        }
      },

      channels: () => clone(channels),

      /* Would this write be refused right now? Runs the tool on a copy and keeps
       * nothing; returns the refusal text, or null. Only for the write tools. */
      refusal(tool, args = {}) {
        if (!["mute_channel", "unmute_channel", "set_processing"].includes(tool)) return null;
        const r = TOOLS[tool](clone(channels), args);
        return r.outcome === "refused" ? r.detail : null;
      },

      reset() {
        channels = clone(data.channels);
        counter = 0;
        snapshots = [];
        plans = new Map();
        planCounter = 0;
        lastWrite = null;
        announce();
      },
    };

    const faders = () => channels.filter((c) => c.fader != null).length;
    function strip(next, fader) {
      if (!Number.isInteger(fader) || fader < 1 || fader > faders()) {
        throw new DeskError(`no fader ${fader}: the console has faders 1-${faders()}`);
      }
      return next.find((c) => c.fader === fader);
    }
    function intArg(body, key) {
      const v = body[key];
      if (typeof v !== "number" || !Number.isInteger(v)) throw new DeskError(`${key} must be an integer`);
      return v;
    }
    function deskAct(next, body) {
      const kind = body.action;
      if (kind === "mute") {
        const c = strip(next, intArg(body, "fader"));
        c.muted = !c.muted;
        return { muted: c.muted };
      }
      if (kind === "fader") {
        const level = body.level;
        if (typeof level !== "number" || Number.isNaN(level)) throw new DeskError("level must be a number from 0 to 1");
        const fader = intArg(body, "fader");
        if (level < 0 || level > 1) throw new DeskError(`fader level ${level} is outside 0-1`);
        const c = strip(next, fader);
        const pos = Math.round(level * FADER_MAX);
        c.level = round3(pos / FADER_MAX);
        return { position: pos };
      }
      if (kind === "processing") {
        const { channel, processor, enabled } = body;
        if (typeof channel !== "string" || typeof processor !== "string") throw new DeskError("channel and processor must be strings");
        if (typeof enabled !== "boolean") throw new DeskError("enabled must be true or false");
        if (!Object.prototype.hasOwnProperty.call(data.tiers, processor)) {
          throw new DeskError(`unknown processor ${JSON.stringify(processor)}; one of ${Object.keys(data.tiers).sort().join(", ")}`);
        }
        const c = findChannel(next, channel);
        if (!c) throw new DeskError(`unknown channel: ${channel}`);
        c.processing[processor] = enabled;
        return { enabled };
      }
      throw new DeskError("action must be 'mute', 'fader' or 'processing'");
    }

    return engine;
  }

  return { createEngine, panelArgs };
});
