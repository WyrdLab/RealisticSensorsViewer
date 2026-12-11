import { api } from "../api.js";
import { state, update } from "../state.js";
import { esc } from "../util.js";
import { tilesOf } from "../order.js";
import { buildTargets, decodeCount, makeProbe, maxHalfWindow, windowIndices }
  from "../probes.js";
import { resolveKey } from "./grid.js";
import { toCsv } from "../csv.js";

// pinned probes — the pinned-probe panel.
//
// EXPLICITLY activated. Hover stays exactly what it always was: the instant
// one-pixel readout. This is the other thing — a point you place on purpose,
// read across every stream and across a window of frames, in one request.

const half = (st) =>
  Math.min(st.probeWindow ?? 5, maxHalfWindow(tilesOf(st).length));

// The request, or null when there is nothing to ask. Kept separate from the
// fetch so the panel can show the shape (and the cost) before anything is sent.
export function probeRequest(st) {
  if (!st.probeOn || !st.probes?.length || !st.session) return null;
  const keys = st.timeline.keys;
  if (!keys.length) return null;
  const idx = windowIndices(st.cursor, half(st), keys.length);
  const targets = buildTargets(tilesOf(st), keys, idx,
                               (s, k) => resolveKey(s, k, st.snap));
  if (!Object.keys(targets).length) return null;
  return { idx,
           points: st.probes.map((p) => ({ u: p.u, v: p.v })),
           targets };
}

// Memoized on the REQUEST, so a render caused by anything else (a playback
// tick, a stat landing, a hover) does not re-ask. Never called while playing:
// the pacing loop owns fetches then, and racing it would fake readiness — the
// same rule schedulePrefetch keeps.
let lastSig = "";
let inFlight = false;

export function maybeFetchProbes(st) {
  if (st.playing) return;
  const req = probeRequest(st);
  if (!req) { lastSig = ""; return; }
  const sig = JSON.stringify([req.points, req.targets]);
  if (sig === lastSig || inFlight) return;
  lastSig = sig;
  inFlight = true;
  api.probe(req.points, req.targets)
    .then((r) => update({ probeData: r }))
    .catch((e) => update({ probeData: { error: e.message } }))
    .finally(() => { inFlight = false; });
}

const cellText = (res) => {
  if (!res) return "—";
  if (res.sentinel) return `${res.value}*`;
  if (res.no_hit) return "NaN";
  if (Array.isArray(res.value)) return res.value.join(",");
  return typeof res.value === "number" ? res.value.toPrecision(5) : "—";
};

// The table as DATA — header row plus one row per frame offset. The rail, the
// wide sheet and the CSV all render from this, so the file you export is the
// table you were looking at rather than a second computation of it.
export function probeRows(st, probeIdx) {
  const req = probeRequest(st);
  const data = st.probeData?.values;
  if (!req || !data) return null;
  const streams = tilesOf(st);
  const keys = st.timeline.keys;
  const head = ["offset", "frame", ...streams.map((s) => s.name)];
  const rows = req.idx.map((i) => {
    const off = i - st.cursor;
    const cells = streams.map((s) => {
      const k = resolveKey(s, keys[i], st.snap);
      const at = k === null ? null : data[s.id]?.[String(k)];
      // null from the server is a GAP — this stream has no frame at that key.
      // It must not be shown, or exported, as a value from somewhere else.
      return at ? cellText(at[probeIdx]) : "";
    });
    return [off > 0 ? `+${off}` : String(off), keys[i], ...cells];
  });
  return { head, rows };
}

export function probeCsv(st) {
  const out = [];
  (st.probes ?? []).forEach((p, i) => {
    const t = probeRows(st, i);
    if (!t) return;
    if (out.length) out.push([]);                 // blank line between probes
    out.push([`# probe ${i + 1}`, `u=${p.u.toFixed(6)}`, `v=${p.v.toFixed(6)}`]);
    out.push(t.head, ...t.rows);
  });
  return out.length ? toCsv(out) : "";
}

function probeTable(st, probeIdx) {
  const req = probeRequest(st);
  const data = st.probeData?.values;
  if (!req) return "";
  if (st.probeData?.error)
    return `<div class="probeerr">${esc(st.probeData.error)}</div>`;
  if (!data) return `<div class="hint">reading…</div>`;
  const streams = tilesOf(st);
  const keys = st.timeline.keys;
  const head = streams.map((s) =>
    `<th title="${esc(s.name)}">${esc(s.name.slice(0, 6))}</th>`).join("");
  const rows = req.idx.map((i) => {
    const off = i - st.cursor;
    const cells = streams.map((s) => {
      const k = resolveKey(s, keys[i], st.snap);
      const at = k === null ? null : data[s.id]?.[String(k)];
      // `null` from the server is a GAP — this stream has no frame at that
      // key — and must not be shown as a value from somewhere else.
      return `<td>${at ? esc(cellText(at[probeIdx])) : "·"}</td>`;
    }).join("");
    return `<tr class="${off === 0 ? "at-cursor" : ""}">
      <th>${off > 0 ? `+${off}` : off}</th>${cells}</tr>`;
  }).join("");
  return `<div class="probetable"><table>
    <tr><th></th>${head}</tr>${rows}</table></div>`;
}

