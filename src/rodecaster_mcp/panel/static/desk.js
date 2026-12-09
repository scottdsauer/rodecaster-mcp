/*
 * rodecaster-mcp virtual desk: a 2.5D RØDECaster Duo inside the live panel.
 *
 * The desk replaces the channel-strip cards when the stream's `hello.desk` is
 * "interactive" (the simulator) or "mirror" (a real Duo). It is drawn with
 * plain HTML + CSS at a fixed 660x620 design size (the Duo is nearly square), then scaled and tilted with
 * a CSS 3D transform (no canvas, no three.js, no dependencies).
 *
 * Modes (set by panel.js):
 *   interactive  the controls are hands on the simulated console: dragging a
 *                fader, pressing a mute button or tapping a processing block
 *                on the touchscreen sends `POST /desk` (docs/panel-events.md).
 *                The lit state always comes back from the stream, never from
 *                an optimistic local toggle (a press can be refused).
 *   mirror       a real console: the same desk, read-only, moving with the
 *                stream.
 *   replay       a recording: read-only, moving with the recording.
 *
 * panel.js owns the network: it passes `send(body)`, which resolves to
 * { ok, status, data } and never throws. Exposed as window.VirtualDesk.
 */
(() => {
  "use strict";

  const PROCESSORS = [
    ["hpf", "HPF"],
    ["noise_gate", "Gate"],
    ["compressor", "Comp"],
    ["deesser", "De-ess"],
    ["aphex", "Aphex"],
    ["eq", "EQ"],
    ["bypass_processing", "Bypass"],
  ];

  /** The drawing, in design pixels (see .desk-body in panel.css). The Duo is nearly square. */
  const DESIGN = {
    w: 660,
    h: 620,
    depth: 40, // chassis thickness (the front face)
    tilt: 30, // degrees, wide screens
    tiltNarrow: 12, // degrees, phones
    trackH: 190, // fader slot
    capH: 50, // fader cap
  };
  DESIGN.travel = DESIGN.trackH - DESIGN.capH;

  const FADERS = 4; // the Duo's physical faders
  const PADS = 6; // SMART pads, display only (3 rows x 2 columns)
  const PAD_COLORS = ["#ff5a52", "#ffa63d", "#7ee84a", "#3dc7ff", "#e04ff0", "#3d6bff"];
  const STRIP_COLORS = ["#ff4fd8", "#3ddc84", "#4d8bff", "#ff5a52"]; // the channel buttons, strips 1-4
  const SEND_EVERY_MS = 100; // fader drag throttle
  const KEY_STEP = 2 / 127; // one arrow press, in fader units
  const KEY_PAGE = 0.1;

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

  const SVG_NS = "http://www.w3.org/2000/svg";

  /** A small inline icon: a 24x24 stroke drawing from path data (no external requests). */
  function icon(paths, cls) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    if (cls) svg.setAttribute("class", cls);
    for (const d of paths) {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      svg.append(p);
    }
    return svg;
  }

  const ICON_HEADPHONES = ["M4 14v-2a8 8 0 0 1 16 0v2", "M4 14h2.5a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z", "M20 14h-2.5a1 1 0 0 0-1 1v4a1 1 0 0 0 1 1H19a1 1 0 0 0 1-1z"];
  const ICON_SPEAKER_OFF = ["M11 5 6 9H3v6h3l5 4z", "M16 9l6 6", "M22 9l-6 6"];

  const clamp01 = (x) => Math.max(0, Math.min(1, x));
  const pct = (x) => `${Math.round(x * 100)}%`;

  /** Flash a control as changed; the colour says who changed it (shared keyframes with the feed). */
  function flash(node, origin) {
    if (!node) return;
    node.classList.remove("flash");
    node.dataset.origin = origin;
    void node.offsetWidth; // restart if already flashing
    node.classList.add("flash");
    const done = () => node.classList.remove("flash");
    node.addEventListener("animationend", done, { once: true });
    setTimeout(done, 1800);
  }

  function hzText(hz) {
    if (hz === null || hz === undefined) return null;
    const n = Number(hz);
    return `${n % 1 ? n.toFixed(1) : n} Hz`;
  }

  class VirtualDesk {
    constructor({ send } = {}) {
      this.send = typeof send === "function" ? send : null;
      this.mode = "mirror";
      this.channels = [];
      this.byFader = new Map(); // fader number -> channel view
      this.faders = []; // 1-based: { ch, root, chbtn, mute, fader, track, cap, num, level, shown, dragging, q, sent }
      this.selected = 1; // the strip whose processing the touchscreen shows (the channel button picks it)
      this.drag = null;
      this.lastSend = 0;
      this._noteTimer = null;
      this._build();
    }

    // --- DOM --------------------------------------------------------------

    _build() {
      // Touchscreen (bezel + glass + UI): the mixer page, meters left, the selected channel's processing right.
      this.screenUi = el("div", { class: "scr-ui", role: "group", "aria-label": "Touchscreen: channel meters and processing" });
      this.screenMode = el("span", { class: "scr-mode" });
      const screen = el(
        "div",
        { class: "scr" },
        el("div", { class: "scr-glass" }, el("div", { class: "scr-bar" }, el("span", { text: "MIXER" }), this.screenMode), this.screenUi)
      );

      // SMART pads: display only, 3 rows x 2 columns with the bank buttons under them.
      const padGrid = el(
        "div",
        { class: "pad-grid" },
        ...Array.from({ length: PADS }, (_, i) =>
          el("div", { class: "pad", title: `SMART pad ${i + 1} · display only`, "data-pad": String(i + 1) }, el("span", { class: "pad-n", text: String(i + 1) }))
        )
      );
      for (let i = 0; i < PADS; i++) padGrid.children[i].style.setProperty("--pc", PAD_COLORS[i % PAD_COLORS.length]);
      const padNav = el(
        "div",
        { class: "pad-nav", "aria-hidden": "true" },
        el("span", { class: "pad-bank", title: "Previous pad bank · display only", text: "‹" }),
        el("span", { class: "pad-bank", title: "Next pad bank · display only", text: "›" })
      );
      const pads = el("div", { class: "pads", "aria-label": "SMART pads (display only)" }, padGrid, padNav);

      // Encoder and headphone knobs: display only.
      const enc = el("div", { class: "enc", title: "Encoder · display only", "aria-label": "Rotary encoder (display only)" }, el("i", { "aria-hidden": "true" }));
      const hp = el(
        "div",
        { class: "hp" },
        ...[1, 2].map((n) => el("div", { class: `hp-knob hp-${n}`, title: `Headphones ${n} · display only`, "aria-label": `Headphone level ${n} (display only)` }, el("i", { "aria-hidden": "true" }))),
        el("div", { class: "hp-legend", "aria-hidden": "true" }, el("span", { text: "1" }), icon(ICON_HEADPHONES), el("span", { text: "2" }))
      );

      // The fader bank: 4 outlined strips, each a channel button over a fader over LISTEN + MUTE.
      const bank = el("div", { class: "bank" });
      for (let n = 1; n <= FADERS; n++) {
        const chbtn = el("button", { class: "chbtn", type: "button", "data-fader": String(n), "aria-pressed": "false", title: `Channel ${n}: show on the touchscreen` });
        chbtn.style.setProperty("--cc", STRIP_COLORS[n - 1]);
        const listen = el("div", { class: "listen", title: "Listen · display only", "aria-label": `Listen, fader ${n} (display only)` }, icon(ICON_HEADPHONES));
        const mute = el("button", { class: "mute", type: "button", "data-fader": String(n), "aria-pressed": "false" }, icon(ICON_SPEAKER_OFF));
        const track = el("div", { class: "track", "aria-hidden": "true" });
        const cap = el("div", {
          class: "cap",
          role: "slider",
          "data-fader": String(n),
          "aria-orientation": "vertical",
          "aria-valuemin": "0",
          "aria-valuemax": "100",
          "aria-valuenow": "0",
        });
        const fader = el("div", { class: "fader", "data-fader": String(n) }, el("div", { class: "ticks ticks-l", "aria-hidden": "true" }), track, el("div", { class: "ticks ticks-r", "aria-hidden": "true" }), cap);
        const num = el("span", { class: "fnum", text: String(n) });
        const root = el("div", { class: "fstrip", "data-fader": String(n) }, chbtn, fader, el("div", { class: "fbtns" }, listen, mute), num);
        bank.append(root);
        this.faders[n] = { ch: null, root, chbtn, mute, fader, track, cap, num, level: null, shown: 0, dragging: false, q: { timer: null, pending: null }, sent: null };

        fader.addEventListener("pointerdown", (e) => this._onPointerDown(e, n));
        fader.addEventListener("pointermove", (e) => this._onPointerMove(e));
        fader.addEventListener("pointerup", (e) => this._onPointerUp(e));
        fader.addEventListener("pointercancel", (e) => this._onPointerUp(e));
        fader.addEventListener("lostpointercapture", (e) => this._onPointerUp(e));
        cap.addEventListener("keydown", (e) => this._onKey(e, n));
        cap.addEventListener("keyup", () => this._onKeyUp(n));
        mute.addEventListener("click", () => this._pressMute(n));
        chbtn.addEventListener("click", () => this._select(n));
      }

      // The name plate (plain text, under the encoder where the wordmark sits; not RØDE's artwork).
      const plate = el("div", { class: "plate" }, el("b", { text: "RØDECaster Duo" }), el("span", { text: "unofficial · virtual" }));

      this.top = el("div", { class: "desk-top" }, screen, hp, enc, plate, bank, pads);
      this.front = el("div", { class: "desk-front", "aria-hidden": "true" });
      this.body = el("div", { class: "desk-body" }, this.top, this.front);
      this.stage = el("div", { class: "desk-stage" }, this.body);
      this.note = el("p", { class: "desk-note", role: "status", hidden: true });
      this.hint = el("p", { class: "desk-hint" });

      // Phones: the touchscreen again, large enough to read and tap.
      this.zoomUi = el("div", { class: "scr-ui", role: "group", "aria-label": "Touchscreen (enlarged)" });
      this.zoom = el("section", { class: "scr-zoom", "aria-label": "Touchscreen, enlarged" }, el("h3", { text: "Touchscreen" }), this.zoomUi);

      this.root = el("div", { class: "desk", "data-mode": this.mode }, this.stage, this.note, this.hint, this.zoom);

      // Touchscreen taps (both copies) by delegation: a processor chip, or a meter column to select its channel.
      this.root.addEventListener("click", (e) => {
        const blk = e.target.closest(".blk");
        if (blk) {
          if (!blk.disabled) this._tapProcessing(blk.dataset.ch, blk.dataset.proc);
          return;
        }
        const vm = e.target.closest(".vm");
        if (vm && !vm.disabled) this._select(Number(vm.dataset.fader));
      });

      // Scale to the column and give the stage the projected height.
      this._ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => this._fit()) : null;
      if (this._ro) this._ro.observe(this.stage);
      else window.addEventListener("resize", () => this._fit());

      this._renderScreen();
      this.setMode(this.mode);
    }

    /**
     * Fit the fixed-size drawing to the stage width; un-tilt a little on phones.
     * Perspective makes the near edge wider than the far one, so the scale is
     * checked against the projected width, not the design width.
     */
    _fit() {
      const w = this.stage.clientWidth;
      if (!w) return;
      const tilt = w < 520 ? DESIGN.tiltNarrow : DESIGN.tilt;
      this.body.style.setProperty("--tilt", `${tilt}deg`);
      let s = Math.min(1.35, w / DESIGN.w);
      const projected = () => Math.max(this.body.getBoundingClientRect().width, this.front.getBoundingClientRect().width);
      for (let i = 0; i < 3; i++) {
        this.body.style.setProperty("--s", String(s));
        const pw = projected();
        if (pw <= w + 0.5) break;
        s *= w / pw;
      }
      // The projected height of the tilted top plus the front face's lip.
      const top = this.stage.getBoundingClientRect().top;
      const bottom = Math.max(this.body.getBoundingClientRect().bottom, this.front.getBoundingClientRect().bottom);
      const h = Math.ceil(bottom - top + 8);
      if (Math.abs(h - this.stage.clientHeight) > 1) {
        // Written on the next frame so the observer never sees its own change.
        cancelAnimationFrame(this._fitRaf);
        this._fitRaf = requestAnimationFrame(() => {
          this.stage.style.height = `${h}px`;
        });
      }
    }

    // --- public API (panel.js) -------------------------------------------------

    /** "interactive" | "mirror" | "replay". */
    setMode(mode) {
      this.mode = mode === "interactive" || mode === "replay" ? mode : "mirror";
      this.root.dataset.mode = this.mode;
      const live = this.mode === "interactive";
      for (let n = 1; n <= FADERS; n++) {
        const f = this.faders[n];
        this._setControlEnabled(f, live && !!f.ch);
      }
      for (const blk of this.root.querySelectorAll(".blk")) blk.disabled = !live;
      this.screenMode.textContent = live ? "SIMULATED" : this.mode === "replay" ? "REPLAY" : "MIRROR";
      this.hint.textContent = live
        ? "Drag the faders, press the mute buttons and tap the screen: each acts as a hand on the simulated console, so it shows up as “at the console”."
        : this.mode === "replay"
          ? "A recording: the controls move as they did, and can’t be touched."
          : "A mirror of the real console: the controls move with the hardware and can’t be touched from here.";
      if (this.drag) this._endDrag(false);
    }

    /** Full state: the channel views (every strip; the desk picks the four with a fader). */
    setState(channels) {
      this.channels = Array.isArray(channels) ? channels : [];
      this.byFader = new Map();
      for (const ch of this.channels) {
        if (typeof ch.fader === "number" && ch.fader >= 1 && ch.fader <= FADERS) this.byFader.set(ch.fader, ch);
      }
      this.root.classList.toggle("is-offline", this.channels.length === 0);
      for (let n = 1; n <= FADERS; n++) {
        const f = this.faders[n];
        f.ch = this.byFader.get(n) || null;
        const label = f.ch ? f.ch.label || f.ch.source_hint || f.ch.name : "—";
        f.mute.setAttribute("aria-label", f.ch ? `Mute ${label} (fader ${n})` : `Mute, fader ${n} (unassigned)`);
        f.cap.setAttribute("aria-label", f.ch ? `Fader ${n}, ${label}` : `Fader ${n} (unassigned)`);
        this._setMute(n, f.ch ? f.ch.muted : null);
        this._setLevel(n, f.ch ? f.ch.level : null);
        this._setControlEnabled(f, this.mode === "interactive" && !!f.ch);
      }
      this._renderScreen();
    }

    /** One `change` event, after panel.js has applied it to `ch`. */
    applyChange(ev, ch, quiet) {
      if (!ch) return;
      const origin = ev.cause ? "claude" : "human";
      const n = typeof ch.fader === "number" ? ch.fader : null;
      const f = n ? this.faders[n] : null;
      if (ev.field === "muted") {
        if (f) {
          this._setMute(n, ch.muted);
          if (!quiet) flash(f.mute, origin);
        }
      } else if (ev.field === "level") {
        if (f) {
          this._setLevel(n, ch.level);
          if (!quiet && !f.dragging) flash(f.cap, origin);
        }
      } else if (typeof ev.field === "string" && ev.field.startsWith("processing.")) {
        this._updateProc(ch);
        if (!quiet) this._flashProc(ch, ev.field.slice(11), origin);
      } else if (ev.field === "hpf_hz") {
        this._updateProc(ch);
        if (!quiet) this._flashProc(ch, "hpf", origin);
      }
    }

    /** Flash a processor chip; when its channel isn't the one on screen, flash that channel's meter instead. */
    _flashProc(ch, key, origin) {
      const blocks = this._blocks(ch.name, key);
      if (blocks.length) for (const blk of blocks) flash(blk, origin);
      else for (const vm of this._meters(ch.name)) flash(vm, origin);
    }

    /** Forget the console (replay scrub, disconnect). */
    clear() {
      if (this.drag) this._endDrag(false);
      this.setState([]);
      this._hideNote();
    }

    // --- faders and mutes ---------------------------------------------------------

    _setControlEnabled(f, on) {
      f.mute.disabled = !on;
      f.root.classList.toggle("is-live", on);
      if (on) {
        f.cap.setAttribute("tabindex", "0");
        f.cap.removeAttribute("aria-disabled");
      } else {
        f.cap.removeAttribute("tabindex");
        f.cap.setAttribute("aria-disabled", "true");
      }
    }

    _setMute(n, muted) {
      const f = this.faders[n];
      f.mute.setAttribute("aria-pressed", muted === true ? "true" : "false");
      f.mute.classList.toggle("is-unknown", muted !== true && muted !== false);
      f.root.classList.toggle("is-muted", muted === true);
      for (const vm of this.root.querySelectorAll(`.vm[data-fader="${n}"]`)) vm.classList.toggle("is-muted", muted === true);
    }

    /** A level from the stream. Never moves a cap someone is holding. */
    _setLevel(n, level) {
      const f = this.faders[n];
      f.level = typeof level === "number" ? clamp01(level) : null;
      f.root.classList.toggle("is-nolevel", f.level === null);
      if (f.dragging || f.q.pending !== null) return;
      this._show(n, f.level === null ? 0 : f.level);
    }

    /** Draw fader n at `level` (0-1) and mirror it on the touchscreen meter. */
    _show(n, level) {
      const f = this.faders[n];
      f.shown = level;
      f.cap.style.transform = `translateY(${((1 - level) * DESIGN.travel).toFixed(2)}px)`;
      f.cap.setAttribute("aria-valuenow", String(Math.round(level * 100)));
      f.cap.setAttribute("aria-valuetext", pct(level));
      for (const vm of this.root.querySelectorAll(`.vm[data-fader="${n}"]`)) {
        vm.querySelector(".vm-bar i").style.height = pct(level);
        vm.querySelector(".vm-bar").setAttribute("aria-label", `Fader level ${pct(level)}`);
      }
    }

    _onPointerDown(e, n) {
      if (this.mode !== "interactive" || this.drag) return;
      const f = this.faders[n];
      if (!f.ch) return;
      if (typeof e.button === "number" && e.button !== 0) return;
      e.preventDefault();
      const rect = f.track.getBoundingClientRect();
      const travelFrac = DESIGN.travel / DESIGN.trackH;
      const travelPx = Math.max(1, rect.height * travelFrac);
      let level = f.shown;
      if (!e.target.closest(".cap")) {
        // Click on the slot: the cap jumps so its centre is under the pointer.
        const half = DESIGN.capH / 2 / DESIGN.trackH;
        level = clamp01(1 - ((e.clientY - rect.top) / rect.height - half) / travelFrac);
      }
      this.drag = { n, id: e.pointerId, y0: e.clientY, l0: level, travelPx, level };
      try {
        f.fader.setPointerCapture(e.pointerId);
      } catch (err) {
        /* no capture: moves still arrive while the pointer is over the fader */
      }
      f.dragging = true;
      f.cap.classList.add("is-dragging");
      this._show(n, level);
      this._queueSend(n, level, false);
      if (typeof f.cap.focus === "function") f.cap.focus({ preventScroll: true });
    }

    _onPointerMove(e) {
      const d = this.drag;
      if (!d || e.pointerId !== d.id) return;
      e.preventDefault();
      d.level = clamp01(d.l0 + (d.y0 - e.clientY) / d.travelPx);
      this._show(d.n, d.level);
      this._queueSend(d.n, d.level, false);
    }

    _onPointerUp(e) {
      const d = this.drag;
      if (!d || e.pointerId !== d.id) return;
      this._endDrag(true);
    }

    /** Let go: send the final position (or just drop it), then follow the stream again. */
    _endDrag(send) {
      const d = this.drag;
      this.drag = null;
      if (!d) return;
      const f = this.faders[d.n];
      f.dragging = false;
      f.cap.classList.remove("is-dragging");
      if (send && this.mode === "interactive") this._queueSend(d.n, d.level, true);
      else {
        clearTimeout(f.q.timer);
        f.q.timer = null;
        f.q.pending = null;
        this._show(d.n, f.level === null ? 0 : f.level);
      }
    }

    _onKey(e, n) {
      if (this.mode !== "interactive") return;
      const f = this.faders[n];
      if (!f.ch) return;
      let next = null;
      switch (e.key) {
        case "ArrowUp":
        case "ArrowRight":
          next = f.shown + KEY_STEP;
          break;
        case "ArrowDown":
        case "ArrowLeft":
          next = f.shown - KEY_STEP;
          break;
        case "PageUp":
          next = f.shown + KEY_PAGE;
          break;
        case "PageDown":
          next = f.shown - KEY_PAGE;
          break;
        case "Home":
          next = 0;
          break;
        case "End":
          next = 1;
          break;
        default:
          return;
      }
      e.preventDefault();
      next = clamp01(next);
      this._show(n, next);
      this._queueSend(n, next, false);
    }

    _onKeyUp(n) {
      const f = this.faders[n];
      if (this.mode !== "interactive" || !f.ch) return;
      if (f.q.pending !== null || (f.sent !== null && f.sent !== f.shown)) this._queueSend(n, f.shown, true);
    }

    /** Throttle fader posts to one per SEND_EVERY_MS; `final` sends at once. */
    _queueSend(n, level, final) {
      const f = this.faders[n];
      f.q.pending = level;
      const due = this.lastSend + SEND_EVERY_MS - performance.now();
      if (final || due <= 0) {
        clearTimeout(f.q.timer);
        f.q.timer = null;
        this._flush(n, final);
        return;
      }
      if (!f.q.timer) {
        f.q.timer = setTimeout(() => {
          f.q.timer = null;
          this._flush(n, false);
        }, due);
      }
    }

    _flush(n, final) {
      const f = this.faders[n];
      if (f.q.pending === null) return;
      const level = f.q.pending;
      f.q.pending = null;
      this.lastSend = performance.now();
      this._sendFader(n, level, final);
    }

    _sendFader(n, level, final) {
      const f = this.faders[n];
      f.sent = level;
      const body = { action: "fader", fader: n, level: Math.round(level * 1000) / 1000 };
      this._post(body).then((res) => {
        if (!res) return;
        if (res.ok && res.data && typeof res.data.position === "number") {
          // The console's 7-bit position is the truth; the stream will say the same.
          f.level = clamp01(res.data.position / 127);
        }
        // Reconcile once the hand is off the cap and nothing more is queued.
        if ((final || !res.ok) && !f.dragging && f.q.pending === null) this._show(n, f.level === null ? 0 : f.level);
      });
    }

    _pressMute(n) {
      if (this.mode !== "interactive") return;
      const f = this.faders[n];
      if (!f.ch) return;
      f.mute.classList.add("is-pressed");
      setTimeout(() => f.mute.classList.remove("is-pressed"), 160);
      this._post({ action: "mute", fader: n });
    }

    // --- touchscreen ----------------------------------------------------------

    /**
     * The mixer page, drawn twice (on the desk and in the phone zoom): one
     * vertical meter per strip on the left, the selected strip's processing on
     * the right. Selection is local to the page (nothing is posted), so it works
     * in every mode.
     */
    _renderScreen() {
      for (const ui of [this.screenUi, this.zoomUi]) {
        const meters = el("div", { class: "vms", role: "group", "aria-label": "Channel meters: tap one to show its processing" });
        for (let n = 1; n <= FADERS; n++) meters.append(this._renderMeter(this.byFader.get(n) || null, n));
        ui.replaceChildren(meters, this._renderProc(this.byFader.get(this.selected) || null, this.selected));
      }
      this._syncSelection();
    }

    _renderMeter(ch, n) {
      const f = this.faders[n];
      const label = ch ? ch.label || ch.source_hint || ch.name : "—";
      const bar = el("span", { class: "vm-bar", role: "img", "aria-label": ch ? `Fader level ${pct(f.shown)}` : "No channel" }, el("i"), el("b", { class: "vm-m", text: "M", "aria-hidden": "true" }));
      bar.firstChild.style.height = pct(ch ? f.shown : 0);
      const vm = el(
        "button",
        {
          class: `vm${ch ? "" : " is-empty"}${ch && ch.muted === true ? " is-muted" : ""}`,
          type: "button",
          "data-fader": String(n),
          "data-col": ch ? ch.name : null,
          "aria-pressed": "false",
          "aria-label": ch ? `${label} (${ch.name}, fader ${n})${ch.muted === true ? ", muted" : ""}: show processing` : `Fader ${n}: no channel`,
        },
        bar,
        el("span", { class: "vm-name", title: ch ? ch.name : null, text: label })
      );
      vm.disabled = !ch;
      return vm;
    }

    _renderProc(ch, n) {
      if (!ch) {
        return el("div", { class: "scr-proc is-empty", "data-fader": String(n) }, el("div", { class: "scr-proc-head" }, el("b", { text: "—" }), el("small", { text: `fader ${n}: no channel` })));
      }
      const live = this.mode === "interactive";
      const label = ch.label || ch.source_hint || ch.name;
      const procs = ch.processing && typeof ch.processing === "object" ? ch.processing : {};
      return el(
        "div",
        { class: "scr-proc", "data-col": ch.name, "data-fader": String(n) },
        el("div", { class: "scr-proc-head" }, el("b", { title: ch.name, text: label }), el("small", { text: `${ch.name} · fader ${n}` })),
        el(
          "div",
          { class: "scr-proc-grid", role: "group", "aria-label": `${label} processing` },
          ...PROCESSORS.map(([key, name]) => {
            const on = procs[key];
            const hz = key === "hpf" ? hzText(ch.hpf_hz) : null;
            const blk = el(
              "button",
              {
                class: "blk",
                type: "button",
                "data-ch": ch.name,
                "data-proc": key,
                "data-field": `processing.${key}`,
                "aria-pressed": on === true ? "true" : "false",
                "data-state": on === true ? "on" : on === false ? "off" : "unknown",
                "aria-label": `${name} ${on === true ? "on" : on === false ? "off" : "unknown"}, ${label}${hz ? `, ${hz}` : ""}`,
              },
              el("span", { text: name }),
              hz ? el("small", { text: hz }) : null
            );
            blk.disabled = !live;
            return blk;
          })
        )
      );
    }

    /** Show strip n's channel on the screen (the channel button, or a tap on its meter). */
    _select(n) {
      if (!(n >= 1 && n <= FADERS)) return;
      this.selected = n;
      const ch = this.byFader.get(n) || null;
      for (const ui of [this.screenUi, this.zoomUi]) {
        const old = ui.querySelector(".scr-proc");
        const fresh = this._renderProc(ch, n);
        if (old) old.replaceWith(fresh);
        else ui.append(fresh);
      }
      this._syncSelection();
    }

    _syncSelection() {
      for (let n = 1; n <= FADERS; n++) {
        const on = n === this.selected;
        this.faders[n].chbtn.setAttribute("aria-pressed", on ? "true" : "false");
        this.faders[n].root.classList.toggle("is-selected", on);
      }
      for (const vm of this.root.querySelectorAll(".vm")) vm.setAttribute("aria-pressed", Number(vm.dataset.fader) === this.selected ? "true" : "false");
    }

    /** Patch the on-screen processing chips in place when they show this channel (keeps the meter's glide). */
    _updateProc(ch) {
      const panels = this.root.querySelectorAll(`.scr-proc[data-col="${CSS.escape(ch.name)}"]`);
      if (!panels.length) return; // not the selected channel: its chips are drawn from `channels` when selected
      const procs = ch.processing && typeof ch.processing === "object" ? ch.processing : {};
      for (const panel of panels) {
        for (const blk of panel.querySelectorAll(".blk")) {
          const key = blk.dataset.proc;
          const on = procs[key];
          blk.setAttribute("aria-pressed", on === true ? "true" : "false");
          blk.dataset.state = on === true ? "on" : on === false ? "off" : "unknown";
          if (key === "hpf") {
            const hz = hzText(ch.hpf_hz);
            let small = blk.querySelector("small");
            if (hz && !small) blk.append((small = el("small")));
            if (small) {
              if (hz) small.textContent = hz;
              else small.remove();
            }
          }
        }
      }
    }

    _blocks(name, key) {
      return this.root.querySelectorAll(`.blk[data-ch="${CSS.escape(name)}"][data-proc="${CSS.escape(key)}"]`);
    }

    _meters(name) {
      return this.root.querySelectorAll(`.vm[data-col="${CSS.escape(name)}"]`);
    }

    _tapProcessing(name, key) {
      if (this.mode !== "interactive") return;
      const ch = this.channels.find((c) => c.name === name);
      if (!ch || !key) return;
      const cur = ch.processing && typeof ch.processing === "object" ? ch.processing[key] : null;
      for (const blk of this._blocks(name, key)) {
        blk.classList.add("is-pressed");
        setTimeout(() => blk.classList.remove("is-pressed"), 160);
      }
      this._post({ action: "processing", channel: name, processor: key, enabled: cur !== true });
    }

    // --- network (through panel.js) ----------------------------------------------

    /** Resolves to { ok, status, data } or null when nothing was sent. Never throws. */
    _post(body) {
      if (this.mode !== "interactive" || !this.send) return Promise.resolve(null);
      return Promise.resolve()
        .then(() => this.send(body))
        .then(
          (res) => {
            const r = res && typeof res === "object" ? res : { ok: false, status: 0, data: null };
            if (!r.ok) this._notice(this._explain(r));
            else this._hideNote();
            return r;
          },
          () => {
            this._notice("Could not reach the panel server. Is the rodecaster-mcp server still running?");
            return { ok: false, status: 0, data: null };
          }
        );
    }

    _explain(r) {
      const why = r.data && typeof r.data === "object" && typeof r.data.error === "string" ? r.data.error : "";
      if (r.status === 400) return `The console refused that: ${why || "bad request"}.`;
      if (r.status === 403) return "The panel server refused the request (403): the page token or origin was not accepted. Reload the panel from a fresh open_panel link.";
      if (r.status === 404) return "This console has no virtual desk to drive (404): the desk is a mirror.";
      if (r.status === 0) return "Could not reach the panel server.";
      return `The panel server answered ${r.status}${why ? `: ${why}` : ""}.`;
    }

    _notice(text) {
      clearTimeout(this._noteTimer);
      this.note.textContent = text;
      this.note.hidden = false;
      this._noteTimer = setTimeout(() => this._hideNote(), 7000);
    }

    _hideNote() {
      clearTimeout(this._noteTimer);
      this._noteTimer = null;
      this.note.hidden = true;
    }
  }

  window.VirtualDesk = VirtualDesk;
})();
