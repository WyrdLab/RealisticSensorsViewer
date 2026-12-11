import { api } from "../api.js";
import { currentKey, inspectorSid, state, streamById, update }
  from "../state.js";
import { refreshSession } from "../main.js";
import { clearTileView, resolveKey, setTileView, tileNatural, tileView }
  from "./grid.js";
import { centerOn, normalizedOfPixel, parsePixel } from "../viewmath.js";
import { maybeFetchProbes, probeSection, wireProbes }
  from "./probepanel.js";
import { ALL, axisX, fullRange, levelsOf, nearerHandle, validWindow,
         withLevels } from "../levels.js";
import { esc } from "../util.js";
import { nanSwatch, saveSetting } from "./overlays.js";
import { toggleColorPop } from "./colorpop.js";

// delta 9: "ice" is not a matplotlib colormap — cividis substitutes.
const CMAPS = ["inferno", "viridis", "turbo", "gray",
               "magma", "plasma", "cividis", "tab20"];

// finding 4 (defense in depth): a sid can go stale between a keypress and
// its handler (unload / hide). Every entry point resolves it or bails.
function liveTarget() {
  const sid = inspectorSid();
  if (!sid || !state.session) return null;
  const s = streamById(sid), stt = state.session.states[sid];
  return s && stt ? { sid, s, stt } : null;
}

async function patchView(sid, body) {
  await api.patchStream(sid, body);
  await refreshSession();                   // view_rev bump re-keys tile URLs
}

// the levels op list: the pins ARE the levels black and white points, so there is one
// control now instead of two vocabularies for one mapping. The values stay
// ABSOLUTE — stream units for a float stream, 0..255 for rgb — because the
// same physical window has to mean the same thing on every stream.

// The axis a stream's levels are read against: its global range for a float
// stream, the byte range for an image.
export function levelsAxis(sid) {
  const s = streamById(sid);
  if ((s?.semantics?.controls ?? "float") === "rgb") return { lo: 0, hi: 255 };
  const st = state.stats[sid];
  return { lo: st?.vmin ?? 0, hi: st?.vmax ?? 1 };
}

export function currentLevels(sid, channel = ALL) {
  const stt = state.session?.states[sid];
  const ax = levelsAxis(sid);
  return levelsOf(stt?.ops, channel) ?? { ...fullRange(ax.lo, ax.hi),
                                          channel: null };
}

export async function setLevels(sid, channel, patch) {
  const cur = currentLevels(sid, channel);
  const black = patch.black ?? cur.black, white = patch.white ?? cur.white;
  if (!validWindow(black, white)) return;    // never swap a handle silently
  const stt = state.session?.states[sid];
  await patchView(sid, { ops: withLevels(stt?.ops, channel,
                                         { ...patch, black, white }) });
}

export function nudgePin(which, delta) {    // "[" / "]" keys — 1% of the axis
  const t = liveTarget();
  if (!t) return;
  const ax = levelsAxis(t.sid);
  const step = (ax.hi - ax.lo) * 0.01 * delta;
  const cur = currentLevels(t.sid);
  setLevels(t.sid, ALL, which === "lo" ? { black: cur.black + step }
                                       : { white: cur.white + step });
}

export function pinFromHover() {      // "p": the nearer handle takes the value
  const h = state.hover, t = liveTarget();
  if (!h || !t || typeof h.res?.value !== "number") return;
  const cur = currentLevels(t.sid);
  const which = nearerHandle(h.res.value, cur.black, cur.white);
  setLevels(t.sid, ALL, { [which]: h.res.value });
}

// D21 — the prototype's click-normalization, restored. Alt-click a pixel and
// the stream's pins re-centre on its value; the window is ±8% of the GLOBAL
// range (the prototype's constant, carried over rather than re-derived).
// Right-click puts back whatever the first alt-click displaced — the SNAPSHOT
// is taken once, so a run of alt-clicks still returns to where you started.
const normSnapshot = new Map();          // sid -> {norm_mode, ops}

// #10 (feedback wave): the clipped-% line is async, but the LAYOUT must not
// wait for it — cache the last text per (sid, lo, hi) and render it
// synchronously; the async call only refreshes the cache.
const clipCache = new Map();             // sid -> {lo, hi, text}