export function probeSection(st) {
  const n = st.probes?.length ?? 0;
  if (!st.probeOn)
    return `<section class="probes"><h6>Probes</h6>
      <button class="btn btn-secondary" data-probe-on>turn probes on</button>
      <p class="hint">place a point and read it across every stream and a
        window of frames. Hover stays the instant single-pixel readout.</p>
      </section>`;
  const req = probeRequest(st);
  const cost = req ? decodeCount(req.targets) : 0;
  // A control that does nothing and says nothing is the defect the owner hit
  // (2026-09-01): "add from readout" reads state.hover, and without a hover
  // there is simply nothing to pin.
  const ready = typeof st.hover?.u === "number";
  const cap = maxHalfWindow(tilesOf(st).length);
  const w = half(st);
  const list = (st.probes ?? []).map((p, i) => `<div class="proberow">
      <b>${i + 1}</b>
      <span class="mono">${p.u.toFixed(3)}, ${p.v.toFixed(3)}</span>
      <button class="btn btn-ghost" data-probe-del="${p.id}"
        title="remove this probe">✕</button></div>
    ${probeTable(st, i)}`).join("");
  return `<section class="probes"><h6>Probes
      <span class="tag tag-accent">on</span></h6>
    <div class="presets">
      <button class="btn btn-secondary" data-probe-add
        ${ready ? "" : "disabled"}
        title="${ready ? "pin a probe at the pixel in the readout above"
          : "hover a pixel first — this pins whatever the readout is showing"}"
        >add from readout</button>
      <button class="btn btn-ghost" data-probe-off>off</button>
      ${n ? `<button class="btn btn-ghost" data-probe-clear>clear</button>
        <button class="btn btn-ghost" data-probe-copy
          title="copy every probe's table to the clipboard as CSV">copy</button>
        <button class="btn btn-ghost" data-probe-csv
          title="download every probe's table as a .csv file">export csv</button>
        <button class="btn btn-ghost" data-probe-wide
          title="open the tables full width — the rail is too narrow for many
                 streams">open wide</button>` : ""}</div>
    ${ready ? "" : `<p class="hint">hover a pixel on any tile (or use "go to
      pixel" above) and the button wakes up.</p>`}
    <div class="setrow"><span>Window ±</span>
      <span class="field"><input class="input" id="probe-w"
        inputmode="numeric" value="${w}"> frames</span></div>
    <p class="hint">${cost} frame decode${cost === 1 ? "" : "s"} per
      refresh${w >= cap && cap > 0
        ? ` · ±${cap} is the most this many streams allow` : ""}</p>
    ${n ? list : `<p class="hint">no probes yet — hover a pixel (or use
      "go to pixel" above), then add it.</p>`}</section>`;
}

export function wireProbes(el) {
  el.querySelector("[data-probe-on]")?.addEventListener("click",
    () => update({ probeOn: true }));
  el.querySelector("[data-probe-off]")?.addEventListener("click",
    () => update({ probeOn: false, probeData: null }));
  el.querySelector("[data-probe-clear]")?.addEventListener("click",
    () => update({ probes: [], probeData: null }));
  el.querySelector("[data-probe-wide]")?.addEventListener("click",
    () => update({ panels: { ...state.panels, probes: true } }));
  el.querySelector("[data-probe-copy]")?.addEventListener("click", async (ev) => {
    const csv = probeCsv(state);
    if (!csv) return;
    const btn = ev.currentTarget;
    try {
      await navigator.clipboard.writeText(csv);
      btn.textContent = "copied";
    } catch {
      // Clipboard access can be refused (permission, or a non-secure origin
      // if someone serves this off the LAN). Say so instead of appearing to
      // work — the export button is the way out.
      btn.textContent = "copy blocked";
    }
    setTimeout(() => { btn.textContent = "copy"; }, 1600);
  });
  el.querySelector("[data-probe-csv]")?.addEventListener("click", () => {
    const csv = probeCsv(state);
    if (!csv) return;
    // A blob URL, revoked after the click: no server round trip, and nothing
    // external — the frontend stays offline (delta 1).
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `rsviewer-probes-frame-${state.cursor}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  });
  el.querySelector("[data-probe-add]")?.addEventListener("click", () => {
    // The readout carries a PIXEL of a particular stream; the probe is stored
    // normalized, which is what lets it mean something on the others.
    const h = state.hover;
    if (!h || typeof h.u !== "number") return;
    update({ probes: [...(state.probes ?? []), makeProbe(h.u, h.v)],
             probeData: null });
  });
  el.querySelectorAll("[data-probe-del]").forEach((b) =>
    b.addEventListener("click", () => update({
      probes: state.probes.filter((p) => String(p.id) !== b.dataset.probeDel),
      probeData: null })));
  el.querySelector("#probe-w")?.addEventListener("keydown", (ev) => {
    ev.stopPropagation();
    if (ev.key !== "Enter") return;
    ev.target.blur();                       // or the focused-input guard eats
    const n = Number(ev.target.value);      // the render that shows the result
    if (Number.isFinite(n))
      update({ probeWindow: Math.max(0, Math.min(60, Math.round(n))),
               probeData: null });
  });
}
