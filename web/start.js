/* Runs before the deferred scripts: creates the demo engine the panel reads. */
(function () {
  "use strict";
  window.rodecasterDemo = window.RodecasterDemo.createEngine(window.RODECASTER_DEMO_DATA, { delayMs: 400 });
  if (!new URLSearchParams(location.search).has("demo")) history.replaceState(null, "", "?demo" + location.hash);
})();