function targetFor(sid) {                // like liveTarget(), but not the
  if (!sid || !state.session) return null;             // SELECTED stream
  const s = streamById(sid), stt = state.session.states[sid];
  return s && stt ? { s, stt } : null;
}

export async function clickNormalize(sid, key, x, y) {
  const t = targetFor(sid);
  if (!t || key === null) return;
  // Two honest no-ops: an rgb stream has no pins at all (D2), and without
  // global stats there is no range to take 8% OF. Neither is guessed at.
  if ((t.s.semantics?.controls ?? "float") === "rgb") return;
  const stats = state.stats[sid];
  if (!stats || typeof stats.vmin !== "number"
      || typeof stats.vmax !== "number" || !(stats.vmax > stats.vmin)) return;
  const res = await api.value(sid, key, x, y).catch(() => null);
  // batch-2 review F2: a sky sentinel (depth 65504) is a NUMBER but not a
  // scene value — centring a ±8% window on it pins the range into the sky.
  // Every other consumer branches on `sentinel`; this one must bail on it,
  // exactly like the NaN no-hit beside it.
  if (!res || res.no_hit || res.sentinel
      || typeof res.value !== "number") return;
  const half = 0.08 * (stats.vmax - stats.vmin);
  if (!normSnapshot.has(sid))
    normSnapshot.set(sid, { norm_mode: t.stt.norm_mode,
                            ops: t.stt.ops ?? [] });
  await setLevels(sid, ALL, { black: res.value - half,
                              white: res.value + half });
}

export function clearClickNormalize(sid) {
  const t = targetFor(sid);
  if (!t) return;
  const prev = normSnapshot.get(sid);
  if (prev) { normSnapshot.delete(sid); patchView(sid, prev); return; }
  // Nothing was displaced by an alt-click. Clearing a window set some other
  // way is still "back to the normalization mode"; anything else is there
  // already.
  if ((t.stt.ops ?? []).length)
    patchView(sid, { norm_mode: "global", ops: [] });
}

// batch-2 review F3: sids are PATH-stable across unload/re-add, so a snapshot
// left behind by an unloaded stream would restore its pre-unload clim onto the
// fresh one. Pruned by main.js on every session refresh, against the same
// known-sids set (all LOADED streams) that pruneTsMaps uses.
export function pruneNormSnapshot(known) {
  for (const sid of [...normSnapshot.keys()])
    if (!known.has(sid)) normSnapshot.delete(sid);
  // review N15: same sid-keyed lifetime, same prune — a re-added
  // regenerated capture must not show the old clipped-% text
  for (const sid of [...clipCache.keys()])
    if (!known.has(sid)) clipCache.delete(sid);
}

export function cycleNorm() {
  const t = liveTarget();
  if (!t) return;
  // the levels op list: "manual" left with the pins — a levels op IS a manual window.
  const order = ["global", "frame"];
  patchView(t.sid,
    { norm_mode: order[(order.indexOf(t.stt.norm_mode) + 1) % 2] });
}

export function cycleCmap() {
  const t = liveTarget();
  if (!t) return;
  const cur = t.stt.cmap ?? CMAPS[0];
  patchView(t.sid, { cmap: CMAPS[(CMAPS.indexOf(cur) + 1) % CMAPS.length] });
}

// D23: the reset SPLITS. The button beside the presets undoes the range work
// only (pins dropped, normalization back to global) and leaves the colormap
// alone; the colormap block gets its own reset to the kind default. The `r`
// key keeps the FULL reset — one keystroke that puts the stream back to how
// it arrived, documented as such in the keymap sheet.
export function resetLevels() {        // "reset levels" beside the presets
  const t = liveTarget();
  if (!t) return;
  patchView(t.sid, { norm_mode: "global", ops: [] });
}

export function resetCmap() {
  const t = liveTarget();
  if (!t) return;
  patchView(t.sid, { cmap: null });
}

export function resetView() {
  const t = liveTarget();
  if (!t) return;
  // D23's FULL reset: `r` puts the stream back to how it arrived, and the
  // tile's zoom and pan back to fitted (clearTileView) — they are part of "how
  // this stream is being shown", and leaving them behind made `r` a reset that
  // visibly did not reset. Client-side, so it does not ride the server patch.
  clearTileView(t.sid);
  patchView(t.sid, { norm_mode: "global", ops: [], cmap: null });
}

