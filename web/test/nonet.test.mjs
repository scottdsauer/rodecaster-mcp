import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";

const BANNED = /\b(fetch|XMLHttpRequest|EventSource|WebSocket|sendBeacon)\b/;
const exists = (f) => existsSync(new URL(`../${f}`, import.meta.url));
const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), "utf8");

// Task 7 extends this list when it creates chat.js, start.js and boot.js.
for (const f of ["engine.js", "intents.js", "chat.js", "start.js", "boot.js"]) {
  if (!exists(f)) continue;
  test(`${f} makes no network calls`, () => {
    assert.ok(!BANNED.test(read(f)), `${f} mentions a network API`);
  });
}

if (exists("chat.js")) {
  test("chat.js never uses innerHTML", () => {
    assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML/.test(read("chat.js")));
  });
}
