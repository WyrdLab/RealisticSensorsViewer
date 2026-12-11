import { test } from "node:test";
import assert from "node:assert/strict";

import {
  MAX_DECODES, buildTargets, decodeCount, makeProbe, maxHalfWindow,
  resetProbeIds, windowIndices,
} from "../../src/rsviewer/frontend/js/probes.js";

test("the window is frames either side of the cursor, clamped", () => {
  assert.deepEqual(windowIndices(5, 2, 100), [3, 4, 5, 6, 7]);
  assert.deepEqual(windowIndices(0, 2, 100), [0, 1, 2]);
  assert.deepEqual(windowIndices(99, 2, 100), [97, 98, 99]);
  assert.deepEqual(windowIndices(0, 0, 100), [0]);
  assert.deepEqual(windowIndices(0, 5, 0), []);
});

test("targets name the keys each stream actually shows", () => {
  const streams = [{ id: "a" }, { id: "b" }];
  const keys = [10, 20, 30];
  // "a" has every frame; "b" only has one, and snapping repeats it
  const resolve = (s, k) => (s.id === "a" ? k : 20);
  const t = buildTargets(streams, keys, [0, 1, 2], resolve);
  assert.deepEqual(t.a, [10, 20, 30]);
  assert.deepEqual(t.b, [20]);          // deduped: one decode, not three
});

test("a stream with nothing in the window is left out entirely", () => {
  // an empty list is a request for nothing that reads as "answered, nothing"
  const t = buildTargets([{ id: "a" }], [1, 2], [0, 1], () => null);
  assert.deepEqual(t, {});
  assert.equal(decodeCount(t), 0);
});

test("the decode count is what the server's bound is measured against", () => {
  const t = { a: [1, 2, 3], b: [1, 2] };
  assert.equal(decodeCount(t), 5);
});

test("the advertised window stays under the server's refusal", () => {
  for (const n of [1, 3, 7, 22, 100]) {
    const half = maxHalfWindow(n);
    assert.ok(n * (2 * half + 1) <= MAX_DECODES, `${n} streams, half ${half}`);
    // and it is the LARGEST such window, not a timid one
    assert.ok(n * (2 * (half + 1) + 1) > MAX_DECODES, `${n} could go wider`);
  }
  assert.equal(maxHalfWindow(0), 0);
});

test("probes have identities, not just positions", () => {
  // two probes on the same normalized point are still two probes
  resetProbeIds();
  const a = makeProbe(0.5, 0.5), b = makeProbe(0.5, 0.5);
  assert.notEqual(a.id, b.id);
  assert.deepEqual([a.u, a.v], [0.5, 0.5]);
});
