import { api } from "../api.js";
import { currentKey, state, streamById, update }
  from "../state.js";
import { esc } from "../util.js";
import { orderAfterDrop, tileIds, tilesOf } from "../order.js";
import { addPane, assignPane, drawnSids, paneList, paneOfSid, paneSids,
         panesNeedBuild, removePane, resizePane, togglePane } from "../panes.js";
import { DEFAULT_VIEW, containRect, insideImage, normalizedAt, transformFor,
         zoomToRegion } from "../viewmath.js";
import { renderFocus, teardownFocus } from "./focus.js";
// D21: the click-normalization pair lives with the other pin logic. This is
// a module cycle (inspector.js imports resolveKey from here) and is safe for
// the same reason the transport.js cycle below is: both bindings are hoisted
// function declarations used only at event/render time, never at module
// evaluation.
import { clearClickNormalize, clickNormalize, stripReadoutHtml }
  from "./inspector.js";
// D13: the ONE position formatter. transport.js imports resolveKey from here,
// so this pair is a module cycle — safe because both bindings are hoisted
// function declarations used only at render time, never at module evaluation.
import { positionCounter } from "./transport.js";
import { MODE_CHIPS_HTML, syncModeChips, wireModeChips }
  from "./modechips.js";

// keys_runs = [[lo,hi],...] inclusive. floor/ceil/nearest are PRESENTATION
// lookups on server-shipped data (the server's /api/frame nearest remains
// the API-level instrument — spec N3).
export function coverage(runs, key) {
  let floor = null, ceil = null;
  for (const [lo, hi] of runs) {
    if (key >= lo && key <= hi) return { hit: key, floor: key, ceil: key };
    if (hi < key) floor = hi;
    if (lo > key && ceil === null) ceil = lo;
  }
  return { hit: null, floor, ceil };
}

export function resolveKey(stream, key, snap) {
  if (state.timeline.sync === "timestamp") {
    // D12: ONE knob. Within tau the nearest match displays clean; beyond it
    // the tile is a GAP — which ends the frozen-last-frame lie.
    const hit = state.resolved[stream.id];
    if (!hit) return null;
    const tolNs = (state.settings?.tsTolerance ?? 0.5) * 1e9;
    return hit.dt_ns <= tolNs ? hit.key : null;
  }
  const c = coverage(stream.keys_runs, key);
  if (c.hit !== null) return c.hit;
  if (snap === "off") return null;
  if (snap === "prev") return c.floor ?? c.ceil;      // tie semantics: Task 6
  if (snap === "next") return c.ceil ?? c.floor;
  const df = c.floor === null ? Infinity : key - c.floor;
  const dc = c.ceil === null ? Infinity : c.ceil - key;
  return df <= dc ? c.floor : c.ceil;                 // closest, tie prev
}

const tiles = new Map();          // sid -> {root, img, head, note}

// textContent, so no esc() can be missed (same helper shape as session.js)
const setText = (node, v) => {
  const s = String(v ?? "");
  if (node.textContent !== s) node.textContent = s;
};

// review: the tile header names the stream but not WHERE it is — hover it.
// .title takes text, never markup: no esc() needed (and none would help).
// ST4/I5: the hover now also answers "which frame am I looking at" (the ONE
// shared position formatter — D13) and "what are these files" (the server's
// dominant extension), the two questions the owner asked the tooltip.
function headTitle(head, s, img, pos) {
  head.title = `${s.path}\n${s.frames} frames · ${s.ext || "no extension"} · ${
    img.naturalWidth || "?"}×${img.naturalHeight || "?"} px\n${pos ?? ""}`;
}

function tileEl(s) {
  const root = document.createElement("div");
  root.className = "tile";
  root.dataset.sid = s.id;
  root.draggable = true;              // tile drag; the <img> stays undraggable
  root.innerHTML = `
    <div class="tile-head"><span class="tname">${esc(s.name)}</span>
      <span class="approx-badge"
        title="stats approximate — click this badge to compute exact">≈</span>
      <span class="kbadge">${esc(s.kind ?? "bare")}</span>
      <span class="ddot"
        title="frame status — amber: decoding · red: decode failed"></span></div>
    <div class="well"><img alt="" draggable="false">
      <button class="unzoom" data-unzoom hidden
        title="reset this tile's zoom">⤢</button>
      <span class="snap-mark" hidden
        title="nearest frame — this stream has none at the requested one">◦</span>
      <div class="probemarks"></div>
      <div class="note"></div></div>`;
  const img = root.querySelector("img");
  img.addEventListener("load", () => {
    root.classList.remove("decoding", "decode-error");
    headTitle(root.querySelector(".tile-head"), s, img,    // px known now
              positionCounter(state).text);
    update({});            // D9: refresh the decoded pill as loads land
  });
  img.addEventListener("error", async () => {
    root.classList.remove("decoding");
    root.classList.add("decode-error");    // ddot red until a load lands
    const { refreshSession } = await import("../main.js");
    // F11: the server latches stream.error on the 422 it returns for a
    // rendered stream that will not decode — and (v1.2.1 F1) for a
    // passthrough stream whose source file will not READ. What does NOT
    // latch is corrupt-but-readable rgb bytes: those pass through and fail
    // in the browser's own decoder, so the tile goes blank with no server-
    // side error to show. Refresh either way — the latch is what turns a
    // blank tile into a named one.
    refreshSession();
  });
  root.addEventListener("click", (ev) => select(s.id, ev));
  // D22: entering focus SELECTS the stream too — the inspector must describe
  // what the single view shows. Belt and braces: the click handler above
  // already selects on the first click of a dbl-click, and removing this
  // `selected` was measured BLIND (2026-08-17 probe sabotage c). Stated
  // anyway so focus entry does not depend on that coincidence.
  root.addEventListener("dblclick",
    () => update({ focusedSid: s.id, selected: [s.id] }));
  // ST4: the header used to SWALLOW its click for an exact-stats recompute —
  // an unlabelled action on the tile's most clickable strip, which also made
  // the header the one place a click did not select. The recompute moved onto
  // the ≈ badge (the thing that says the stats are approximate); the badge
  // click deliberately does NOT stop propagation, so it selects too and the
  // header has no dead zone left.
  root.querySelector(".approx-badge").addEventListener("click",
    () => computeExact(s.id));
  // the condensed transport follow-up (owner 2026-09-01): the toolbar reset clears EVERY
  // tile, which is the wrong grain when one tile is zoomed. This one is on the
  // tile itself, appears only when that tile is zoomed, and stops the click
  // from also selecting.
  root.querySelector("[data-unzoom]").addEventListener("click", (ev) => {
    ev.stopPropagation();
    clearTileView(s.id);
  });
  wireHover(root.querySelector(".well"), img, s.id);
  tiles.set(s.id, { root, img, marks: root.querySelector(".probemarks"),
                    head: root.querySelector(".tile-head"),
                    badge: root.querySelector(".approx-badge"),
                    kbadge: root.querySelector(".kbadge"),
                    mark: root.querySelector(".snap-mark"),
                    note: root.querySelector(".note") });
  return root;
}

