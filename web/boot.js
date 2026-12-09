/* Wires the chat, the scripted assistant and the panel together. */
(function () {
  "use strict";
  const chat = document.querySelector("rodecaster-chat");
  const panel = document.querySelector("rodecaster-panel");
  const assistant = window.RodecasterDemo.createAssistant(window.rodecasterDemo, window.RODECASTER_DEMO_DATA);
  chat.attach(assistant);
  chat.addEventListener("reset", () => {
    panel.clearFeed();
    assistant.reset();
    window.rodecasterDemo.reset();
  });
})();
