// Decision-bearing invariants that live across module boundaries, checked at
// the source level because the modules they live in touch `document` at import
// time. Each one pins a decision that a later edit would otherwise undo
// silently.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) =>
  readFileSync(new URL(`../../src/rsviewer/frontend/${rel}`, import.meta.url),
               "utf8");

test("export scope walks LOAD order, never tile order (tile drag)", () => {
  // The load-bearing reason tile order is client-side: arranging your screen
  // must never reorder your export. If scopeFor ever reads the display order,
  // that promise is gone and nothing else would notice.
  const src = read("js/ui/overlays.js");
  const from = src.indexOf("function scopeFor(");
  assert.notEqual(from, -1, "scopeFor not found");
  const body = src.slice(from, src.indexOf("\n}", from));
  assert.ok(!/displayOrder|orderedStreams/.test(body),
            "scopeFor must not use the display order");
  assert.match(body, /st\.session\.streams/);
});

test("nextExisting is retired, not merely unbound (stream stepping)", () => {
  const t = read("js/ui/transport.js");
  assert.ok(!/nextExisting/.test(t), "transport.js still defines nextExisting");
  assert.ok(!/nextExisting/.test(read("js/keymap.js")));
  assert.ok(!/nextExisting/.test(read("js/bindings.js")));
});

test("the tile order has exactly one definition (plan Task 1.1)", () => {
  // Four call sites used to filter session.streams on `enabled` inline. Any
  // new one is a fifth spelling that will drift.
  const inline = /streams\s*\.?\s*\.filter\(\s*\(?\s*\w+\s*\)?\s*=>[^)]*states\[[^\]]+\]\??\.enabled/g;
  for (const f of ["js/ui/grid.js", "js/ui/focus.js", "js/keymap.js"]) {
    const hits = read(f).match(inline) ?? [];
    assert.deepEqual(hits, [], `${f} filters on enabled inline: ${hits}`);
  }
});