const fmtv = (v) => v === null || v === undefined ? "—"
  : typeof v === "number" ? v.toPrecision(5) : JSON.stringify(v);

// I1/D16: the hover readout is SELECTION-INDEPENDENT. It followed any hovered
// tile already (I2), but it lived inside the branch that needs a selection —
// so on a fresh session, where reading a pixel is the FIRST thing you do, the
// rail said "select a tile" and hovering did nothing visible. Rendered from
// st.hover alone here and emitted by BOTH branches; the pins / normalization /
// colormap / metadata sections keep their selection gate.
// Z1 (wave 4): ONE spelling of the hover facts (D13's rule — copies only
// drift). The rail section below, the grid strip and the focus strip all
// render from these parts.
export function hoverParts(st) {
  const h = st.hover;
  if (!h) return null;
  const hs = streamById(h.sid);
  // D12: the readout carries the match detail in BOTH modes — which frame is
  // actually on screen for the hovered stream, and how far off it is.
  const pad5 = (n) => n === null || n === undefined ? "—"
    : String(n).padStart(5, "0");
  // #2 (owner 2026-09-01): report the frame the VALUE was read at, not the
  // frame the cursor is on. Recomputing this live meant that scrubbing with
  // the pointer parked showed the NEW frame's number beside the OLD frame's
  // value — a wrong reading that looked authoritative. refreshHover() below
  // moves the pair together; until it lands, they still agree.
  const hk = h.k ?? (hs ? resolveKey(hs, currentKey(), st.snap) : null);
  const hit = st.resolved[h.sid];
  const frameExtra = st.timeline.sync === "timestamp"
    ? (hit && hit.dt_ns > 0 ? ` · Δ ${Math.round(hit.dt_ns / 1e6)} ms` : "")
    : (hk !== null && hk !== currentKey()
        ? ` · nearest (asked ${pad5(currentKey())})` : "");
  const value = h.res.sentinel ? `${h.res.value} — sky sentinel`
    : h.res.no_hit ? "no hit (NaN)" : fmtv(h.res.value);
  return { name: hs?.name ?? "", x: h.x, y: h.y, value,
           units: h.res.units ?? "", cls: h.res.class_name ?? "",
           frameKey: pad5(hk), frameExtra };
}

// The one-line rendering the always-visible strip slots use ("" = no hover).
export function stripReadoutHtml(st) {
  const p = hoverParts(st);
  if (!p) return "";
  return `<b>${esc(p.name)}</b> · ${esc(p.x)},${esc(p.y)} ·
    <b>${esc(p.value)}</b>${p.units ? ` ${esc(p.units)}` : ""}${
    p.cls ? ` · ${esc(p.cls)}` : ""} · frame ${p.frameKey}${p.frameExtra}`;
}

function readoutSection(st, sid) {
  const p = hoverParts(st);
  return `<section class="readout"><h6>Pixel readout${
    p ? ` — ${esc(p.name)}` : ""}</h6>
    ${p ? `<div>x, y <b>${esc(p.x)}, ${esc(p.y)}</b></div>
      <div>value <b>${esc(p.value)}</b> ${esc(p.units)}
        ${p.cls ? `· ${esc(p.cls)}` : ""}</div>
      <div>frame <b>${p.frameKey}</b>${p.frameExtra}</div>`
    : `<div class="hint">hover a tile, or type a coordinate below</div>`}
    ${sid ? `<div class="gotorow">
      <span class="field"><label>x</label>
        <input class="input goto" id="goto-x" inputmode="numeric"></span>
      <span class="field"><label>y</label>
        <input class="input goto" id="goto-y" inputmode="numeric"></span>
      <button class="btn btn-secondary" id="goto-go"
        title="centre the view on this pixel and read its value">go</button>
      </div>
      <div class="gotoerr" id="goto-err"></div>` : ""}</section>`;
}

