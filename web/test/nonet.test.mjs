import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const BANNED = /\b(fetch|XMLHttpRequest|EventSource|WebSocket|sendBeacon)\b/;
const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), "utf8");

// A missing file throws in read(), so it fails the test.
for (const f of ["engine.js", "intents.js", "chat.js", "start.js", "boot.js"]) {
  test(`${f} makes no network calls`, () => {
    assert.ok(!BANNED.test(read(f)), `${f} mentions a network API`);
  });
}

test("chat.js never uses innerHTML", () => {
  assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML/.test(read("chat.js")));
});

test("index.html has no inline scripts", () => {
  const tags = read("index.html").match(/<script\b[^>]*>/gi) || [];
  assert.ok(tags.length > 0);
  for (const t of tags) assert.match(t, /\bsrc\s*=/, `inline script: ${t}`);
});