// split panes: panes are a convenience for ARRANGING what you look at. One
// shared timeline, no server state, no effect on export. Pane membership is a
// different thing from `enabled` on purpose: `enabled` decides TIMELINE
// membership (/api/timeline unions the keys of enabled streams), so reusing the
// eye for panes would let arranging your screen move the frame positions
// everyone scrubs through.
//
// With one pane the header is hidden and the layout is byte-for-byte today's.
function ensurePanes(grid, panes, st) {
  const wanted = panes.map((p) => p.id).join("|");
  // The DOM is consulted, not just the marker: focus mode wipes #grid's
  // children and the marker survives it (panes.js panesNeedBuild).
  if (panesNeedBuild(grid.dataset.panes, wanted, grid.querySelector(".pane"))) {
    grid.dataset.panes = wanted;
    grid.innerHTML = panes.map((p, i) => `${i ? `<div class="panesplit"
        data-split="${esc(p.id)}" title="drag to resize"></div>` : ""}
      <div class="pane" data-pane="${esc(p.id)}">
        <div class="panehead">
          <button data-pane-collapse="${esc(p.id)}"
            title="collapse this pane — its streams stay on the timeline but
                   stop being drawn">▾</button>
          <span class="panecount"></span>
          <button data-pane-close="${esc(p.id)}"
            title="remove this pane; its streams move to the first one"
            >✕</button>
        </div>
        <div class="panegrid"></div>
      </div>`).join("");
  }
  grid.classList.toggle("multi", panes.length > 1);
  for (const p of panes) {
    const el = grid.querySelector(`[data-pane="${CSS.escape(p.id)}"]`);
    if (!el) continue;
    el.style.flex = `${p.size} 1 0`;
    el.classList.toggle("collapsed", p.collapsed);
    el.querySelector("[data-pane-collapse]").textContent =
      p.collapsed ? "▸" : "▾";
    const n = paneSids(tileIds(st), st.settings, p.id, panes).length;
    el.querySelector(".panecount").textContent =
      p.collapsed ? "collapsed" : `${n} tile${n === 1 ? "" : "s"}`;
  }
}

export function renderGrid(st) {
  const grid = document.getElementById("grid");
  if (!st.session) return;
  if (st.focusedSid) { renderFocus(st); return; }   // transport stays docked
  teardownFocus();      // defect 8: remove focus markup when leaving focus
  // D4: clean view trades chrome for pixels — headers fully hidden (name AND
  // badge), gap from a setting. Selection/hover/focus live on the tile and
  // well, not the head, so they are untouched.
  grid.classList.toggle("clean", st.cleanView);
  // D19: an empty session is legal now (`rsview` with no paths), so the
  // grid must say what to do instead of showing an unexplained blank. Scoped
  // to ZERO STREAMS — "all hidden" is a different situation with its own
  // controls in the Session tab, and claiming "nothing loaded" there would lie.
  const empty = st.session.streams.length === 0;
  grid.classList.toggle("empty", empty);
  // #4 (feedback wave): the inline auto-fill template puts the empty-state
  // card in the FIRST ~200px track — the .empty centering rules only work
  // with the template cleared.
  if (empty) {
    delete grid.dataset.panes;              // the cards live in #grid itself
    for (const [sid, t] of tiles) { t.root.remove(); tiles.delete(sid); }
    grid.classList.remove("multi");
    // X4: while the loader works, the empty grid says SO — never the Add
    // button (the owner watched a big load behind an "Add stream" card and
    // reasonably concluded nothing was happening).
    if (st.loadStatus?.active) {
      const d = st.loadStatus.detail ?? {};
      const what = st.loadStatus.phase === "walking"
        ? `scanned ${d.scanned ?? 0} folders`
        : st.loadStatus.phase === "indexing"
          ? `indexing ${d.i}/${d.n}`             // Z2: i = completed streams
          : (st.loadStatus.current ?? "");
      grid.innerHTML = `<div class="gridempty"><h4>loading…</h4>
        <p class="hint">${esc(st.loadStatus.current ?? "")}</p>
        <p class="hint">${esc(what)}</p></div>`;
      renderToolbar(st, 0);
      renderStrip(st);
      return;
    }
    if (!grid.querySelector("[data-empty-add]")) {
      grid.innerHTML = `<div class="gridempty">
        <h4>no streams loaded</h4>
        <p class="hint">point the viewer at a sensor folder, or at any folder
          of frames</p>
        ${st.config?.discovery?.available === false ? `<p class="hint">sensor
          discovery is unavailable — folders load as bare streams and you pick
          the profile per stream. <code>rsview --provider-path &lt;path&gt;</code>
          enables it.</p>` : ""}
        <button class="btn btn-primary" data-empty-add>Add stream</button>
      </div>`;
      grid.querySelector("[data-empty-add]").addEventListener("click",
        async () => (await import("./session.js")).openAddFlow());
    }
    renderToolbar(st, 0);
    renderStrip(st);
    return;
  }
  if (grid.querySelector(".gridempty")) {
    grid.innerHTML = "";                                      // streams landed
    delete grid.dataset.panes;
  }
  const panes = paneList(st.settings);
  ensurePanes(grid, panes, st);
  const order = tileIds(st);
  const drawn = drawnSids(order, st.settings);
  const want = new Set(drawn);
  // A tile for a stream nobody is drawing is removed outright — that is what
  // makes a collapsed pane cost nothing: no tile, no <img>, no frame request.
  for (const [sid, t] of tiles)
    if (!want.has(sid)) { t.root.remove(); tiles.delete(sid); }
  const key = currentKey();
  const pos = positionCounter(st).text;      // ST4: one string for all tiles
  for (const p of panes) {
    const host = grid.querySelector(
      `[data-pane="${CSS.escape(p.id)}"] .panegrid`);
    if (!host) continue;
    host.style.gridTemplateColumns =
      `repeat(auto-fill, minmax(${st.tileZoom}px, 1fr))`;
    host.style.gap = st.cleanView ? `${st.settings?.cleanGap ?? 2}px` : "12px";
    const sids = paneSids(order, st.settings, p.id, panes);
    // review 1.7: appendChild MOVES a node — re-appending every tile on every
    // render (playback ticks, hover updates) reflowed the grid and disturbed
    // its scroll. Reorder only when the wanted order actually changed.
    const have = [...host.children].map((c) => c.dataset.sid);
    const orderChanged = sids.length !== have.length
      || sids.some((sid, i) => sid !== have[i]);
    for (const sid of sids) {
      const s = streamById(sid);
      if (!s) continue;
      let cell = tiles.get(sid);
      if (!cell) { tileEl(s); cell = tiles.get(sid); }
      if (orderChanged || cell.root.parentElement !== host)
        host.appendChild(cell.root);
      updateTile(cell, s, st, key, pos);
    }
  }
  renderToolbar(st, drawn.length);
  renderStrip(st);
}

