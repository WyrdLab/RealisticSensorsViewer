import { test } from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_VIEW, ZOOM_MAX, ZOOM_MIN, centerOn, clampView, containRect,
  insideImage, normalizedAt, normalizedOfPixel, panBy, parsePixel,
  pixelOfNormalized,
  transformFor, zoomBy, zoomToRegion,
} from "../../src/rsviewer/frontend/js/viewmath.js";

const SMALL = { w: 640, h: 480 };
const BIG = { w: 1920, h: 1080 };
const close = (a, b, eps = 1e-9) =>
  assert.ok(Math.abs(a - b) < eps, `${a} !== ${b}`);

test("the default view is exactly the old centred transform", () => {
  const t = transformFor(DEFAULT_VIEW, SMALL, 2);
  assert.equal(t.tx, 0);
  assert.equal(t.ty, 0);
  assert.equal(t.scale, 2);
});

test("a centred point stays centred at any resolution or fit", () => {
  // the property that makes the view portable between streams: nothing here
  // takes the well size, so a divider drag or a stream switch cannot move it
  for (const nat of [SMALL, BIG])
    for (const fit of [0.3, 1, 4]) {
      const t = transformFor({ zoom: 3, cx: 0.5, cy: 0.5 }, nat, fit);
      assert.equal(t.tx, 0);
      assert.equal(t.ty, 0);
    }
});

test("an off-centre point translates by its offset from the image centre", () => {
  const t = transformFor({ zoom: 1, cx: 1, cy: 0.5 }, SMALL, 2);
  close(t.tx, -0.5 * 640 * 2);       // right edge held at the well centre
  close(t.ty, 0);
});

test("a pan and its inverse return the same view", () => {
  const start = { zoom: 4, cx: 0.5, cy: 0.5 };
  const there = panBy(start, 37, -19, SMALL, 1.5);
  const back = panBy(there, -37, 19, SMALL, 1.5);
  close(back.cx, start.cx);
  close(back.cy, start.cy);
  assert.notEqual(there.cx, start.cx);     // it really moved
});

test("panning cannot fling the image out of the well", () => {
  const v = panBy({ zoom: 1, cx: 0.5, cy: 0.5 }, 1e6, 1e6, SMALL, 1);
  assert.equal(v.cx, 0);
  assert.equal(v.cy, 0);
  assert.ok(v.cx >= 0 && v.cx <= 1 && v.cy >= 0 && v.cy <= 1);
});

test("zoom clamps at both ends and holds the centre", () => {
  const v = { zoom: 1, cx: 0.2, cy: 0.8 };
  assert.equal(zoomBy(v, 1e6).zoom, ZOOM_MAX);
  assert.equal(zoomBy(v, 1e-6).zoom, ZOOM_MIN);
  assert.equal(zoomBy(v, 2).cx, 0.2);       // the point you keep looking at
  assert.equal(zoomBy(v, 2).cy, 0.8);
});

test("carrying a view to another resolution keeps what you were looking at", () => {
  // region zoom: the whole point. Same normalized point, same zoom factor, and
  // the transform differs only by the pixel dimensions it is expressed in.
  const v = { zoom: 3, cx: 0.25, cy: 0.75 };
  const a = transformFor(v, SMALL, 1);
  const b = transformFor(v, BIG, 1);
  close(a.tx / (SMALL.w * 3), b.tx / (BIG.w * 3));
  assert.equal(a.scale, b.scale);
});

test("centring on a pixel targets the middle of that pixel", () => {
  // pixel 0 of a 2px image is the LEFT HALF, so its centre is 0.25 — not 0,
  // which is the image edge and would put half the well outside the image
  assert.deepEqual(normalizedOfPixel(0, 0, { w: 2, h: 2 }),
                   { cx: 0.25, cy: 0.25 });
  assert.deepEqual(normalizedOfPixel(1, 1, { w: 2, h: 2 }),
                   { cx: 0.75, cy: 0.75 });
});

test("pixel and normalized round-trip, and the edges stay in range", () => {
  for (const [x, y] of [[0, 0], [319, 240], [639, 479]]) {
    const n = normalizedOfPixel(x, y, SMALL);
    assert.deepEqual(pixelOfNormalized(n.cx, n.cy, SMALL), { x, y });
  }
  assert.deepEqual(pixelOfNormalized(1, 1, SMALL), { x: 639, y: 479 });
  assert.deepEqual(pixelOfNormalized(0, 0, SMALL), { x: 0, y: 0 });
  assert.deepEqual(pixelOfNormalized(-9, 9, SMALL), { x: 0, y: 479 });
});

test("centerOn keeps the zoom and clamps the point", () => {
  assert.deepEqual(centerOn({ zoom: 5, cx: 0.5, cy: 0.5 }, 0.1, 2),
                   { zoom: 5, cx: 0.1, cy: 1 });
  assert.deepEqual(clampView({ zoom: 100, cx: -1, cy: 0.5 }),
                   { zoom: ZOOM_MAX, cx: 0, cy: 0.5 });
});