// jump to pixel: one action, two effects — the view centres on the pixel AND the
// readout reports it, so a typed coordinate does what pointing at it would.
// Coordinates are typed in STREAM PIXELS (what the readout prints) and held
// normalized (so the same point means something on a stream of another size).
async function gotoPixel(sid, el) {
  const err = el.querySelector("#goto-err");
  const say = (m) => { if (err) err.textContent = m; };
  const focused = state.focusedSid === sid;
  // The focus well owns its own <img>, outside the tiles map. Dynamic import
  // so inspector.js does not take a static edge back into focus.js, which
  // already imports this module.
  const { centerFocusOn, focusNatural } = await import("./focus.js");
  const nat = focused ? focusNatural() : tileNatural(sid);
  const hit = parsePixel(el.querySelector("#goto-x")?.value,
                         el.querySelector("#goto-y")?.value, nat);
  if (hit.error) return say(hit.error);
  say("");
  const n = normalizedOfPixel(hit.x, hit.y, nat);
  if (focused) centerFocusOn(n.cx, n.cy);
  else {
    // At zoom 1 the whole picture is already on screen, so there is nothing
    // to centre and panning would only slide the image off its own well.
    const v = tileView(state, sid);
    if (v.zoom > 1) setTileView(sid, centerOn(v, n.cx, n.cy));
  }
  const s = streamById(sid);
  const k = s ? resolveKey(s, currentKey(), state.snap) : null;
  if (k === null) return say("this stream has no frame at the current position");
  const res = await api.value(sid, k, hit.x, hit.y).catch(() => null);
  if (res) update({ hover: { sid, k, x: hit.x, y: hit.y,
                             u: n.cx, v: n.cy, res } });
  else say("could not read that pixel");
}

// the levels op list: the distribution the levels handles are drawn over. The server
// computes it (the frontend brief's hard constraint 2 names a browser-computed
// histogram by example); this draws the bars it is given and the two handles.
// Memoized per (stream, frame, bins): renderInspector runs at playback rate and
// an unmemoized fetch here would be a request per tick.
const histoCache = new Map();          // "sid|key" -> payload | "pending"

function drawHistogram(el, st, sid, cur, ax, isRgb, chan) {
  const cv = el.querySelector("#histo");
  if (!cv) return;
  const s = streamById(sid);
  const key = s ? resolveKey(s, currentKey(), st.snap) : null;
  if (key === null) return;
  const ck = `${sid}|${key}`;
  const hit = histoCache.get(ck);
  if (hit === undefined) {
    histoCache.set(ck, "pending");
    if (histoCache.size > 400) {       // crude bound, same shape as prefetched
      for (const k of [...histoCache.keys()].slice(0, 200))
        histoCache.delete(k);
    }
    api.histogram(sid, key).then((h) => {
      histoCache.set(ck, h);
      update({});                      // one re-render when it lands
    }).catch(() => histoCache.delete(ck));
    return;
  }
  if (hit === "pending") return;
  const w = cv.clientWidth || cv.parentElement.clientWidth || 260;
  cv.width = w;
  const h = cv.height;
  const ctx = cv.getContext("2d");
  const css = (v) => getComputedStyle(document.documentElement)
    .getPropertyValue(v).trim();
  ctx.clearRect(0, 0, w, h);
  const series = hit.kind === "rgb"
    ? (chan === ALL ? Object.values(hit.channels)
                    : [hit.channels[chan] ?? []])
    : [hit.counts ?? []];
  const colors = hit.kind === "rgb" && chan === ALL
    ? ["#c1443c", "#3c8c4a", "#3a63a8"]
    : [css("--color-neutral-700") || "#555"];
  const peak = Math.max(1, ...series.flat());
  series.forEach((counts, si) => {
    ctx.fillStyle = colors[si] ?? colors[0];
    ctx.globalAlpha = series.length > 1 ? 0.55 : 0.85;
    const bw = w / Math.max(1, counts.length);
    counts.forEach((c, i) => {
      const bh = (c / peak) * (h - 2);
      ctx.fillRect(i * bw, h - bh, Math.max(1, bw - 0.5), bh);
    });
  });
  ctx.globalAlpha = 1;
  // the two handles, on the GLOBAL axis — never rescaled to the window, or
  // the bars would move as you drag and the picture would be unreadable
  const lo = hit.kind === "rgb" ? 0 : (hit.lo ?? ax.lo);
  const hi = hit.kind === "rgb" ? 255 : (hit.hi ?? ax.hi);
  ctx.fillStyle = css("--color-accent") || "#b4432f";
  for (const v of [cur.black, cur.white]) {
    if (!Number.isFinite(v)) continue;
    const x = axisX(v, lo, hi) * w;
    ctx.fillRect(Math.min(w - 2, Math.max(0, x - 1)), 0, 2, h);
  }
}

