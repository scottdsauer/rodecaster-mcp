/* <rodecaster-chat>: the scripted preview chat. Visitor text is only ever set
 * with textContent. No network, no HTML string parsing. */
(function (root, factory) {
  const api = factory(root);
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis, function (root) {
  "use strict";

  const LABEL = "Preview assistant (scripted)";
  const BROKEN = "Something broke in the preview. Press Reset.";
  const NO_DOM = typeof root.HTMLElement === "undefined" || !root.customElements;

  function el(tag, props, text) {
    const node = document.createElement(tag);
    if (props) for (const [k, v] of Object.entries(props)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  if (NO_DOM) return {};

  class RodecasterChat extends root.HTMLElement {
    constructor() {
      super();
      this._assistant = null;
      this._busy = false;
      this._gen = 0;
    }

    connectedCallback() {
      if (this._built) return;
      this._built = true;
      this._log = el("div", { class: "chat-log", role: "log", "aria-live": "polite" });
      this._chips = el("div", { class: "chips" });
      this._form = el("form", { class: "chat-form" });
      this._input = el("input", { type: "text", maxlength: "200", "aria-label": "Message", placeholder: "Ask about the console", autocomplete: "off" });
      this._send = el("button", { type: "submit", class: "chat-send" }, "Send");
      this._reset = el("button", { type: "button", class: "chat-reset" }, "Reset");
      this._form.append(this._input, this._send);
      this.append(this._log, this._chips, this._form, this._reset);
      this._form.addEventListener("submit", (e) => {
        e.preventDefault();
        const text = this._input.value.trim();
        if (text) this._submit(text);
      });
      this._reset.addEventListener("click", () => this._doReset());
      this._renderChips(this._defaultChips());
    }

    attach(assistant) {
      this._assistant = assistant;
      this._renderChips(this._defaultChips());
    }

    _defaultChips() {
      const api = root.RodecasterDemo;
      return (api && api.DEFAULT_CHIPS) || [];
    }

    _setBusy(busy) {
      this._busy = busy;
      this._input.disabled = busy;
      this._send.disabled = busy;
      if (this._reset) this._reset.disabled = busy;
      for (const b of this._chips.querySelectorAll("button")) b.disabled = busy;
    }

    _renderChips(labels) {
      this._chips.replaceChildren();
      for (const label of labels) {
        const b = el("button", { type: "button", class: "chip" }, label);
        b.disabled = this._busy;
        b.addEventListener("click", () => this._submit(label));
        this._chips.append(b);
      }
    }

    _addMessage(role, text) {
      const m = el("div", { class: `msg msg-${role}` });
      if (role === "assistant") m.append(el("div", { class: "msg-label" }, LABEL));
      m.append(el("div", { class: "msg-text" }, text));
      this._log.append(m);
      this._scroll();
      return m;
    }

    _addCard(card) {
      const d = el("details", { class: "tool-card", "data-outcome": String(card.outcome) });
      const s = el("summary");
      s.append(
        el("span", { class: "tool-name" }, String(card.tool)),
        el("span", { class: "pill", "data-outcome": String(card.outcome) }, String(card.outcome)),
        el("span", { class: "sim-tag" }, "simulated"),
      );
      const body = el("div", { class: "tool-body" });
      body.append(el("pre", { class: "tool-args" }, JSON.stringify(card.args ?? {})));
      if (card.detail) body.append(el("div", { class: "tool-detail" }, String(card.detail)));
      d.append(s, body);
      return d;
    }

    _scroll() {
      this._log.scrollTop = this._log.scrollHeight;
    }

    async _submit(text) {
      if (this._busy || !this._assistant) return;
      this._addMessage("user", text);
      this._input.value = "";
      this._setBusy(true);
      const gen = this._gen;
      try {
        const out = await this._assistant.reply(text);
        if (gen !== this._gen) return;
        const m = this._addMessage("assistant", out.text);
        for (const card of out.cards || []) m.append(this._addCard(card));
        this._renderChips(out.chips && out.chips.length ? out.chips : this._defaultChips());
        this._scroll();
      } catch (err) {
        if (gen !== this._gen) return;
        console.error(err);
        this._addMessage("assistant", BROKEN);
      } finally {
        if (gen === this._gen) {
          this._setBusy(false);
          this._input.focus();
        }
      }
    }

    _doReset() {
      if (this._busy) return;
      this._gen += 1;
      this._log.replaceChildren();
      this._input.value = "";
      this._renderChips(this._defaultChips());
      this._setBusy(false);
      this.dispatchEvent(new CustomEvent("reset"));
    }
  }

  if (!root.customElements.get("rodecaster-chat")) root.customElements.define("rodecaster-chat", RodecasterChat);
  return { RodecasterChat };
});
