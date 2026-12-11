import { api } from "../api.js";
import { currentKey, inspectorSid, state, update } from "../state.js";
import { esc } from "../util.js";
import { resolveKey, schedulePrefetch, tileCounts } from "./grid.js";

let advanceTimes = [];

// D3: markers are KEY VALUES in the active domain, so an index needs a
// lookup. They are always set from currentKey(), so indexOf is exact.
export const idxOf = (k) => state.timeline.keys.indexOf(k);
const loopRange = () => {                   // [inIdx, outIdx] or null
  if (state.loopIn === null || state.loopOut === null) return null;
  const a = idxOf(state.loopIn), b = idxOf(state.loopOut);
  if (a === -1 || b === -1) return null;
  return [Math.min(a, b), Math.max(a, b)];
};
export function seekHome() {
  seek(state.loopIn !== null && idxOf(state.loopIn) !== -1
    ? idxOf(state.loopIn) : 0);
}
export function seekEnd() {
  seek(state.loopOut !== null && idxOf(state.loopOut) !== -1
    ? idxOf(state.loopOut) : state.timeline.keys.length - 1);
}

export function seek(i) {
  const n = state.timeline.keys.length;
  if (!n) return;
  let cursor = Math.max(0, Math.min(n - 1, i));
  const lr = loopRange();                   // D3: playback stays in the range
  if (state.playing && lr) cursor = Math.max(lr[0], Math.min(lr[1], cursor));
  update({ cursor });
  if (state.timeline.sync === "timestamp") syncResolve();
  // stem mode needs no per-seek fetch any more: the whole stem->ns map is
  // already in hand (ST3c), so the seconds come free on every tick.
  schedulePrefetch();                     // D11
}

// Task 1's bulk endpoint: ONE request per stream for the WHOLE stem->ns map,
// memoized as a PROMISE so concurrent callers share the flight. `null`
// memoizes "this stream has no metadata". Replaces the per-(sid,key)
// /api/metadata fetch the mode switch used to await (P1: 2.5 s, 404 on key 0).
const tsMaps = new Map();          // sid -> Promise<Map<stemKey, ns> | null>

export function tsMap(sid) {
  if (!tsMaps.has(sid))
    // batch-1 review F3: `.catch(() => null)` memoized the FAILURE — one
    // dropped request and that stream had no seconds for the page's life.
    // Drop the entry instead, so the next need re-fetches.
    tsMaps.set(sid, api.timestamps(sid).then(
      (r) => new Map(Object.entries(r.map).map(([k, v]) => [Number(k), v])),
      () => { tsMaps.delete(sid); return null; }));
  return tsMaps.get(sid);
}

// F3: both memos live for the page's life, so an unloaded stream would keep
// its map forever. main.js prunes them against the live session on every
// refresh (the same prune step that drops stale selection/focus ids).
export function pruneTsMaps(known) {
  for (const m of [tsMaps, tsReady])
    for (const sid of [...m.keys()]) if (!known.has(sid)) m.delete(sid);
}

// ST3c: renderers cannot await, so they read this synchronous view of the
// landed maps and kick the fetch through ensureTsMap. Because the whole map
// arrives at once, the seconds survive PLAYBACK — v1 skipped the per-(sid,key)
// fetch while playing (it cost 2.5 s a call), which is why the owner saw the
// seconds vanish the moment play started.
const tsReady = new Map();         // sid -> Map<stemKey, ns> | null

function ensureTsMap(sid) {
  if (!sid || tsReady.has(sid)) return;
  tsReady.set(sid, null);                  // claim it: never fetch twice
  // F3 note: the claim is kept even when the fetch failed. Renderers run at
  // playback rate, so dropping it here would retry at render rate against a
  // sick server. The retry comes from an explicit caller (the mode switch,
  // which awaits tsMap directly) or after a prune — never from a render.
  tsMap(sid).then((m) => { tsReady.set(sid, m); update({}); });
}

const nsFor = (sid, key) => tsReady.get(sid)?.get(key) ?? null;