// #2: keep the readout honest across a seek. The value is captured at hover
// time and nothing used to refresh it, so it went stale the moment the frame
// changed. Memoized on (stream, frame, x, y) and single-flighted, because
// renderInspector runs at playback rate.
let hoverSig = "";
let hoverBusy = false;

export function refreshHover(st) {
  const h = st.hover;
  if (!h || hoverBusy) return;
  const s = streamById(h.sid);
  const k = s ? resolveKey(s, currentKey(), st.snap) : null;
  if (k === null || k === h.k) return;
  const sig = `${h.sid}|${k}|${h.x}|${h.y}`;
  if (sig === hoverSig) return;
  hoverSig = sig;
  hoverBusy = true;
  api.value(h.sid, k, h.x, h.y)
    .then((res) => { if (state.hover) update({ ...{}, hover:
      { ...state.hover, k, res } }); })
    .catch(() => {})
    .finally(() => { hoverBusy = false; });
}

export function renderInspector(st) {
  const el = document.getElementById("inspector-rail");
  refreshHover(st);            // #2: before the focused-input guard, or a
                               // readout goes stale while you type in a field
  // Task 12b convention: never rewrite a focused input (pin typing survives
  // background stat polls / hover updates)
  if (el.contains(document.activeElement)
      && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName))
    return;
  const sid = inspectorSid();
  const s = sid ? streamById(sid) : null;
  const stt = sid ? st.session?.states[sid] : null;
  if (!st.session || !sid || !s || !stt) {      // finding 4: stale sid
    // D16: the readout comes FIRST here — it is the section that works with
    // nothing selected, so the hint sits below it as the smaller offer.
    el.innerHTML = `<div class="rail-head">Inspector</div>
      ${readoutSection(st, null)}
      ${probeSection(st)}
      <p class="hint">select a tile for pins, normalization and metadata</p>`;
    wireProbes(el);
    maybeFetchProbes(st);
    return;
  }
  const stats = st.stats[sid];
  const controls0 = s.semantics?.controls ?? "float";
  const chan = controls0 === "rgb" ? (st.levelsChannel ?? ALL) : ALL;
  const lv = levelsOf(stt.ops, chan);
  const pinned = !!(stt.ops ?? []).length;
  const ax = controls0 === "rgb" ? { lo: 0, hi: 255 }
                                 : { lo: stats?.vmin, hi: stats?.vmax };
  const cur = lv ?? { black: ax.lo, white: ax.hi, gamma: 1 };
  // D2 REVISED by the levels op list: the inspector still adapts to the stream's
  // semantics, but "rgb" no longer means "no color controls" — it means no
  // COLORMAP and no no-hit rendering. Levels reaches every class but polarity.
  const controls = controls0;
  // R8 revises D2: treat-as is offered on EVERY stream, not bare ones only.
  // On a discovered stream the null option is not "none" — it is the kind
  // discovery found, which is what makes it read as a reset rather than a
  // wipe. The explicit Reset button is the same patch, shown only when there
  // is something to undo.
  const discovered = s.kind !== null;
  const treatAs = `
    <section class="treatas"><h6>Treat as</h6>
      <select class="input" id="treat-as">
        <option value=""${stt.kind_override ? "" : " selected"}>${discovered
          ? `discovered: ${esc(s.kind)}` : "—  none (raw passthrough)"}</option>
        ${(st.config?.kinds ?? []).map((k) =>
          `<option value="${esc(k)}"${stt.kind_override === k ? " selected" : ""}
            >${esc(k)}</option>`).join("")}
      </select>
      ${stt.kind_override ? `<button class="btn btn-secondary"
        id="treat-as-reset">Reset to ${discovered
          ? `discovered (${esc(s.kind)})` : "raw"}</button>` : ""}
      <p class="hint">${discovered
        ? `discovery classified this as <b>${esc(s.kind)}</b>; override it to
           borrow another kind's raw semantics (extraction, units, colormap).`
        : `bare folder: pick a kind to borrow its raw semantics (extraction,
           units, colormap).`} Stats keep their old values until you click a
        tile header to recompute.</p></section>`;
  // I5: the Stream block used to render for "rgb" streams ONLY, so a float
  // stream had nowhere to say what its files are. It is unconditional now —
  // kind / units / frames / file type / path are stream facts, not controls.
  const infoBlock = `
    <section><h6>Stream</h6>
      <div class="mdrow"><span>kind</span><b>${esc(
        stt.kind_override ? `${stt.kind_override} (treat as)`
                          : s.kind ?? "bare")}</b></div>
      <div class="mdrow"><span>units</span><b>${
        esc(s.semantics?.units ?? "—")}</b></div>
      <div class="mdrow"><span>frames</span><b>${esc(s.frames)}</b></div>
      <div class="mdrow"><span>file type</span><b>${
        esc(s.ext || "no extension")}</b></div>
      <div class="mdrow"><span>path</span><b><code>${esc(s.path)}</code></b></div>
    </section>`;
  // X2 (wave 2): polarity streams get their OWN section — three named
  // colors + per-class toggles; pins/norm/cmap/NaN make no sense over
  // ternary data. Defaults match the exporter (contract §10: +1 blue).
  const pol = { pos: "#0000ff", neg: "#ff0000", zero: "#0a0a0a",
                show_pos: true, show_neg: true, ...(stt.polarity ?? {}) };
  const polaritySection = `
    <section class="pins"><h6>Polarity</h6>
      <div class="nanrow">${[["pos", "+1 (on)"], ["neg", "−1 (off)"],
                            ["zero", "0 / background"]].map(([kk, label]) =>
        `<span class="field"><label>${label}</label>
           <button class="btn nan-swatch" data-pol-color="${kk}"
             style="--sw:${esc(pol[kk])}"
             title="pick the ${label} color"></button></span>`).join("")}
      </div>
      <div class="presets">
        <label class="seg-opt"><input type="checkbox" data-pol-show="show_pos"
          ${pol.show_pos ? "checked" : ""}>show +1</label>
        <label class="seg-opt"><input type="checkbox" data-pol-show="show_neg"
          ${pol.show_neg ? "checked" : ""}>show −1</label>
        <button class="btn btn-ghost" data-pol-reset
          title="back to the exporter's colors (+1 blue / −1 red, dark 0)"
          >reset</button>
      </div>
      <p class="hint">defaults match the exporter's raw_colorized:
        +1 blue, −1 red, dark zero.</p></section>`;
  // D23: range pins and normalization are ONE section — they are two halves of
  // the same question (what value maps to what colour), and the owner read the
  // split as two unrelated controls.
  // the levels op list: ONE color control for BOTH stream classes. An ordinary image
  // used to get nothing here at all — controls_class says "rgb", D2 hid the
  // pins, normalization and colormap, and its bytes were served untouched.
  // Levels reaches it now, and it is the same control a float stream gets.
  const isRgb = controls === "rgb";
  const preset = (label, plo, phi, title) => stats && stats[plo] !== null
    && stats[phi] !== null && !isRgb
    ? `<button class="btn btn-secondary" title="${esc(title)}"
        data-levels="${stats[plo]},${stats[phi]}">${label}</button>` : "";
  const chanTabs = isRgb ? `<span class="seg">${
    [ALL, "r", "g", "b"].map((c) => `<label class="seg-opt">
      <input type="radio" name="lvchan" data-lvchan="${c}"
        ${chan === c ? "checked" : ""}>${c}</label>`).join("")}</span>` : "";
  const levelsSections = `
    <section class="pins">
      <h6>Levels ${pinned ? '<span class="tag tag-accent">adjusted</span>' : ""}</h6>
      ${chanTabs}
      <canvas class="histo" id="histo" height="52"></canvas>
      <div class="pinrow">
        <span class="field"><label>black</label>
          <input class="input pin" id="lv-black"
            value="${esc(fmtv(cur.black))}"></span>
        <span class="field"><label>white</label>
          <input class="input pin" id="lv-white"
            value="${esc(fmtv(cur.white))}"></span>
        <span class="field"><label>gamma</label>
          <input class="input pin" id="lv-gamma"
            value="${esc(cur.gamma ?? 1)}"></span></div>
      ${isRgb ? `<div class="statline">0 – 255 · 8-bit ${esc(chan)}</div>`
              : `<div class="statline">min ${esc(fmtv(stats?.vmin))} ·
        from /stats · ${esc(stats?.status ?? "…")} ·
        max ${esc(fmtv(stats?.vmax))}</div>`}
      <div class="presets">${preset("p1–p99", "p1", "p99",
          "set the window to the 1st–99th percentile — clips the extreme 1% tails")}
        ${preset("p5–p95", "p5", "p95",
          "set the window to the 5th–95th percentile — clips the extreme 5% tails")}
        <button class="btn btn-ghost" data-reset
          title="drop every levels op, back to plain normalization (r resets the colormap too)"
          >reset levels</button></div>
      <div class="clipnote" id="clipnote">${(() => {
        const c = clipCache.get(sid);
        return pinned && c && c.lo === cur.black && c.hi === cur.white
          ? esc(c.text) : "";
      })()}</div>
      <p class="hint">alt-click image: centre the window on a pixel ·
        right-click: revert</p>
      ${isRgb ? "" : `<span class="seg">${["global", "frame"].map((m) =>
        `<label class="seg-opt"><input type="radio" name="norm"
          ${stt.norm_mode === m ? "checked" : ""} data-norm="${m}">${m}</label>`)
        .join("")}</span>
      <p class="hint">what a levels window is measured against when there is
        no window: the whole stream, or this frame alone.</p>`}
      ${isRgb ? "" : `<h6>Colormap</h6>
      <div class="swatches">${CMAPS.map((c) =>
        `<button class="sw sw-${c} ${stt.cmap === c ? "on" : ""}" data-cmap="${c}"
          title="${c}"><span class="swname">${esc(c)}</span></button>`).join("")}</div>
      <div class="presets"><button class="btn btn-ghost" data-reset-cmap
        title="back to this kind's default colormap">reset colormap</button></div>`}
      <h6>No-hit (NaN) render</h6>
      <div class="nanrow"><span class="seg">${["checker", "solid"].map((m) =>
        `<label class="seg-opt"><input type="radio" name="nan"
          ${st.nanRender === m ? "checked" : ""} data-nan="${m}">${m}</label>`)
        .join("")}</span>
        ${nanSwatch("inspector", st.settings?.nanColor)}</div></section>`;

  el.innerHTML = `
    <div class="rail-head">Inspector
      <span class="tag tag-neutral">${esc(stt.kind_override ?? s.kind ?? "bare")}
        / ${esc(s.name)}</span></div>
    ${readoutSection(st, sid)}
    ${probeSection(st)}
    ${controls === "polarity" ? polaritySection : levelsSections}
    ${treatAs}
    ${infoBlock}
    <section><h6 class="fold" data-panel="metadata">
      ${st.panels.metadata ? "−" : "+"} Metadata</h6>
      <div id="md-body"></div></section>
