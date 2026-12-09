/* Scripted preview assistant: turns text into the real MCP tool calls and runs
 * them on the demo engine. Pure text in, plain text out (the UI renders with
 * textContent). It only knows the scripted intents below. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.RodecasterDemo = Object.assign(root.RodecasterDemo || {}, api);
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const DEFAULT_CHIPS = ["What's connected?", "Take a snapshot", "Mute my mic", "What changed?", "Check my setup for a call"];

  const norm = (text) => String(text ?? "").toLowerCase().replace(/[^a-z0-9%\s]+/g, " ").replace(/\s+/g, " ").trim();
  const has = (s, re) => re.test(s);

  // [pattern, channel number]; order matters (specific before general)
  const CHANNEL_WORDS = [
    [/\b(?:channel|ch|strip)\s*(\d+)\b/, null],
    [/\bmaster\b/, 9],
    [/\bwireless\b/, 2],
    [/\busb chat\b|\bthe call\b|\bcall\b|\bchat\b/, 4],
    [/\busb 1\b|\bcomputer\b|\blaptop\b/, 3],
    [/\bmic 1\b|\bmy mic\b|\bmicrophone\b|\bmic\b/, 1],
    [/\b(\d+)\b/, null],
  ];
  function parseChannel(text) {
    const s = norm(text);
    for (const [re, n] of CHANNEL_WORDS) {
      const m = re.exec(s);
      if (m) return `Channel ${n ?? Number(m[1])}`;
    }
    return null;
  }

  const PROCESSORS = [
    ["bypass_processing", /\bbypass\b/],
    ["hpf", /\bhigh pass\b|\bhpf\b|\blow cut\b/],
    ["noise_gate", /\bnoise gate\b|\bgate\b/],
    ["compressor", /\bcompressor\b|\bcomp\b/],
    ["deesser", /\bde ?esser\b/],
    ["aphex", /\baphex\b/],
    ["eq", /\beq\b/],
  ];
  // phrases that round-trip through parse (used for chips)
  const PROC_PHRASE = { bypass_processing: "bypass", hpf: "high-pass", noise_gate: "gate", compressor: "compressor", deesser: "de-esser", aphex: "aphex", eq: "EQ" };
  const PROC_NAME = { bypass_processing: "Processing bypass", hpf: "High-pass filter", noise_gate: "Noise gate", compressor: "Compressor", deesser: "De-esser", aphex: "Aphex", eq: "EQ" };
  const PROC_SHORT = { hpf: "HPF", noise_gate: "gate", compressor: "compressor", deesser: "de-esser", eq: "EQ", aphex: "Aphex" };

  function parse(text) {
    const s = norm(text);
    if (has(s, /\bturn up\b|\bturn down\b|\blouder\b|\bquieter\b|\bvolume\b|%|\bfader\b|\blevel\b/)) return { intent: "fader" };

    const proc = PROCESSORS.find(([, re]) => re.test(s));
    if (proc) {
      const out = { intent: "processing" };
      const channel = parseChannel(text);
      if (channel) out.channel = channel;
      out.processor = proc[0];
      if (has(s, /\bturn off\b|\bswitch off\b|\bdisable\b|\bkill\b|\boff\b/)) out.enabled = false;
      else if (has(s, /\bturn on\b|\bswitch on\b|\benable\b|\bon\b/)) out.enabled = true;
      return out;
    }

    const mute = has(s, /\bunmute\b/) ? "unmute" : has(s, /\bmute\b/) ? "mute" : null;
    if (mute) {
      const out = { intent: mute };
      const channel = parseChannel(text);
      if (channel) out.channel = channel;
      return out;
    }

    if (has(s, /\bsnapshot\b|\bsave this\b|\bsave it\b|\bsave the\b/)) {
      const out = { intent: "snapshot" };
      const m = /\b(?:save (?:this|it) as|call it|name it|label it|called)\s+(.+?)\s*[.!?]*$/i.exec(String(text).trim());
      if (m && m[1]) out.label = m[1];
      return out;
    }
    if (has(s, /\bchanged?\b|\bdiff\b|\bdifference\b|\bwhat s different\b/)) return { intent: "diff" };
    if (has(s, /\bundo\b|\bput it back\b|\brestore\b|\brevert\b|\bgo back\b/)) return { intent: "undo" };
    if (has(s, /^(yes|yeah|yep|yup|ok|okay|sure|go ahead|do it|please do|confirm)\b/)) return { intent: "yes" };
    if (has(s, /^(no|nope|nah|cancel|don t|stop)\b/)) return { intent: "no" };
    if (has(s, /\bcheck\b|\bcheckup\b|\baudit\b|\bsetup\b/)) return { intent: "checkup" };
    if (has(s, /\bchannels\b|\bstrips\b|\blist\b/)) return { intent: "channels" };
    if (has(s, /\bconnected\b|\bconnect\b|\bstatus\b|\bfirmware\b|\bsimulated\b/)) return { intent: "status" };
    if (has(s, /\bhelp\b|\bwhat can you do\b/)) return { intent: "help" };
    return { intent: "unknown" };
  }

  function chipFor(fix) {
    const ch = fix.args.channel;
    if (fix.tool === "mute_channel") return `Mute ${ch}`;
    if (fix.tool === "unmute_channel") return `Unmute ${ch}`;
    if (fix.tool === "set_processing") return `Turn ${fix.args.enabled ? "on" : "off"} ${PROC_PHRASE[fix.args.processor]} on ${ch}`;
    return null;
  }

  const REFUSAL_PREFIX = "The safety layer refused that: ";
  const CALL_PROFILE_SUMMARY = "I checked it as a call setup (Mic 1 = host, the Wireless not in use, computer audio, the call).";

  /* createAssistant(engine, data): `data` is the demo data (data/demo.json);
   * the assistant reads data.checkup.profile from it for the checkup. */
  function createAssistant(engine, data) {
    let pendingPlan = null;
    let hand = new Set(); // "channel|field" changed at the desk since the last snapshot
    const key = (ev) => `${ev.channel}|${ev.field}`;
    engine.subscribe((ev) => {
      if (ev.type === "hello" || (ev.type === "snapshot" && ev.action === "taken")) hand = new Set();
      else if (ev.type === "change") { if (ev.cause === null) hand.add(key(ev)); else hand.delete(key(ev)); }
    });

    const labelOf = (name) => (engine.channels().find((c) => c.name === name) || {}).label || null;
    const named = (name) => { const l = labelOf(name); return l ? `${name} (${l})` : name; };
    const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

    async function run(tool, args, reason) {
      const r = await engine.call(tool, Object.assign({}, args, { reason }));
      return { tool, args, outcome: r.outcome, detail: r.detail, result: r.result };
    }
    const out = (text, cards = [], chips = []) => ({ text, cards, chips });
    const help = () => out("I'm a scripted preview and only know what the real MCP can do. Try one of these:", [], DEFAULT_CHIPS.slice());
    const needChannel = (verb) => out(`Which channel? For example: "${verb} my mic" or "${verb} channel 3".`);
    const generic = (card) => out(REFUSAL_PREFIX + (card.detail || "that didn't work."), [card]);
    const refusedReply = (card, channel) => {
      const d = String(card.detail || "");
      // input validation, not the safety layer
      if (/\[unknown_channel\]/.test(d)) {
        const all = engine.channels();
        return out(`There's no ${channel} on this console. It has ${all[0].name} to ${all[all.length - 1].name}.`, [card]);
      }
      if (/no input source assigned/.test(d)) return out(`${REFUSAL_PREFIX}${channel} has no input assigned, so the server won't change its mute.`, [card]);
      if (/master/.test(d)) return out("I can't mute the master strip: the server only mutes individual channels.", [card]);
      if (/not mapped/.test(d)) {
        const l = labelOf(channel);
        const who = l ? `the ${l} mic's` : `${channel}'s`;
        return out(`${REFUSAL_PREFIX}${who} mix sends aren't mapped yet, so the server can't verify a mute. You can press its mute button on the desk yourself.`, [card]);
      }
      if (/\[tier\]/.test(d)) return out(`${REFUSAL_PREFIX}only the high-pass filter is verified on a real Duo so far. The rest stays off-limits until it's been tested at the desk. You can tap it on the desk's screen yourself.`, [card]);
      return generic(card);
    };

    const cantFix = (why) => {
      if (/no input source assigned/.test(why)) return "I can't fix this from here: the server won't change the mute of a strip with no input assigned";
      if (/\[tier\]/.test(why)) return "I can't fix this from here: only the high-pass filter is verified for writes so far, so do it on the desk's screen";
      if (/not mapped/.test(why)) return "I can't fix this from here: its mix sends aren't mapped yet, so press its mute button on the desk";
      return "I can't fix this from here: the server would refuse it";
    };

    const handlers = {
      async status(p, text) {
        const c = await run("get_status", {}, text);
        const d = c.result.device;
        return out(`Connected to a simulated ${d.model} (firmware ${d.firmware}). Nothing here touches real hardware.`, [c]);
      },
      async channels(p, text) {
        const c = await run("list_channels", {}, text);
        const wanted = [1, 2, 3, 4, 8];
        const lines = c.result.channels.filter((x) => wanted.includes(x.number)).map((x) => {
          const order = ["hpf", "noise_gate", "compressor", "deesser", "eq", "aphex"];
          const list = order.filter((k) => x.processing[k]).map((k) => PROC_SHORT[k]);
          return `${x.name} · ${x.label || "unassigned"} · ${x.muted ? "muted" : "live"} · ${list.length ? list.join(", ") : "no processing"}`;
        });
        return out(lines.join("\n"), [c]);
      },
      async mute(p, text) { return muteOrUnmute(p, text, true); },
      async unmute(p, text) { return muteOrUnmute(p, text, false); },
      async processing(p, text) {
        if (!p.channel) return out('Which channel? For example: "turn off the high-pass on my mic".');
        if (p.enabled === undefined) return out(`Do you want ${PROC_NAME[p.processor].toLowerCase()} on or off for ${p.channel}?`);
        const c = await run("set_processing", { channel: p.channel, processor: p.processor, enabled: p.enabled }, text);
        const word = p.enabled ? "on" : "off";
        if (c.outcome === "sent") return out(`${PROC_NAME[p.processor]} ${word} on ${p.channel}.`, [c]);
        if (c.outcome === "noop") return out(`${p.channel} already had the ${PROC_NAME[p.processor].toLowerCase()} ${word}, so I didn't send anything.`, [c]);
        if (c.outcome === "refused") return refusedReply(c, p.channel);
        return out(c.detail || "Something broke in the preview.", [c]);
      },
      async snapshot(p, text) {
        const args = p.label ? { label: p.label } : {};
        const c = await run("take_snapshot", args, text);
        return out("Saved a snapshot. Ask me 'what changed?' any time.", [c], ["What changed?"]);
      },
      async diff(p, text) {
        const c = await run("diff_snapshot", {}, text);
        if (c.outcome === "refused") return out("There's no snapshot yet. Want me to take one?", [c], ["Take a snapshot"]);
        const changes = c.result.changes;
        const since = c.result.auto ? "the automatic snapshot taken before the first change" : "the snapshot";
        if (!changes.length) return out(`Nothing has changed since ${since}.`, [c]);
        const lines = changes.map((ch) => `- ${ch.summary}${hand.has(`${ch.where}|${ch.field}`) ? " (by hand)" : ""}`);
        const tip = c.result.auto ? "\nYou haven't taken a snapshot yet, so I compared with the one the server saved automatically." : "";
        return out(`Since ${since}:\n${lines.join("\n")}${tip}`, [c]);
      },
      async undo(p, text) {
        const c = await run("plan_restore", {}, text);
        if (c.outcome === "refused") return out("There's no snapshot yet. Want me to take one?", [c], ["Take a snapshot"]);
        const r = c.result;
        const which = r.auto ? "the automatic snapshot taken before the first change" : "the snapshot";
        if (!r.writes.length && !r.by_hand.length) return out(`Nothing to restore: the console already matches ${which}.`, [c]);
        const lines = r.auto ? [`Going back to ${which}.`] : [];
        if (r.writes.length) { lines.push("I can put these back:"); r.writes.forEach((w) => lines.push(`- ${w.summary}`)); }
        if (r.by_hand.length) { lines.push("You'd need to do these by hand:"); r.by_hand.forEach((b) => lines.push(`- ${b.step}`)); }
        if (!r.writes.length) return out(lines.join("\n") + "\nI can't write any of that, so it's yours to do at the desk.", [c]);
        pendingPlan = r.plan_id;
        return out(lines.join("\n") + "\nGo ahead?", [c], ["Yes", "No"]);
      },
      async yes(p, text, plan) {
        if (!plan) return help();
        const c = await run("restore_snapshot", { plan_id: plan }, text);
        if (c.outcome === "refused") return generic(c);
        const n = c.result.applied.filter((a) => a.outcome === "sent").length;
        let t = c.outcome === "noop"
          ? "Nothing needed putting back: the console already had those settings."
          : `Restored. ${n} setting${n === 1 ? "" : "s"} put back.`;
        if (c.result.by_hand.length) t += "\nStill to do by hand:\n" + c.result.by_hand.map((b) => `- ${b.step}`).join("\n");
        return out(t, [c]);
      },
      async no(p, text, plan) { return plan ? out("OK, nothing changed.") : help(); },
      async checkup(p, text) {
        const c = await run("run_checkup", { profile: data.checkup.profile }, text);
        const findings = c.result.findings;
        if (!findings.length) return out(`${CALL_PROFILE_SUMMARY}\nNo problems found.`, [c]);
        // no chip for a fix the server would refuse (e.g. muting a strip with no
        // input: the real checkup suggests it, but the safety layer refuses it)
        const lines = findings.map((f) => {
          const why = f.fix && engine.refusal(f.fix.tool, f.fix.args);
          return `- ${f.title} (${f.citation})${why ? `. ${cantFix(why)}` : ""}`;
        });
        const chips = findings.filter((f) => f.fix && !engine.refusal(f.fix.tool, f.fix.args)).map((f) => chipFor(f.fix)).filter(Boolean);
        return out(`${CALL_PROFILE_SUMMARY}\n${lines.join("\n")}`, [c], chips);
      },
      async fader(p, text) {
        const ch = parseChannel(text);
        const f = ch && (engine.channels().find((c) => c.name === ch) || {}).fader;
        const where = f ? `fader ${f}` : "the fader";
        return out(`I can't move faders: they aren't motorised, so the server never writes fader positions. Drag ${where} on the desk yourself.`);
      },
      async help() { return help(); },
      async unknown() { return help(); },
    };

    async function muteOrUnmute(p, text, muted) {
      const verb = muted ? "mute" : "unmute";
      if (!p.channel) return needChannel(cap(verb));
      const c = await run(muted ? "mute_channel" : "unmute_channel", { channel: p.channel }, text);
      const state = muted ? "muted" : "live";
      if (c.outcome === "sent") return out(`Done: ${named(p.channel)} is ${muted ? "muted" : "unmuted"}.`, [c]);
      if (c.outcome === "noop") return out(`${p.channel} was already ${state === "live" ? "unmuted" : "muted"}, so I didn't send anything.`, [c]);
      if (c.outcome === "refused") return refusedReply(c, p.channel);
      return out(c.detail || "Something broke in the preview.", [c]);
    }

    return {
      async reply(text) {
        const p = parse(text);
        const plan = pendingPlan;
        pendingPlan = null;
        const asked = String(text).trim().replace(/\s+/g, " ");
        const reason = `You asked: "${asked.length > 60 ? asked.slice(0, 59) + "…" : asked}"`;
        return handlers[p.intent](p, reason, plan);
      },
      reset() { pendingPlan = null; hand = new Set(); },
    };
  }

  return { parse, parseChannel, createAssistant, DEFAULT_CHIPS };
});
