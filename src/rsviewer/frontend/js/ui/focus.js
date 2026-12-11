import { api } from "../api.js";
import { currentKey, state, streamById, update } from "../state.js";
import { esc, wheelSteps } from "../util.js";
import { ensureStrip, resolveKey, stripReadout } from "./grid.js";
import { clearClickNormalize, clickNormalize } from "./inspector.js";
import { saveSetting } from "./overlays.js";
import { stepStream, tileIds, tilesOf } from "../order.js";
import { DEFAULT_VIEW, centerOn, panBy, transformFor, zoomBy }
  from "../viewmath.js";

// The focus view (client view state). D20: `zoom` is a factor ON TOP of
// `fitScale`, the contain-fit of the image in the well — 1 means "fitted", not
// "1 device pixel per source pixel". region zoom: the PAN is now the normalized
// image point held at the well centre rather than a CSS-pixel offset, which is
// what lets the view survive a stream switch to a different resolution. All
// the arithmetic lives in viewmath.js and is tested there.
let view = { ...DEFAULT_VIEW };
let fitScale = 1;
let builtSid = null;
let stripWheel = 0;      // stream stepping wheel accumulator (util.wheelSteps)
let ro = null;                          // well ResizeObserver (D20 refit)

export function teardownFocus() {
  const f = document.querySelector("#grid .focus");
  if (f) {
    f.remove();
    document.getElementById("grid-toolbar").innerHTML = "";
    const strip = document.getElementById("grid-strip");
    strip.textContent = "";
    delete strip.dataset.stripMode;   // Z1: a re-entered focus must re-render
  }
  ro?.disconnect();
  ro = null;
  builtSid = null;
}

export function renderFocus(st) {
  const s = streamById(st.focusedSid);
  if (!s) { update({ focusedSid: null }); return; }
  if (builtSid !== s.id) {              // build ONCE per focused stream
    teardownFocus();
    // region zoom: the view is NOT reset here any more — that reset is what
    // threw the zoom away on every stream switch. `fitScale` is left alone
    // too: computeFit() re-runs on the new image's load, and holding the old
    // scale until then beats snapping to 1 and flashing.
    buildFocus(s);
    builtSid = s.id;
  }
  // Z1 (wave 4): the strip is the readout's always-visible home in BOTH
  // modes — here it shares the line with the escape hint (finding 10b).
  // the condensed transport: built once per mode rather than rewritten on every hover, which
  // is what lets the mode chips live in it without being replaced under the
  // pointer (S1).
  const strip = document.getElementById("grid-strip");
  ensureStrip(strip, "focus",
              `<span class="fexit">focus — Esc returns</span>`);
  stripReadout(strip, st);
  updateFocus(st, s);                   // every render: mutate in place
}