// --- object-fit: contain, and the pixel mapping that depends on it ----------

test("containRect finds the letterboxed picture inside a 4:3 tile well", () => {
  const well = { left: 0, top: 0, width: 400, height: 300 };   // 4:3
  const c = containRect(well, { w: 1920, h: 1080 });           // 16:9
  assert.equal(c.width, 400);                 // width-bound
  assert.equal(c.height, 225);
  assert.equal(c.left, 0);
  assert.equal(c.top, 37.5);                  // letterboxed top and bottom
});

test("mapping against the ELEMENT box instead of the picture is wrong", () => {
  // the pre-existing tile defect, stated as arithmetic: the vertical centre
  // agrees by luck, everything else does not
  const well = { left: 0, top: 0, width: 400, height: 300 };
  const nat = { w: 1920, h: 1080 };
  const c = containRect(well, nat);
  const elementBox = normalizedAt(200, 20, well).v;      // the old formula
  const picture = normalizedAt(200, 20, c).v;            // the right one
  assert.ok(Math.abs(elementBox - picture) > 0.1,
            `${elementBox} vs ${picture}`);
  assert.ok(!insideImage({ u: 0.5, v: picture }),        // above the picture
            "a point in the letterbox is not in the image");
  assert.equal(normalizedAt(200, 150, c).v, 0.5);        // centre still agrees
});

test("a matching aspect needs no letterbox and changes nothing", () => {
  const well = { left: 0, top: 0, width: 400, height: 300 };
  const c = containRect(well, { w: 640, h: 480 });
  assert.deepEqual([c.left, c.top, c.width, c.height], [0, 0, 400, 300]);
});

test("containRect degrades to the element box before the image is known", () => {
  const well = { left: 3, top: 5, width: 400, height: 300 };
  const c = containRect(well, { w: 0, h: 0 });
  assert.deepEqual([c.left, c.top, c.width, c.height], [3, 5, 400, 300]);
});

test("a dragged region becomes a view centred on it", () => {
  const content = { width: 400, height: 300 };
  const well = { width: 400, height: 300 };
  const v = zoomToRegion(DEFAULT_VIEW,
                         { u0: 0.25, v0: 0.25, u1: 0.75, v1: 0.75 },
                         content, well);
  assert.equal(v.cx, 0.5);
  assert.equal(v.cy, 0.5);
  assert.equal(v.zoom, 2);              // half the image fills the well
});

test("a region drawn backwards works the same as one drawn forwards", () => {
  const content = { width: 400, height: 300 }, well = content;
  const a = zoomToRegion(DEFAULT_VIEW, { u0: .2, v0: .2, u1: .6, v1: .6 },
                         content, well);
  const b = zoomToRegion(DEFAULT_VIEW, { u0: .6, v0: .6, u1: .2, v1: .2 },
                         content, well);
  assert.deepEqual(a, b);
});

test("a region CONTAINS: the whole selection stays visible", () => {
  // a wide selection in a square well must not be cropped to fill it
  const v = zoomToRegion(DEFAULT_VIEW, { u0: 0, v0: .4, u1: 1, v1: .6 },
                         { width: 400, height: 400 }, { width: 400, height: 400 });
  assert.equal(v.zoom, 1);              // width-bound, not height-bound
});

test("a click is not a region and leaves the view alone", () => {
  const v = { zoom: 3, cx: .1, cy: .9 };
  assert.deepEqual(zoomToRegion(v, { u0: .5, v0: .5, u1: .5, v1: .5 },
                                { width: 400, height: 300 },
                                { width: 400, height: 300 }), v);
});

// --- jump to pixel: a typed coordinate -----------------------------------------

test("a valid coordinate parses to a pixel", () => {
  assert.deepEqual(parsePixel("10", "20", SMALL), { x: 10, y: 20 });
  assert.deepEqual(parsePixel(" 0 ", "479", SMALL), { x: 0, y: 479 });
});

test("an out-of-range coordinate is REFUSED, never clamped", () => {
  // a clamp is a wrong answer that looks like a right one
  const r = parsePixel("5000", "10", SMALL);
  assert.ok(r.error.includes("between 0 and 639"), r.error);
  assert.equal(r.x, undefined);
  assert.ok(parsePixel("10", "480", SMALL).error.includes("479"));
  assert.ok(parsePixel("-1", "10", SMALL).error);
});

test("junk in a coordinate names the field that is wrong", () => {
  assert.match(parsePixel("", "1", SMALL).error, /^x /);
  assert.match(parsePixel("1", "", SMALL).error, /^y /);
  assert.match(parsePixel("1.5", "1", SMALL).error, /whole number/);
  assert.match(parsePixel("12px", "1", SMALL).error, /whole number/);
});

test("a coordinate cannot be checked before the frame is known", () => {
  assert.match(parsePixel("1", "1", { w: 0, h: 0 }).error, /no frame/);
  assert.match(parsePixel("1", "1", null).error, /no frame/);
});