function updateTile(cell, s, st, key, pos) {
  const stt = st.session.states[s.id];
  const stats = st.stats[s.id];
  headTitle(cell.head, s, cell.img, pos);
  cell.root.classList.toggle("selected",
    st.selected.includes(s.id));
  // D8: the accent belongs to SELECTION alone. Approx stats moved off the
  // header tint onto an explicit badge — VISIBLE while stats are missing,
  // approx or refining; hidden only once they are exact.
  cell.badge.hidden =
    s.semantics?.controls === "polarity"     // X2: stats are meaningless
    || (!(stats && stats.status !== "exact") && stats !== undefined);
  // R8: an override may now sit on ANY stream, including one discovery
  // classified — so the kind badge has to track it. A tile silently rendering
  // under a kind nobody can see is exactly the mislabeling risk D2's old
  // bare-only rule was really guarding against; the badge is what replaces it.
  const ov = stt.kind_override;
  cell.kbadge.textContent = ov ? `${ov} ⟲` : (s.kind ?? "bare");
  cell.kbadge.classList.toggle("overridden", !!ov);
  cell.kbadge.title = ov
    ? `treat as ${ov}${s.kind ? ` — discovered ${s.kind}` : ""}`
      + "; reset in the inspector"
    : "";
  // D14: two modes, checker | solid. "magenta" and "custom" were the same
  // rendering under two names; they migrate to solid on load (overlays.js).
  cell.root.classList.toggle("nan-solid", st.nanRender === "solid");
  if (st.nanRender === "solid")
    cell.root.style.setProperty("--nan-color",
                                st.settings?.nanColor ?? "#ff00ff");
  // Y4/Y5 (wave 3): placeholder tiles — staged/indexing streams exist in
  // the grid from discovery time; the loading splash lives HERE (owner:
  // "the placeholder tile is where the loading splash belongs").
  const status = s.status ?? "loaded";
  if (status !== "loaded") {
    cell.root.classList.add("gap");                 // neutral well (DH §1C)
    cell.root.classList.remove("decoding", "decode-error", "degraded");
    cell.pre = null;
    cell.img.removeAttribute("src");
    delete cell.img.dataset.src;
    const det = st.loadStatus?.detail;
    // Z2: per-stream live count from the aggregate map (old shape fallback)
    const live = det?.streams?.[s.id]
      ?? (det?.stream === s.id ? det.files : null);
    cell.note.textContent =
      status === "indexing"
        ? `loading… ${live ? `· ${live.toLocaleString()} files` : ""}`
        : status === "staged" ? "queued"
        : status === "cancelled" ? "cancelled"
        : s.error ?? "error";
    return;
  }
  if (s.error) {                                    // degraded / non-viewable
    cell.root.classList.add("degraded");
    cell.root.classList.remove("decoding", "decode-error");
    cell.pre = null;                                // stale preload dies too
    cell.img.removeAttribute("src");
    delete cell.img.dataset.src;                    // memo must die with src
    cell.note.textContent = s.error;
    return;
  }
  const k = key === null ? null : resolveKey(s, key, st.snap);
  if (k === null) {                                  // gap (neutral, DH §1C)
    cell.root.classList.add("gap");
    cell.root.classList.remove("decoding", "decode-error");
    cell.pre = null;                                // stale preload dies too
    cell.img.removeAttribute("src");
    delete cell.img.dataset.src;                    // memo must die with src
    const pad = (n) => String(n).padStart(5, "0");
    if (st.timeline.sync === "timestamp") {
      // stem-key hints would mix domains (finding 10) — key IS a timestamp.
      // D12: the honest reason is the tolerance, so name it.
      cell.note.innerHTML =
        `NO FRAME WITHIN ${st.settings?.tsTolerance ?? 0.5}s`;
      return;
    }
    const c = key === null ? {} : coverage(s.keys_runs, key);
    cell.note.innerHTML = `NO FRAME AT ${pad(key ?? 0)}<br>
      <small>stream covers ${s.frames} of ${st.timeline.keys.length}
      ${c.floor !== null || c.ceil !== null
        ? `· nearest ${c.floor ?? "—"} / ${c.ceil ?? "—"}` : ""}</small>`;
    return;
  }
  cell.root.classList.remove("gap", "degraded");
  cell.note.textContent = "";
  applyTileView(cell, st);            // region zoom: per-tile region zoom
  updateProbeMarks(cell, st);         // pinned probes: where the probes sit here
  // D12 match indication follows the active key mode: frame mode marks a
  // SNAPPED tile; ts mode within tau is clean (beyond tau it is a gap above).
  cell.mark.hidden = !(st.timeline.sync === "stem" && k !== key);
  const src = api.frameUrl(s.id, k, stt.view_rev);
  if (cell.img.dataset.src !== src) {
    cell.root.classList.add("decoding");             // hatch until load
    cell.img.dataset.src = src;
    // X1 (wave 2): double-buffer — decode OFF-DOM, assign when ready, so
    // the on-screen bitmap never blanks mid-swap (Chromium drops the old
    // frame the instant src changes; measured 10% blank rAF ticks at
    // 15 fps). A failed preload still assigns: the img's own error
    // handler carries the F11 latch flow unchanged.
    const pre = new Image();
    cell.pre = pre;                                  // latest preload wins
    pre.src = src;
    pre.decode().then(
      () => { if (cell.pre === pre) cell.img.src = src; },
      () => { if (cell.pre === pre) cell.img.src = src; });
  }
}

