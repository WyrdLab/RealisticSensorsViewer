import { test } from "node:test";
import assert from "node:assert/strict";

import { NOTCH, wheelSteps } from "../../src/rsviewer/frontend/js/util.js";

const w = (deltaY, deltaMode = 0) => ({ deltaY, deltaMode });

test("one mouse notch is one step", () => {
  const r = wheelSteps(0, w(100));
  assert.equal(r.steps, 2);          // 100px = two 50px notches
  assert.equal(r.rest, 0);
});

test("a trackpad flick accumulates instead of firing per event", () => {
  let acc = 0, steps = 0;
  for (let i = 0; i < 10; i++) {     // ten 8px nudges = 80px = one step
    const r = wheelSteps(acc, w(8));
    acc = r.rest;
    steps += r.steps;
  }
  assert.equal(steps, 1);
});

test("direction is carried, and the remainder is not lost", () => {
  const up = wheelSteps(0, w(-60));
  assert.equal(up.steps, -1);
  assert.equal(Math.round(up.rest), -10);
});

test("line and page delta modes are converted, not taken literally", () => {
  // deltaMode 1 delivers ~3 LINES per notch; taken literally that is 3px and
  // the strip would never move
  assert.equal(wheelSteps(0, w(3, 1)).steps, 0);
  assert.equal(wheelSteps(0, w(4, 1)).steps, 1);
  assert.ok(wheelSteps(0, w(1, 2)).steps >= 1);
  assert.equal(NOTCH, 50);
});