// D13: ONE rule for "where are we". The play bar and the streams toolbar were
// two independent computations of the same thing — and they disagreed (the
// toolbar showed the RAW key, the play bar the resolved frame + seconds).
// Copies only drift, so both call this (mind.md: dedupe the RULE).
export function positionCounter(st) {
  if (!st.session) return { html: "", text: "", title: "" };
  const pad = (n) => String(n).padStart(5, "0");
  const secs = (v) => `${(v / 1e9).toFixed(4)} s`;
  const keys = st.timeline.keys;
  const key = keys[st.cursor] ?? null;
  const isTs = st.timeline.sync === "timestamp";
  const selSid = inspectorSid() ?? st.session.streams[0]?.id;
  // F9c: in ts mode the frame half must agree with what the TILE shows —
  // resolveKey applies tau (and F2's existing-frames filter), so a match
  // beyond tolerance reads "—" instead of naming a frame nobody displays.
  const selStream = selSid ? st.session.streams.find((s) => s.id === selSid)
                           : null;
  const frameKey = isTs
    ? (selStream ? resolveKey(selStream, key, st.snap) : null) : key;
  if (!isTs) ensureTsMap(selSid);       // lazy, once per stream, memoized
  const ns = isTs ? key : (key === null ? null : nsFor(selSid, key));
  const last = keys.length ? keys[keys.length - 1] : null;
  // ST4: the tile tooltip needs the SAME position as plain text (.title takes
  // no markup). Built from the same pieces here rather than stripped from the
  // html downstream — one rule, two renderings, no second computation.
  const head = `frame ${frameKey === null ? "—" : pad(frameKey)}${
    ns === null ? "" : ` · ${secs(ns)}`}`;
  const tail = last === null ? "—" : (isTs ? secs(last) : pad(last));
  return {
    html: `${head} <small>/ ${tail}</small>`,
    text: `${head} / ${tail}`,
    title: ns === null ? "" : `${ns} ns`,
  };
}

async function syncResolve() {
  const ts = currentKey();
  if (ts === null) return;
  const r = await api.resolve(ts).catch(() => null);
  if (r) update({ resolved: r.resolved });
}

export function step(d) { seek(state.cursor + d); }

// D10: decode-paced playback. The fixed-interval timer advanced on the clock
// whether or not the frames had arrived, so at 22 streams the grid played a
// hatch field. Now each tick waits for tileCounts().pending === 0, with a per-tick
// skip-cap of 2x the frame period so one straggler cannot freeze playback.
let playToken = 0;

export function setPlaying(on) {
  playToken += 1;                        // invalidates any scheduled step
  const lr0 = loopRange();
  if (on && !state.loop
      && state.cursor >= (lr0 ? lr0[1] : state.timeline.keys.length - 1))
    seek(lr0 ? lr0[0] : 0);                                        // 10c
  update({ playing: on });
  if (!on) return;
  advanceTimes = [];                     // stale stamps would fake decode-bound
  const token = playToken;
  const period = () => 1000 / state.fps;

  const step_ = () => {
    if (token !== playToken || !state.playing) return;
    const lr = loopRange();                 // D3: loopOut ends, loopIn wraps
    const endIdx = lr ? lr[1] : state.timeline.keys.length - 1;
    const wrapIdx = lr ? lr[0] : 0;
    const atEnd = state.cursor >= endIdx;
    if (atEnd && !state.loop) { setPlaying(false); return; }
    advanceTimes.push(performance.now());
    if (advanceTimes.length > 20) advanceTimes.shift();
    const span = advanceTimes.length > 1
      ? advanceTimes[advanceTimes.length - 1] - advanceTimes[0] : 0;
    state.actualFps = span                       // sanctioned bypass (v1)
      ? (advanceTimes.length - 1) / (span / 1000) : null;
    seek(atEnd ? wrapIdx : state.cursor + 1);
    waitThenSchedule();
  };

  const waitThenSchedule = () => {
    const started = performance.now();
    const cap = period() * 2;                    // D10 skip-cap
    const poll = () => {
      if (token !== playToken || !state.playing) return;
      const { pending, expecting } = tileCounts();
      const ready = pending === 0;
      // batch-2 D-1: the cap exists to skip ONE dead straggler, never to
      // power through a systemically cold cache — releasing the tick with
      // everything pending is the original bug at a different speed.
      // Measured: cold 30 fps released every tick (0% ready at advance).
      // F3 decision: at <=2 expecting tiles the straggler concept
      // degenerates — the cap NEVER releases (fully decode-bound). A dead
      // stream is already excluded as degraded; a slow one holds playback
      // honestly rather than being skipped past.
      const threshold = expecting <= 2 ? 0
        : Math.max(1, Math.ceil(expecting * 0.1));
      const stragglerOnly = pending <= threshold && threshold > 0;
      const waited = performance.now() - started;
      const due = Math.max(0, period() - waited);
      if (ready || (waited >= cap && stragglerOnly))
        setTimeout(step_, ready ? due : 0);
      else setTimeout(poll, 16);
    };
    poll();
  };

  waitThenSchedule();
}

