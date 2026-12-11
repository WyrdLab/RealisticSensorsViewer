// rebindable keys — the ONE binding table.
//
// Before this, `keymap.js` was a hardcoded if-chain on `ev.key` and
// `overlays.js` held a hardcoded `KEYS` array that DESCRIBED that chain. Two
// spellings of one rule, and the sheet could only ever be right by hand. Now
// the chain dispatches on ids resolved from this table and the sheet renders
// from the same table, so a rebind reaches both for free.
//
// DOM-free ON PURPOSE: everything here is testable under node (tests/js), and
// nothing in it may touch `document` or `state`.

// Layout hazard, centralized: most layouts deliver "I" for shift+i, but some
// (and synthetic events) deliver "i" with shiftKey set. The old chain worked
// around this per binding — `k === "I" || (k === "i" && ev.shiftKey)` — which
// is exactly the kind of rule that gets forgotten on the next one added.
// Single characters normalize to lower case and the MODIFIER decides.
export const normKey = (k) => (k && k.length === 1 ? k.toLowerCase() : k);

// A binding: { id, keys: [...], shift, alt, label }.
//   shift / alt: true = required, false = must be absent, null = don't care.
// `null` exists for the keys where the character IS the shifted one — "+" is
// shift+"=", "?" is shift+"/" on most layouts — so demanding shift:false there
// would make the binding unreachable and demanding true would break the
// layouts that deliver it unshifted.
export const DEFAULT_BINDINGS = [
  { id: "play", keys: [" "], shift: false, alt: false,
    label: "play / pause" },
  { id: "stepBack", keys: ["ArrowLeft"], shift: false, alt: false,
    label: "step back 1 frame" },
  { id: "stepForward", keys: ["ArrowRight"], shift: false, alt: false,
    label: "step forward 1 frame" },
  { id: "stepBackBig", keys: ["ArrowLeft"], shift: true, alt: false,
    label: "step back 10 frames" },
  { id: "stepForwardBig", keys: ["ArrowRight"], shift: true, alt: false,
    label: "step forward 10 frames" },
  { id: "prevStream", keys: ["ArrowLeft"], shift: false, alt: true,
    label: "previous stream (same as scrolling the filmstrip)" },
  { id: "nextStream", keys: ["ArrowRight"], shift: false, alt: true,
    label: "next stream (same as scrolling the filmstrip)" },
  { id: "fpsUp", keys: ["ArrowUp"], shift: false, alt: false,
    label: "playback rate +1" },
  { id: "fpsDown", keys: ["ArrowDown"], shift: false, alt: false,
    label: "playback rate -1" },
  { id: "seekHome", keys: ["Home"], shift: null, alt: false,
    label: "first frame (or loop in)" },
  { id: "seekEnd", keys: ["End"], shift: null, alt: false,
    label: "last frame (or loop out)" },
  { id: "loopIn", keys: ["i"], shift: false, alt: false,
    label: "set loop in at the cursor" },
  { id: "loopOut", keys: ["o"], shift: false, alt: false,
    label: "set loop out at the cursor" },
  { id: "loopInClear", keys: ["i"], shift: true, alt: false,
    label: "clear loop in" },
  { id: "loopOutClear", keys: ["o"], shift: true, alt: false,
    label: "clear loop out" },
  { id: "loopToggle", keys: ["l"], shift: false, alt: false,
    label: "loop on / off" },
  { id: "railTabNext", keys: ["t"], shift: false, alt: false,
    label: "next rail tab: Session / Inspector / Log" },
  { id: "railTabPrev", keys: ["t"], shift: true, alt: false,
    label: "previous rail tab" },
  { id: "focusToggle", keys: ["f"], shift: false, alt: false,
    label: "focus / unfocus the selected tile" },
  { id: "zoomOut", keys: ["-", "_"], shift: null, alt: false,
    label: "zoom tiles out 10%" },
  { id: "zoomIn", keys: ["+", "="], shift: null, alt: false,
    label: "zoom tiles in 10%" },
  { id: "fitAll", keys: ["0"], shift: false, alt: false,
    label: "fit all tiles in view" },
  { id: "cleanView", keys: ["v"], shift: false, alt: false,
    label: "clean view (headers hidden)" },
  { id: "gridDensity", keys: ["g"], shift: false, alt: false,
    label: "cycle grid density" },
  { id: "snapCycle", keys: ["s"], shift: false, alt: false,
    label: "cycle snap-to-nearest" },
  { id: "pinFromHover", keys: ["p"], shift: false, alt: false,
    label: "move the nearer levels handle to the hovered value" },
  { id: "pinLoUp", keys: ["["], shift: false, alt: false,
    label: "nudge the black point up" },
  { id: "pinLoDown", keys: ["["], shift: true, alt: false,
    label: "nudge the black point down" },
  { id: "pinHiUp", keys: ["]"], shift: false, alt: false,
    label: "nudge the white point up" },
  { id: "pinHiDown", keys: ["]"], shift: true, alt: false,
    label: "nudge the white point down" },
  { id: "normCycle", keys: ["n"], shift: false, alt: false,
    label: "cycle normalization (global / frame)" },
  { id: "cmapCycle", keys: ["c"], shift: false, alt: false,
    label: "cycle colormap" },
  { id: "resetStream", keys: ["r"], shift: false, alt: false,
    label: "reset stream view — pins, normalization, colormap, region zoom" },
  { id: "keysSheet", keys: ["?"], shift: null, alt: false,
    label: "this sheet" },
];