function buildFocus(s) {
  const tb = document.getElementById("grid-toolbar");
  tb.innerHTML = `<button class="btn btn-ghost" id="backgrid">← back to grid</button>
    <b>${esc(s.name)}</b> <span class="tag tag-neutral">${esc(s.kind ?? "bare")}</span>
    <button class="btn btn-ghost" id="striporient"
      title="move the filmstrip (bottom / right)"></button>
    <button class="btn btn-ghost meta" id="f-zoominfo"
      style="margin-left:auto" title="back to fitted"></button>`;
  tb.querySelector("#backgrid").addEventListener("click",
    () => update({ focusedSid: null }));
  tb.querySelector("#f-zoominfo").addEventListener("click", resetFocusView);
  tb.querySelector("#striporient").addEventListener("click", () =>
    saveSetting({ focusStrip:
      (state.settings?.focusStrip ?? "bottom") === "bottom" ? "right" : "bottom" }));
  const grid = document.getElementById("grid");
  grid.innerHTML = "";
  // split panes: this wipe destroys the pane elements, so the marker that says
  // they exist has to go with them. ensurePanes checks the DOM as well and
  // would recover without this — but a wiper that leaves a marker claiming the
  // opposite is the bug itself, not just its symptom.
  delete grid.dataset.panes;
  grid.classList.remove("multi");
  const f = document.createElement("div");
  f.className = "focus";
  // D20: well + caption are ONE pane so the divider has a single thing to
  // resize against, whichever way the strip is turned.
  f.innerHTML = `
    <div class="fmain">
      <div class="fwell" id="fwell">
        <img id="fimg" draggable="false" hidden>
        <div class="note" id="fnote" hidden></div>
        <div class="cross-h" id="ch" hidden></div>
        <div class="cross-v" id="cv" hidden></div>
        <div class="chip" id="chip" hidden></div>
      </div>
      <div class="fcaption" id="fcaption"></div>
    </div>
    <div class="fdiv" id="fdiv" title="drag to resize the filmstrip"></div>
    <div class="filmstrip" id="strip"></div>`;
  grid.appendChild(f);
  // finding 10b's escape hint now rides the per-render strip line (Z1)
  wireWell(f.querySelector("#fwell"));
  wireDivider(f.querySelector("#fdiv"), f);
  // D20: the fit is recomputed whenever either input changes — the image
  // (a new frame or a new stream) or the well (divider drag, orientation
  // flip, window resize).
  f.querySelector("#fimg").addEventListener("load", computeFit);
  ro = new ResizeObserver(computeFit);
  ro.observe(f.querySelector("#fwell"));
  const strip = f.querySelector("#strip");
  strip.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-sid]");        // delegation: survives
    // D22: switching streams from the filmstrip SELECTS the new one, so the
    // inspector follows the single view. The strip only ever lists ENABLED
    // streams, so refreshSession's selected-prune cannot drop this sid.
    if (b) update({ focusedSid: b.dataset.sid,        // child rebuilds
                    selected: [b.dataset.sid] });
  });
  // stream stepping: scrolling the filmstrip walks the STREAMS. Additive and
  // collision-free — the zoom wheel is bound to #fwell alone, and this strip
  // had no wheel handler at all. preventDefault so the strip does not also
  // scroll under the gesture that is already changing the stream.
  strip.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const r = wheelSteps(stripWheel, ev);
    stripWheel = r.rest;
    if (!r.steps) return;
    const next = stepStream(tileIds(state), state.focusedSid,
                            r.steps > 0 ? 1 : -1);
    if (next) update({ focusedSid: next, selected: [next] });
  }, { passive: false });
}

// D20: the image FITS the well by default, upscaling included — a 640×480
// stream used to sit postage-stamp-sized in the middle of a 1200 px well
// because `max-width:100%` can only ever shrink. The base scale is contain;
// the user's zoom multiplies it.
function computeFit() {
  const well = document.getElementById("fwell");
  const img = document.getElementById("fimg");
  if (!well || !img || !img.naturalWidth || !well.clientWidth) return;
  fitScale = Math.min(well.clientWidth / img.naturalWidth,
                      well.clientHeight / img.naturalHeight);
  applyTransform();
}

const naturalOf = (img) => ({ w: img?.naturalWidth ?? 0,
                              h: img?.naturalHeight ?? 0 });

function applyTransform() {
  const img = document.getElementById("fimg");
  if (img && img.naturalWidth) {
    const t = transformFor(view, naturalOf(img), fitScale);
    img.style.transform =
      `translate(${t.tx}px, ${t.ty}px) scale(${t.scale})`;
  }
  const zi = document.getElementById("f-zoominfo");
  if (zi) zi.textContent = `zoom ${Math.round(fitScale * view.zoom * 100)}%`
    // F8: zoom is multiplicative (×1.2 / ÷1.2), so a round trip lands at
    // 0.9999999999999998 — an exact === would drop the "(fit)" label there.
    + `${Math.abs(view.zoom - 1) < 1e-9 ? " (fit)" : ""}`
    + " · click to fit · Esc returns";
}

