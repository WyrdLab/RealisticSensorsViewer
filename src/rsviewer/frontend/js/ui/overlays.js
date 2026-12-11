import { api } from "../api.js";
import { currentKey, state, streamById, update } from "../state.js";
import { esc } from "../util.js";
import { browseOpen } from "./browse.js";
import { normalizeHex, toggleColorPop } from "./colorpop.js";
import { pushLog } from "./rail.js";
import { probeCsv, probeRows } from "./probepanel.js";
import { FIXED_KEYS, POINTER_HINTS, findConflicts, formatBinding,
         resolveBindings } from "../bindings.js";

// rebindable keys: the sheet used to hold its OWN copy of the key list — a second
// spelling of keymap.js that could only be right by hand. Both now render from
// bindings.js, so a rebind reaches the sheet with no second edit.
// `capturing` is the id whose row is waiting for a keystroke (module state:
// the sheet rebuilds its markup on every render and must not lose it).
let capturing = null;
let keyNote = "";

function keyRows(st) {
  const bound = resolveBindings(st.settings?.keyOverrides);
  const rows = bound.map((b) => `<div class="keyrow">
      <button class="kbdbtn" data-rebind="${esc(b.id)}"
        title="click to rebind">${capturing === b.id
          ? "<kbd class=\"capturing\">press a key…</kbd>"
          : `<kbd>${esc(formatBinding(b))}</kbd>`}</button>
      <span>${esc(b.label)}</span></div>`);
  // Not rebindable, and the sheet says which and why rather than just
  // omitting them (an absent row reads as a missing feature).
  const fixed = FIXED_KEYS.map(([kk, label]) => `<div class="keyrow">
      <kbd class="kbd-fixed" title="not rebindable">${esc(kk)}</kbd>
      <span>${esc(label)}</span></div>`);
  const ptr = POINTER_HINTS.map(([kk, label]) => `<div class="keyrow">
      <kbd class="kbd-fixed">${esc(kk)}</kbd>
      <span>${esc(label)}</span></div>`);
  return rows.concat(fixed, ptr).join("");
}

// A rebind that would collide is REFUSED and named, never applied and never
// silently dropped: a binding the user loses without being told is the whole
// failure this guards against (bindings.js findConflicts).
function commitRebind(st, id, ev) {
  const chord = { keys: [ev.key], shift: !!ev.shiftKey, alt: !!ev.altKey };
  const next = { ...(st.settings?.keyOverrides ?? {}), [id]: chord };
  const clash = findConflicts(resolveBindings(next))
    .find((pair) => pair.includes(id));
  if (clash) {
    keyNote = `that chord already belongs to "${
      clash.find((x) => x !== id)}" — nothing changed`;
    return false;
  }
  keyNote = "";
  saveSetting({ keyOverrides: next });
  return true;
}

function wireKeySheet(root, st) {
  root.querySelectorAll("[data-rebind]").forEach((b) =>
    b.addEventListener("click", () => {
      capturing = b.dataset.rebind;
      keyNote = "";
      update({});
    }));
  root.querySelector("[data-keys-reset]")?.addEventListener("click", () => {
    capturing = null;
    keyNote = "";
    saveSetting({ keyOverrides: {} });
  });
  if (!capturing) return;
  // Capture phase, once: the global keymap listener is on `window` in the
  // bubble phase, so without capture the keystroke being RECORDED would also
  // be EXECUTED — rebinding "play" would play.
  const onKey = (ev) => {
    if (["Shift", "Alt", "Control", "Meta"].includes(ev.key)) return;
    ev.preventDefault();
    ev.stopPropagation();
    window.removeEventListener("keydown", onKey, true);
    const id = capturing;
    capturing = null;
    if (ev.key === "Escape") { keyNote = ""; update({}); return; }  // cancel
    if (!commitRebind(st, id, ev)) update({});   // refused: re-render the note
  };
  window.addEventListener("keydown", onKey, true);
}

// D8: the sheet is "Keys & legend" now — the tile-state vocabulary lost its
// header tint, so it needs somewhere to be written down. Swatches mirror the
// shipped rules in app.css (DH §1C is the state checklist those came from).
const LEGEND = [
  ["lg-decoded", "decoded — the frame is shown"],
  ["lg-decoding", "decoding — header dot pulses amber (red: failed); "
    + "the hatch fills only a tile with no frame yet"],
  ["lg-gap", "gap — no frame at this position"],
  ["lg-degraded", "degraded — stream cannot be decoded"],
  ["lg-approx", "≈ stats approximate — click the badge for exact"],
  // R8: the override badge replaces the bare-only rule as the thing that keeps
  // a tile honest, so it belongs in the written-down vocabulary.
  ["lg-overridden", "kind ⟲ — \"treat as\" override is live; reset in the inspector"],
  ["lg-selected", "selected — 2px accent frame"],
  // D14: "magenta" and "custom" were ONE rendering with two names — a solid
  // fill, one of them with the colour nailed down. One legend row now, and it
  // shows the colour actually in force.
  ["lg-checker", "no-hit (NaN) — checker"],
  ["lg-solid", "no-hit (NaN) — solid colour (click the swatch to change)"]];

