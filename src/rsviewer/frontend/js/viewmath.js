// Zoom + pan as NORMALIZED state (region zoom). DOM-free (tests/js).
//
// The stored view is `{ zoom, cx, cy }`:
//   zoom  a factor on top of the well's contain-fit — D20 already made it
//         that, so 1 means "fitted" at ANY resolution and the number is
//         already portable between streams. Nothing here changes it.
//   cx cy the normalized IMAGE point sitting at the CENTER of the well.
//
// Center, not top-left, because the well resizes on its own — the filmstrip
// divider drag, the bottom/right flip, a window resize — and computeFit()
// re-runs on all three. A center-anchored view is invariant under all of them
// by construction: nothing in this file takes the well's size as an argument.
// A top-left anchor would need re-deriving on every one of those events.
//
// 0.5, 0.5 is dead center, which is exactly what the transform before region zoom
// did with x = y = 0 — so the default is today's behaviour, not a new one.

export const DEFAULT_VIEW = Object.freeze({ zoom: 1, cx: 0.5, cy: 0.5 });

export const ZOOM_MIN = 0.25;
export const ZOOM_MAX = 16;

const clamp01 = (v) => Math.min(1, Math.max(0, v));

// cx/cy stay INSIDE the image: the point held at the well centre is always a
// real pixel, so the image can never be flung entirely out of view.
export function clampView(view) {
  return {
    zoom: Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, view.zoom)),
    cx: clamp01(view.cx),
    cy: clamp01(view.cy),
  };
}

// The CSS transform: translate(tx, ty) scale(scale), applied to an image that
// is already centred in the well. Putting image point (cx, cy) at the well
// centre means undoing its offset from the image centre.
// -0 is what `-(0.5 - 0.5) * n` produces, and it reaches the CSS as
// "translate(-0px, …)". Harmless to render, but it makes a dead-centre view
// compare unequal to zero under Object.is, which is what every assertion and
// every memo-on-equality here uses. Normalized, without swallowing NaN the way
// `|| 0` would.
const noNegZero = (v) => (v === 0 ? 0 : v);

export function transformFor(view, natural, fitScale) {
  const scale = fitScale * view.zoom;
  return {
    scale,
    tx: noNegZero(-(view.cx - 0.5) * natural.w * scale),
    ty: noNegZero(-(view.cy - 0.5) * natural.h * scale),
  };
}

// A drag of (dx, dy) CSS pixels moves the IMAGE that way, so the point under
// the well centre moves the opposite way, in image units.
export function panBy(view, dx, dy, natural, fitScale) {
  const scale = fitScale * view.zoom;
  if (!(scale > 0) || !natural.w || !natural.h) return view;
  return clampView({ ...view,
    cx: view.cx - dx / (natural.w * scale),
    cy: view.cy - dy / (natural.h * scale) });
}

// Zooming holds the CENTRE still — the point you are looking at is the point
// you keep. (Zoom-to-cursor is a different gesture and would need the pointer
// position; it is deliberately not what the wheel does here.)
export function zoomBy(view, factor) {
  return clampView({ ...view, zoom: view.zoom * factor });
}

// jump to pixel and region zoom: centre a normalized point without disturbing the zoom.
export const centerOn = (view, cx, cy) => clampView({ ...view, cx, cy });

// A pixel's normalized centre. `+ 0.5` targets the middle of the pixel rather
// than its top-left corner, so centring on pixel 0 of a 2-px image lands at
// 0.25 — inside pixel 0 — instead of on the image edge.
export const normalizedOfPixel = (x, y, natural) =>
  ({ cx: (x + 0.5) / natural.w, cy: (y + 0.5) / natural.h });

// The inverse, for display only. The probe endpoint does its own mapping
// server-side: it differs per stream, and two spellings would drift.
export const pixelOfNormalized = (cx, cy, natural) => ({
  x: Math.min(natural.w - 1, Math.max(0, Math.floor(cx * natural.w))),
  y: Math.min(natural.h - 1, Math.max(0, Math.floor(cy * natural.h))),
});