// NOT rebindable, and each for a reason worth writing down.
//   esc      — a LAYERED dismissal (color popover, then the Open-in menu,
//              then focus, then a sheet). Its meaning depends on what is open,
//              so it is not one action to bind.
//   1 - 9    — a family, not a chord; rebinding one of nine is meaningless.
export const FIXED_KEYS = [
  ["esc", "close popover · close Open-in menu · leave focus · close sheet"],
  ["1 – 9", "select tile n"],
];

// Pointer gestures. They belong in the sheet — they are how half the tool is
// driven — but they are not keyboard bindings and nothing here rebinds them.
export const POINTER_HINTS = [
  ["click", "select tile (header included)"],
  ["dbl-click", "focus a tile"],
  ["⌘/ctrl scroll", "zoom tiles"],
  ["⌥ click", "centre the levels window on the clicked pixel (±8%)"],
  ["⇧ drag", "zoom a tile to the region you draw"],
  ["scroll strip", "previous / next stream (single view)"],
  ["right-click", "clear back to the previous normalization"],
];

const SYMBOL = { " ": "space", ArrowLeft: "←", ArrowRight: "→",
                 ArrowUp: "↑", ArrowDown: "↓", Home: "home", End: "end" };

export function formatBinding(b) {
  const mods = `${b.alt ? "⌥ " : ""}${b.shift ? "⇧ " : ""}`;
  return mods + b.keys.map((k) => SYMBOL[k] ?? k).join(" / ");
}

// Specificity: a binding that PINS both modifiers must be tested before one
// that pins neither, or `zoomIn` (shift: null) would swallow a future shifted
// "=" binding. Sorting makes the order a property of the table rather than of
// the order somebody happened to type it in.
const specificity = (b) => (b.shift === null ? 0 : 1) + (b.alt === null ? 0 : 1);

export function matchBinding(bindings, ev) {
  const k = normKey(ev.key);
  let best = null, bestScore = -1;
  for (const b of bindings) {
    if (!b.keys.some((x) => normKey(x) === k)) continue;
    if (b.shift !== null && b.shift !== !!ev.shiftKey) continue;
    if (b.alt !== null && b.alt !== !!ev.altKey) continue;
    const s = specificity(b);
    if (s > bestScore) { best = b; bestScore = s; }
  }
  return best ? best.id : null;
}

// An override names an id and replaces its CHORD only — never its label, and
// never its existence. An override for an unknown id is dropped rather than
// resurrecting a binding that no longer exists (the same rule tileOrder uses
// for an unloaded stream).
export function resolveBindings(overrides, defaults = DEFAULT_BINDINGS) {
  const o = overrides ?? {};
  return defaults.map((b) => {
    const ov = o[b.id];
    if (!ov || !Array.isArray(ov.keys) || !ov.keys.length) return b;
    return { ...b, keys: ov.keys,
             shift: ov.shift ?? false, alt: ov.alt ?? false };
  });
}

// Two bindings collide when one chord could reach either. Reported, never
// auto-resolved: silently dropping the loser is how a user loses a key and
// never finds out.
export function findConflicts(bindings) {
  const out = [];
  for (let i = 0; i < bindings.length; i++)
    for (let j = i + 1; j < bindings.length; j++) {
      const a = bindings[i], b = bindings[j];
      if (!a.keys.some((k) => b.keys.some((x) => normKey(x) === normKey(k))))
        continue;
      const modClash = (x, y) => x === null || y === null || x === y;
      if (modClash(a.shift, b.shift) && modClash(a.alt, b.alt))
        out.push([a.id, b.id]);
    }
  return out;
}