// The single view keeps its zoom across stream switches, so leaving and re-entering
// focus is no longer the way back to "fitted" — there has to be an explicit
// one, and the readout that shows the zoom is where a user looks for it.
// jump to pixel: put a normalized point at the centre of the single view. The zoom
// is untouched — jumping to a pixel is a "look here", not a "look closer".
export function centerFocusOn(cx, cy) {
  view = centerOn(view, cx, cy);
  applyTransform();
}

// The natural size of the focused frame, for the same validation as
// tileNatural — the focus well has its own <img>, outside the tiles map.
export function focusNatural() {
  const img = document.getElementById("fimg");
  return img?.naturalWidth ? { w: img.naturalWidth, h: img.naturalHeight }
                           : null;
}

export function resetFocusView() {
  view = { ...DEFAULT_VIEW };
  applyTransform();
}

// D20: drag the divider to resize the filmstrip. The size is written straight
// to the CSS variable during the drag (an event-driven presentation write —
// the same recorded exception as the crosshair) and SAVED once on release;
// a save per pointermove would hit localStorage at pointer rate.
// batch-2 review F4: the render path also writes --strip (from settings), and
// a render runs on every playback tick — so during a drag the two writers
// fought at fps rate and the strip jittered. The drag OWNS the variable while
// it lasts; the saved size takes over again on release.
let dragging = false;

function wireDivider(div, f) {
  div.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    div.setPointerCapture(ev.pointerId);
    const vertical = f.classList.contains("strip-right");
    const r = f.querySelector("#strip").getBoundingClientRect();
    const start = vertical ? r.width : r.height;
    const p0 = vertical ? ev.clientX : ev.clientY;
    let size = start;
    dragging = true;
    const move = (e) => {           // the strip is BELOW/RIGHT of the divider,
      const d = (vertical ? e.clientX : e.clientY) - p0;   // so pushing the
      size = Math.max(40, Math.min(400, start - d));       // divider at it
      f.style.setProperty("--strip", `${Math.round(size)}px`);  // shrinks it
    };
    // batch-2 review F5: a cancelled drag (pointercancel / capture stolen)
    // ends the same way MINUS the save — `size` is wherever the pointer got
    // to, and persisting an interrupted drag is not what the user asked for.
    // `up` unbinds `cancel` first, so the lostpointercapture that follows a
    // normal release cannot undo the save.
    const finish = (savePos) => {
      dragging = false;
      div.removeEventListener("pointermove", move);
      div.removeEventListener("pointerup", up);
      div.removeEventListener("pointercancel", cancel);
      div.removeEventListener("lostpointercapture", cancel);
      if (savePos) saveSetting({ focusStripSize: Math.round(size) });
    };
    const up = () => finish(true);
    const cancel = () => finish(false);
    div.addEventListener("pointermove", move);
    div.addEventListener("pointerup", up);
    div.addEventListener("pointercancel", cancel);
    div.addEventListener("lostpointercapture", cancel);
  });
}