`;

  // execution fix 2026-08-14 (plan defect 7): Enter must BLUR before the
  // re-render — the Task 12b focused-input guard otherwise holds the
  // inspector stale (norm radio / pinned tag / clipped caption) until focus
  // happens to leave. Matches the fps input's Enter contract ("applies and
  // releases"). Esc must blur for the same reason or its revert render is
  // guard-blocked.
  const commit = (ev) => {
    ev.target.blur();
    setLevels(sid, chan, {
      black: parseFloat(el.querySelector("#lv-black").value),
      white: parseFloat(el.querySelector("#lv-white").value),
      gamma: parseFloat(el.querySelector("#lv-gamma").value) || 1 });
  };
  el.querySelectorAll(".pin").forEach((inp) =>
    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") commit(ev);
      if (ev.key === "Escape") { ev.target.blur(); renderInspector(state); }
      ev.stopPropagation();
    }));
  wireProbes(el);
  maybeFetchProbes(st);
  el.querySelector("#goto-go")?.addEventListener("click",
    () => gotoPixel(sid, el));
  el.querySelectorAll(".goto").forEach((inp) =>
    inp.addEventListener("keydown", (ev) => {
      // Same contract as the pin inputs: Enter BLURS before acting, or the
      // focused-input guard at the top of renderInspector swallows the very
      // render that would show the result (or the error).
      if (ev.key === "Enter") { ev.target.blur(); gotoPixel(sid, el); }
      ev.stopPropagation();
    }));
  el.querySelectorAll("[data-levels]").forEach((b) =>
    b.addEventListener("click", () => {
      const [a, c] = b.dataset.levels.split(",").map(Number);
      setLevels(sid, chan, { black: a, white: c });
    }));
  el.querySelectorAll("[data-lvchan]").forEach((r) =>
    r.addEventListener("change",
      () => update({ levelsChannel: r.dataset.lvchan })));
  drawHistogram(el, st, sid, cur, ax, controls === "rgb", chan);
  // D23: two resets, two scopes. The colormap one is absent for rgb.
  el.querySelector("[data-reset]")
    ?.addEventListener("click", () => resetLevels());
  el.querySelector("[data-reset-cmap]")
    ?.addEventListener("click", () => resetCmap());
  // X2: polarity controls — every change sends the full merged object
  el.querySelectorAll("[data-pol-color]").forEach((b) =>
    b.addEventListener("click", (ev) =>
      toggleColorPop(ev.currentTarget, pol[b.dataset.polColor],
        (hex) => patchView(sid,
          { polarity: { ...pol, [b.dataset.polColor]: hex } }))));
  el.querySelectorAll("[data-pol-show]").forEach((r) =>
    r.addEventListener("change", () => patchView(sid,
      { polarity: { ...pol, [r.dataset.polShow]: r.checked } })));
  el.querySelector("[data-pol-reset]")?.addEventListener("click",
    () => patchView(sid, { polarity: null }));
  el.querySelector("#treat-as")?.addEventListener("change", (ev) =>
    patchView(sid, { kind_override: ev.target.value || null }));
  el.querySelector("#treat-as-reset")?.addEventListener("click", () =>
    patchView(sid, { kind_override: null }));       // R8: null IS the reset
  el.querySelectorAll("[data-norm]").forEach((r) => r.addEventListener(
    "change", () => patchView(sid, { norm_mode: r.dataset.norm })));
  el.querySelectorAll("[data-cmap]").forEach((b) => b.addEventListener(
    "click", () => patchView(sid, { cmap: b.dataset.cmap })));
  // The no-hit mode PERSISTS (it goes through the same save as the Settings
  // sheet's copy of this control). It used to be view-state-only, which made
  // any unrelated settings save silently revert it: save() -> applySettings()
  // -> update({ nanRender: settings.nanRender ?? "checker" }). One knob, one
  // source of truth.
  el.querySelectorAll("[data-nan]").forEach((r) => r.addEventListener(
    "change", () => saveSetting({ nanRender: r.dataset.nan })));
  // D6/D14: the colour is a SETTING (it persists); the picker is the in-page
  // popover — a native colour input cannot be closed from script.
  el.querySelector("[data-colorpop]")?.addEventListener("click", (ev) =>
    toggleColorPop(ev.currentTarget, st.settings?.nanColor ?? "#ff00ff",
                   (hex) => saveSetting({ nanColor: hex })));
  el.querySelector(".fold").addEventListener("click", () => update(
    { panels: { ...state.panels, metadata: !state.panels.metadata } }));

  if (pinned && stats && controls !== "rgb")  // clipped % caption (Task 2 API)
    api.clipped(sid, cur.black, cur.white).then((c) => {
      const text = `window ${cur.black} → ${cur.white} · ` +
        `clipped ${c.clipped_pct.toFixed(1)}%`;
      clipCache.set(sid, { lo: cur.black, hi: cur.white, text });
      const n = el.querySelector("#clipnote");
      if (n) n.textContent = text;
    }).catch(() => {});
  if (st.panels.metadata) {
    const k = resolveKey(s, currentKey(), st.snap);
    if (k !== null)
      api.metadata(sid, k).then((md) => {
        const body = el.querySelector("#md-body");
        if (body) body.innerHTML = Object.entries(md).map(([kk, vv]) =>
          `<div class="mdrow"><span>${esc(kk)}</span><b>${
            esc(typeof vv === "object" ? JSON.stringify(vv) : vv)}</b></div>`)
          .join("");
      }).catch(() => {});
  }
}
