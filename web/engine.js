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

  class DeskError extends Error {}

  function createEngine(data, { delayMs = 0 } = {}) {
    const started = Date.now();
    const subscribers = new Set();
    let channels = clone(data.channels);
    let counter = 0;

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
      const m = /^(?:channel[\s-]*)?(\d+)$/i.exec(s);
      if (!m) return null;
      return list.find((c) => c.number === Number(m[1])) || null;
    }

    const refuse = (detail) => ({ outcome: "refused", detail, result: { error: detail } });

    function setMute(next, args, muted) {
      const c = findChannel(next, args.channel);
      if (!c) return refuse(`unknown channel: ${args.channel}`);
      if (c.master) return refuse(data.refusals.master);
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
        outcome: "sent", detail: data.messages.sent,
        result: { tool, channel: c.name, property: data.props.mute, before, after: muted, sent: true, noop: false, simulated: true, message: data.messages.sent },
      };
    }

    function setProcessing(next, args) {
      const c = findChannel(next, args.channel);
      if (!c) return refuse(`unknown channel: ${args.channel}`);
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
        outcome: "sent", detail: data.messages.sent,
        result: { tool: "set_processing", channel: c.name, property: data.props[p], before, after: args.enabled, sent: true, noop: false, simulated: true, message: data.messages.sent },
      };
    }

    const TOOLS = {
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
        const { reason, ...shown } = args || {};
        const start = { type: "activity", phase: "start", id, tool, args: shown };
        if (reason !== undefined) start.reason = reason;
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
        } catch (err) {
          engine._failNext = false;
          next = null;
          const detail = "Something broke in the preview: " + (err && err.message ? err.message : String(err));
          res = { outcome: "error", detail, result: { error: detail } };
        }
        const end = { type: "activity", phase: "end", id, tool, outcome: res.outcome };
        if (res.detail !== undefined) end.detail = res.detail;
        emit(end);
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

      reset() {
        channels = clone(data.channels);
        counter = 0;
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

  return { createEngine };
});