test("the focus view is NOT reset on a stream switch (region zoom)", () => {
  const src = read("js/ui/focus.js");
  const from = src.indexOf("if (builtSid !== s.id)");
  assert.notEqual(from, -1);
  const block = src.slice(from, from + 700);
  assert.ok(!/Object\.assign\(view/.test(block),
            "the per-stream rebuild resets the view again");
  assert.ok(!/view\s*=\s*\{\s*\.\.\.DEFAULT_VIEW\s*\}/.test(block),
            "the per-stream rebuild resets the view again");
});

test("focus pan/zoom goes through viewmath, not inline arithmetic", () => {
  const src = read("js/ui/focus.js");
  assert.match(src, /panBy\(/);
  assert.match(src, /zoomBy\(/);
  assert.match(src, /transformFor\(/);
  // the old CSS-pixel pan state would silently un-do region zoom
  assert.ok(!/view\.x|view\.y/.test(src), "focus.js still stores a pixel pan");
});

test("the tile pixel probe maps against the PICTURE, not the element box", () => {
  // The letterbox defect: `.well img` is inset:0/100% inside a 4:3 well with
  // object-fit:contain, so its bounding rect is the well and the picture sits
  // inside it. Mapping against the raw rect answers with a pixel that was
  // never under the pointer on any stream that is not 4:3.
  const src = read("js/ui/grid.js");
  const from = src.indexOf("export function pixelAt(");
  assert.notEqual(from, -1);
  const body = src.slice(from, src.indexOf("\n}", from));
  assert.match(body, /containRect\(/);
  assert.match(body, /insideImage\(/);
  assert.ok(!/\.width \* img\.naturalWidth/.test(body),
            "pixelAt is back to mapping against the element box");
});

test("a tile's transform is built from the WELL, not from the image", () => {
  // Reading the base size off the <img> would feed the transform its own
  // output, and the zoom would compound on every render.
  const src = read("js/ui/grid.js");
  const from = src.indexOf("function applyTileView(");
  assert.notEqual(from, -1);
  const body = src.slice(from, src.indexOf("\n}", from));
  assert.match(body, /querySelector\("\.well"\)\.getBoundingClientRect\(\)/);
});

test("probes are never driven by hover (pinned probes)", () => {
  // A hover-driven cross-frame window would re-fetch N frames x M streams on
  // every mouse move — the one shape that cannot work, and the reason probes
  // are pinned and explicitly activated.
  const src = read("js/ui/probepanel.js");
  const from = src.indexOf("export function maybeFetchProbes(");
  assert.notEqual(from, -1);
  const body = src.slice(from, src.indexOf("\n}", from));
  assert.ok(!/state\.hover|st\.hover/.test(body),
            "the probe fetch reads the hover state");
  assert.match(body, /if \(st\.playing\) return;/);   // same rule as prefetch
  assert.match(body, /lastSig/);                      // memoized on the request
});

test("the client's probe bound mirrors the server's refusal", () => {
  // Two numbers that must agree: the UI advertises the widest window it can
  // ask for, and the server refuses anything past it. A drift means either a
  // window the user cannot use or a refusal they cannot predict.
  const js = read("js/probes.js");
  const py = readFileSync(new URL(
    "../../src/rsviewer/server/routes_frames.py", import.meta.url), "utf8");
  const jsMax = /MAX_DECODES = (\d+)/.exec(js)[1];
  const pyMax = /PROBE_MAX_DECODES = (\d+)/.exec(py)[1];
  assert.equal(jsMax, pyMax);
  assert.equal(/MAX_POINTS = (\d+)/.exec(js)[1],
               /PROBE_MAX_POINTS = (\d+)/.exec(py)[1]);
});

test("levels replaced the pins, it does not sit beside them (the levels op list)", () => {
  // Two ways to say one mapping was the thing this removed. manual_clim and
  // norm_mode "manual" must be gone from the client entirely, or a stream can
  // still be windowed two ways and the user has to know which won.
  // comments stripped: the word survives in the note explaining WHY it went,
  // and a test that cannot tell a comment from code is a test nobody trusts
  const code = (f) => read(f).replace(/\/\/[^\n]*/g, "");
  for (const f of ["js/ui/inspector.js", "js/ui/focus.js", "js/ui/grid.js",
                   "js/keymap.js"]) {
    const src = code(f);
    assert.ok(!/manual_clim/.test(src), `${f} still uses manual_clim`);
    assert.ok(!/"manual"/.test(src), `${f} still offers norm_mode "manual"`);
  }
});

test("an ordinary image now gets color controls (the levels op list)", () => {
  // Before this an rgb stream got NO color section at all: `controls === "rgb"
  // ? "" : ...`. A regression to that shape silently takes the feature away
  // from exactly the streams it was built for.
  const src = read("js/ui/inspector.js");
  assert.ok(!/controls === "rgb" \? "" :/.test(src),
            "the color section is hidden for rgb streams again");
  assert.match(src, /levelsSections/);
});

test("the histogram is fetched, never computed in the browser", () => {
  // The frontend brief's hard constraint 2 names a browser-computed histogram
  // by example. The server sends counts; this draws them.
  const src = read("js/ui/inspector.js");
  const from = src.indexOf("function drawHistogram(");
  assert.notEqual(from, -1);
  const body = src.slice(from, src.indexOf("\nexport function renderInspector",
                                           from));
  assert.match(body, /api\.histogram\(/);
  assert.ok(!/naturalWidth|getImageData|createImageBitmap/.test(body),
            "drawHistogram reads pixels itself");
  assert.match(body, /histoCache/);      // memoized: renders run at fps
});

test("prefetch follows DRAWN tiles, not enabled streams (split panes)", () => {
  // The one line panes had to change. A collapsed pane's streams stay enabled
  // and stay on the timeline, but they have no tile — and a prefetch still
  // following `enabled` would decode their whole window into the RAM cache,
  // server-side, forever, for something nobody is looking at.
  const src = read("js/ui/grid.js");
  const from = src.indexOf("export function schedulePrefetch(");
  assert.notEqual(from, -1);
  const body = src.slice(from, src.indexOf("\n}", src.indexOf("prefetched.size",
                                                              from)));
  assert.match(body, /drawnSids\(/);
  assert.ok(!/tilesOf\(state\)\.filter\(\(s\) => !s\.error\)\s*;/.test(body),
            "prefetch is back on the enabled set");
});

test("panes never reach the server (split panes)", () => {
  // Panes are a display convenience. If pane handling ever patched a stream,
  // arranging your screen would move the shared timeline — /api/timeline
  // unions the keys of ENABLED streams.
  const panes = read("js/panes.js");
  assert.ok(!/api\.|fetch\(/.test(panes), "panes.js talks to the server");
  const src = read("js/ui/grid.js");
  for (const marker of ["data-pane-collapse", "data-pane-close", "data-split"]) {
    const at = src.indexOf(marker, src.indexOf("gridRoot.addEventListener"));
    if (at === -1) continue;
    const around = src.slice(at - 400, at + 800);
    assert.ok(!/patchStream|api\.patch/.test(around),
              `${marker} handling patches the server`);
  }
});

test("a pane's tiles come from the ONE display order", () => {
  // panes filter the order; they do not invent one, or a dragged arrangement
  // would mean something different inside a pane than outside it
  const src = read("js/ui/grid.js");
  assert.match(src, /paneSids\(order, st\.settings, p\.id, panes\)/);
});

test("the transport's third row is gone (condensed transport, option A)", () => {
  // Its hint text was already the `?` sheet's job — and since the keys became rebindable the
  // sheet renders from the binding table, so it is the ONLY place that stays
  // right after a rebind. A hint line re-added here would go stale silently.
  const src = read("js/ui/transport.js");
  assert.ok(!/t-row3/.test(src), "transport.js still builds a third row");
  assert.ok(!/class="hints"/.test(src), "the static hint line is back");
});

test("key mode and snap have exactly ONE home (condensed transport, option C)", () => {
  const chips = read("js/ui/modechips.js");
  assert.match(chips, /data-mode=/);
  assert.match(chips, /data-snap=/);
  for (const f of ["js/ui/transport.js", "js/ui/grid.js", "js/ui/focus.js"])
    assert.ok(!/data-mode="|data-snap="/.test(read(f)),
              `${f} builds its own copy of the mode chips`);
});

test("the status line is built once per MODE, not per render (condensed transport, option C)", () => {
  // Focus mode used to rewrite the whole strip whenever the readout changed.
  // With controls in that strip, a rebuild between mousedown and mouseup
  // destroys the control the click was travelling toward — S1, exactly.
  const focus = read("js/ui/focus.js");
  const from = focus.indexOf("export function renderFocus(");
  const body = focus.slice(from, focus.indexOf("\n}", from));
  assert.ok(!/strip\.innerHTML\s*=/.test(body),
            "renderFocus rewrites the whole strip again");
  assert.match(body, /ensureStrip\(/);
  const grid = read("js/ui/grid.js");
  assert.match(grid, /el\.dataset\.stripMode === mode/);
});

test("every build-once guard checks the DOM, not just its flag", () => {
  // Learned three times now: renderToolbar (2026-08-17), ensureStrip, and
  // ensurePanes (owner report 2026-09-01 — focus wiped the panes and the
  // marker survived, so the grid came back empty and stayed empty). Focus mode
  // wipes #grid and #grid-toolbar wholesale; any guard that trusts a flag or a
  // dataset marker alone will claim a skeleton that is no longer there.
  const src = read("js/ui/grid.js");
  for (const [name, needle] of [
    ["ensurePanes", "panesNeedBuild(grid.dataset.panes"],
    ["ensureStrip", 'el.dataset.stripMode === mode && el.querySelector('],
    ["renderToolbar", '!toolbarBuilt || !el.querySelector("#g-counter")'],
  ]) assert.ok(src.includes(needle), `${name} no longer consults the DOM`);
});

test("the focus builder clears the marker for what it destroys", () => {
  const src = read("js/ui/focus.js");
  const from = src.indexOf("function buildFocus(");
  const body = src.slice(from, src.indexOf("grid.appendChild(f);", from));
  assert.match(body, /grid\.innerHTML = ""/);
  assert.match(body, /delete grid\.dataset\.panes/);
});

test("the readout reports the frame its VALUE came from (#2)", () => {
  // It recomputed the frame live from the cursor while the value stayed at
  // whatever was read on hover, so scrubbing with the pointer parked showed
  // the NEW frame's number beside the OLD frame's value — a wrong reading
  // that looked authoritative (owner report 2026-09-01).
  const src = read("js/ui/inspector.js");
  const from = src.indexOf("export function hoverParts(");
  const body = src.slice(from, src.indexOf("\n}", from));
  assert.match(body, /const hk = h\.k \?\?/,
               "hoverParts recomputes the frame instead of reporting h.k");
});

test("the readout is re-read when the frame under it moves (#2)", () => {
  const src = read("js/ui/inspector.js");
  assert.match(src, /export function refreshHover\(/);
  // it must run BEFORE the focused-input guard, or the readout goes stale
  // for as long as the pointer sits in one of the rail's inputs
  const ri = src.indexOf("export function renderInspector(");
  const guard = src.indexOf("document.activeElement", ri);
  const call = src.indexOf("refreshHover(st)", ri);
  assert.ok(call !== -1 && call < guard,
            "refreshHover runs after the focused-input guard");
  // and every capture point records the frame it read at
  for (const f of ["js/ui/grid.js", "js/ui/focus.js", "js/ui/inspector.js"])
    assert.match(read(f), /hover: \{[^}]*\bk\b/s,
                 `${f} stores a hover without the frame it was read at`);
});

test("the view reset sits next to the zoom controls and is labelled (#1)", () => {
  // Owner 2026-09-01: "not discoverable next to the controls I was already
  // using" — a bare glyph in the fit group read as a fourth fit mode.
  const src = read("js/ui/grid.js");
  const bar = src.slice(src.indexOf('<span class="fit">'),
                        src.indexOf("</span>`;", src.indexOf('<span class="fit">')));
  const order = ["data-split", "data-linkzoom", "data-regionreset"]
    .map((a) => bar.indexOf(a));
  assert.ok(order.every((i) => i !== -1), "a toolbar control went missing");
  assert.deepEqual(order, [...order].sort((a, b) => a - b),
                   "reset must follow split and link, not sit between them");
  assert.match(bar, /data-regionreset[\s\S]*?>⤢ reset view</,
               "the reset lost its text label");
});

test("a zoomed tile carries its own way back (#1)", () => {
  const src = read("js/ui/grid.js");
  assert.match(src, /data-unzoom/);
  assert.match(src, /clearTileView\(s\.id\)/);
  // and it must not also select the tile underneath it
  assert.match(src, /data-unzoom\]"\)\.addEventListener\("click", \(ev\) => \{\s*ev\.stopPropagation\(\)/);
});

test("the probe panel sits above Levels in the rail (owner 2026-09-01)", () => {
  // It was the LAST section, under Treat-as, Stream, Levels, Colormap, No-hit
  // and the readout — so turning probes on changed something below the fold,
  // which is most of why it looked like nothing happened.
  const src = read("js/ui/inspector.js");
  const order = ["readoutSection(st, sid)", "probeSection(st)",
                 'controls === "polarity"', "treatAs", "infoBlock"]
    .map((m) => src.lastIndexOf("${" + m));
  assert.ok(order.every((i) => i !== -1), "a rail section went missing");
  assert.deepEqual(order, [...order].sort((a, b) => a - b),
                   "readout and probes must render before Levels");
});

test("add from readout is disabled when there is nothing to add", () => {
  // A control that does nothing and says nothing was the defect; the codebase
  // already says "a dead-looking button beats a live one that does nothing".
  const src = read("js/ui/probepanel.js");
  assert.match(src, /const ready = typeof st\.hover\?\.u === "number"/);
  assert.match(src, /data-probe-add\s*\n?\s*\$\{ready \? "" : "disabled"\}/);
});

test("copy and CSV render the SAME table the rail shows", () => {
  // Two computations of one table would drift, and the drift would be a file
  // that disagrees with the screen without either looking wrong.
  const src = read("js/ui/probepanel.js");
  assert.match(src, /export function probeRows\(/);
  assert.match(src, /export function probeCsv\(/);
  const csvFrom = src.indexOf("export function probeCsv(");
  const body = src.slice(csvFrom, src.indexOf("\n}", csvFrom));
  assert.match(body, /probeRows\(st, i\)/);
  // and the on-screen table is built from it too
  const tblFrom = src.indexOf("function probeTable(");
  assert.ok(tblFrom > -1);
  // the wide sheet renders from the same function
  assert.match(read("js/ui/overlays.js"), /probeRows\(st, i\)/);
});

test("a gap exports as empty, never as a value from another frame", () => {
  const src = read("js/ui/probepanel.js");
  const from = src.indexOf("export function probeRows(");
  const body = src.slice(from, src.indexOf("\n}", src.indexOf("return { head, rows }", from)));
  assert.match(body, /return at \? cellText\(at\[probeIdx\]\) : "";/);
});

// The cut-in-half view bug. Source-level, so it pins the two rules and nothing more — only a
// browser shows the layout they produce (scripts/browser-check).
const cssRule = (css, selector) => {
  const m = css.match(new RegExp(
    `(?:^|\\n)${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`));
  assert.ok(m, `no rule for ${selector}`);
  return m[1];
};

test("the single view grows to fill #grid's flex row (the cut-in-half view bug)", () => {
  // #grid is a flex ROW (split panes); without grow the focus pane sized to
  // the filmstrip and left the rest of the grid blank.
  const css = read("app.css");
  assert.match(cssRule(css, "#grid"), /display:\s*flex/);
  const focus = cssRule(css, ".focus");
  assert.match(focus, /flex:\s*1\b/, ".focus must grow in #grid's row");
  assert.match(focus, /min-width:\s*0/, ".focus must shrink below its strip");
});

test("the focus image is centred without auto margins (the cut-in-half view bug)", () => {
  // `inset:0; margin:auto` pins an image wider than the well to its left
  // edge; the fit transform then scales it about the wrong centre.
  const img = cssRule(read("app.css"), ".fwell img");
  assert.ok(!/margin:\s*auto/.test(img), "auto margins are back");
  assert.match(img, /left:\s*50%/);
  assert.match(img, /top:\s*50%/);
  assert.match(img, /translate:\s*-50%\s+-50%/);
});
