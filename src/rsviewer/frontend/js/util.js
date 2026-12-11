// innerHTML interpolation guard (batch-3 review finding 3): stream names
// come from FOLDER NAMES on disk; a shared capture with a hostile name
// must render as text, never execute.
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
            '"': "&quot;", "'": "&#39;" }[c]));

// stream stepping: turning a wheel gesture into DISCRETE steps. A trackpad emits
// dozens of small deltas per flick and a mouse notch emits one large one, so
// acting on every event would blow past every stream in the list. Accumulate
// and emit a step per NOTCH worth of travel, carrying the remainder so a slow
// scroll still gets there. deltaMode 1 is lines and 2 is pages — both arrive
// in units nothing else here understands, so they are converted first.
export const NOTCH = 50;

export function wheelSteps(accum, ev) {
  const scale = ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? 400 : 1;
  const d = (ev.deltaY || ev.deltaX || 0) * scale;
  const total = accum + d;
  const steps = Math.trunc(total / NOTCH);
  return { steps, rest: total - steps * NOTCH };
}