const SETTINGS_KEY = "rsviewer-settings";
export const loadSettings = () => {
  try { return JSON.parse(localStorage.getItem(SETTINGS_KEY)) ?? {}; }
  catch { return {}; }
};

// D14: three no-hit modes collapse to two. "magenta" and "custom" rendered
// the SAME way — a solid fill — so they migrate to "solid" carrying the
// colour that was actually on screen. A stored magenta therefore overwrites
// `nanColor`: keeping the rendering is what the migration owes the user, and
// a displaced custom colour is the honest cost of merging two modes.
// Applied in applySettings, the ONE funnel both load and save pass through,
// so the migrated value persists on the next save without a boot-time write.
function migrateNoHit(s) {
  if (s.nanRender === "magenta")
    return { ...s, nanRender: "solid", nanColor: "#ff00ff" };
  // batch-2 review F6: the carried colour comes straight out of localStorage,
  // so it goes through the same validator every other colour path uses (the
  // legend interpolates it into markup; esc'd there, validated here).
  if (s.nanRender === "custom")
    return { ...s, nanRender: "solid",
             nanColor: normalizeHex(s.nanColor) ?? "#ff00ff" };
  return s;
}

export function applySettings(raw) {
  const s = migrateNoHit(raw);
  document.documentElement.classList.toggle("theme-dark",
    s.theme === "dark" || (s.theme !== "light"
      && window.matchMedia("(prefers-color-scheme: dark)").matches));
  // NOTE: no tileZoom write here. applySettings also runs on every settings
  // SAVE, so a zoom write would snap the tiles back mid-session whenever any
  // unrelated setting changed. Default zoom applies at BOOT only — main.js.
  update({ fps: s.fps ?? 15, loop: s.loop ?? true,
           snap: s.snap ?? "prev", nanRender: s.nanRender ?? "checker",
           settings: s });
}
export function saveSetting(patch) { save(patch); }

function save(patch) {
  const s = { ...state.settings, ...patch };
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
  applySettings(s);
}

// D18 (revisits D7): the external-tool table AUTO-SAVES per row. The Save
// button and the discard-draft-on-close are gone — they were the OE1
// vanishing-config bug: every edit lived in a draft that the next close threw
// away, and nothing said so. Module state is now only what the server cannot
// know: row IDENTITY (a row keeps its element while its ext is retyped), rows
// added but not yet named, and the last per-row error.
let owRows = null;                 // [{id, ext, cmd, saved|null, error}]
let owNextId = 1;
// #9 / review finding 8: the provider-path edit in flight — survives the
// sheet rebuilds that happen on every update() until Apply commits it
let discDraft = null;

const seedOwRows = (map) => {
  owRows = Object.entries(map ?? {}).map(([ext, cmd]) =>
    ({ id: owNextId++, ext, cmd, saved: { ext, cmd }, error: "" }));
};

// The error is written to the DOM directly as well as into the row state: a
// `change` fires on blur, which usually lands focus on ANOTHER field of this
// sheet — and the sheet's focused-input guard would then swallow the very
// render that shows the message.
function showRowError(rowEl, msg) {
  if (!rowEl) return;
  rowEl.classList.toggle("owrow-err", !!msg);
  const n = rowEl.querySelector(".ow-rowerr");
  if (n) n.textContent = msg || "";
}

// The pair a row currently contributes to the whole-map PUT. A row sitting in
// error contributes its last SAVED pair, so one bad row can never drag the
// others back to a state the server never had — and (batch-3 review N4) so
// does a SAVED row whose ext has been blanked: emptying a field is an edit in
// progress, not a deletion. ✕ is the deletion affordance, and it is the only
// thing that takes a row off the server.
const owEffective = (r, edited) =>
  (r === edited || (!r.error && r.ext)) ? { ext: r.ext, cmd: r.cmd } : r.saved;

// Whole-map PUT under per-row UX (recorded debt: a row endpoint is the upgrade
// if contention ever matters). Resolves true when the server took the map.
async function putOwRows(edited, rowEl) {
  const map = {};
  for (const r of owRows) {
    const use = owEffective(r, edited);
    if (use && use.ext) map[use.ext] = use.cmd;
  }
  // N5: the row's saved bookkeeping is stamped from what was SENT, captured
  // before the await — reading the DOM/row back afterwards would record a
  // value the user typed while the PUT was in flight as server truth.
  const sent = edited ? { ext: edited.ext, cmd: edited.cmd } : null;
  try {
    const saved = await api.putOpenWith(map);
    if (edited) { edited.saved = sent; edited.error = ""; }
    showRowError(rowEl, "");
    update({ openWith: saved });
    return true;
  } catch (e) {
    const msg = e.detail?.reason ?? e.message;
    if (edited) { edited.error = msg; showRowError(rowEl, msg); update({}); }
    else pushLog(`external tools — ${msg}`, "error");
    return false;
  }
}