// region zoom: the tile's own zoom/pan. The BASE size comes from the well, which
// is never transformed — reading it off the <img> would feed the transform its
// own output. An untouched tile gets no transform at all, so the default really
// is today's rendering rather than a re-derivation of it.
export function tileView(st, sid) {
  return st.tileViews?.[sid] ?? DEFAULT_VIEW;
}

function applyTileView(cell, st) {
  const v = tileView(st, cell.root.dataset.sid);
  const img = cell.img;
  if (v === DEFAULT_VIEW || (v.zoom === 1 && v.cx === 0.5 && v.cy === 0.5)) {
    if (img.style.transform) img.style.transform = "";
    cell.root.classList.remove("zoomed");
    cell.root.querySelector("[data-unzoom]").hidden = true;
    return;
  }
  if (!img.naturalWidth) return;
  const well = cell.root.querySelector(".well").getBoundingClientRect();
  const c = containRect(well, { w: img.naturalWidth, h: img.naturalHeight });
  const t = transformFor(v, { w: c.width, h: c.height }, 1);
  img.style.transform = `translate(${t.tx}px, ${t.ty}px) scale(${t.scale})`;
  cell.root.classList.add("zoomed");
  cell.root.querySelector("[data-unzoom]").hidden = false;
}

// pinned probes: a probe is one normalized point, so it lands on a DIFFERENT pixel
// of every differently-sized stream — which is exactly what makes drawing it on
// each tile worth doing. Positioned against the picture (containRect), never the
// well, for the same reason pixelAt is: on a stream that is not 4:3 the two are
// not the same box.
function updateProbeMarks(cell, st) {
  const marks = cell.marks;
  if (!marks) return;
  const want = st.probeOn ? (st.probes ?? []) : [];
  if (!want.length) {
    if (marks.childElementCount) marks.innerHTML = "";
    return;
  }
  const img = cell.img;
  if (!img.naturalWidth) return;
  if (marks.childElementCount !== want.length)
    marks.innerHTML = want.map((_, i) =>
      `<i class="pmark"><b>${i + 1}</b></i>`).join("");
  const wr = cell.root.querySelector(".well").getBoundingClientRect();
  const c = containRect(img.getBoundingClientRect(),
                        { w: img.naturalWidth, h: img.naturalHeight });
  want.forEach((p, i) => {
    const el = marks.children[i];
    if (!el) return;
    el.style.left = `${c.left - wr.left + p.u * c.width}px`;
    el.style.top = `${c.top - wr.top + p.v * c.height}px`;
  });
}

// Reset one tile back to fitted. Exported because `r` (reset stream view) and
// the toolbar both mean it, and because the inspector owns the other half of
// that reset.
// The natural size of what a tile is currently showing, or null. Exported so
// jump to pixel can validate a typed coordinate against the real frame instead of
// guessing — and through the tiles map rather than a selector, because a sid is
// a PATH and would need escaping in one.
export function tileNatural(sid) {
  const img = tiles.get(sid)?.img;
  return img?.naturalWidth ? { w: img.naturalWidth, h: img.naturalHeight }
                           : null;
}

export function clearTileView(sid) {
  if (!state.tileViews?.[sid]) return;
  const next = { ...state.tileViews };
  delete next[sid];
  update({ tileViews: next });
}

export function setTileView(sid, view) {
  update({ tileViews: state.linkZoom
    ? Object.fromEntries(tileIds(state).map((id) => [id, view]))
    : { ...state.tileViews, [sid]: view } });
}

function select(sid, ev) {
  // review: shift-click range-selects; the browser's own shift-extend also
  // flashed a text selection across the grid. #grid is user-select:none and
  // the default is suppressed here.
  if (ev.shiftKey) ev.preventDefault();
  const cur = state.selected;
  let selected;
  const order = tileIds(state);
  const anchor = cur[cur.length - 1];
  if (ev.shiftKey && cur.length && order.indexOf(anchor) !== -1) {
    const a = order.indexOf(anchor), b = order.indexOf(sid);
    selected = order.slice(Math.min(a, b), Math.max(a, b) + 1);
  } else if (ev.ctrlKey || ev.metaKey) {
    selected = cur.includes(sid) ? cur.filter((x) => x !== sid)
                                 : [...cur, sid];
  } else selected = [sid];
  update({ selected });
}

