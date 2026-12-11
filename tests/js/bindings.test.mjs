// Node unit tests for the DOM-free frontend logic (rebindable keys onward).
// Run by `node --test tests/js`, wrapped for pytest in tests/test_frontend_js.py.
// NOTE: nothing here may import a module that touches `document` at import
// time — that is the constraint that keeps the pure logic pure.
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_BINDINGS, findConflicts, formatBinding, matchBinding, normKey,
  resolveBindings,
} from "../../src/rsviewer/frontend/js/bindings.js";

const ev = (key, { shift = false, alt = false } = {}) =>
  ({ key, shiftKey: shift, altKey: alt });

test("the shipped table has no colliding chords", () => {
  assert.deepEqual(findConflicts(DEFAULT_BINDINGS), []);
});

test("every binding has a unique id and a label", () => {
  const ids = DEFAULT_BINDINGS.map((b) => b.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const b of DEFAULT_BINDINGS) {
    assert.ok(b.label, `${b.id} has no label`);
    assert.ok(b.keys.length, `${b.id} has no keys`);
  }
});

test("normKey lower-cases single characters and leaves named keys alone", () => {
  assert.equal(normKey("I"), "i");
  assert.equal(normKey("ArrowRight"), "ArrowRight");
  assert.equal(normKey(" "), " ");
});

test("arrows dispatch by modifier", () => {
  const b = DEFAULT_BINDINGS;
  assert.equal(matchBinding(b, ev("ArrowRight")), "stepForward");
  assert.equal(matchBinding(b, ev("ArrowRight", { shift: true })),
               "stepForwardBig");
  assert.equal(matchBinding(b, ev("ArrowRight", { alt: true })),
               "nextStream");
  assert.equal(matchBinding(b, ev("ArrowLeft")), "stepBack");
});

test("shift+i reaches the clear whichever way the layout delivers it", () => {
  // The hazard the old chain worked around per binding: most layouts send "I",
  // some (and synthetic events) send "i" with shiftKey set. Both must clear.
  const b = DEFAULT_BINDINGS;
  assert.equal(matchBinding(b, ev("I", { shift: true })), "loopInClear");
  assert.equal(matchBinding(b, ev("i", { shift: true })), "loopInClear");
  assert.equal(matchBinding(b, ev("i")), "loopIn");
});

test("a key whose character IS the shifted one matches either way", () => {
  const b = DEFAULT_BINDINGS;
  assert.equal(matchBinding(b, ev("=")), "zoomIn");
  assert.equal(matchBinding(b, ev("+", { shift: true })), "zoomIn");
  assert.equal(matchBinding(b, ev("-")), "zoomOut");
  assert.equal(matchBinding(b, ev("?", { shift: true })), "keysSheet");
});

test("an unbound key matches nothing", () => {
  assert.equal(matchBinding(DEFAULT_BINDINGS, ev("q")), null);
  assert.equal(matchBinding(DEFAULT_BINDINGS, ev("F5")), null);
});

test("a more specific binding wins over a don't-care one", () => {
  const table = [
    { id: "loose", keys: ["z"], shift: null, alt: null, label: "" },
    { id: "tight", keys: ["z"], shift: true, alt: false, label: "" },
  ];
  assert.equal(matchBinding(table, ev("z", { shift: true })), "tight");
  assert.equal(matchBinding(table, ev("z")), "loose");
});

test("an override replaces the chord and nothing else", () => {
  const r = resolveBindings({ play: { keys: ["k"], shift: false, alt: false } });
  const play = r.find((b) => b.id === "play");
  assert.deepEqual(play.keys, ["k"]);
  assert.equal(play.label, "play / pause");        // label is never overridden
  assert.equal(matchBinding(r, ev("k")), "play");
  assert.equal(matchBinding(r, ev(" ")), null);    // and the old chord is gone
});

test("a junk override is dropped, never applied", () => {
  const base = DEFAULT_BINDINGS.find((b) => b.id === "play");
  for (const junk of [{}, { keys: [] }, { keys: "k" }, null]) {
    const play = resolveBindings({ play: junk }).find((b) => b.id === "play");
    assert.deepEqual(play.keys, base.keys);
  }
  // an override naming an id that no longer exists resurrects nothing
  const r = resolveBindings({ noSuchAction: { keys: ["k"] } });
  assert.equal(r.length, DEFAULT_BINDINGS.length);
  assert.equal(matchBinding(r, ev("k")), null);
});

test("findConflicts reports a collision an override can create", () => {
  // rebinding play onto "l" collides with loopToggle — reported, not silently
  // resolved, because a silently dropped binding is a key the user loses
  // without ever being told
  const r = resolveBindings({ play: { keys: ["l"], shift: false, alt: false } });
  const clashes = findConflicts(r).map((p) => p.slice().sort().join("+"));
  assert.ok(clashes.includes("loopToggle+play"), clashes.join(", "));
});

test("formatBinding renders the modifiers and the symbols", () => {
  const by = (id) => DEFAULT_BINDINGS.find((b) => b.id === id);
  assert.equal(formatBinding(by("play")), "space");
  assert.equal(formatBinding(by("stepForwardBig")), "⇧ →");
  assert.equal(formatBinding(by("nextStream")), "⌥ →");
  assert.equal(formatBinding(by("zoomIn")), "+ / =");
  assert.equal(formatBinding(by("seekHome")), "home");
});