// Client normalization, applied VISIBLY (the fields show what will be stored):
// the extension gets its leading dot and lower case, and a command without
// {path} gets " {path}" appended instead of being rejected (D18).
async function commitOwRow(rowEl) {
  if (!rowEl || !owRows) return;
  const row = owRows.find((r) => r.id === Number(rowEl.dataset.owid));
  if (!row) return;
  const extI = rowEl.querySelector(".ow-ext");
  const cmdI = rowEl.querySelector(".ow-cmd");
  let ext = extI.value.trim().toLowerCase();
  if (ext && !ext.startsWith(".")) ext = `.${ext}`;
  let cmd = cmdI.value.trim();
  if (cmd && !cmd.includes("{path}")) cmd += " {path}";
  extI.value = ext;
  cmdI.value = cmd;
  row.ext = ext;
  row.cmd = cmd;
  if (!ext) {                      // an unnamed row is local until it is named
    row.error = "";
    showRowError(rowEl, "");
    return;
  }
  // batch-3 review F2: the map is keyed by extension, so two rows claiming one
  // ext meant the later row silently won and the earlier one vanished on the
  // next PUT. Caught client-side (the server cannot see it — by the time the
  // map is built the collision has already happened) and pinned to the row
  // exactly like a 400: nothing is sent, and both rows keep their values.
  const clash = owRows.some((r) => r !== row && owEffective(r, null)?.ext === ext);
  if (clash) {
    row.error = `duplicate ${ext} — edit or remove the other row`;
    showRowError(rowEl, row.error);
    return;
  }
  await putOwRows(row, rowEl);
}

export const exportScope = (st) => scopeFor(st);

let exportBuilt = false;
// D1: the picker takes over #overlay-root, so the export sheet is torn down
// and rebuilt around it; the chosen dest rides across the rebuild here.
let pendingDest = null;

// review: every sheet needs a visible way out (Esc was the only one). ONE
// delegated listener — the sheets rebuild their own markup freely.
const closeAllPanels = () =>
  update({ panels: { ...state.panels, keymap: false, settings: false,
                     export: false, probes: false } });
document.getElementById("overlay-root").addEventListener("click", (ev) => {
  if (ev.target.closest("[data-x]")) closeAllPanels();
});

const sheetX = `<button class="btn btn-icon sheet-x" data-x
  title="close (esc)">✕</button>`;

// D14: the swatch is ALWAYS rendered, in BOTH modes. Revealing it only under
// "solid" is exactly the bug the owner hit: choosing the radio puts focus on
// an INPUT, the focused-input guard suppresses the very render that would
// reveal the control, and it never appears. A control that is always there
// cannot fail to appear. One markup, two call sites (this sheet and the
// inspector rail) — the popover behind it is a singleton.
export const nanSwatch = (id, color) =>
  `<button class="nan-swatch" data-colorpop="${esc(id)}"
    title="solid no-hit colour — click to change"
    style="--sw:${esc(normalizeHex(color) ?? "#ff00ff")}"></button>`;

