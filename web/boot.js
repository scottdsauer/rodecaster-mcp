/* Wires the chat, the scripted assistant and the panel together. */
(function () {
  "use strict";
  const demo = window.RodecasterDemo;
  const engine = window.rodecasterDemo;
  const chat = document.querySelector("rodecaster-chat");
  const panel = document.querySelector("rodecaster-panel");
  const missing = [
    [demo && demo.createAssistant, "window.RodecasterDemo"],
    [engine, "window.rodecasterDemo (engine)"],
    [chat && typeof chat.attach === "function", "<rodecaster-chat> element"],
    [panel && typeof panel.clearFeed === "function", "<rodecaster-panel> element"],
  ].filter(([ok]) => !ok).map(([, name]) => name);
  if (missing.length) {
    console.error("rodecaster preview: missing " + missing.join(", ") + "; not starting.");
    return;
  }
  const assistant = demo.createAssistant(engine, window.RODECASTER_DEMO_DATA);
  chat.attach(assistant);
  chat.addEventListener("reset", () => {
    panel.clearFeed();
    assistant.reset();
    engine.reset();
  });
})();