async function computeExact(sid) {
  let st = await api.statsExact(sid);
  update({ stats: { ...state.stats, [sid]: st } });
  for (let i = 0; i < 120 && st.status === "refining"; i++) {
    await new Promise((r) => setTimeout(r, 500));
    st = await api.stats(sid);
  }
  update({ stats: { ...state.stats, [sid]: st } });
}

export async function ensureStats(sid) {             // lazy, once per stream
  if (state.stats[sid]) return;
  const s = streamById(sid);
  // Task 17b: a stats scan on a non-viewable stream decodes server-side
  // and its DecodeError latch CLOBBERS the profile's friendly note.
  // X2: polarity streams have no stats to fetch at all.
  // Y4: staged/indexing/cancelled streams have no frames to scan yet.
  if (!s || s.error || s.semantics?.controls === "polarity"
      || (s.status ?? "loaded") !== "loaded") return;
  const st = await api.stats(sid).catch(() => null);
  if (st) update({ stats: { ...state.stats, [sid]: st } });
}

// The pointer -> (frame, pixel) mapping, ONE spelling: the hover readout and
// D21's alt-click ask the same question of the same well, and two copies of
// this arithmetic would only drift.
//
// It used to map against the <img>'s bounding rect. That rect is the WELL —
// `inset: 0; width/height: 100%` inside a 4:3 box — while `object-fit: contain`
// letterboxes the picture inside it, so every stream whose aspect was not 4:3
// read back the wrong pixel, increasingly wrong toward the edges, and the
// clamp turned a point in the letterbox into an edge pixel that was never
// under the pointer. containRect() finds the picture; outside it there is no
// pixel and the honest answer is none, which is what the focus well (whose
// element box IS the picture) has always done.
export function pixelAt(img, sid, ev) {
  const k = resolveKey(streamById(sid), currentKey(), state.snap);
  if (k === null || !img.naturalWidth) return null;
  const nat = { w: img.naturalWidth, h: img.naturalHeight };
  const n = normalizedAt(ev.clientX, ev.clientY,
                         containRect(img.getBoundingClientRect(), nat));
  if (!insideImage(n)) return null;
  return { k, u: n.u, v: n.v,
           x: Math.min(nat.w - 1, Math.floor(n.u * nat.w)),
           y: Math.min(nat.h - 1, Math.floor(n.v * nat.h)) };
}

function wireHover(well, img, sid) {
  let last = 0;
  well.addEventListener("mousemove", async (ev) => {
    const now = Date.now();
    if (now - last < 50) return;                     // 50 ms debounce (DH Q4)
    last = now;
    const p = pixelAt(img, sid, ev);
    if (!p) return;
    const res = await api.value(sid, p.k, p.x, p.y).catch(() => null);
    // u,v ride along so a probe pinned from the readout is normalized from the
    // start — deriving it later would need the image size at that moment
    if (res) update({ hover: { sid, k: p.k, x: p.x, y: p.y,
                               u: p.u, v: p.v, res } });
  });
  well.addEventListener("mouseleave", () => update({ hover: null }));
  // D21: alt-click re-centres this stream's pins on the clicked pixel;
  // right-click restores what that displaced. The context menu is suppressed
  // on the WELL only — everywhere else in the page it stays the browser's.
  // Neither handler stops propagation: the click still selects the tile, so
  // the inspector shows the pins it just moved.
  well.addEventListener("click", (ev) => {
    if (!ev.altKey) return;
    const p = pixelAt(img, sid, ev);
    if (p) clickNormalize(sid, p.k, p.x, p.y);
  });
  well.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    clearClickNormalize(sid);
  });
  wireRegionZoom(well, img, sid);
}

// The region-zoom select. SHIFT+drag, because the tile well's other gestures
// are all taken and each for a reason: plain drag rearranges tiles,
// click selects, alt-click re-centres the range (D21), right-click reverts it,
// and ctrl/meta+wheel resizes tiles. Shift+CLICK still range-selects — a click
// is not a drag, and the native tile drag is suppressed for the shifted case in
// the dragstart handler below.
function wireRegionZoom(well, img, sid) {
  well.addEventListener("mousedown", (ev) => {
    if (!ev.shiftKey || ev.button !== 0 || !img.naturalWidth) return;
    ev.preventDefault();
    const band = document.createElement("div");
    band.className = "rubber";
    well.appendChild(band);
    const wr = well.getBoundingClientRect();
    const x0 = ev.clientX, y0 = ev.clientY;
    const draw = (e) => {
      const l = Math.min(x0, e.clientX) - wr.left;
      const t = Math.min(y0, e.clientY) - wr.top;
      band.style.left = `${l}px`;
      band.style.top = `${t}px`;
      band.style.width = `${Math.abs(e.clientX - x0)}px`;
      band.style.height = `${Math.abs(e.clientY - y0)}px`;
    };
    const up = (e) => {
      window.removeEventListener("mousemove", draw);
      window.removeEventListener("mouseup", up);
      band.remove();
      const nat = { w: img.naturalWidth, h: img.naturalHeight };
      const content = containRect(img.getBoundingClientRect(), nat);
      const a0 = normalizedAt(x0, y0, content);
      const a1 = normalizedAt(e.clientX, e.clientY, content);
      setTileView(sid, zoomToRegion(tileView(state, sid),
        { u0: a0.u, v0: a0.v, u1: a1.u, v1: a1.v },
        { width: content.width, height: content.height },
        { width: wr.width, height: wr.height }));
    };
    window.addEventListener("mousemove", draw);
    window.addEventListener("mouseup", up);
  });
}

