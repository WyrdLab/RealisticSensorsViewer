// The guard that makes rebindable keys worth doing: the table and the dispatch must
// name the SAME set of actions. keymap.js cannot be imported here — it pulls
// ui/grid.js, which touches `document` at module scope — so this reads the
// source. Text-level, but it fails on exactly the drift the refactor exists to
// end: a binding with no action (a dead key) or an action with no binding (an
// unreachable feature).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { DEFAULT_BINDINGS }
  from "../../src/rsviewer/frontend/js/bindings.js";

const src = readFileSync(
  new URL("../../src/rsviewer/frontend/js/keymap.js", import.meta.url), "utf8");

function actionIds() {
  const start = src.indexOf("const ACTIONS = {");
  assert.notEqual(start, -1, "ACTIONS block not found in keymap.js");
  // brace-match to the end of the object literal, so a nested arrow body
  // cannot truncate the scan
  let depth = 0, i = src.indexOf("{", start);
  const from = i;
  for (; i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}" && --depth === 0) break;
  }
  const body = src.slice(from + 1, i);
  // top-level keys only: `  name:` at exactly two spaces of indent
  return new Set([...body.matchAll(/^ {2}([A-Za-z][A-Za-z0-9]*):/gm)]
    .map((m) => m[1]));
}

test("every binding has an action and every action has a binding", () => {
  const ids = actionIds();
  const bound = new Set(DEFAULT_BINDINGS.map((b) => b.id));
  const dead = [...bound].filter((x) => !ids.has(x));
  const unreachable = [...ids].filter((x) => !bound.has(x));
  assert.deepEqual(dead, [], `bindings with no action: ${dead}`);
  assert.deepEqual(unreachable, [],
                   `actions with no binding: ${unreachable}`);
});

test("the dispatch goes through the table, not a key chain", () => {
  // A regression here means someone re-added `if (k === "x")` beside the
  // table, which is how the two spellings came back last time.
  assert.match(src, /matchBinding\(bindings\(\), ev\)/);
  const chainy = [...src.matchAll(/ev\.key === "(\w[\w ]*)"/g)].map((m) => m[1]);
  // Escape is the ONE documented exception (layered dismissal, FIXED_KEYS).
  assert.deepEqual([...new Set(chainy)], ["Escape"], chainy.join(", "));
});
