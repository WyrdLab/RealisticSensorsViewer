// The condensed transport: the key-mode and snap chips, moved out of the transport's third
// row into the fused status line. Importable under node because the module
// takes no DOM at import time — the transport is reached by dynamic import,
// which is also what breaks the grid → chips → transport → grid cycle.
import { test } from "node:test";
import assert from "node:assert/strict";

import { MODE_CHIPS_HTML, syncModeChips }
  from "../../src/rsviewer/frontend/js/ui/modechips.js";

// The smallest thing that answers querySelector/querySelectorAll the way
// syncModeChips asks: a flat list of fake radios plus the two seg wrappers.
function fakeStrip() {
  const radios = [
    { dataset: { mode: "stem" }, checked: false, disabled: false },
    { dataset: { mode: "timestamp" }, checked: false, disabled: false },
    ...["off", "prev", "next", "closest"].map((v) =>
      ({ dataset: { snap: v }, checked: false, disabled: false })),
  ];
  const cls = { on: false,
                toggle(_n, v) { this.on = v; } };
  return {
    radios,
    keymodeSeg: { classList: cls },
    querySelectorAll(sel) {
      if (sel === "[data-mode]") return radios.filter((r) => r.dataset.mode);
      if (sel === "[data-snap]") return radios.filter((r) => r.dataset.snap);
      return [];
    },
    querySelector(sel) {
      return sel === "#keymode-seg" ? this.keymodeSeg : null;
    },
  };
}

const stateFor = (sync, snap, switching = false) =>
  ({ timeline: { sync }, snap, syncSwitching: switching });

test("the markup carries both key modes and all four snap settings", () => {
  for (const m of ['data-mode="stem"', 'data-mode="timestamp"'])
    assert.ok(MODE_CHIPS_HTML.includes(m), m);
  for (const v of ["off", "prev", "next", "closest"])
    assert.ok(MODE_CHIPS_HTML.includes(`data-snap="${v}"`), v);
  assert.ok(MODE_CHIPS_HTML.includes('id="keymode-seg"'));
});

test("the markup is a CONSTANT, so it can never be rebuilt under a click", () => {
  // The status line's skeleton is built once per mode; if this were a function
  // of state it would invite a per-render rebuild, which is the S1 hazard the
  // focus strip used to have.
  assert.equal(typeof MODE_CHIPS_HTML, "string");
  assert.ok(!MODE_CHIPS_HTML.includes("checked"),
            "checked state belongs to syncModeChips, not the markup");
});

test("the chips show the STATE's mode and nothing else", () => {
  const el = fakeStrip();
  syncModeChips(el, stateFor("timestamp", "next"));
  const on = el.radios.filter((r) => r.checked).map((r) =>
    r.dataset.mode ?? r.dataset.snap);
  assert.deepEqual(on, ["timestamp", "next"]);
});

test("a switch in flight makes the key-mode chips dead and says so", () => {
  // ST3a: between click and landing the control used to display the mode the
  // user asked for while the state was still the old one, and a background
  // render snapped it back — which read as "it reverted".
  const el = fakeStrip();
  syncModeChips(el, stateFor("stem", "prev", true));
  assert.ok(el.radios.filter((r) => r.dataset.mode).every((r) => r.disabled));
  assert.equal(el.keymodeSeg.classList.on, true);
  // and it still shows the mode the STATE is in, not the one clicked
  assert.equal(el.radios.find((r) => r.checked).dataset.mode, "stem");
  // snap is unaffected by a key-mode switch
  assert.ok(el.radios.filter((r) => r.dataset.snap).every((r) => !r.disabled));
});

test("landing re-enables them", () => {
  const el = fakeStrip();
  syncModeChips(el, stateFor("stem", "prev", true));
  syncModeChips(el, stateFor("timestamp", "prev", false));
  assert.ok(el.radios.filter((r) => r.dataset.mode).every((r) => !r.disabled));
  assert.equal(el.keymodeSeg.classList.on, false);
  assert.equal(el.radios.find((r) => r.checked).dataset.mode, "timestamp");
});
