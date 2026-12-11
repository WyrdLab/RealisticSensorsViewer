// Tile order — the one function every consumer reads (plan Task 1.1), and the
// stream stepping that rides on alt+arrow and the filmstrip wheel.
import { test } from "node:test";
import assert from "node:assert/strict";

import { displayOrder, moveInOrder, orderAfterDrop, orderedStreams,
         stepStream }
  from "../../src/rsviewer/frontend/js/order.js";

const session = (spec) => ({
  streams: spec.map(([id]) => ({ id, name: id })),
  states: Object.fromEntries(spec.map(([id, on]) => [id, { enabled: on }])),
});

const THREE = session([["a", true], ["b", true], ["c", true]]);

test("display order is the enabled streams in session order", () => {
  assert.deepEqual(displayOrder(THREE), ["a", "b", "c"]);
  assert.deepEqual(orderedStreams(THREE).map((s) => s.id), ["a", "b", "c"]);
});

test("a hidden stream is not in the order at all", () => {
  const s = session([["a", true], ["b", false], ["c", true]]);
  assert.deepEqual(displayOrder(s), ["a", "c"]);
});

test("no session is an empty order, not a throw", () => {
  assert.deepEqual(displayOrder(null), []);
  assert.deepEqual(orderedStreams(undefined), []);
});

test("stepStream walks the order", () => {
  assert.equal(stepStream(["a", "b", "c"], "a", 1), "b");
  assert.equal(stepStream(["a", "b", "c"], "c", -1), "b");
});

test("stepStream CLAMPS at the ends rather than wrapping", () => {
  // a wrap makes "am I at the last stream" invisible
  assert.equal(stepStream(["a", "b", "c"], "c", 1), null);
  assert.equal(stepStream(["a", "b", "c"], "a", -1), null);
});

test("stepping from nothing selected lands on an end, not on nothing", () => {
  assert.equal(stepStream(["a", "b", "c"], null, 1), "a");
  assert.equal(stepStream(["a", "b", "c"], null, -1), "c");
  assert.equal(stepStream([], null, 1), null);
});

test("a stream that vanished from the order does not strand the step", () => {
  // sids are path-stable and a stream can be unloaded between keypress and
  // handler — the same staleness main.js prunes selection for
  assert.equal(stepStream(["a", "b"], "gone", 1), "a");
});

// --- tile drag: a saved tile order -----------------------------------------

test("a saved order leads and the unnamed follow in session order", () => {
  const s = session([["a", true], ["b", true], ["c", true]]);
  assert.deepEqual(displayOrder(s, ["c"]), ["c", "a", "b"]);
  assert.deepEqual(displayOrder(s, ["c", "a"]), ["c", "a", "b"]);
});

test("an order naming a stream that is gone leaves no hole", () => {
  const s = session([["a", true], ["b", true]]);
  assert.deepEqual(displayOrder(s, ["gone", "b", "alsogone", "a"]),
                   ["b", "a"]);
});

test("a newly added stream lands at the end, not mid-arrangement", () => {
  const s = session([["a", true], ["b", true], ["new", true]]);
  assert.deepEqual(displayOrder(s, ["b", "a"]), ["b", "a", "new"]);
});

test("a hidden stream stays out even when the order names it", () => {
  const s = session([["a", true], ["b", false]]);
  assert.deepEqual(displayOrder(s, ["b", "a"]), ["a"]);
});

test("an empty or absent order is exactly today's behaviour", () => {
  const s = session([["a", true], ["b", true]]);
  for (const o of [undefined, null, [], "nonsense"])
    assert.deepEqual(displayOrder(s, o), ["a", "b"]);
});

test("moveInOrder places the dragged tile in front of its target", () => {
  assert.deepEqual(moveInOrder(["a", "b", "c"], "c", "a"), ["c", "a", "b"]);
  assert.deepEqual(moveInOrder(["a", "b", "c"], "a", "c"), ["b", "a", "c"]);
});

test("moveInOrder sends a tile to the end when there is no target", () => {
  assert.deepEqual(moveInOrder(["a", "b", "c"], "a", null), ["b", "c", "a"]);
});

test("moveInOrder never duplicates or drops a stream", () => {
  const start = ["a", "b", "c", "d"];
  for (const moved of start)
    for (const before of [...start, null]) {
      const out = moveInOrder(start, moved, before);
      assert.equal(out.length, start.length, `${moved} -> ${before}`);
      assert.deepEqual([...out].sort(), [...start].sort());
    }
});

test("orderAfterDrop resolves a drop onto the far half of a tile", () => {
  const o = ["a", "b", "c", "d"];
  assert.deepEqual(orderAfterDrop(o, "d", "a", false), ["d", "a", "b", "c"]);
  assert.deepEqual(orderAfterDrop(o, "d", "a", true), ["a", "d", "b", "c"]);
  assert.deepEqual(orderAfterDrop(o, "a", "d", true), ["b", "c", "d", "a"]);
});

test("dropping a tile just after its own left neighbour leaves it put", () => {
  // It is already there, so the honest answer is "no change" rather than a
  // move that happens to land in the same place.
  const o = ["a", "b", "c"];
  assert.deepEqual(orderAfterDrop(o, "b", "a", true), ["a", "b", "c"]);
  assert.deepEqual(orderAfterDrop(o, "b", "c", false), ["a", "b", "c"]);
});

test("orderAfterDrop on empty space or on itself changes nothing", () => {
  const o = ["a", "b", "c"];
  assert.deepEqual(orderAfterDrop(o, "b", null, false), o);
  assert.deepEqual(orderAfterDrop(o, "b", "b", true), o);
});

test("orderAfterDrop never duplicates or drops a stream either", () => {
  const start = ["a", "b", "c", "d"];
  for (const moved of start)
    for (const target of [...start, null])
      for (const after of [true, false]) {
        const out = orderAfterDrop(start, moved, target, after);
        assert.deepEqual([...out].sort(), [...start].sort(),
                         `${moved} -> ${target} after=${after}`);
      }
});