// batch-1 review F2: this toolbar innerHTML-rebuilt on EVERY render — the
// same hazard S1 fixed in the session rail, on buttons the pointer aims at
// during playback. Build the skeleton once, delegate the clicks, update the
// text/classes in place (the Task 2 reconcile discipline).
let toolbarBuilt = false, toolbarBound = false;

function buildToolbar(el) {
  el.innerHTML = `<span class="rail-head">Streams</span>
    <span class="meta counter" id="g-counter"></span>
    <span class="meta" id="g-tiles"></span>
    <span class="tag tag-neutral pill-decoded" id="g-decoded"></span>
    <span class="zoom">
      <button data-z="-" title="zoom out 10% (−)">−</button>
      <span id="g-zoom"></span>
      <button data-z="+" title="zoom in 10% (+)">+</button>
      <button data-z="reset" title="reset to the default zoom (Settings)"
        >reset</button></span>
    <span class="fit">
      <button data-clean title="clean view (v)"><span class="icon"
        style="--icon:url(assets/icons/layout-grid.svg)"></span></button>
      <button data-fit="all" title="fit all tiles in view (0)">⊞</button>
      <button data-fit="width" title="fit tile width">↔</button>
      <button data-fit="height" title="fit tile height">↕</button>
      <button data-split
        title="split the grid into another pane — drag a tile into it">⫽</button>
      <button data-linkzoom
        title="apply a region zoom to EVERY tile, not just the one dragged"
        >link</button>
      <button data-regionreset
        title="clear every tile's region zoom (shift+drag a tile to set one)"
        >⤢ reset view</button></span>`;
  // batch-2 review F1: the SKELETON is rebuilt whenever focus mode wipes this
  // container (Task 8's DOM check), but the delegated listener lives on the
  // container itself, which PERSISTS — re-binding stacked one handler per
  // focus round-trip (zoom + became ~21% a click, clean view a silent no-op
  // at even counts). Skeleton and binding have different lifetimes; the bind
  // is once for the page.
  if (toolbarBound) return;
  toolbarBound = true;
  el.addEventListener("click", (ev) => {         // one listener, bound once
    const b = ev.target.closest("button");
    if (!b || !el.contains(b)) return;
    if (b.dataset.z !== undefined) {
      const z = b.dataset.z;                 // review S9: ±10%, not ±40 px
      if (z === "reset") return setZoom(state.settings?.defaultZoom ?? 200);
      return setZoom(z === "+" ? state.tileZoom * 1.1 : state.tileZoom / 1.1);
    }
    if (b.dataset.fit !== undefined) return fit(b.dataset.fit);
    if (b.hasAttribute("data-clean"))
      return update({ cleanView: !state.cleanView });
    if (b.hasAttribute("data-linkzoom"))
      return update({ linkZoom: !state.linkZoom });
    if (b.hasAttribute("data-regionreset")) return update({ tileViews: {} });
    if (b.hasAttribute("data-split")) {
      import("./overlays.js").then(({ saveSetting }) =>
        saveSetting({ panes: addPane(state.settings) }));
      return;
    }
  });
}

function renderToolbar(st, nTiles) {
  const el = document.getElementById("grid-toolbar");
  // Defect found by Task 8's probe (2026-08-17): focus mode OWNS this bar —
  // buildFocus overwrites it and teardownFocus empties it — so the batch-1
  // build-once flag alone claimed a skeleton that was no longer in the DOM,
  // and the first render after LEAVING focus threw on a null #g-counter
  // (grid dead until reload; dbl-click + Esc reached it). Check the DOM, not
  // just the flag — the same shape as the export sheet's `!exportBuilt ||
  // !root.querySelector(".export-sheet")`.
  if (!toolbarBuilt || !el.querySelector("#g-counter")) {
    buildToolbar(el);
    toolbarBuilt = true;
  }
  // D9: decode status for the CURRENT frame. Gap/degraded tiles are excluded
  // from BOTH sides — they are not expected to show an image, so counting
  // them would make a fully-decoded frame read as incomplete forever.
  let done = 0, total = 0;
  for (const [, cell] of tiles) {
    if (cell.root.classList.contains("gap")
        || cell.root.classList.contains("degraded")) continue;
    total += 1;
    if (!cell.root.classList.contains("decoding")) done += 1;
  }
  // D13: the toolbar showed the RAW key while the play bar showed the
  // RESOLVED frame + seconds — two counters disagreeing about "where are we".
  // Same string, same function, no second computation to drift.
  const pos = positionCounter(st);
  const counter = el.querySelector("#g-counter");
  if (counter.dataset.html !== pos.html) {   // pos.html carries <small> markup
    counter.dataset.html = pos.html;
    counter.innerHTML = pos.html;
  }
  counter.title = pos.title;            // .title takes TEXT — no esc() needed
  setText(el.querySelector("#g-tiles"), `${nTiles} tiles`);
  setText(el.querySelector("#g-decoded"), `${done}/${total} decoded`);
  const zoom = el.querySelector("#g-zoom");
  setText(zoom, `${Math.round(st.tileZoom / 2)}%`);
  zoom.title = `tile width ${st.tileZoom} px`;
  el.querySelector("[data-clean]").classList.toggle("on", st.cleanView);
  el.querySelector("[data-linkzoom]").classList.toggle("on", st.linkZoom);
  // the reset is only meaningful once something is zoomed — a dead-looking
  // button beats a live one that does nothing
  el.querySelector("[data-regionreset]").disabled =
    !Object.keys(st.tileViews ?? {}).length;
}