export function setFps(v) {
  const n = Math.round(Number(v));
  const fps = Number.isFinite(n) ? Math.max(1, Math.min(120, n)) : state.fps;
  update({ fps });
  if (state.playing) setPlaying(true);     // re-arm at the new rate
}

let built = false;
export function renderTransport(st) {
  const el = document.getElementById("transport");
  if (!st.session) return;
  if (!built) { buildTransport(el); built = true; }
  updateTransport(el, st);
}

// Built ONCE (Task 12b convention: hot-path renderers reconcile). Handlers
// read live `state` at event time, so they never need rebinding — and the
// fps input is never destroyed while the user is typing in it.
function buildTransport(el) {
  el.innerHTML = `
    <div class="t-row1">
      <button data-t="home" title="first frame (home)">\u21e4</button>
      <button data-t="-1" title="step back 1 frame (\u2190 \u00b7 shift \u00d710)">\u25c0</button>
      <button data-t="play" id="t-play" class="btn-primary"
        title="play / pause (space)">\u25b6</button>
      <button data-t="+1" title="step forward 1 frame (\u2192 \u00b7 shift \u00d710)">\u25b6</button>
      <button data-t="end" title="last frame (end)">\u21e5</button>
      <span class="counter" id="t-counter"></span>
      <span class="fpsbox"><input id="fps" class="input" inputmode="numeric"
        title="playback rate (\u2191 / \u2193 \u00b7 enter applies)">
        fps <small id="t-bound"></small></span>
      <button data-t="loop" id="t-loop" title="loop at the end (l)">\u27f3</button>
    </div>
    <div class="bandwrap">
      <canvas id="coverage" height="26"></canvas>
      <div class="bandnames" id="band-names"></div>
      <div class="framechip" id="band-chip" hidden></div>
      <button class="bandtoggle" id="band-toggle"
        title="expand / collapse the coverage band">▾</button>
    </div>
    <div class="bandlegend" id="band-legend" hidden>
      <span class="lg"><i class="lg-present"></i>frame present</span>
      <span class="lg"><i class="lg-gap"></i>gap</span>
      <span class="lg"><i class="lg-hidden"></i>hidden stream</span>
      <span class="lg"><i class="lg-play"></i>playhead</span>
    </div>
    </div>`;
  // the condensed transport (A + C, owner 2026-09-01): the third row is gone. Its hint text
  // was already the `?` sheet's job — and since the keys became rebindable the sheet renders
  // from the binding table, so it is the ONLY place that stays right after a
  // rebind. Its two segmented controls moved down into the fused status line
  // (ui/modechips.js), beside the readout they qualify.
  el.querySelectorAll("[data-t]").forEach((b) =>
    b.addEventListener("click", () => {
      const t = b.dataset.t;
      const keys = state.timeline.keys;
      if (t === "home") seekHome();
      else if (t === "end") seekEnd();
      else if (t === "play") setPlaying(!state.playing);
      else if (t === "loop") update({ loop: !state.loop });
      else step(Number(t));
    }));
  const fps = el.querySelector("#fps");
  fps.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { setFps(Number(fps.value)); fps.blur(); }
    if (ev.key === "Escape") { fps.value = state.fps; fps.blur(); }
    ev.stopPropagation();                  // don't trigger the global keymap
  });
  el.querySelector("#band-toggle").addEventListener("click",
    () => update({ bandTall: !state.bandTall }));
}

