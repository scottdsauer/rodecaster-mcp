/*
 * rodecaster-mcp live panel: <rodecaster-panel>.
 *
 * A read-only co-pilot view of the console. It shows the channel strips and,
 * front and center, what Claude did and why: each tool call with the reason
 * Claude gave, its outcome (including refusals by the safety layer), and every
 * change, tagged "by Claude" or "at the console".
 *
 * Event contract: docs/panel-events.md (schema v1). Modes, from the URL:
 *   live    (default)      ?token=...      Server-Sent Events from "events"
 *   replay  ?replay=<url>  a .jsonl recording, played back on its own clock
 *   demo    ?demo          events from an in-page engine (window.rodecasterDemo)
 *
 * Plain JS, no build step, no dependencies. Served under a strict CSP
 * (default-src 'self'), so nothing inline and nothing external.
 */
(() => {
  "use strict";

  const SCHEMA = 1;

  // --- labels ------------------------------------------------------------

  const PROCESSORS = [
    ["hpf", "HPF"],
    ["noise_gate", "Gate"],
    ["compressor", "Comp"],
    ["deesser", "De-ess"],
    ["aphex", "Aphex"],
    ["eq", "EQ"],
    ["bypass_processing", "Bypass"],
  ];
  const PROC_LABEL = Object.fromEntries(PROCESSORS);

  /** Outcome -> how it reads. A refusal is the safety system working, not an error. */
  const OUTCOMES = {
    sent: { label: "sent", tone: "ok", note: "Written to the console and verified." },
    dry_run: { label: "dry run", tone: "neutral", note: "Encoded only; nothing was sent." },
    noop: { label: "no change", tone: "neutral", note: "Already in that state." },
    refused: { label: "refused", tone: "refused", note: "The safety layer refused this." },
    approval_needed: { label: "approval needed", tone: "wait", note: "Waiting for the console owner's confirmation code." },
    error: { label: "error", tone: "error", note: "Something unexpected failed." },
    ok: { label: "ok", tone: "ok", note: null },
  };

  /** Tool name + args -> a plain-words request ("Mute Channel 2"). */
  const TOOL_WORDS = {
    get_status: () => "Check console status",
    server_info: () => "Read server info",
    list_channels: () => "List channels",
    list_pads: () => "List SMART pads",
    list_properties: () => "List properties",
    get_routing: () => "Read routing",
    get_property: (a) => `Read ${a.property || "a property"}${onChannel(a)}`,
    set_property: (a) => `Set ${a.property || "a property"}${onChannel(a)}${"value" in a ? ` to ${fmtValue(a.value)}` : ""}`,
    mute_channel: (a) => `Mute ${a.channel || "a channel"}`,
    unmute_channel: (a) => `Unmute ${a.channel || "a channel"}`,
    set_processing: (a) => {
      const what = PROC_LABEL[a.processor] || a.processor || "processing";
      const how = a.enabled === true ? "Turn on" : a.enabled === false ? "Turn off" : "Set";
      return `${how} ${what}${onChannel(a)}`;
    },
    take_snapshot: (a) => (a.label ? `Take snapshot “${a.label}”` : "Take a snapshot"),
    list_snapshots: () => "List snapshots",
    diff_snapshot: () => "Compare console with snapshot",
    plan_restore: () => "Plan a restore",
    restore_snapshot: () => "Restore a snapshot",
    resync: () => "Resync with the console",
    release_device: () => "Release the console",
    run_checkup: (a) => `Run a checkup${a.profile ? ` (${a.profile})` : ""}`,
    play_clip: () => "Play a clip",
    record_voice_check: () => "Record a voice check",
    end_voice_check: () => "End the voice check",
    open_panel: () => "Open this panel",
  };

  function onChannel(a) {
    return a.channel ? ` on ${a.channel}` : "";
  }

  function describeTool(tool, args) {
    const a = args && typeof args === "object" ? args : {};
    const fn = TOOL_WORDS[tool];
    if (fn) return fn(a);
    const words = String(tool || "tool").replace(/_/g, " ");
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  function fmtValue(v) {
    if (v === null || v === undefined) return "unknown";
    if (typeof v === "boolean") return v ? "on" : "off";
    if (typeof v === "object") return JSON.stringify(v);
    return String(v);
  }

  /** Field value as shown on a strip or in a change line. */
  function fmtField(field, v) {
    if (v === null || v === undefined) return "unknown";
    if (field === "muted") return v ? "muted" : "open";
    if (field === "hpf_hz") return `${Number(v) % 1 ? Number(v).toFixed(1) : Number(v)} Hz`;
    if (field === "level") return `${Math.round(Number(v) * 100)}%`;
    return fmtValue(v);
  }

  function fieldLabel(field) {
    if (field === "muted") return "mute";
    if (field === "hpf_hz") return "HPF";
    if (field === "level") return "fader";
    if (field && field.startsWith("processing.")) return PROC_LABEL[field.slice(11)] || field.slice(11);
    return field || "?";
  }

  /** Seconds since the hub started -> "m:ss.s". */
  function fmtT(t) {
    if (typeof t !== "number" || !isFinite(t)) return "";
    const m = Math.floor(t / 60);
    const s = t - m * 60;
    return `${m}:${s < 10 ? "0" : ""}${s.toFixed(1)}`;
  }

  /** Make a refusal readable: drop the MCP wrapper prefix, keep the reason. */
  function tidyDetail(detail) {
    return String(detail || "").replace(/^Error executing tool \w+:\s*/, "");
  }

  // --- tiny DOM builder ----------------------------------------------------

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  // --- the component ---------------------------------------------------------

  // Visible actor wording (CSS classes and origin keys stay "claude").
  const LABELS_CLAUDE = {
    sub: "What Claude did to the console, why, and what the safety layer refused.",
    tally: "changes by Claude", legend: "changed by Claude", feed: "Claude", head: "Claude",
    reason: "Claude’s reason", notBy: "not by Claude", foot: "by Claude",
  };
  const LABELS_DEMO = {
    sub: "What the preview assistant did to the console, why, and what the safety layer refused.",
    tally: "changes by the assistant", legend: "changed by the assistant", feed: "Assistant", head: "Preview assistant",
    reason: "Assistant’s reason", notBy: "not by the assistant", foot: "by the assistant",
  };

  class RodecasterPanel extends HTMLElement {
    connectedCallback() {
      if (this._built) return;
      this._built = true;
      // Demo events come from a scripted assistant, never Claude: relabel before building.
      const demo = new URLSearchParams(location.search).has("demo");
      this.labels = demo ? LABELS_DEMO : LABELS_CLAUDE;
      this._buildSkeleton();
      this.reset();

      const q = new URLSearchParams(location.search);
      const theme = q.get("theme");
      if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;

      if (q.has("demo")) {
        this._startDemo();
        return;
      }
      const replay = q.get("replay");
      if (replay) this._startReplay(replay);
      else this._startLive(q.get("token") || "");
    }

    _buildSkeleton() {
      this.simEl = el("div", { class: "sim", hidden: true, role: "note", text: "Simulated" });
      this.modelEl = el("span", { class: "model", text: "Waiting for console…" });
      this.fwEl = el("span", { class: "fw" });
      this.showEl = el("span", { class: "show" });
      this.connDot = el("span", { class: "dot", "aria-hidden": "true" });
      this.connText = el("span", { class: "conn-text", text: "connecting…" });
      this.connEl = el("div", { class: "conn", role: "status", "data-state": "connecting" }, this.connDot, this.connText);

      const top = el(
        "header",
        { class: "top" },
        el(
          "div",
          { class: "brand" },
          el("h1", { class: "brand-name", text: "rodecaster-mcp" }),
          el("span", { class: "brand-sub", text: this.labels.sub })
        ),
        el("div", { class: "device" }, this.modelEl, this.fwEl, this.showEl),
        this.simEl,
        this.connEl
      );

      this.streamBanner = el("div", { class: "banner", hidden: true, role: "status" });
      this.deviceBanner = el("div", { class: "banner", hidden: true, role: "alert" });
      this.versionBanner = el("div", { class: "banner", hidden: true, role: "status", "data-tone": "info" });

      this.stripsEl = el("div", { class: "strips" });
      // The virtual desk (desk.js) takes the strips' place when the stream maps one.
      this.deskWrap = el("div", { class: "desk-wrap", hidden: true });
      this.desk = null;
      this.deskMode = null;
      this.replaying = false;
      this.demo = null;
      this.token = "";
      this.consoleEmpty = el("p", { class: "console-empty", text: "No console state yet." });
      this.tallyEls = {};
      const tally = el(
        "dl",
        { class: "tally", "aria-label": "Session tally" },
        ...[
          ["calls", "tool calls"],
          ["claude", this.labels.tally],
          ["human", "changes at the console"],
          ["refused", "refused by the safety layer"],
          ["snapshots", "snapshots"],
        ].map(([key, label]) => {
          this.tallyEls[key] = el("dd", { text: "0" });
          return el("div", { class: `tally-item tally--${key}` }, this.tallyEls[key], el("dt", { text: label }));
        })
      );
      const consoleSec = el(
        "section",
        { class: "console", "aria-labelledby": "console-h" },
        el("div", { class: "section-head" }, el("h2", { id: "console-h", text: "Console" }), el("span", { class: "legend" }, el("span", { class: "l-claude", text: this.labels.legend }), el("span", { class: "l-human", text: "changed at the console" }))),
        this.deskWrap,
        this.stripsEl,
        this.consoleEmpty,
        tally
      );

      this.feedEl = el("ol", { class: "feed", "aria-live": "polite", "aria-relevant": "additions text" });
      this.feedEmpty = el("p", { class: "feed-empty", text: "Waiting for the first tool call…" });
      const feedSec = el(
        "section",
        { class: "feed-wrap", "aria-labelledby": "feed-h" },
        el("div", { class: "section-head" }, el("h2", { id: "feed-h", text: "Activity" }), el("span", { class: "legend" }, el("span", { class: "l-claude", text: this.labels.feed }), el("span", { class: "l-human", text: "console" }), el("span", { class: "l-refused", text: "safety layer" }))),
        this.feedEl,
        this.feedEmpty
      );

      this.transportEl = el("footer", { class: "transport", hidden: true, "aria-label": "Replay controls" });

      this.append(top, this.streamBanner, this.deviceBanner, this.versionBanner, el("main", { class: "body" }, consoleSec, feedSec), this.transportEl);

      // "by Claude" links on strips scroll to the activity card.
      this.addEventListener("click", (e) => {
        const a = e.target.closest("a[data-activity]");
        if (!a) return;
        e.preventDefault();
        const card = this.feedEl.querySelector(`[data-activity-id="${CSS.escape(a.dataset.activity)}"]`);
        if (!card) return;
        card.scrollIntoView({ behavior: "smooth", block: "center" });
        card.classList.add("spot");
        setTimeout(() => card.classList.remove("spot"), 1800);
      });
    }

    /** Forget everything we rendered (replay scrub, or a fresh start). */
    reset() {
      this.channels = new Map(); // name -> channel view (+ _last: who changed it)
      this.clearFeed();
      this.stripsEl.replaceChildren();
      this._setDeskMode(null);
      this.feedEmpty.hidden = false;
      this.consoleEmpty.hidden = false;
      this.consoleEmpty.textContent = "No console state yet.";
      this.deviceBanner.hidden = true;
      this.versionBanner.hidden = true;
      this.simEl.hidden = true;
      this.modelEl.textContent = "Waiting for console…";
      this.fwEl.textContent = "";
      this.showEl.textContent = "";
    }

    /** Clear the activity feed and tally only (demo Reset calls this before engine.reset()). */
    clearFeed() {
      this.activities = new Map(); // id -> { start, end, card }
      this.counts = { claude: 0, human: 0, snapshots: 0 };
      this._updateTally();
      this.feedEl.replaceChildren();
      this.feedEmpty.hidden = false;
    }

    // --- event handling ---------------------------------------------------

    /**
     * Apply one stream event. `quiet` skips animations (used when a scrub
     * rebuilds state from the start of the recording).
     */
    apply(ev, quiet = false) {
      if (!ev || typeof ev !== "object") return;
      if (typeof ev.v === "number" && ev.v > SCHEMA) {
        // Newer schema: say so plainly instead of guessing at the fields.
        this.versionBanner.textContent = `This stream was made by a newer version of rodecaster-mcp (schema v${ev.v}; this panel knows v${SCHEMA}). Events it does not understand are not shown.`;
        this.versionBanner.hidden = false;
        return;
      }
      switch (ev.type) {
        case "hello":
          return this._onHello(ev);
        case "state":
          return this._onState(ev, quiet);
        case "change":
          return this._onChange(ev, quiet);
        case "activity":
          return this._onActivity(ev, quiet);
        case "snapshot":
          return this._onSnapshot(ev);
        case "approval":
          return this._onApproval(ev);
        default:
          return; // unknown types are ignored so older panels survive newer streams
      }
    }

    /** hello: which console this is. */
    _onHello(ev) {
      this.modelEl.textContent = ev.model || "Unknown console";
      this.fwEl.textContent = ev.firmware ? `fw ${ev.firmware}` : "";
      this.showEl.textContent = ev.show ? `show: ${ev.show}` : "";
      this.simEl.hidden = !ev.simulated;
      document.title = `${ev.simulated ? "[SIM] " : ""}${ev.model || "console"} · rodecaster-mcp panel`;
      this._setDeskMode(ev.desk === "interactive" || ev.desk === "mirror" ? ev.desk : null);
    }

    /**
     * Show the virtual desk (desk.js) for a mapped console, or fall back to the
     * strip cards. A recording is never interactive, whatever its hello said.
     */
    _setDeskMode(mode) {
      this.deskMode = mode;
      const Desk = window.VirtualDesk;
      if (mode && Desk) {
        if (!this.desk) {
          this.desk = new Desk({ send: (body) => this._postDesk(body) });
          this.deskWrap.append(this.desk.root);
        }
        this.desk.setMode(this.replaying ? "replay" : mode);
        if (this.channels.size) this.desk.setState([...this.channels.values()]);
        this.deskWrap.hidden = false;
        this.stripsEl.hidden = true;
        this.classList.add("has-desk");
      } else {
        if (this.desk) this.desk.clear();
        this.deskWrap.hidden = true;
        this.stripsEl.hidden = false;
        this.classList.remove("has-desk");
      }
    }

    /** POST /desk (simulator only). Resolves to { ok, status, data }; rejects only when unreachable. */
    async _postDesk(body) {
      if (this.demo) return Promise.resolve(this.demo.desk(body));
      const res = await fetch("desk", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Panel-Token": this.token },
        body: JSON.stringify(body),
      });
      let data = null;
      try {
        data = await res.json();
      } catch (err) {
        /* not JSON (a plain-text refusal): data stays null */
      }
      return { ok: res.ok, status: res.status, data };
    }

    /** state: the full picture (every channel), or "console gone". */
    _onState(ev, quiet) {
      const channels = Array.isArray(ev.channels) ? ev.channels : [];
      if (ev.connected === false && channels.length === 0) {
        this.channels.clear();
        this.stripsEl.replaceChildren();
        if (this.desk) this.desk.clear();
        this.consoleEmpty.textContent = "Console disconnected. Values are hidden until it is back.";
        this.consoleEmpty.hidden = false;
        this.deviceBanner.textContent = "The console is disconnected. Nothing shown here is current until it reconnects.";
        this.deviceBanner.setAttribute("data-tone", "error");
        this.deviceBanner.hidden = false;
        return;
      }
      this.deviceBanner.hidden = true;
      // Keep "last changed by" tags across a resync when the channel is still there.
      const previous = this.channels;
      this.channels = new Map();
      for (const ch of channels) {
        const old = previous.get(ch.name);
        this.channels.set(ch.name, { ...ch, _last: old ? old._last : null });
      }
      this.stripsEl.replaceChildren(...[...this.channels.values()].map((ch) => this._renderStrip(ch)));
      if (this.desk && this.deskMode) this.desk.setState([...this.channels.values()]);
      this.consoleEmpty.hidden = this.channels.size > 0;
      if (this.channels.size === 0) this.consoleEmpty.textContent = "Connected, but the console reported no channels.";
      void quiet;
    }

    /** change: one field of one channel; by Claude (cause = activity id) or by hand (cause null). */
    _onChange(ev, quiet) {
      const ch = this.channels.get(ev.channel);
      const origin = ev.cause ? "claude" : "human";
      this.counts[origin] += 1;
      this._updateTally();
      if (ch) {
        if (ev.field === "muted") ch.muted = ev.to;
        else if (ev.field === "hpf_hz") ch.hpf_hz = ev.to;
        else if (ev.field === "level") ch.level = typeof ev.to === "number" ? ev.to : null;
        else if (typeof ev.field === "string" && ev.field.startsWith("processing.")) {
          ch.processing = { ...(ch.processing || {}), [ev.field.slice(11)]: ev.to };
        }
        ch._last = { origin, cause: ev.cause || null, t: ev.t };
        const fresh = this._renderStrip(ch);
        const old = this.stripsEl.querySelector(`[data-channel="${CSS.escape(ev.channel)}"]`);
        if (old) old.replaceWith(fresh);
        else this.stripsEl.append(fresh);
        if (!quiet) {
          flash(fresh, origin);
          const target = fresh.querySelector(`[data-field="${CSS.escape(ev.field)}"]`);
          if (target) flash(target, origin);
        }
        if (this.desk && this.deskMode) this.desk.applyChange(ev, ch, quiet);
      }

      const line = this._effectLine(ev);
      const act = ev.cause ? this.activities.get(ev.cause) : null;
      if (act && act.card) {
        // Attach the verified change to the tool call that caused it.
        let list = act.card.querySelector(".effects");
        if (!list) {
          list = el("ul", { class: "effects", "aria-label": "Changes" });
          act.card.append(list);
        }
        list.append(line);
        if (!quiet) flash(act.card, "claude");
        return;
      }
      // No activity to hang it on: a change at the console (or one we missed the start of).
      const card = el(
        "li",
        { class: `card card--${origin}` },
        this._head(origin === "claude" ? this.labels.head : "At the console", ev.t, origin === "human" ? pill("by hand", "human") : null),
        el("h3", { class: "card-title", text: `${ev.channel || "A channel"}: ${fieldLabel(ev.field)} ${fmtField(ev.field, ev.from)} → ${fmtField(ev.field, ev.to)}` }),
        el("p", { class: "detail", text: origin === "human" ? `Changed on the console itself, ${this.labels.notBy}.` : `Caused by activity ${ev.cause}.` })
      );
      this._addCard(card, quiet);
    }

    /** activity: a tool call in two halves (start, end) with the same id. */
    _onActivity(ev, quiet) {
      const id = String(ev.id ?? "");
      let act = this.activities.get(id);
      if (!act) {
        act = { start: null, end: null, card: null };
        this.activities.set(id, act);
      }
      if (ev.phase === "start") act.start = ev;
      else if (ev.phase === "end") act.end = ev;
      else return;

      const start = act.start || {};
      const end = act.end;
      const tool = start.tool || (end && end.tool) || "tool";
      const outcome = end ? OUTCOMES[end.outcome] || { label: String(end.outcome || "done"), tone: "neutral", note: null } : null;
      const tone = !end ? "claude" : outcome.tone === "refused" ? "refused" : outcome.tone === "error" ? "error" : outcome.tone === "wait" ? "wait" : "claude";

      const card = el(
        "li",
        { class: `card card--${tone}`, "data-activity-id": id, id: `act-${id}` },
        this._head(
          tone === "refused" ? "Safety layer" : this.labels.head,
          start.t ?? (end && end.t),
          end ? pill(outcome.label, outcome.tone) : pill("working…", "working")
        ),
        el("h3", { class: "card-title", text: describeTool(tool, start.args) })
      );

      if (start.reason) {
        card.append(el("div", { class: "reason-wrap" }, el("p", { class: "reason-label", text: this.labels.reason }), el("blockquote", { class: "reason", text: start.reason })));
      }
      const args = start.args && typeof start.args === "object" ? Object.entries(start.args) : [];
      if (args.length) {
        card.append(
          el(
            "dl",
            { class: "args", "aria-label": "Arguments" },
            ...args.map(([k, v]) => el("div", {}, el("dt", { class: "k", text: `${k}=` }), el("dd", { text: fmtValue(v) })))
          )
        );
      }
      if (end) {
        const detail = tidyDetail(end.detail);
        if (end.outcome === "refused") {
          card.append(el("p", { class: "detail" }, el("span", { class: "shield", text: "Refused by the safety layer." }), detail || "No detail given."));
        } else if (detail) {
          card.append(el("p", { class: "detail", text: detail }));
        } else if (outcome.note) {
          card.append(el("p", { class: "detail", text: outcome.note }));
        }
      }
      if (act.card) {
        // Patch the existing card in place (no re-entrance animation) and keep
        // any change lines already attached: an end can arrive after its changes.
        const oldEffects = act.card.querySelector(".effects");
        if (oldEffects) card.append(oldEffects);
        act.card.className = card.className;
        act.card.replaceChildren(...card.childNodes);
      } else {
        act.card = card;
        this._addCard(card, quiet);
      }
      this._updateTally();
    }

    /** snapshot: taken or restored. */
    _onSnapshot(ev) {
      const taken = ev.action === "taken";
      const card = el(
        "li",
        { class: "card card--snapshot" },
        this._head("Snapshot", ev.t, pill(taken ? "saved" : "restored", "neutral")),
        el("h3", { class: "card-title", text: taken ? `Snapshot taken${ev.label ? `: “${ev.label}”` : ""}` : "Snapshot restored" }),
        el("p", { class: "detail", text: taken ? "A safety net: the console can be put back to this point." : "The console was put back to a saved state." }),
        ev.id ? el("p", { class: "snap-id", text: taken ? `id ${ev.id}` : `plan ${ev.id}` }) : null
      );
      this._addCard(card, false);
      if (taken) {
        this.counts.snapshots += 1;
        this._updateTally();
      }
    }

    /** approval: the console owner has to type a confirmation code. */
    _onApproval(ev) {
      const card = el(
        "li",
        { class: "card card--wait" },
        this._head("Approval", ev.t, pill(ev.state === "pending" ? "pending" : String(ev.state || ""), "wait")),
        el("h3", { class: "card-title", text: `${ev.tool ? describeTool(ev.tool, {}) : "A write"} needs the owner’s approval` }),
        el("p", { class: "detail", text: "This is a first real write of its kind on this console. Nothing happens until the owner types the confirmation code at the desk." })
      );
      this._addCard(card, false);
    }

    // --- rendering helpers ------------------------------------------------

    _updateTally() {
      let refused = 0;
      for (const act of this.activities.values()) if (act.end && act.end.outcome === "refused") refused += 1;
      const n = { calls: this.activities.size, claude: this.counts.claude, human: this.counts.human, refused, snapshots: this.counts.snapshots };
      for (const [k, v] of Object.entries(n)) this.tallyEls[k].textContent = String(v);
    }

    _head(who, t, pillEl) {
      return el("div", { class: "card-head" }, el("span", { class: "who", text: who }), typeof t === "number" ? el("time", { text: `+${fmtT(t)}` }) : null, pillEl);
    }

    _addCard(card, quiet) {
      void quiet; // animations are suppressed by the panel-level "quiet" class during a rebuild
      this.feedEl.prepend(card); // newest at the top
      this.feedEmpty.hidden = true;
    }

    _effectLine(ev) {
      return el("li", {}, el("span", { class: "ch", text: ev.channel || "?" }), ` ${fieldLabel(ev.field)} ${fmtField(ev.field, ev.from)} → ${fmtField(ev.field, ev.to)}`);
    }

    _renderStrip(ch) {
      const muted = ch.muted;
      const muteState = muted === true ? "is-muted" : muted === false ? "is-open" : "is-unknown";
      const procs = ch.processing && typeof ch.processing === "object" ? ch.processing : {};
      const strip = el(
        "article",
        { class: `strip ${muteState}${ch.master ? " is-master" : ""}`, "data-channel": ch.name, "aria-label": `${ch.name}${ch.master ? " (master)" : ""}` },
        el("div", { class: "lamp", "aria-hidden": "true" }),
        el("div", { class: "strip-num", text: ch.number ?? "–" }),
        ch.master ? el("div", { class: "strip-role", text: "Master" }) : null,
        el("h3", { class: "strip-name", text: ch.name || "Channel" }),
        el(
          "p",
          { class: "strip-hint", title: ch.source_hint ? "Unverified source hint from the server's label map" : "" },
          ch.source_hint ? [ch.source_hint, el("span", { class: "q", "aria-label": "unverified", text: "?" })] : " "
        ),
        el("div", { class: "mute", "data-field": "muted", text: muted === true ? "Muted" : muted === false ? "Open" : "mute: unknown" }),
        el(
          "ul",
          { class: "procs", "aria-label": "Processing" },
          ...PROCESSORS.map(([key, label]) => {
            const on = procs[key];
            const state = on === true ? "is-on" : on === false ? "is-off" : "is-unknown";
            const hz = key === "hpf" && ch.hpf_hz !== null && ch.hpf_hz !== undefined ? el("small", { text: fmtField("hpf_hz", ch.hpf_hz) }) : null;
            return el("li", { class: `proc ${state}`, "data-field": `processing.${key}`, "aria-label": `${label} ${on === true ? "on" : on === false ? "off" : "unknown"}` }, label, hz);
          })
        ),
        this._renderLast(ch._last)
      );
      if (ch._last) strip.dataset.lastOrigin = ch._last.origin;
      return strip;
    }

    _renderLast(last) {
      const foot = el("footer", { class: "strip-last" });
      if (!last) return foot;
      foot.append(el("span", { class: "strip-last-label", text: "last change" }));
      if (last.origin === "claude") {
        foot.append(el("a", { href: `#act-${last.cause}`, "data-activity": last.cause, text: this.labels.foot }));
      } else {
        foot.append(el("span", { class: "by-human", text: "at the console" }));
      }
      return foot;
    }

    _setConn(state, text) {
      this.connEl.dataset.state = state;
      this.connText.textContent = text;
    }

    // --- live mode -----------------------------------------------------------

    _startLive(token) {
      this.token = token;
      this._setConn("connecting", "connecting…");
      const url = "events" + (token ? `?token=${encodeURIComponent(token)}` : "");
      let es;
      try {
        es = new EventSource(url);
      } catch (err) {
        this._showStream("error", "This browser cannot open the event stream (EventSource is unavailable).");
        this._setConn("lost", "unavailable");
        return;
      }
      es.onopen = () => {
        this._setConn("live", "live");
        this.streamBanner.hidden = true;
      };
      es.onmessage = (m) => {
        let ev;
        try {
          ev = JSON.parse(m.data);
        } catch (err) {
          return; // not JSON: ignore
        }
        this.apply(ev, false);
      };
      es.onerror = () => {
        if (es.readyState === EventSource.CLOSED) {
          this._setConn("lost", "stream closed");
          this._showStream("error", "The event stream closed. Reload this page, or call the open_panel tool again for a fresh link.");
        } else {
          this._setConn("connecting", "reconnecting…");
          this._showStream("warn", "Lost the event stream; reconnecting. Values below may be stale until the stream is back.");
        }
      };
    }

    _showStream(tone, text) {
      this.streamBanner.textContent = text;
      this.streamBanner.setAttribute("data-tone", tone);
      this.streamBanner.hidden = false;
    }

    // --- demo mode -----------------------------------------------------------

    _startDemo() {
      this.demo = window.rodecasterDemo;
      if (!this.demo) {
        this._showStream("error", "The demo engine did not load.");
        return;
      }
      this._setConn("live", "preview");
      this.demo.subscribe((ev) => this.apply(ev, false));
    }

    // --- replay mode ---------------------------------------------------------

    async _startReplay(url) {
      this.replaying = true; // the desk never posts from a recording
      const name = url.split("/").pop() || url;
      this._setConn("replay", `replay · ${name}`);
      let text;
      try {
        const res = await fetch(url, { credentials: "same-origin" });
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        text = await res.text();
      } catch (err) {
        this._setConn("lost", "replay failed");
        this._showStream("error", `Could not load the recording at ${url}: ${err.message}`);
        return;
      }
      const events = [];
      for (const line of text.split(/\r?\n/)) {
        if (!line.trim()) continue;
        try {
          events.push(JSON.parse(line));
        } catch (err) {
          /* skip a bad line */
        }
      }
      if (!events.length) {
        this._showStream("warn", "The recording is empty.");
        return;
      }
      this.player = new Player(this, events, name);
      this.player.play();
    }
  }

  /** Flash an element as changed; the color says who changed it. */
  function flash(node, origin) {
    node.classList.remove("flash");
    node.dataset.origin = origin;
    // Force a restart if it was already flashing.
    void node.offsetWidth;
    node.classList.add("flash");
    const done = () => node.classList.remove("flash");
    node.addEventListener("animationend", done, { once: true });
    setTimeout(done, 1800); // reduced motion has no animation (and so no animationend)
  }

  function pill(label, tone) {
    return el("span", { class: `pill pill--${tone}`, text: label });
  }

  // --- replay player -------------------------------------------------------

  /**
   * Plays a recording on a virtual clock using each event's `t`. Scrubbing
   * resets the panel and re-applies events from the start up to that point,
   * so the state is always what the stream would have produced.
   */
  class Player {
    constructor(panel, events, name) {
      this.panel = panel;
      this.events = events.slice().sort((a, b) => (a.t || 0) - (b.t || 0));
      this.duration = (this.events[this.events.length - 1].t || 0) + 1.0;
      this.clock = 0;
      this.cursor = 0;
      this.speed = 1;
      this.playing = false;
      this._timer = null;
      this._lastNow = 0;
      this._buildTransport(name);
      this._render();
    }

    _buildTransport(name) {
      const t = this.panel.transportEl;
      this.playBtn = el("button", { class: "tp-btn tp-play", type: "button", "aria-label": "Pause", text: "❚❚" });
      this.restartBtn = el("button", { class: "tp-btn tp-restart", type: "button", "aria-label": "Restart", title: "Restart", text: "↺" });
      this.scrub = el("input", { class: "tp-scrub", type: "range", min: "0", max: String(Math.round(this.duration * 1000)), step: "10", value: "0", "aria-label": "Scrub through the recording" });
      this.timeEl = el("span", { class: "tp-time", "aria-live": "off" });
      this.speedBtns = [1, 2, 4].map((s) => el("button", { type: "button", "data-speed": String(s), "aria-pressed": s === 1 ? "true" : "false", text: `${s}×` }));
      const speeds = el("div", { class: "tp-speed", role: "group", "aria-label": "Playback speed" }, ...this.speedBtns);
      t.append(this.playBtn, this.restartBtn, this.scrub, this.timeEl, speeds, el("span", { class: "tp-src", text: name }));
      t.hidden = false;
      document.body.classList.add("has-transport");

      this.playBtn.addEventListener("click", () => (this.playing ? this.pause() : this.play()));
      this.restartBtn.addEventListener("click", () => {
        this.seek(0);
        this.play();
      });
      this.scrub.addEventListener("input", () => {
        this.pause();
        this.seek(Number(this.scrub.value) / 1000);
      });
      for (const b of this.speedBtns) {
        b.addEventListener("click", () => {
          this.speed = Number(b.dataset.speed);
          for (const o of this.speedBtns) o.setAttribute("aria-pressed", o === b ? "true" : "false");
        });
      }
    }

    play() {
      if (this.cursor >= this.events.length && this.clock >= this.duration) this.seek(0);
      clearTimeout(this._timer); // never run two tickers (restart while playing)
      this.playing = true;
      this._lastNow = performance.now();
      this._tick();
      this._render();
    }

    pause() {
      this.playing = false;
      clearTimeout(this._timer);
      this._timer = null;
      this._render();
    }

    /** Jump to `seconds`: rebuild from the start, quietly. */
    seek(seconds) {
      const target = Math.max(0, Math.min(this.duration, seconds));
      this.panel.classList.add("quiet");
      this.panel.reset();
      this.cursor = 0;
      while (this.cursor < this.events.length && (this.events[this.cursor].t || 0) <= target) {
        this.panel.apply(this.events[this.cursor++], true);
      }
      this.clock = target;
      // Let the rebuilt DOM settle before animations come back.
      requestAnimationFrame(() => this.panel.classList.remove("quiet"));
      this._render();
    }

    _tick() {
      if (!this.playing) return;
      const now = performance.now();
      const dt = Math.min(0.5, (now - this._lastNow) / 1000) * this.speed;
      this._lastNow = now;
      this.clock = Math.min(this.duration, this.clock + dt);
      while (this.cursor < this.events.length && (this.events[this.cursor].t || 0) <= this.clock) {
        this.panel.apply(this.events[this.cursor++], false);
      }
      this._render();
      if (this.clock >= this.duration) {
        this.playing = false;
        return;
      }
      this._timer = setTimeout(() => this._tick(), 40);
    }

    _render() {
      const atEnd = this.clock >= this.duration;
      this.playBtn.textContent = this.playing ? "❚❚" : atEnd ? "↺" : "▶";
      this.playBtn.setAttribute("aria-label", this.playing ? "Pause" : atEnd ? "Play again" : "Play");
      this.scrub.value = String(Math.round(this.clock * 1000));
      this.timeEl.textContent = `${fmtT(this.clock)} / ${fmtT(this.duration)}`;
    }
  }

  customElements.define("rodecaster-panel", RodecasterPanel);
})();