export function renderOverlays(st) {
  if (browseOpen()) return;   // F1: the picker owns #overlay-root while up
  const root = document.getElementById("overlay-root");
  if (st.panels.keymap) {
    exportBuilt = false;
    root.innerHTML = `<div class="sheet elev-lg"><h6>Keys &amp; legend</h6>${sheetX}
      <div class="keycols">${keyRows(st)}</div>
      <div class="keynote">${esc(keyNote)}</div>
      <p class="hint">click a key to rebind it · Esc cancels the capture</p>
      <button class="btn btn-ghost" data-keys-reset>reset all keys</button>
      <section><h6>Tile states</h6>
        <div class="legendgrid">${LEGEND.map(([cls, label]) =>
          `<div class="legrow"><i class="${cls}"${
            cls === "lg-solid"                     // show the ACTUAL colour
              ? ` style="background:${esc(st.settings?.nanColor ?? "#ff00ff")}"`
              : ""}>${cls === "lg-approx" ? "≈" : ""}</i><span>${
            esc(label)}</span></div>`).join("")}</div></section>
      <p class="hint">Esc closes</p></div>`;
    wireKeySheet(root, st);
    return;
  }
  // pinned probes follow-up (owner 2026-09-01): the rail is 320 px and the table
  // is one column per stream, so at 20 streams it was technically correct and
  // practically unreadable. Same sheet pattern as Keys and Settings.
  if (st.panels.probes) {
    exportBuilt = false;
    const blocks = (st.probes ?? []).map((p, i) => {
      const t = probeRows(st, i);
      if (!t) return "";
      return `<section><h6>Probe ${i + 1}
        <span class="meta">u ${p.u.toFixed(4)} · v ${p.v.toFixed(4)}</span></h6>
        <div class="probetable wide"><table>
          <tr>${t.head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr>
          ${t.rows.map((r) => `<tr class="${r[0] === "0" ? "at-cursor" : ""}">${
            r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}
        </table></div></section>`;
    }).join("");
    root.innerHTML = `<div class="sheet sheet-wide elev-lg"><h6>Probe readings</h6>
      ${sheetX}
      ${blocks || `<p class="hint">no probes placed yet</p>`}
      <div class="presets">
        <button class="btn btn-secondary" data-probe-copy2>copy CSV</button>
        <button class="btn btn-secondary" data-probe-csv2>export csv</button>
      </div>
      <p class="hint">rows are frame offsets from the cursor · columns are
        streams · a blank cell is a gap, not a zero · Esc closes</p></div>`;
    root.querySelector("[data-probe-copy2]")?.addEventListener("click",
      async (ev) => {
        const csv = probeCsv(st);
        if (!csv) return;
        const b = ev.currentTarget;
        try { await navigator.clipboard.writeText(csv); b.textContent = "copied"; }
        catch { b.textContent = "copy blocked"; }
        setTimeout(() => { b.textContent = "copy CSV"; }, 1600);
      });
    root.querySelector("[data-probe-csv2]")?.addEventListener("click", () => {
      const csv = probeCsv(st);
      if (!csv) return;
      const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `rsviewer-probes-frame-${st.cursor}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    });
    return;
  }
  if (st.panels.settings) {
    exportBuilt = false;
    if (owRows === null) seedOwRows(st.openWith);
    // Task 12b convention: never rewrite a focused input. The sheet rebuilds
    // on EVERY render (playback ticks, stat arrivals) and now carries a free
    // number field — without this guard it dies under the user's fingers.
    if (root.contains(document.activeElement)
        && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName))
      return;
    const s = st.settings ?? {};
    const seg = (name, opts, cur) => `<span class="seg">${opts.map((o) =>
      `<label class="seg-opt"><input type="radio" name="${name}"
        data-set="${name}" data-val="${o}" ${cur === o ? "checked" : ""}>
        ${o}</label>`).join("")}</span>`;
    root.innerHTML = `<div class="sheet elev-lg"><h6>Settings</h6>${sheetX}
      <p class="hint">stored in localStorage · Esc closes</p>
      <section><h6>Appearance</h6>
        ${seg("theme", ["light", "dark", "system"], s.theme ?? "system")}
      </section>
      <section><h6>Defaults</h6>
        <div class="setrow"><span>Playback rate</span>
          <span class="field"><input class="input" data-set="fps"
            inputmode="numeric" value="${s.fps ?? 15}"> fps</span></div>
        <div class="setrow"><span>Default zoom</span>
          <span class="field"><input class="input" data-set="defaultZoom"
            inputmode="numeric" value="${s.defaultZoom ?? 200}"> px</span></div>
        <div class="setrow"><span>Loop</span>
          ${seg("loop", ["on", "off"], (s.loop ?? true) ? "on" : "off")}</div>
        <div class="setrow"><span>Tile arrangement</span>
          <button class="btn btn-ghost" data-reset-tileorder>reset to load
            order</button></div>
        <p class="hint">drag tiles in the grid to rearrange them. The
          arrangement is stored in THIS browser and never changes export
          order — export walks the order the streams were loaded in.</p>
        <div class="setrow"><span>Clean-view gap</span>
          <span class="field"><input class="input" data-set="cleanGap"
            inputmode="numeric" value="${s.cleanGap ?? 2}"> px</span></div>
        <div class="setrow"><span>Timestamp tolerance</span>
          <span class="field"><input class="input" data-set="tsTolerance"
            inputmode="decimal" value="${s.tsTolerance ?? 0.5}"> s</span></div>
        <p class="hint">matches within this window display clean; beyond it
          the tile shows a gap</p>
        <div class="setrow"><span>Snap</span>
          ${seg("snap", ["off", "prev", "next", "closest"],
                s.snap ?? "prev")}</div>
        <div class="setrow"><span>No-hit render</span>
          ${seg("nanRender", ["checker", "solid"], s.nanRender ?? "checker")}
          ${nanSwatch("settings", s.nanColor)}</div>
        <div class="setrow"><span>Prefetch window</span>
          <span class="field"><input class="input" data-set="prefetchWindow"
            inputmode="numeric" value="${s.prefetchWindow ?? 8}"> frames</span></div>
        <p class="hint">frames pre-decoded around the cursor; 0 disables</p>
      </section>
      <section><h6>Export defaults</h6>
        <div class="setrow"><span>Format</span>
          ${seg("exportFormat", ["png", "raw"],
                s.exportDefaults?.format ?? "png")}</div>
        <div class="setrow"><span>Convert fps</span>
          <span class="field"><input class="input" data-set="exportFps"
            inputmode="numeric" value="${s.exportDefaults?.fps ?? 15}"></span></div>
        <div class="field"><label>Destination folder</label>
          <input class="input" data-set="exportDest"
            value="${esc(s.exportDefaults?.dest ?? "")}"
            placeholder="(server export dir)"></div>
        <p class="hint">prefill only — the Export dialog still rules</p>
      </section>
      <section><h6>Loading</h6>
        <div class="setrow"><span>Index workers</span>
          <span class="hint">${st.config?.load_workers ?? 1} in parallel per
            folder — set at launch with <code>--load-workers N</code>
            (1 = sequential; capped at cpu/2, max 61)</span></div>
      </section>
      <section><h6>Sensor discovery</h6>
        <div class="setrow"><span>Status</span>
          <span class="hint">${(() => {
            const d = st.config?.discovery;
            if (!d?.available)
              return "unavailable — every folder loads as a bare stream";
            return `active · ${esc(d.source ?? "")}`;
          })()}</span></div>
        <div class="field"><label>provider paths (server-side, persisted)
          </label>
          <div class="pickrow">
            <input class="input" id="disc-path"
              placeholder="/path/to/provider-repo, /path/to/another"
              value="${esc(discDraft ?? (st.config?.discovery?.configured
                ?? []).join(", "))}">
            <button class="btn btn-secondary" data-disc-browse
              title="browse server folders">…</button>
            <button class="btn btn-secondary" data-disc-apply>Apply</button>
          </div></div>
        ${(st.config?.discovery?.providers ?? []).length ? `<p class="hint">
          resolved: ${(st.config.discovery.providers ?? []).map(p =>
            `<b>${esc(p.name)}</b> · ${esc(p.source)}` +
            (p.version ? ` · v${esc(p.version)}` : "") +
            (p.commit ? ` (${esc(p.commit)})` : "")).join(" · ")}</p>` : ""}
        ${(st.config?.discovery?.errors ?? []).length ? `<p class="hint">
          not loaded: ${(st.config.discovery.errors ?? [])
            .map(esc).join(" · ")}</p>` : ""}
        <p class="hint">comma-separated; a provider is any repo shipping
          <code>rsviewer_provider.py</code>.
          #9: applies to folders loaded AFTER the change — already-loaded
          streams keep their classification. Clear the field and Apply to fall
          back to installed providers / sibling checkouts. R7: discovery only
          classifies a capture folder into a sensor kind; without it you pick
          the profile per stream with &ldquo;treat as&rdquo;.</p>
      </section>
      <section><h6>Memory</h6>
        <p class="hint">ONE budget (<code>--ram-budget-gb</code>), split by
          what is cached. Frames are many and cheap to rebuild; a
          time-spanning source is one per file and expensive, so neither can
          evict the other. The appbar dot appears only when a share evicts
          (amber) or could not cache something at all (red).</p>
        ${(() => {
          const ram = st.session?.ram;
          if (!ram) return "";
          const gb = (b) => `${(b / (1 << 30)).toFixed(2)} GB`;
          return `<p class="hint">budget ${gb(ram.budget)} · using
            ${gb(ram.used)}</p>` + Object.entries(ram.shares).map(([k, v]) =>
            `<p class="hint"><b>${esc(k)}</b>: ${gb(v.used)} of ${gb(v.cap)}
              · ${esc(v.items)} item${v.items === 1 ? "" : "s"}
              · ${esc(v.evictions)} eviction${v.evictions === 1 ? "" : "s"}
              ${v.refused ? ` · <b>refused</b>: ${esc(v.refused)}` : ""}</p>`)
            .join("");
        })()}
      </section>
      <section><h6>External tools</h6>
        <p class="hint">server-side and persisted — every row saves itself as
          you leave it; there is no Save button and nothing to discard. One row
          per extension; <code>{path}</code> is appended for you if you leave
          it out. A Windows program must be double-quoted
          (<code>"C:\\dir\\app.exe" {path}</code>) or the backslashes are
          eaten — the <b>…</b> picker does that for you.</p>
        <div class="owrows">${owRows.map((r) =>
          `<div class="owrow${r.error ? " owrow-err" : ""}"
             data-owid="${esc(r.id)}">
             <input class="input ow-ext" value="${esc(r.ext)}" size="6"
               placeholder=".exr">
             <input class="input ow-cmd" value="${esc(r.cmd)}"
               placeholder="viewer {path}">
             <button class="btn btn-secondary" data-ow-pick
               title="pick the program on the server">…</button>
             <button class="btn btn-ghost" data-ow-del
               title="remove this row">✕</button>
             <div class="hint err ow-rowerr">${esc(r.error)}</div></div>`)
          .join("")}</div>
        <div class="oactions">
          <button class="btn btn-secondary" data-ow-add>+ Add</button></div>
        <p class="hint" id="ow-pathhint"><code>{path}</code> = the frame's
          file — required, added automatically.</p>
      </section>
      <p class="hint">Per-kind defaults live in the server's kind profiles
        (design delta 2); export directory is a server flag (delta 3).</p>`;
    root.querySelectorAll("[data-set]").forEach((r) =>
      r.addEventListener("change", () => {
        const key = r.dataset.set, v = r.dataset.val ?? r.value;
        const EXPORT = { exportFormat: "format", exportFps: "fps",
                         exportDest: "dest" };
        if (EXPORT[key]) {              // prefill bag, not live view state
          const bag = { ...(state.settings?.exportDefaults ?? {}) };
          bag[EXPORT[key]] = key === "exportFps"
            ? Math.max(1, Math.min(120, Math.round(Number(v)) || 15)) : v;
          return save({ exportDefaults: bag });
        }
        const NUM = { fps: [1, 120, 15, true],
                      defaultZoom: [120, 420, 200, true],
                      cleanGap: [0, 40, 2, true],
                      prefetchWindow: [0, 120, 8, true],
                      tsTolerance: [0, 60, 0.5, false] };   // seconds, float
        if (NUM[key]) {                   // free number fields, clamped
          const [lo, hi, dflt, whole] = NUM[key];
          // F5: Number("") === 0, so a cleared field would silently store
          // zero (tau 0 = every tile a gap; zoom 0 -> clamped 120). Blank is
          // INVALID: revert to the stored value.
          const raw = String(v).trim();
          const n = raw === "" ? NaN
            : (whole ? Math.round(Number(v)) : Number(v));
          if (!Number.isFinite(n)) {
            r.value = state.settings?.[key] ?? dflt;
            return;
          }
          const clamped = Math.max(lo, Math.min(hi, n));
          r.value = clamped;
          return save({ [key]: clamped });
        }
        save({ [key]: key === "loop" ? v === "on" : v });
      }));
    root.querySelector("[data-colorpop]")?.addEventListener("click", (ev) =>
      toggleColorPop(ev.currentTarget, state.settings?.nanColor ?? "#ff00ff",
                     (hex) => save({ nanColor: hex })));
    // D18: per-row commit. `change` fires on a blur that followed an edit —
    // exactly "commit when you leave the row" — and Enter blurs into it.
    root.querySelectorAll(".owrows .input").forEach((inp) => {
      inp.addEventListener("change", () => commitOwRow(inp.closest(".owrow")));
      inp.addEventListener("keydown", (ev) => {
        // batch-3 review F1: stop only the key this row actually HANDLES.
        // Swallowing every key killed Esc inside these two fields — the one
        // input in the sheet you could not close from — while the global
        // keymap ignores INPUT targets for everything else anyway. Letting Esc
        // through blurs the field first, so the close commits the row for free.
        if (ev.key !== "Enter") return;
        ev.target.blur();                // blur -> change -> commitOwRow
        ev.stopPropagation();
      });
    });
    // Rows are keyed by their own ID, never by position or by the ext being
    // typed (F9f: an ext edited in place no longer matches its original key,
    // and deleting by that key removed the wrong row or none).
    root.querySelectorAll("[data-ow-del]").forEach((b) =>
      b.addEventListener("click", async () => {
        const rowEl = b.closest(".owrow");
        const i = owRows.findIndex((r) => r.id === Number(rowEl.dataset.owid));
        if (i < 0) return;
        const [gone] = owRows.splice(i, 1);
        const ok = await putOwRows(null, null);   // deletion saves itself too
        // batch-3 review N12: a failed delete-PUT left the table showing a row
        // the server still has. Put it back, reseeded from last-known-good (a
        // row that was never saved has nothing to come back to). The failure
        // itself is already in the Log.
        if (!ok && gone.saved) {
          gone.ext = gone.saved.ext;
          gone.cmd = gone.saved.cmd;
          gone.error = "";
          owRows.splice(Math.min(i, owRows.length), 0, gone);
          update({});
        }
      }));
    root.querySelectorAll("[data-ow-pick]").forEach((b) =>
      b.addEventListener("click", async () => {
        const id = Number(b.closest(".owrow").dataset.owid);
        const { openBrowse } = await import("./browse.js");
        openBrowse((chosen) => {
          const row = owRows.find((r) => r.id === id);
          if (!row) return;
          // Quote anything shlex would mangle — a Windows path or a space.
          row.cmd = `${/[\s\\]/.test(chosen) ? `"${chosen}"` : chosen} {path}`;
          update({});
          commitOwRow(document.querySelector(`.owrow[data-owid="${id}"]`));
        }, null, () => update({}), { files: true });
      }));
    // D18: "+ Add" creates an EMPTY row on demand — no standing blank row
    // pretending to be a table entry. The new row is local until it is named.
    root.querySelector("[data-reset-tileorder]")?.addEventListener("click",
      () => saveSetting({ tileOrder: [] }));   // [] reads as "no arrangement"
    root.querySelector("[data-ow-add]")?.addEventListener("click", () => {
      owRows.push({ id: owNextId++, ext: "", cmd: "", saved: null, error: "" });
      update({});
      document.querySelector(".owrows .owrow:last-child .ow-ext")?.focus();
    });
    // #9: the provider pointers, editable at runtime. Result lands in the Log
    // either way — the sheet's status line refreshes from the new config.
    // Review finding 8: the sheet rebuilds on every update() (pollLoad
    // ticks, stat arrivals) and the focused-input guard does not cover the
    // browse flow — the DRAFT survives rebuilds until Apply commits it.
    root.querySelector("#disc-path")?.addEventListener("input",
      (ev) => { discDraft = ev.target.value; });
    root.querySelector("[data-disc-apply]")?.addEventListener("click",
      async () => {
        const v = root.querySelector("#disc-path").value
          .split(",").map(s => s.trim()).filter(Boolean);
        try {
          await api.putProviders(v.length ? v : null);
          discDraft = null;               // committed: config is the truth now
          const config = await api.config();
          update({ config });
          pushLog(`discovery: ${config.discovery.available
            ? `active · ${config.discovery.source}` : "unavailable"}`);
        } catch (e) { pushLog(String(e.message), "error"); }
      });
    root.querySelector("[data-disc-browse]")?.addEventListener("click",
      async () => {
        const { openBrowse } = await import("./browse.js");
        openBrowse((chosen) => {
          discDraft = chosen;             // survives sheet rebuilds
          const inp = root.querySelector("#disc-path");
          if (inp) inp.value = chosen;
        });
      });
    return;
  }
  if (st.panels.export) {
    // Task 16b finding 1: NOT a cold surface — the 1 s job poll, playback
    // ticks and stat arrivals all re-render it. Build once per open so the
    // form is never rebuilt under the user's fingers; update in place.
    if (!exportBuilt || !root.querySelector(".export-sheet")) {
      buildExportDialog(st);
      pendingDest = null;        // consumed: it must not outlive ONE rebuild
      exportBuilt = true;
    }
    updateExportDialog(st);
    return;
  }
  exportBuilt = false;      // DOM goes on close; the poll keeps running
  // D18: dropping the rows on close is no longer a DISCARD — everything is
  // already on the server, so the next open reseeds from server truth. That
  // is the whole of the OE1 fix: there is nothing left to lose here.
  owRows = null;
  root.innerHTML = "";
}