// review S9: zoom is MULTIPLICATIVE now (buttons/keys ±10%, wheel ±5%) — the
// old fixed ±40 px / ±20 px steps read as coarse jumps. Rounded to whole px
// for display; the smallest step (5% of the 120 px floor = 6 px) survives it.
// D10: playback advances only when every enabled tile for the current frame
// has arrived — OFFSCREEN INCLUDED (owner's explicit steer; no viewport
// gating). Hidden-via-eye streams have no tile at all, so they never count.
// F3: the straggler rule needs a DENOMINATOR, and it must be the tiles
// actually expecting an image — gap/degraded tiles never decode, so counting
// them inflated the allowance (at 22 tiles with 3 degraded, "10%" silently
// meant 3 of 19, not 3 of 22).
export function tileCounts() {
  let pending = 0, expecting = 0;
  for (const [, cell] of tiles) {
    if (cell.root.classList.contains("gap")
        || cell.root.classList.contains("degraded")) continue;
    expecting += 1;
    if (cell.root.classList.contains("decoding")) pending += 1;
  }
  return { pending, expecting };
}

export function setZoom(px) {
  update({ tileZoom: Math.round(Math.max(120, Math.min(420, px))),
           fitMode: "none" });
}

function fit(mode) {
  // split panes: fit against a PANE, not the row of them — with two panes the
  // full width is not what any tile has to fit into.
  const grid = document.getElementById("grid");
  const box = grid.querySelector(".panegrid") ?? grid;
  const n = tiles.size || 1;
  const gap = 12, pad = 24;
  const w = box.clientWidth - pad, h = box.clientHeight - pad;
  const aspect = (() => {
    const any = [...tiles.values()].find((t) => t.img.naturalWidth);
    return any ? any.img.naturalHeight / any.img.naturalWidth : 3 / 4;
  })();
  let px;
  if (mode === "width") px = w;
  else if (mode === "height") px = Math.floor((h - 30) / aspect);
  else {                                             // all: max px fitting n
    px = 420;
    while (px > 120) {
      const cols = Math.max(1, Math.floor((w + gap) / (px + gap)));
      const rows = Math.ceil(n / cols);
      if (rows * (px * aspect + 30 + gap) <= h) break;
      px -= 10;
    }
  }
  update({ tileZoom: Math.max(120, Math.min(420, px)), fitMode: mode });
}

// D11: prefetch a window of frames around the cursor so stepping is warm.
// Requests only — zero client computation (ADR 0006). NEVER while playing:
// the pacing loop owns fetches then, and racing it would fake readiness.
// NOTE (ts mode): resolveKey answers for the CURRENT resolved map, so the
// window collapses onto the current key and prefetch is a no-op there —
// warming ts mode needs a per-key resolve, which no endpoint offers yet.
const prefetched = new Set();
let prefetchTimer = null;
export function schedulePrefetch() {
  clearTimeout(prefetchTimer);
  if (state.playing) return;
  prefetchTimer = setTimeout(() => {
    if (state.playing) return;      // F4: playback may have started in the
                                    // 200 ms since this was scheduled
    const n = state.settings?.prefetchWindow ?? 8;
    if (!n || !state.session) return;
    const keys = state.timeline.keys;
    const around = [];
    for (let d = 1; d <= n; d++) {
      if (state.cursor + d < keys.length) around.push(keys[state.cursor + d]);
      if (state.cursor - d >= 0) around.push(keys[state.cursor - d]);
    }
    // split panes: DRAWN, not enabled. A collapsed pane's streams stay enabled
    // and stay on the timeline, but they have no tile — and a prefetch that
    // still followed `enabled` would decode their whole window, server-side,
    // into the RAM cache, forever, for something nobody is looking at. This is
    // the one line panes had to change.
    const drawn = new Set(drawnSids(tileIds(state), state.settings));
    const enabled = tilesOf(state)
      .filter((s) => !s.error && drawn.has(s.id));
    for (const key of around)
      for (const s of enabled) {
        const k = resolveKey(s, key, state.snap);
        if (k === null) continue;
        const src = api.frameUrl(s.id, k, state.session.states[s.id].view_rev);
        if (!prefetched.has(src)) {
          prefetched.add(src);
          const im = new Image();
          im.src = src;                  // browser cache warms; server RAM
        }                                //   cache warms via the decode
      }
    if (prefetched.size > 2000) prefetched.clear();   // crude bound
  }, 200);
}

// the condensed transport (A + C): ONE status line. The grid's strip and the transport's
// chip row were two thin rows either side of the picture, separated by a
// divider and two sets of padding; they are one row now, and the mode chips
// sit beside the readout they qualify.
//
// The skeleton is built ONCE PER MODE and only #s-readout's content changes
// after that. Focus mode used to rewrite the whole strip on every hover, which
// with controls in it is the S1 hazard exactly: a rebuild between mousedown and
// mouseup destroys the control the click was travelling to. `tail` is the only
// part that differs between the two modes.
export function ensureStrip(el, mode, tail) {
  if (el.dataset.stripMode === mode && el.querySelector("#s-readout"))
    return;
  el.dataset.stripMode = mode;
  // Z1 (wave 4): the hover readout's always-visible home — first in the
  // strip, flex-grown so appearing/vanishing never shifts its neighbours
  el.innerHTML = `<span id="s-readout"></span>${MODE_CHIPS_HTML}${tail}`;
  wireModeChips();
}

export function stripReadout(el, st) {
  const ro = el.querySelector("#s-readout");
  if (!ro) return;
  const html = stripReadoutHtml(st);
  if (ro.dataset.html !== html) { ro.dataset.html = html; ro.innerHTML = html; }
  syncModeChips(el, st);
}

function renderStrip(st) {
  const el = document.getElementById("grid-strip");
  ensureStrip(el, "grid",
    `<span id="s-count"></span>
     <span class="legend"><i class="approx-chip">≈</i> approx stats</span>`);
  stripReadout(el, st);
  setText(el.querySelector("#s-count"),
          `${tiles.size} tiles · ${st.tileZoom} px wide`);
}