function wireWell(well) {
  let last = 0;
  well.addEventListener("mousemove", async (ev) => {
    // Crosshair + chip POSITION are event-driven presentation writes — the
    // RECORDED exception to state->render (like actualFps): routing 60 Hz
    // cursor moves through the full render loop would hammer every
    // renderer. Chip CONTENT flows through update({hover}) -> updateChip.
    const wr = well.getBoundingClientRect();
    const ch = document.getElementById("ch"),
          cv = document.getElementById("cv"),
          chip = document.getElementById("chip");
    ch.hidden = cv.hidden = false;
    ch.style.top = `${ev.clientY - wr.top}px`;
    cv.style.left = `${ev.clientX - wr.left}px`;
    chip.style.left = `${ev.clientX - wr.left + 12}px`;
    chip.style.top = `${ev.clientY - wr.top + 12}px`;
    const img = document.getElementById("fimg");
    if (!img || img.hidden || !img.naturalWidth) return;
    const now = Date.now();
    if (now - last < 50) return;                      // 50 ms debounce
    last = now;
    const p = focusPixel(ev);
    if (!p) return;
    const res = await api.value(p.sid, p.k, p.x, p.y).catch(() => null);
    if (res) update({ hover: { sid: p.sid, k: p.k, x: p.x, y: p.y,
                               u: p.u, v: p.v, res } });
  });
  well.addEventListener("mouseleave", () => {
    for (const id of ["ch", "cv", "chip"])
      document.getElementById(id).hidden = true;
    update({ hover: null });
  });
  well.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    view = zoomBy(view, ev.deltaY < 0 ? 1.2 : 1 / 1.2);
    applyTransform();
  }, { passive: false });
  // D21: same pair as the tile wells. The focus well REJECTS out-of-image
  // coordinates rather than clamping (its image is letterboxed inside the
  // well), so the pixel math stays local here — matching wireWell's hover.
  well.addEventListener("click", (ev) => {
    if (!ev.altKey) return;
    const p = focusPixel(ev);
    if (p) clickNormalize(p.sid, p.k, p.x, p.y);
  });
  well.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    clearClickNormalize(state.focusedSid);
  });
  well.addEventListener("mousedown", (ev) => {
    if (ev.button !== 0 || ev.altKey) return;   // alt-drag is not a pan (D21)
    // INCREMENTAL now: the pan is stored in image units, so a drag has to be
    // integrated pointer-move by pointer-move rather than recomputed from a
    // fixed anchor. It also means the clamp cannot be escaped by dragging far
    // and coming back.
    let px = ev.clientX, py = ev.clientY;
    const move = (e) => {
      view = panBy(view, e.clientX - px, e.clientY - py,
                   naturalOf(document.getElementById("fimg")), fitScale);
      px = e.clientX;
      py = e.clientY;
      applyTransform();
    };
    const up = () => { window.removeEventListener("mousemove", move);
                       window.removeEventListener("mouseup", up); };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  });
}

// The focus well's pointer -> (stream, frame, pixel) mapping, ONE spelling
// (hover readout and D21's alt-click). Unlike a tile well it REJECTS
// out-of-image coordinates: the image is letterboxed inside the well, so a
// clamp would invent a pixel the pointer is not over.
function focusPixel(ev) {
  const img = document.getElementById("fimg");
  if (!img || img.hidden || !img.naturalWidth) return null;
  const s = streamById(state.focusedSid);
  const k = s ? resolveKey(s, currentKey(), state.snap) : null;
  if (k === null) return null;
  // getBoundingClientRect reflects the transform: mapping stays exact
  const r = img.getBoundingClientRect();
  const u = (ev.clientX - r.left) / r.width;
  const v = (ev.clientY - r.top) / r.height;
  const x = Math.floor(u * img.naturalWidth);
  const y = Math.floor(v * img.naturalHeight);
  if (x < 0 || y < 0 || x >= img.naturalWidth || y >= img.naturalHeight)
    return null;
  return { sid: s.id, k, x, y, u, v };
}