let pollTimer = null;
// D15: an export error used to live only inside the sheet — close it and the
// reason was gone. It is logged ONCE per distinct message (the poll restates
// the same error every second). Logged from the TIMER, never from a render.
let loggedExportError = null;

function pollExport() {
  clearInterval(pollTimer);
  loggedExportError = null;                 // a new run may fail differently
  pollTimer = setInterval(async () => {
    const j = await api.exportStatus().catch(() => null);
    if (!j) return;
    // finding 5: keep the client stamp or the ETA divides by NaN
    update({ exportJob: { ...j, _t0: state.exportJob?._t0 ?? Date.now() } });
    if (j.error && j.error !== loggedExportError) {
      loggedExportError = j.error;
      pushLog(`export — ${j.error}`, "error");
    }
    if (j.status !== "running") clearInterval(pollTimer);
  }, 1000);
}

// finding 10d: never offer errored or hidden streams for export
function scopeFor(st) {
  const base = st.selected.length
    ? st.selected
    : st.session.streams.filter((s) => st.session.states[s.id].enabled
                                       && !s.error).map((s) => s.id);
  return base.filter((sid) => {
    const s = streamById(sid);
    return s && !s.error && st.session.states[sid]?.enabled !== false;
  });
}

function buildExportDialog(st) {
  const root = document.getElementById("overlay-root");
  const keys = st.timeline.keys;
  // F9e: loop markers can sit in either order, and a stale marker can fall
  // outside the current timeline — order and clamp before prefilling.
  const lo = keys.length ? keys[0] : null;
  const hi = keys.length ? keys[keys.length - 1] : null;
  const clamp = (v) => v === null || v === undefined || lo === null ? v
    : Math.max(lo, Math.min(hi, v));
  let eFrom = clamp(st.loopIn ?? currentKey());
  let eTo = clamp(st.loopOut ?? hi);
  if (eFrom !== null && eTo !== null && eFrom > eTo) [eFrom, eTo] = [eTo, eFrom];
  root.innerHTML = `<div class="sheet elev-lg export-sheet"><h6>Export</h6>${sheetX}
    <p class="hint" id="e-scope"></p>
    <div class="setrow"><span>Format</span><span class="seg">
      <label class="seg-opt"><input type="radio" name="efmt" value="png"
        ${(st.settings?.exportDefaults?.format ?? "png") === "png" ? "checked" : ""}
        >rendered PNG (current settings)</label>
      <label class="seg-opt"><input type="radio" name="efmt" value="raw"
        ${st.settings?.exportDefaults?.format === "raw" ? "checked" : ""}>
        raw source files</label></span></div>
    <div class="erange">
      <span class="field"><label>from</label>
        <input class="input" id="e-from" value="${eFrom ?? ""}"></span>
      <span class="field"><label>to</label>
        <input class="input" id="e-to" value="${eTo ?? ""}"></span>
      <button class="btn btn-ghost" id="e-cur">current frame only</button></div>
    ${st.loopIn !== null && st.loopOut !== null
      ? `<p class="hint" id="e-loophint">range prefilled from loop markers</p>`
      : ""}
    <div class="setrow"><span>Convert</span><span class="seg">
      ${["none", "mp4", "gif"].map((c) =>
        `<label class="seg-opt"><input type="radio" name="econv" value="${c}"
          ${c === "none" ? "checked" : ""}>${c}</label>`).join("")}
      <small class="hint" id="e-noffmpeg" hidden>ffmpeg not found on server</small>
      <span class="field"><label>fps</label>
        <input class="input" id="e-fps"
          value="${st.settings?.exportDefaults?.fps ?? st.fps}"></span></span></div>
    <div class="field"><label>Destination folder (on the server)</label>
      <div class="pickrow">
        <input class="input" id="e-dest"
          value="${esc(pendingDest ?? (st.settings?.exportDefaults?.dest
                       || st.config?.export_dir || ""))}"
          placeholder="/path/outside/any/loaded/folder">
        <button class="btn btn-secondary" id="e-browse"
          title="browse server folders">…</button></div>
      <p class="hint">picking a folder rebuilds this dialog, so its other
        fields return to their defaults — choose the destination first</p></div>
    <div class="eactions">
      <button class="btn btn-primary" id="e-go">Start export</button></div>
    <div class="eprogress" id="e-progress" hidden>
      <div class="ebar"><i id="e-bar"></i></div>
      <span id="e-status"></span>
      <div id="e-notes"></div>
      <div class="err" id="e-err"></div>
      <button class="btn btn-secondary" id="e-cancel" hidden>Cancel</button>
    </div>
    <p class="hint">Esc closes — a running export keeps running</p></div>`;
  root.querySelector("#e-cur").addEventListener("click", () => {
    root.querySelector("#e-from").value = currentKey() ?? "";
    root.querySelector("#e-to").value = currentKey() ?? "";
  });
  root.querySelector("#e-go").addEventListener("click", async () => {
    const conv = root.querySelector('[name="econv"]:checked').value;
    try {
      const j = await api.exportStart({
        streams: scopeFor(state),
        format: root.querySelector('[name="efmt"]:checked').value,
        from_key: Number(root.querySelector("#e-from").value),
        to_key: Number(root.querySelector("#e-to").value),
        dest: root.querySelector("#e-dest").value.trim(),
        convert: conv === "none" ? null : conv,
        fps: Number(root.querySelector("#e-fps").value) || state.fps,
      });
      update({ exportJob: { ...j, _t0: Date.now() } });
      pollExport();
    } catch (e) { window.alert(e.message); }
  });
  root.querySelector("#e-cancel").addEventListener("click", () =>
    api.exportCancel().catch(() => {}));
  root.querySelector("#e-browse").addEventListener("click", async () => {
    const { openBrowse } = await import("./browse.js");
    const start = root.querySelector("#e-dest").value.trim() || null;
    exportBuilt = false;                     // the picker owns the overlay now
    openBrowse((chosen) => { pendingDest = chosen; update({}); },
               start,
               () => update({}));            // cancel: just rebuild the sheet
  });
}

