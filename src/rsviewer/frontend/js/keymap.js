import { currentKey, inspectorSid, state, update } from "./state.js";
import { seekEnd, seekHome, setFps, setPlaying, step }
  from "./ui/transport.js";
import { stepStream, tileIds, tilesOf } from "./order.js";
import { setZoom } from "./ui/grid.js";
import { cycleCmap, cycleNorm, nudgePin, pinFromHover, resetView }
  from "./ui/inspector.js";
import { cycleRailTab } from "./ui/rail.js";
import { matchBinding, resolveBindings } from "./bindings.js";

const DENSITIES = [160, 200, 280];
const SNAPS = ["off", "prev", "next", "closest"];

// rebindable keys: the chain dispatches on ids from the ONE table (bindings.js) and
// the Keys sheet renders from the same resolved list, so a rebind reaches both
// without a second edit. Memoized on the overrides OBJECT — a keydown handler
// runs at typing rate and must not rebuild the table each time; `saveSetting`
// replaces the settings object wholesale, so identity is a sound cache key.
let memoOverrides = {};
let memoBindings = resolveBindings(null);

export function bindings() {
  const ov = state.settings?.keyOverrides ?? {};
  if (ov !== memoOverrides) {
    memoOverrides = ov;
    memoBindings = resolveBindings(ov);
  }
  return memoBindings;
}

// The actions, by id. Each takes the live state; none touches the DOM beyond
// what its callee already did.
const ACTIONS = {
  play: (st) => setPlaying(!st.playing),
  stepBack: () => step(-1),
  stepForward: () => step(1),
  stepBackBig: () => step(-10),
  stepForwardBig: () => step(10),
  prevStream: (st) => goStream(st, -1),
  nextStream: (st) => goStream(st, 1),
  fpsUp: (st) => setFps(st.fps + 1),
  fpsDown: (st) => setFps(st.fps - 1),
  seekHome: () => seekHome(),
  seekEnd: () => seekEnd(),
  loopIn: (st) => setLoopMarker(st, "loopIn"),
  loopOut: (st) => setLoopMarker(st, "loopOut"),
  loopInClear: () => update({ loopIn: null }),
  loopOutClear: () => update({ loopOut: null }),
  loopToggle: (st) => update({ loop: !st.loop }),
  railTabNext: () => cycleRailTab(1),
  railTabPrev: () => cycleRailTab(-1),
  focusToggle: (st) =>
    update({ focusedSid: st.focusedSid ? null : inspectorSid() }),
  zoomOut: (st) => setZoom(st.tileZoom / 1.1),
  zoomIn: (st) => setZoom(st.tileZoom * 1.1),
  fitAll: () => document.querySelector('[data-fit="all"]')?.click(),
  cleanView: (st) => update({ cleanView: !st.cleanView }),
  gridDensity: (st) => {
    const i = DENSITIES.findIndex((d) => d >= st.tileZoom);
    setZoom(DENSITIES[(Math.max(0, i) + 1) % DENSITIES.length]);
  },
  snapCycle: (st) =>
    update({ snap: SNAPS[(SNAPS.indexOf(st.snap) + 1) % SNAPS.length] }),
  pinFromHover: () => pinFromHover(),
  pinLoUp: () => nudgePin("lo", 1),
  pinLoDown: () => nudgePin("lo", -1),
  pinHiUp: () => nudgePin("hi", 1),
  pinHiDown: () => nudgePin("hi", -1),
  normCycle: () => cycleNorm(),
  cmapCycle: () => cycleCmap(),
  resetStream: () => resetView(),
  keysSheet: (st) =>
    update({ panels: { ...st.panels, keymap: !st.panels.keymap } }),
};

// stream stepping: alt+arrow walks the STREAMS, in display order. In focus mode it
// carries the selection with the focus (the pair the filmstrip click already
// sets, D22 — the inspector must describe what the single view shows); in the
// grid it moves the selection only, so the same verb never silently changes
// what you are looking at.
function goStream(st, delta) {
  const order = tileIds(st);
  const from = st.focusedSid ?? st.selected[st.selected.length - 1] ?? null;
  const next = stepStream(order, from, delta);
  if (next === null) return;                       // clamped at the end
  update(st.focusedSid ? { focusedSid: next, selected: [next] }
                       : { selected: [next] });
}

// D3: markers are set from currentKey() and auto-swap so in <= out.
function setLoopMarker(st, which) {
  const cur = currentKey();
  if (cur === null) return;
  const patch = { [which]: cur };
  const nIn = which === "loopIn" ? cur : st.loopIn;
  const nOut = which === "loopOut" ? cur : st.loopOut;
  if (nIn !== null && nOut !== null && nIn > nOut)
    update({ loopIn: nOut, loopOut: nIn });
  else update(patch);
}

export function installKeymap() {
  window.addEventListener("keydown", (ev) => {
    // finding 2: ctrl/meta belong to the browser — no binding uses them, and
    // leaking them ran destructive view mutations (Ctrl+R reset a manual pin).
    // alt stays: it carries its own bindings.
    if (ev.ctrlKey || ev.metaKey) return;
    // Escape is LAYERED and therefore not a bindable action (bindings.js
    // FIXED_KEYS says so): what it closes depends on what is open. M1: the
    // "Open in…" menu is the shallowest layer — the color popover's
    // capture-phase handler still wins over this one (F9's order).
    if (ev.key === "Escape" && state.openInMenu)
      return update({ openInMenu: false });
    // finding 8: Esc closes an open sheet even from inside its own inputs.
    // The pin/fps inputs stopPropagation their own Esc first, so their
    // revert contract is untouched.
    if (ev.key === "Escape" && (state.panels.keymap || state.panels.settings
                                || state.panels.export || state.panels.probes)) {
      ev.target.blur?.();
      return update({ panels: { ...state.panels, keymap: false,
                                settings: false, export: false,
                                probes: false } });
    }
    if (["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName)) return;
    const st = state;
    if (ev.key === "Escape") {
      if (st.focusedSid) return update({ focusedSid: null });
      return;
    }
    // 1 – 9 is a FAMILY, not a chord (FIXED_KEYS): rebinding one of nine
    // would mean nothing, so it stays ahead of the table.
    if (/^[1-9]$/.test(ev.key) && !ev.altKey) {
      const s = tilesOf(st)[Number(ev.key) - 1];
      // v1.2.1 N3: in focus mode the number keys switch the FOCUSED stream,
      // carrying the selection with it (D22 — the inspector describes what
      // the single view shows). Selecting alone would leave the inspector
      // pointing at a stream the user cannot see.
      if (s) update(st.focusedSid ? { selected: [s.id], focusedSid: s.id }
                                  : { selected: [s.id] });
      return ev.preventDefault();
    }
    const id = matchBinding(bindings(), ev);
    const run = id && ACTIONS[id];
    if (!run) return;
    run(st);
    ev.preventDefault();
  });
}
