import { test } from "node:test";
import assert from "node:assert/strict";

import {
  ALL, axisValue, axisX, clearLevels, levelsOf, nearerHandle, validWindow,
  withLevels,
} from "../../src/rsviewer/frontend/js/levels.js";

test("an empty op list has no levels, and that is not an error", () => {
  assert.equal(levelsOf([], ALL), null);
  assert.equal(levelsOf(undefined), null);
});

test("withLevels adds one op and then edits it in place", () => {
  let ops = withLevels([], ALL, { black: 10, white: 20 });
  assert.equal(ops.length, 1);
  assert.deepEqual(ops[0], { op: "levels", channel: null, black: 10,
                             white: 20, gamma: 1 });
  ops = withLevels(ops, ALL, { gamma: 2.2 });
  assert.equal(ops.length, 1, "editing must not append a second op");
  assert.deepEqual(ops[0], { op: "levels", channel: null, black: 10,
                             white: 20, gamma: 2.2 });
});

test("channels are separate ops in one list", () => {
  let ops = withLevels([], ALL, { black: 0, white: 255 });
  ops = withLevels(ops, "r", { black: 8, white: 200 });
  ops = withLevels(ops, "g", { black: 0, white: 128 });
  assert.equal(ops.length, 3);
  assert.equal(levelsOf(ops, "r").black, 8);
  assert.equal(levelsOf(ops, "g").white, 128);
  assert.equal(levelsOf(ops, ALL).white, 255);
  // and editing one leaves the others alone
  ops = withLevels(ops, "r", { black: 12 });
  assert.equal(ops.length, 3);
  assert.equal(levelsOf(ops, "g").white, 128);
});

test("the null channel and 'all' are the same channel", () => {
  const ops = [{ op: "levels", channel: null, black: 1, white: 2, gamma: 1 }];
  assert.equal(levelsOf(ops, ALL).black, 1);
  assert.equal(withLevels(ops, ALL, { black: 5 }).length, 1);
});

test("clearing takes one channel or all of them", () => {
  let ops = withLevels(withLevels([], ALL, { black: 0, white: 1 }),
                       "r", { black: 0, white: 1 });
  assert.equal(clearLevels(ops, "r").length, 1);
  assert.equal(clearLevels(ops, ALL).length, 1);
  assert.deepEqual(clearLevels(ops), []);
});

test("a window with no width is refused, never swapped", () => {
  // silently swapping would move a handle the user did not move, and the
  // server refuses white <= black anyway
  assert.ok(validWindow(0, 1));
  assert.ok(!validWindow(1, 0));
  assert.ok(!validWindow(1, 1));
  assert.ok(!validWindow(NaN, 1));
});

test("the histogram axis is the global range and clamps", () => {
  assert.equal(axisX(5, 0, 10), 0.5);
  assert.equal(axisX(-3, 0, 10), 0);
  assert.equal(axisX(99, 0, 10), 1);
  assert.equal(axisX(1, 5, 5), 0);            // a degenerate range is not NaN
  assert.equal(axisValue(0.25, 0, 8), 2);
  assert.equal(axisValue(-1, 0, 8), 0);
});

test("nearerHandle picks the handle a value belongs to", () => {
  assert.equal(nearerHandle(1, 0, 10), "black");
  assert.equal(nearerHandle(9, 0, 10), "white");
  assert.equal(nearerHandle(5, 0, 10), "black");   // a tie goes to black
});