function updateExportDialog(st) {
  const root = document.getElementById("overlay-root");
  const sel = scopeFor(st);
  const job = st.exportJob;
  const running = job?.status === "running";
  root.querySelector("#e-scope").textContent =
    `${sel.length} stream(s) ${st.selected.length ? "(selected)" : "(all visible)"}`
    + " · runs server-side; scrubbing stays live · cancel keeps written files";
  root.querySelector("#e-go").disabled = running || !sel.length;
  const noff = st.config && !st.config.has_ffmpeg;
  root.querySelectorAll('[name="econv"]').forEach((r) => {
    if (r.value !== "none") r.disabled = !!noff;
  });
  root.querySelector("#e-noffmpeg").hidden = !noff;
  const prog = root.querySelector("#e-progress");
  if (!job) { prog.hidden = true; return; }
  prog.hidden = false;
  const pct = job.total ? Math.round(100 * job.done / job.total) : 0;
  root.querySelector("#e-bar").style.width = `${pct}%`;
  const eta = running && job.done && job._t0
    ? ` ~${Math.round((job.total - job.done) * (Date.now() - job._t0)
        / job.done / 1000)}s left` : "";
  root.querySelector("#e-status").textContent =
    `${job.status} · frame ${job.done} / ${job.total}${eta}`;
  root.querySelector("#e-notes").innerHTML =
    (job.notes ?? []).map((n) => `<div class="hint">${esc(n)}</div>`).join("");
  root.querySelector("#e-err").textContent = job.error ?? "";
  root.querySelector("#e-cancel").hidden = !running;
}