// tile drag: drag tiles into the order you want. The order is CLIENT state
// (localStorage, like rail width and theme) and deliberately not server state:
// export and "Open in…" walk session.streams, so a server-side order would
// silently reorder your output. tests/js/invariants pins that.
//
// Delegated on #grid, which outlives every tile, so a tile created mid-drag
// (a load landing) cannot arrive unwired.
let dragSid = null;

const clearDropMarks = () => {
  for (const t of document.querySelectorAll(".tile.drop-before, .tile.drop-after"))
    t.classList.remove("drop-before", "drop-after");
  for (const p of document.querySelectorAll(".pane.dropinto"))
    p.classList.remove("dropinto");
};

// Geometry only: which tile, and which half of it. Everything that can be
// wrong about the resulting order lives in order.js and is tested there.
const dropSide = (tile, clientX) => {
  const r = tile.getBoundingClientRect();
  return clientX >= r.left + r.width / 2;          // true = drop AFTER it
};

const gridRoot = document.getElementById("grid");

gridRoot.addEventListener("dragstart", (ev) => {
  const tile = ev.target.closest(".tile");
  if (!tile) return;
  // shift+drag belongs to the region select. Without this the
  // native drag starts on the first pointer move and the rubber band never
  // gets a mousemove of its own.
  if (ev.shiftKey) return ev.preventDefault();
  dragSid = tile.dataset.sid;
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", dragSid);   // Firefox needs a payload
  tile.classList.add("dragging");
});

gridRoot.addEventListener("dragover", (ev) => {
  if (!dragSid) return;
  ev.preventDefault();                              // "yes, you may drop here"
  ev.dataTransfer.dropEffect = "move";
  clearDropMarks();
  // split panes: highlight the PANE the drop would land in, so "this moves it
  // there" is visible before the mouse comes up
  const paneEl = ev.target.closest("[data-pane]");
  if (paneEl && paneOfSid(state.settings, dragSid) !== paneEl.dataset.pane)
    paneEl.classList.add("dropinto");
  const tile = ev.target.closest(".tile");
  if (!tile || tile.dataset.sid === dragSid) return;
  const r = tile.getBoundingClientRect();
  tile.classList.add(ev.clientX < r.left + r.width / 2
    ? "drop-before" : "drop-after");
});

gridRoot.addEventListener("drop", async (ev) => {
  if (!dragSid) return;
  ev.preventDefault();
  const tile = ev.target.closest(".tile");
  const paneEl = ev.target.closest("[data-pane]");
  const order = tileIds(state);
  const moved = dragSid;
  dragSid = null;
  clearDropMarks();
  const next = orderAfterDrop(order, moved, tile?.dataset.sid ?? null,
                              tile ? dropSide(tile, ev.clientX) : false);
  const patch = { tileOrder: next };
  // split panes: dropping into a pane MOVES the stream there. The same drag
  // does both jobs — where you drop says which pane, and where in the pane
  // says the order — so there is no second gesture to learn.
  if (paneEl && paneOfSid(state.settings, moved) !== paneEl.dataset.pane)
    patch.paneOf = assignPane(state.settings, moved, paneEl.dataset.pane);
  const { saveSetting } = await import("./overlays.js");
  saveSetting(patch);
});

gridRoot.addEventListener("dragend", () => {
  dragSid = null;
  clearDropMarks();
  for (const t of document.querySelectorAll(".tile.dragging"))
    t.classList.remove("dragging");
});

gridRoot.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-pane-collapse], [data-pane-close]");
  if (!b) return;
  ev.stopPropagation();                       // never selects a tile underneath
  const { saveSetting } = await import("./overlays.js");
  if (b.dataset.paneCollapse)
    return saveSetting({ panes: togglePane(state.settings,
                                           b.dataset.paneCollapse) });
  saveSetting(removePane(state.settings, b.dataset.paneClose));
});

// The splitter resizes the pane on its LEFT against the one on its right, in
// flex units. Written on release, not per pointermove, for the same reason the
// filmstrip divider is (F4): localStorage at pointer rate.
gridRoot.addEventListener("pointerdown", (ev) => {
  const sp = ev.target.closest("[data-split]");
  if (!sp) return;
  ev.preventDefault();
  sp.setPointerCapture(ev.pointerId);
  const right = sp.nextElementSibling;
  const left = sp.previousElementSibling;
  if (!right || !left) return;
  const lw = left.getBoundingClientRect().width;
  const rw = right.getBoundingClientRect().width;
  const panes = paneList(state.settings);
  const lp = panes.find((p) => p.id === left.dataset.pane);
  const rp = panes.find((p) => p.id === right.dataset.pane);
  const total = (lp?.size ?? 1) + (rp?.size ?? 1);
  const x0 = ev.clientX;
  let frac = lw / Math.max(1, lw + rw);
  const move = (e) => {
    frac = Math.min(0.9, Math.max(0.1,
      (lw + (e.clientX - x0)) / Math.max(1, lw + rw)));
    left.style.flex = `${total * frac} 1 0`;
    right.style.flex = `${total * (1 - frac)} 1 0`;
  };
  const up = async () => {
    sp.removeEventListener("pointermove", move);
    sp.removeEventListener("pointerup", up);
    const { saveSetting } = await import("./overlays.js");
    let next = resizePane(state.settings, lp.id, total * frac);
    next = resizePane({ ...state.settings, panes: next }, rp.id,
                      total * (1 - frac));
    saveSetting({ panes: next });
  };
  sp.addEventListener("pointermove", move);
  sp.addEventListener("pointerup", up);
});

gridRoot.addEventListener("wheel", (ev) => {
  if (!(ev.ctrlKey || ev.metaKey)) return;
  ev.preventDefault();
  setZoom(ev.deltaY < 0 ? state.tileZoom * 1.05 : state.tileZoom / 1.05);
}, { passive: false });