// --- where the image actually IS inside its element ------------------------
//
// `object-fit: contain` changes how the replaced content is PAINTED inside the
// element's content box; it does not change the box. A grid tile's <img> is
// `inset: 0; width/height: 100%` inside a 4:3 well, so its bounding rect is the
// WELL, while the picture is letterboxed inside that rect for any stream whose
// aspect is not 4:3. Mapping a pointer against the element rect therefore
// answers with the wrong pixel, increasingly wrong toward the edges, and clamps
// instead of saying "outside the image". Everything that maps pointer -> pixel
// on a tile must go through here.
//
// The focus well does NOT need this (`.fwell img` is width/height:auto with
// max-width:none, so its element box IS the picture) — which is exactly why
// focusPixel was right and pixelAt was not.
export function containRect(elRect, natural) {
  if (!natural.w || !natural.h || !elRect.width || !elRect.height)
    return { left: elRect.left, top: elRect.top,
             width: elRect.width, height: elRect.height };
  const s = Math.min(elRect.width / natural.w, elRect.height / natural.h);
  const width = natural.w * s, height = natural.h * s;
  return { left: elRect.left + (elRect.width - width) / 2,
           top: elRect.top + (elRect.height - height) / 2, width, height };
}

// Normalized image coordinates of a client point. May fall OUTSIDE 0..1 — the
// caller decides whether that is a clamp (a tile well, where the pointer is
// still over the tile) or a reject (a probe, where inventing a pixel is worse
// than saying nothing).
export const normalizedAt = (clientX, clientY, rect) =>
  ({ u: (clientX - rect.left) / rect.width,
     v: (clientY - rect.top) / rect.height });

export const insideImage = (n) =>
  n.u >= 0 && n.u < 1 && n.v >= 0 && n.v < 1;

// region zoom: a dragged box becomes a view. The region is in normalized image
// coordinates; `content` is the picture's CURRENT on-screen size and `well` the
// box it has to fill. Contain, not cover — the whole selection stays visible.
export function zoomToRegion(view, region, content, well) {
  const u0 = Math.min(region.u0, region.u1), u1 = Math.max(region.u0, region.u1);
  const v0 = Math.min(region.v0, region.v1), v1 = Math.max(region.v0, region.v1);
  const du = u1 - u0, dv = v1 - v0;
  if (!(du > 0) || !(dv > 0)) return view;          // a click, not a drag
  const factor = Math.min(well.width / (du * content.width),
                          well.height / (dv * content.height));
  return clampView({ zoom: view.zoom * factor,
                     cx: (u0 + u1) / 2, cy: (v0 + v1) / 2 });
}

// jump to pixel: a typed coordinate. Entered in STREAM PIXELS — that is what the
// readout prints, so it is what a user types back — and converted to
// normalized space by the caller, so one probe carries across streams of
// different resolutions without a second concept.
//
// REFUSES rather than clamps. A clamped coordinate is a wrong answer that looks
// like a right one: you asked about pixel 5000 and got told about pixel 1919
// without being told that is what happened.
export function parsePixel(xs, ys, natural) {
  if (!natural || !natural.w || !natural.h)
    return { error: "no frame loaded for this stream yet" };
  const one = (raw, hi, name) => {
    const t = String(raw ?? "").trim();
    if (!t) return { error: `${name} is empty` };
    if (!/^-?\d+$/.test(t)) return { error: `${name} must be a whole number` };
    const v = Number(t);
    if (v < 0 || v >= hi)
      return { error: `${name} must be between 0 and ${hi - 1}` };
    return { value: v };
  };
  const x = one(xs, natural.w, "x"), y = one(ys, natural.h, "y");
  if (x.error) return x;
  if (y.error) return y;
  return { x: x.value, y: y.value };
}
