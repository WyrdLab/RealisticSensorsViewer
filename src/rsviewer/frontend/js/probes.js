// Pinned-probe request assembly. DOM-free (tests/js).
//
// The window is frames either side of the cursor, never the whole range: a
// probe over every frame of every stream is a decode per cell, and the owner
// asked for "mid, before, after" precisely to bound it.
//
// The per-stream key resolution stays on THIS side because resolveKey already
// owns snap mode and stem-vs-timestamp keying, and the server must be told what
// the tiles are actually showing rather than guess it a second way.

export const MAX_POINTS = 16;
export const MAX_DECODES = 512;      // mirrors the server's refusal

// The timeline indices in the window, clamped to the timeline.
export function windowIndices(cursor, half, length) {
  const out = [];
  for (let i = cursor - half; i <= cursor + half; i++)
    if (i >= 0 && i < length) out.push(i);
  return out;
}

// {sid: [key, ...]} for the streams and window given. `resolve` is
// resolveKey partially applied — passed in so this file never imports the DOM
// side of the app. A stream with no frame anywhere in the window contributes
// no entry at all rather than an empty list: an empty list is a request for
// nothing, and it reads as "answered, nothing there".
export function buildTargets(streams, keys, indices, resolve) {
  const targets = {};
  for (const s of streams) {
    const seen = new Set();
    for (const i of indices) {
      const k = resolve(s, keys[i]);
      if (k !== null && k !== undefined) seen.add(k);
    }
    if (seen.size) targets[s.id] = [...seen].sort((a, b) => a - b);
  }
  return targets;
}

export const decodeCount = (targets) =>
  Object.values(targets).reduce((n, ks) => n + ks.length, 0);

// The largest half-window that stays under the decode bound, so the UI can say
// "5 is as far as this goes" instead of letting the server refuse.
export function maxHalfWindow(streamCount) {
  if (streamCount <= 0) return 0;
  return Math.max(0, Math.floor((MAX_DECODES / streamCount - 1) / 2));
}

// A stable id per probe. Position alone is not an identity — two probes may sit
// on the same pixel of differently sized streams, and removing "the one at
// 0.5,0.5" would then be ambiguous.
let nextId = 1;
export const makeProbe = (u, v) => ({ id: nextId++, u, v });
export const resetProbeIds = () => { nextId = 1; };   // tests only