// the condensed transport: the key-mode switch, extracted so the chips can live in the
// status line while the machinery stays here with tsMap and syncResolve.
export async function switchKeyMode(mode) {
  // ST3a: the click has already flipped the radio natively, so the
  // control is showing a mode the state has NOT reached. Snap it back
  // at once and disable both while the switch is in flight — a radio
  // that displays an unreached mode is the lie P1 produced. Re-enabled
  // and re-synced in the `finally`, whatever happens.
  if (state.syncSwitching) return update({});
  update({ syncSwitching: true });
  try {
    // review P2: switching key mode threw the position away (cursor 0).
    // Carry it across the domain change — stem key <-> timestamp — and
    // land on the nearest key of the NEW timeline.
    const prevKey = currentKey();            // stem key or ts
    await api.patchSession({ sync: mode });
    const timeline = await api.timeline();
    let cursor = 0;
    if (prevKey !== null && timeline.keys.length) {
      let target = prevKey;
      if (mode === "timestamp") {
        // stem -> ts: the selected (or first) stream's stamp, from the
        // BULK map (Task 1). The per-(sid,key) /api/metadata fetch this
        // replaced cost 2.5 s uncached and 404'd on key 0 — P1 exactly.
        const sid = inspectorSid() ?? state.session.streams[0]?.id;
        const m = sid ? await tsMap(sid) : null;
        const ts = m?.get(prevKey);
        if (ts != null) target = ts;
      } else {
        // ts -> stem: resolve the previous ts back to a stem key
        const r2 = await api.resolve(prevKey).catch(() => null);
        const k = r2 && Object.values(r2.resolved).find((v) => v !== null);
        if (k != null) target = typeof k === "object" ? k.key : k;
      }
      let best = 0;
      timeline.keys.forEach((k, i) => {
        if (Math.abs(k - target) < Math.abs(timeline.keys[best] - target))
          best = i;
      });
      cursor = best;
    }
    // D3 note: markers live in the active domain and do NOT translate —
    // clearing is the simplest honest behaviour (recorded as deferred).
    update({ timeline, cursor, resolved: {},
             loopIn: null, loopOut: null });
    if (mode === "timestamp") syncResolve();
  } catch (e) {
    // batch-1 review F4: the PATCH may have LANDED and a LATER await
    // thrown (timeline, resolve, bulk map). The `finally` re-syncs the
    // radios to the CLIENT's state — which would then show the old mode
    // while the server sits on the new one: P1's lying radio, reached by
    // the error path. Re-read the server's timeline first, best-effort,
    // so the re-sync lands on SERVER truth.
    const t = await api.timeline().catch(() => null);
    if (t) {
      update({ timeline: t, resolved: {}, loopIn: null, loopOut: null,
               cursor: Math.min(state.cursor,
                                Math.max(0, t.keys.length - 1)) });
      if (t.sync === "timestamp") syncResolve();
    }
    window.alert(e.message);
  } finally {
    update({ syncSwitching: false });     // re-enable + re-sync the chips
  }
}

function updateTransport(el, st) {
  el.querySelector("#t-play").textContent = st.playing ? "\u2759\u2759" : "\u25b6";
  // D5/D13: frame number AND seconds, from the ONE shared formatter the
  // streams toolbar also renders. Boot / selection change / key-mode switch
  // don't go through seek(); positionCounter's ensureTsMap is memoized per
  // stream, so calling it from a renderer cannot loop (the same memoized-
  // fetch-from-renderer pattern as focus.js's fetchClipped).
  const counter = el.querySelector("#t-counter");
  const pos = positionCounter(st);
  counter.innerHTML = pos.html;
  counter.title = pos.title;
  const f = el.querySelector("#fps");
  if (document.activeElement !== f) f.value = st.fps;   // never a focused input
  el.querySelector("#t-bound").textContent =
    st.actualFps && st.playing && st.actualFps < st.fps * 0.9
      ? `actual ${st.actualFps.toFixed(1)} / decode-bound` : "";
  const loop = el.querySelector("#t-loop");
  loop.classList.toggle("on", st.loop);
  loop.setAttribute("aria-pressed", String(st.loop));
  // ST3a's radio sync moved with the radios — ui/modechips.js syncModeChips().
  drawCoverage(st);
}