function updateFocus(st, s) {
  const stt = st.session.states[s.id];
  const k = resolveKey(s, currentKey(), st.snap);
  const fwell = document.getElementById("fwell");
  fwell.classList.toggle("nan-solid", st.nanRender === "solid");  // finding 3
  if (st.nanRender === "solid")                                   // D14
    fwell.style.setProperty("--nan-color", st.settings?.nanColor ?? "#ff00ff");
  // D20: layout comes from the SETTINGS, so it survives leaving focus and
  // reloading. The size is one number for either orientation (strip height
  // when it sits at the bottom, width when it sits at the right).
  const f = fwell.closest(".focus");
  const orient = st.settings?.focusStrip === "right" ? "right" : "bottom";
  f.classList.toggle("strip-right", orient === "right");
  f.classList.toggle("strip-bottom", orient === "bottom");
  if (!dragging)                    // F4: the drag owns --strip while it runs
    f.style.setProperty("--strip", `${st.settings?.focusStripSize ?? 72}px`);
  document.getElementById("striporient").textContent =
    orient === "bottom" ? "strip ▾" : "strip ▸";
  applyTransform();                   // keeps the zoom readout live
  const img = document.getElementById("fimg");
  const note = document.getElementById("fnote");
  if (k === null) {
    img.hidden = true; img.removeAttribute("src"); delete img.dataset.src;
    note.hidden = false;
    note.textContent = `NO FRAME AT ${currentKey() ?? "—"}`;
  } else {
    note.hidden = true; img.hidden = false;
    const src = api.frameUrl(s.id, k, stt.view_rev);
    if (img.dataset.src !== src) {
      img.dataset.src = src;
      // X1 (wave 2): same double-buffer as the grid tiles — the focus
      // well must not blank mid-play either.
      const pre = new Image();
      fpre = pre;
      pre.src = src;
      pre.decode().then(
        () => { if (fpre === pre) { img.src = src; applyTransform(); } },
        () => { if (fpre === pre) img.src = src; });
    }
    applyTransform();
  }
  const cap = document.getElementById("fcaption");
  // the levels op list: the caption follows the levels op now — a float stream's
  // window IS its clim, so "how much is clipped" is asked of the same numbers.
  const lv = (stt.ops ?? []).find((o) => o.op === "levels" && !o.channel);
  if (lv && (s.semantics?.controls ?? "float") !== "rgb")
    fetchClipped(s.id, [lv.black, lv.white], cap);
  else cap.textContent = "";
  updateChip(st);
  updateStrip(st, s);
}

let fpre = null;                  // X1: the focus well's in-flight preload

let clippedKey = "", clippedText = "";
function fetchClipped(sid, [lo, hi], cap) {      // memo: no refetch per render
  const key = `${sid}|${lo}|${hi}`;
  if (key === clippedKey) { cap.textContent = clippedText; return; }
  clippedKey = key;
  api.clipped(sid, lo, hi).then((c) => {
    clippedText = `range ${lo} → ${hi} · clipped ${c.clipped_pct.toFixed(1)}%`;
    if (clippedKey === key) cap.textContent = clippedText;
  }).catch(() => {});
}

function updateChip(st) {
  const chip = document.getElementById("chip");
  const h = st.hover;
  if (!h || h.sid !== st.focusedSid) { chip.hidden = true; return; }
  chip.hidden = false;
  const res = h.res;
  chip.innerHTML = `<b>${res.sentinel ? `${esc(res.value)} — sky sentinel`
    : res.no_hit ? "no hit (NaN)"
    : Array.isArray(res.value) ? esc(res.value.join(", "))
    : esc(res.value?.toPrecision?.(5) ?? res.value)}</b>
    ${esc(res.units ?? "")} ${res.class_name ? `· ${esc(res.class_name)}` : ""}
    <small>x ${h.x} · y ${h.y}</small>`;
}

function updateStrip(st, s) {
  const strip = document.getElementById("strip");
  const enabled = tilesOf(st);                     // Task 1.1: ONE order
  const stale = strip.childElementCount !== enabled.length
    || [...strip.children].some((c, i) => c.dataset.sid !== enabled[i].id);
  if (stale)
    strip.innerHTML = enabled.map((o) =>
      `<button class="thumb" data-sid="${esc(o.id)}"
         title="${esc(o.name)} — ${esc(o.kind ?? "bare")}">
         <img draggable="false"></button>`).join("");
  enabled.forEach((o, i) => {
    const b = strip.children[i];
    b.classList.toggle("on", o.id === s.id);
    const ok = resolveKey(o, currentKey(), st.snap);
    const im = b.querySelector("img");
    // errored/non-viewable streams get no fetch (Task 17b: a thumb 422
    // would clobber the profile's friendly note via the error latch)
    if (o.error || ok === null) { im.removeAttribute("src");
                                  delete im.dataset.src; }
    else {
      const src = api.frameUrl(o.id, ok, st.session.states[o.id].view_rev);
      if (im.dataset.src !== src) { im.dataset.src = src; im.src = src; }
    }
  });
}
