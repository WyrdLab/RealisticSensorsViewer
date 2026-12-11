// The levels op list, from the client's side. DOM-free (tests/js).
//
// One vocabulary for both stream classes, which is the point: before this, an
// ordinary image had NO color controls at all, while a float stream had pins,
// normalization and a colormap. Levels is the same control on both — black,
// white, gamma — and it REPLACES the float pins rather than sitting beside
// them, because lo/hi already WERE input black and white.
//
// black/white are ABSOLUTE: stream units for a float stream, 0..255 for rgb.
// Fractions of each stream's own range would have been tidier and wrong — two
// streams pinned to the same fraction would show different physical windows,
// and pinning the same physical range across streams is what this tool is for.
// OWNER RULING 2026-09-28: absolute stays. Asked because it was
// first taken as an assumption. The look-good case needs no fractions: the
// inspector's p1–p99 / p5–p95 presets (float streams; for rgb, 0..255 already
// IS a fraction scaled) compute a window from each stream's own
// stats and store it in absolute units, like any other. Pinned by
// test_one_window_means_one_physical_range_on_every_stream.

export const ALL = "all";               // the channel that means "every one"

const same = (a, b) => (a ?? ALL) === (b ?? ALL);

export const isLevels = (o) => o && o.op === "levels";

// The op editing `channel`, or null when there is none yet.
export function levelsOf(ops, channel = ALL) {
  return (ops ?? []).find((o) => isLevels(o) && same(o.channel, channel))
    ?? null;
}

// What the control shows when no op exists yet: the full range, so opening the
// panel changes nothing until a handle actually moves.
export const fullRange = (lo, hi) =>
  ({ black: lo, white: hi, gamma: 1 });

// Replace (or add) the op for one channel. Returns a NEW list — ops are render
// state and go to the server whole.
export function withLevels(ops, channel, patch) {
  const ch = channel === ALL ? null : channel;
  const next = { op: "levels", channel: ch,
                 ...fullRange(0, 1), ...levelsOf(ops, channel), ...patch };
  delete next.op;
  const op = { op: "levels", channel: ch, black: Number(next.black),
               white: Number(next.white), gamma: Number(next.gamma ?? 1) };
  const rest = (ops ?? []).filter((o) => !(isLevels(o)
                                           && same(o.channel, channel)));
  return [...rest, op];
}

export function clearLevels(ops, channel) {
  if (channel === undefined) return [];          // every channel
  return (ops ?? []).filter((o) => !(isLevels(o) && same(o.channel, channel)));
}

// A window is only meaningful if it has width. The server refuses white <=
// black, so the UI must not send one — and silently swapping them would move a
// handle the user did not move.
export const validWindow = (black, white) =>
  Number.isFinite(black) && Number.isFinite(white) && white > black;

// Where a value sits on the histogram axis, 0..1. The axis is the stream's
// GLOBAL range and never the current window: an axis that follows the handles
// is unreadable, because the bars move as you drag.
export const axisX = (v, lo, hi) =>
  hi > lo ? Math.min(1, Math.max(0, (v - lo) / (hi - lo))) : 0;

export const axisValue = (x, lo, hi) => lo + Math.min(1, Math.max(0, x)) * (hi - lo);

// The value nearer to which of the two handles — what "pin from the hovered
// value" and the [ ] nudges both need.
export const nearerHandle = (v, black, white) =>
  Math.abs(v - black) <= Math.abs(white - v) ? "black" : "white";
