import { test } from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_PANE, addPane, assignPane, drawnSids, paneList, paneOfSid, paneSids,
  panesNeedBuild, removePane, resizePane, togglePane,
} from "../../src/rsviewer/frontend/js/panes.js";

const ORDER = ["a", "b", "c"];

test("no pane settings is ONE pane holding everything — today's layout", () => {
  const panes = paneList(undefined);
  assert.equal(panes.length, 1);
  assert.equal(panes[0].id, DEFAULT_PANE);
  assert.deepEqual(paneSids(ORDER, undefined, DEFAULT_PANE), ORDER);
  assert.deepEqual(drawnSids(ORDER, undefined), ORDER);
});

test("junk pane settings degrade to the default rather than throwing", () => {
  for (const bad of [{ panes: [] }, { panes: "x" }, { panes: null }])
    assert.equal(paneList(bad).length, 1);
  const odd = paneList({ panes: [{}, { size: -4 }] });
  assert.deepEqual(odd.map((p) => p.size), [1, 1]);
});

test("a stream is drawn in the pane it is assigned to", () => {
  const s = { panes: [{ id: "p0" }, { id: "p1" }],
              paneOf: { b: "p1", c: "p1" } };
  assert.deepEqual(paneSids(ORDER, s, "p0"), ["a"]);
  assert.deepEqual(paneSids(ORDER, s, "p1"), ["b", "c"]);
  assert.deepEqual(drawnSids(ORDER, s), ["a", "b", "c"]);
});

test("panes preserve the display order within themselves", () => {
  const s = { panes: [{ id: "p0" }, { id: "p1" }],
              paneOf: { a: "p1", c: "p1" } };
  assert.deepEqual(paneSids(["c", "b", "a"], s, "p1"), ["c", "a"]);
});

test("a stream assigned to a pane that is gone falls back, never vanishes", () => {
  // a stream you cannot see and cannot find is worse than one in the wrong
  // place
  const s = { panes: [{ id: "p0" }], paneOf: { a: "deleted" } };
  assert.equal(paneOfSid(s, "a"), "p0");
  assert.deepEqual(drawnSids(ORDER, s), ORDER);
});

test("a COLLAPSED pane draws nothing", () => {
  // the case that gives "prefetch follows tiles" teeth: these streams stay
  // enabled and stay on the timeline, and must stop costing anything
  const s = { panes: [{ id: "p0" }, { id: "p1", collapsed: true }],
              paneOf: { b: "p1", c: "p1" } };
  assert.deepEqual(paneSids(ORDER, s, "p1"), []);
  assert.deepEqual(drawnSids(ORDER, s), ["a"]);
});

test("splitting adds a pane without disturbing the assignments", () => {
  const s = { panes: [{ id: "p0" }], paneOf: { a: "p0" } };
  const panes = addPane(s);
  assert.deepEqual(panes.map((p) => p.id), ["p0", "p1"]);
  assert.deepEqual(drawnSids(ORDER, { ...s, panes }), ORDER);
});

test("adding a pane never reuses an id that is still in play", () => {
  const panes = addPane({ panes: [{ id: "p0" }, { id: "p1" }, { id: "p3" }] });
  const ids = panes.map((p) => p.id);
  assert.equal(new Set(ids).size, ids.length);
});

test("removing a pane rehomes its streams", () => {
  const s = { panes: [{ id: "p0" }, { id: "p1" }],
              paneOf: { b: "p1", c: "p1" } };
  const out = removePane(s, "p1");
  assert.deepEqual(out.panes.map((p) => p.id), ["p0"]);
  assert.deepEqual(out.paneOf, { b: "p0", c: "p0" });
  assert.deepEqual(drawnSids(ORDER, { ...s, ...out }), ORDER);
});

test("the last pane cannot be removed", () => {
  const s = { panes: [{ id: "p0" }] };
  assert.equal(removePane(s, "p0").panes.length, 1);
});

test("assigning, collapsing and resizing are all pure", () => {
  const s = { panes: [{ id: "p0" }, { id: "p1" }], paneOf: {} };
  assert.deepEqual(assignPane(s, "a", "p1"), { a: "p1" });
  assert.deepEqual(s.paneOf, {}, "assignPane mutated its input");
  assert.equal(togglePane(s, "p1")[1].collapsed, true);
  assert.equal(togglePane(s, "p1")[0].collapsed, false);
  assert.equal(resizePane(s, "p0", 3)[0].size, 3);
  assert.equal(resizePane(s, "p0", 0)[0].size, 0.1);      // clamped
  assert.equal(resizePane(s, "p0", 99)[0].size, 10);
});

// --- the 2026-09-01 regression: a marker that outlived its elements ---------

test("a surviving marker does NOT prove the panes are still built", () => {
  // Owner report: enter the single view, leave it, every tile is gone and only
  // emptying the session brings them back. buildFocus wipes #grid's children;
  // grid.dataset.panes is an attribute on #grid itself and survives, so the
  // guard claimed panes that no longer existed and every tile lookup missed.
  assert.equal(panesNeedBuild("p0", "p0", null), true);
  assert.equal(panesNeedBuild("p0|p1", "p0|p1", undefined), true);
});

test("nothing is rebuilt when the marker AND the elements agree", () => {
  // the reason the guard exists at all: renderGrid runs at playback rate and
  // must not rebuild the panes on every tick
  assert.equal(panesNeedBuild("p0", "p0", {}), false);
});

test("a changed pane set rebuilds even when elements are present", () => {
  assert.equal(panesNeedBuild("p0", "p0|p1", {}), true);
  assert.equal(panesNeedBuild(undefined, "p0", {}), true);
});