function drawCoverage(st) {
  const cv = document.getElementById("coverage");
  if (!cv || !st.session) return;
  const H = st.bandTall ? 60 : 26;                    // DH 1D
  const names = document.getElementById("band-names");
  const chip = document.getElementById("band-chip");
  document.getElementById("band-legend").hidden = !st.bandTall;
  document.getElementById("band-toggle").textContent = st.bandTall ? "▴" : "▾";
  cv.style.height = `${H}px`;
  const keys = st.timeline.keys;
  if (!keys.length) return;
  cv.width = cv.clientWidth || cv.parentElement.clientWidth;
  cv.height = H;
  const ctx = cv.getContext("2d");
  const css = (v) => getComputedStyle(document.documentElement)
    .getPropertyValue(v).trim();
  const streams = st.session.streams;
  const rowH = Math.max(2, Math.floor(H / streams.length));
  const lo = keys[0], hi = keys[keys.length - 1], span = Math.max(1, hi - lo);
  const X = (k) => (k - lo) / span * cv.width;
  ctx.clearRect(0, 0, cv.width, H);
  streams.forEach((s, i) => {
    const on = st.session.states[s.id].enabled;
    ctx.fillStyle = css(on ? "--color-neutral-800" : "--color-neutral-400");
    if (st.timeline.sync === "stem")
      for (const [a, b] of s.keys_runs)
        ctx.fillRect(X(a), i * rowH, Math.max(1, X(b) - X(a)), rowH - 1);
    else {                                  // ts mode: presence, not runs
      const mapped = !(st.timeline.no_timestamp ?? []).includes(s.name);
      if (!mapped) ctx.fillStyle = css("--color-neutral-300");   // gap ink
      ctx.fillRect(0, i * rowH, cv.width, rowH - 1);
    }
  });
  // Z3 (wave 4): trim handles are ALWAYS drawn, at the effective window —
  // null means "track the timeline edge", which is what keeps a handle
  // honest while the staged tree is still growing the timeline. A
  // narrower-than-full window GRAYS OUT the outside (owner add-on) instead
  // of the old inside accent wash.
  const xi = X(st.loopIn ?? lo);
  const xo = X(st.loopOut ?? hi);
  if (st.loopIn !== null || st.loopOut !== null) {
    ctx.save();
    ctx.globalAlpha = 0.45;
    ctx.fillStyle = css("--color-bg");
    ctx.fillRect(0, 0, Math.min(xi, xo), H);
    ctx.fillRect(Math.max(xi, xo), 0, cv.width - Math.max(xi, xo), H);
    ctx.restore();
  }
  ctx.fillStyle = css("--color-accent");
  for (const x of [xi, xo]) {               // stem + top grab tab each
    ctx.fillRect(x - 1, 0, 2, H);
    const tx = Math.min(Math.max(x, 3), cv.width - 3);  // tab stays visible
    ctx.fillRect(tx - 3, 0, 6, 5);          //   even parked on an edge
  }
  const px = X(currentKey() ?? lo);        // elapsed wash + playhead
  ctx.fillStyle = "rgba(32,30,29,.08)";
  ctx.fillRect(0, 0, px, H);
  ctx.fillStyle = css("--color-accent");
  ctx.fillRect(px - 1, -4, 2, H + 8);
  // tall mode: per-stream names + the frame chip (DH 1D — the tall band has
  // no adjacent counter, so it carries its own). DOM overlays, not canvas
  // text: they are pointer-transparent and stay escapable.
  if (st.bandTall) {
    names.innerHTML = streams.map((s, i) =>
      `<span style="top:${i * rowH}px">${esc(s.name)}</span>`).join("");
    names.hidden = false;
    const k = currentKey();
    chip.hidden = false;
    chip.textContent = k === null ? "—"
      : st.timeline.sync === "stem" ? String(k).padStart(5, "0")
      : `${(k / 1e9).toFixed(4)} s`;        // F9d: ts mode reads in seconds
    chip.style.left = `${px}px`;
  } else {
    names.innerHTML = "";
    names.hidden = true;
    chip.hidden = true;
  }
  cv.onmousedown = (ev) => {
    const bestIdx = (e) => {
      const r = cv.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      const target = lo + frac * span;     // nearest master key
      let best = 0;
      keys.forEach((k, i) => {
        if (Math.abs(k - target) < Math.abs(keys[best] - target)) best = i; });
      return best;
    };
    const seekAt = (e) => seek(bestIdx(e));
    // D3: grabbing a marker drags it; the proximity test runs FIRST so a
    // scrub never steals a marker that is under the pointer. Z3: the test
    // uses EFFECTIVE positions, so an edge handle is grabbable while its
    // marker is still null — the first drag materializes it.
    const px0 = ev.clientX - cv.getBoundingClientRect().left;
    const near = (k) => Math.abs(X(k) - px0) <= 6;
    const which = near(st.loopIn ?? lo) ? "loopIn"
      : near(st.loopOut ?? hi) ? "loopOut" : null;
    if (which) {
      const moveM = (e) => update({ [which]: keys[bestIdx(e)] });
      const upM = () => {
        window.removeEventListener("mousemove", moveM);
        window.removeEventListener("mouseup", upM);
        if (state.loopIn !== null && state.loopOut !== null
            && state.loopIn > state.loopOut)          // keep in <= out
          update({ loopIn: state.loopOut, loopOut: state.loopIn });
        // Z3: a handle parked back on its own edge returns to null — full
        // width means "no loop", and null keeps tracking a growing timeline
        if (state.loopIn !== null && idxOf(state.loopIn) === 0)
          update({ loopIn: null });
        if (state.loopOut !== null
            && idxOf(state.loopOut) === keys.length - 1)
          update({ loopOut: null });
      };
      window.addEventListener("mousemove", moveM);
      window.addEventListener("mouseup", upM);
      return;
    }
    seekAt(ev);
    const move = (e) => seekAt(e);
    const up = () => { window.removeEventListener("mousemove", move);
                       window.removeEventListener("mouseup", up); };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };
}
