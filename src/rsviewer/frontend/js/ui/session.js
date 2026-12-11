import { api } from "../api.js";
import { state, update } from "../state.js";
import { refreshSession } from "../main.js";
import { pushLog } from "./rail.js";
import { solo } from "./visibility.js";

// batch-3 review finding 13: <img> cannot inherit currentColor, so icons
// would stay black under the dark theme — mask a span with the SVG instead.
const icon = (name) =>
  `<span class="icon" style="--icon:url(assets/icons/${name}.svg)"></span>`;

// review: sensor groups collapse. Client-only view state (sensor paths) —
// it survives re-renders because the Set outlives them; not persisted.
const collapsed = new Set();

function groups(session) {
  // sensor folders first (their streams share the sensor path prefix),
  // then bare streams, each its own group
  const bySensor = new Map(session.sensors.map((x) => [x.path, { info: x, streams: [] }]));
  const bare = [];
  for (const s of session.streams) {
    const parent = [...bySensor.keys()].find((p) => s.path.startsWith(p + "/"));
    if (parent) bySensor.get(parent).streams.push(s);
    else bare.push(s);
  }
  return { sensors: [...bySensor.values()], bare };
}

// batch-1 review F2: the app bar was the second every-render innerHTML
// rebuild (the rail below was the first, S1). Same hazard, same fix —
// build once, delegate the clicks, update the dynamic bits in place.
// Keymap/Settings toggle state.panels (Task 15); Export lands in Task 16.
// D7: one launch per SELECTED stream (or all visible, matching Export's
// scope rule); the per-stream inspector button is superseded.
let appbarBuilt = false;

function buildAppbar(actions) {
  // M1/D17: the single "Open external" button becomes an "Open in…" menu —
  // the external tool, or the containing folder in the platform file manager.
  actions.innerHTML = `
    <button class="btn btn-secondary" data-panel="keymap">Keys &amp; legend</button>
    <button class="btn btn-secondary" data-panel="settings">Settings</button>
    <span class="menuwrap">
      <button class="btn btn-secondary" data-openin
        aria-haspopup="true">Open in…</button>
      <div class="menu" id="openin-menu" hidden>
        <button data-openin-act="tool">External tool</button>
        <button data-openin-act="folder">Containing folder</button>
      </div>
    </span>
    <button class="btn btn-secondary" data-panel="export">Export</button>`;
  // ONE listener on the container: the buttons outlive every render, so
  // nothing can double-bind (the export sheet's own build-once state lives
  // in overlays.js and is untouched here).
  actions.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b || !actions.contains(b)) return;
    if (b.hasAttribute("data-openin"))
      return update({ openInMenu: !state.openInMenu });
    if (b.dataset.openinAct) { openIn(b.dataset.openinAct); return; }
    const name = b.dataset.panel;
    if (!name) return;
    update({ panels: { ...state.panels, keymap: false, settings: false,
                       export: false, [name]: !state.panels[name] },
             openInMenu: false });
  });
  // Outside-click closes it. Bound once, on the document, and it runs AFTER
  // the handler above (the click bubbles through #appbar-actions first), so
  // opening the menu cannot close it in the same event.
  document.addEventListener("click", (ev) => {
    if (state.openInMenu && !ev.target.closest(".menuwrap"))
      update({ openInMenu: false });
  });
}

// P14: ONE budget, named shares — the meter says only what you can act on.
// Hidden while healthy (silence is the success state); amber once a
// share evicts, red when something could not be cached at all and is therefore
// being rebuilt on every request. The numbers live in Settings.
function renderMemDot(ram) {
  const dot = document.getElementById("mem-dot");
  if (!dot) return;
  if (!ram) { dot.hidden = true; return; }
  const shares = Object.entries(ram.shares ?? {});
  const refused = shares.filter(([, v]) => v.refused);
  const evicting = shares.filter(([, v]) => v.evictions > 0);
  const state = refused.length ? "refused" : evicting.length ? "pressure" : "";
  const title = refused.length
    ? refused.map(([k, v]) => `${k}: ${v.refused}`).join(" · ")
    : evicting.length
      ? `${evicting.map(([k, v]) => `${k}: ${v.evictions} evictions`)
          .join(" · ")} — raise --ram-budget-gb to keep more in memory`
      : "";
  // guard the write: this runs on every session poll, and rewriting an
  // unchanged attribute is what turns a status element into a flicker
  if (dot.dataset.state !== state) {
    dot.dataset.state = state;
    dot.hidden = !state;
    dot.classList.toggle("mem-refused", state === "refused");
  }
  if (dot.title !== title) dot.title = title;
}

function renderAppbar(st) {
  const meta = document.getElementById("appbar-meta");
  const actions = document.getElementById("appbar-actions");
  if (!meta || !actions) return;
  if (!appbarBuilt) { buildAppbar(actions); appbarBuilt = true; }
  // D15: the warning COUNT used to live here as well as in the rail. There is
  // one home for warnings now — the Log tab and its unread badge.
  const n = st.session?.streams.length ?? 0;
  // W1/X4: the loader's phase rides the meta line while it works
  const ls = st.loadStatus;
  const total = ls ? ls.done.length + ls.queue.length + (ls.current ? 1 : 0) : 0;
  const d = ls?.detail ?? {};
  const phase = ls?.phase === "walking"
      ? ` — scanned ${d.scanned ?? 0} folders`
    : ls?.phase === "indexing"
      // Z2: i counts COMPLETED streams now (a pool indexes several at once)
      ? ` — indexing ${d.i}/${d.n}`
    : "";
  const warmTxt = ls?.phase === "warming" && d.total
    ? ` · warming timestamps ${d.i}/${d.n} · ${(d.files ?? 0).toLocaleString()
      }/${d.total.toLocaleString()}…`
    : " · warming timestamps…";
  // round-4 follow-up #3: the k/n here counts PATHS, not streams — with one
  // path "loading 0/1" said nothing the per-row dots don't. The counter now
  // appears only when several paths are queued (where it is real information).
  const count = total > 1 ? ` ${ls.done.length}/${total}` : "";
  const loading = ls?.active ? ` · loading${count}${phase}…`
    : ls?.phase === "warming" ? warmTxt : "";
  const html = `${n} stream${n === 1 ? "" : "s"} · ` +
    `${st.timeline.keys.length} keys${loading}`;
  if (meta.dataset.html !== html) { meta.dataset.html = html; meta.innerHTML = html; }
  renderMemDot(st.session?.ram);
  const local = ["127.0.0.1", "localhost", "::1"]
    .includes(window.location.hostname);
  actions.querySelector("#openin-menu").hidden = !st.openInMenu;
  // F10 belongs on the ACTIONS, not on the menu button: a dead button says
  // nothing, while an open menu whose entries carry the reason does. The
  // server refuses either way — this is only where the reason is readable.
  const title = local ? "for the current frame of every selected stream"
                      : "unavailable — the server is not on this machine (F10)";
  for (const b of actions.querySelectorAll("[data-openin-act]")) {
    b.disabled = !local;
    if (b.title !== title) b.title = title;
  }
}

// M1/D17: both menu actions, one loop — same scope rule as Export (selection,
// else every visible stream), same >5 confirmation, same notes destination.
// The one difference is the missing-frame case: a tool needs a FRAME, while a
// containing folder is answerable without one (the server falls back to the
// stream's own folder).
async function openIn(which) {
  update({ openInMenu: false });
  const { exportScope } = await import("./overlays.js");
  const { resolveKey } = await import("./grid.js");
  const { currentKey } = await import("../state.js");
  const folder = which === "folder";
  const sids = exportScope(state);
  if (!sids.length) return;
  if (sids.length > 5 && !window.confirm(
      `Open ${sids.length} ${folder ? "folders" : "external viewers"}?`)) return;
  const notes = [];
  for (const sid of sids) {
    const s = state.session.streams.find((x) => x.id === sid);
    const k = s ? resolveKey(s, currentKey(), state.snap) : null;
    if (k === null && !folder) { notes.push(`${s?.name}: no frame here`); continue; }
    try { await (folder ? api.openFolder(sid, k) : api.openExternal(sid, k)); }
    catch (e) { notes.push(`${s.name}: ${e.detail?.reason ?? e.message}`); }
  }
  // D15: these notes used to be spliced into session.warnings — a CLIENT edit
  // of server-owned state that the next refresh silently threw away. They are
  // log entries now, which is what they always were.
  for (const n of notes)
    pushLog(`open ${folder ? "folder" : "external"} — ${n}`, "warning");
}

// S1 (v1.2): the rail used to innerHTML-rebuild on EVERY render. During
// playback that is ~15 rebuilds a second, and a rebuild between mousedown and
// mouseup destroys the button the click was travelling to — the owner's
// "eye toggles do nothing while playing". Reconcile instead (the Task 12b
// convention the grid and transport already follow): the shell is built once,
// ONE delegated listener lives on the container, and rows are updated in
// place. Nothing the pointer is aiming at is ever replaced.
let built = false;
const rowEls = new Map();          // rowkey -> row element

function buildShell(el) {
  // #5/#8 (feedback wave, W5): the rail foot (typed path + browse + Load
  // stream) is gone — add/clear live ON the header row, and adding always
  // goes through the browse picker (its path field is editable, D24).
  el.innerHTML = `
    <div class="rail-head">Session
      <span class="headacts">
        <button class="btn btn-ghost" data-act="addplus"
          title="add a stream folder (browse the server)">+</button>
        <button class="btn btn-ghost" data-act="clearall"
          title="unload every folder">${icon("trash-2")}</button>
      </span></div>
    <div class="bulk"><span id="bulk-count"></span>
      <button class="btn btn-ghost" data-act="showall"
        title="show every stream in the session">show all</button>
      <button class="btn btn-ghost" data-act="hideall"
        title="hide every stream (hidden streams never fetch)">hide all</button></div>
    <div class="rows"></div>`;
  // one listener, bound once: rows may come and go, the handler cannot
  el.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-act]");
    if (b && el.contains(b)) act(ev, b);
  });
}

const setText = (node, v) => {      // textContent, so no esc() can be missed
  const s = String(v ?? "");
  if (node.textContent !== s) node.textContent = s;
};

function setIcon(btn, name) {       // literal names only — never user data
  if (btn.dataset.icon === name) return;
  btn.dataset.icon = name;
  btn.innerHTML = icon(name);
}

function streamRowEl(s) {
  const d = document.createElement("div");
  d.className = "srow";
  d.dataset.sid = s.id;
  // Y5 (wave 3, Option A): far-right status dot — always visible, its own
  // column, so the eye keeps its single job and hidden rows stay readable
  d.innerHTML = `<button class="eye" data-act="toggle"
      title="click: show/hide · alt-click: solo"></button>
    <span class="name"><span class="nm"></span> <small></small></span>
    <span class="count"></span>
    <span class="sdot"></span>
    <span class="acts"><button data-act="cancel" class="cancelx" hidden
      title="cancel loading this stream">✕</button><button data-act="unload"
      title="unload folder">${icon("trash-2")}</button></span>`;
  return d;
}

function updateStreamRow(d, s, st, indent) {
  const stt = st.session.states[s.id];
  d.classList.toggle("hidden", !stt.enabled);
  d.classList.toggle("sel", st.selected.includes(s.id));
  d.classList.toggle("child", indent > 0);      // S2: indent via the grid
  setIcon(d.querySelector(".eye"), stt.enabled ? "eye" : "eye-off");
  const name = d.querySelector(".name");
  name.classList.toggle("errored", !!s.error);
  if (s.error) name.title = s.error; else name.removeAttribute("title");
  setText(d.querySelector(".nm"), s.name);
  // Y5: the small text carries the transient state; kind when settled
  const status = s.status ?? "loaded";
  setText(d.querySelector("small"),
          s.error ?? (status !== "loaded" ? status : s.kind ?? ""));
  // count column: "—" until real, live amber ticker for EVERY in-flight
  // index (Z2: detail.streams maps sid → live count; the old single-stream
  // shape stays as the fallback)
  const det = st.loadStatus?.detail;
  const live = det?.streams?.[s.id]
    ?? (det?.stream === s.id ? det.files : null);
  const countEl = d.querySelector(".count");
  if (status === "loaded") {
    countEl.classList.remove("tick");
    setText(countEl, s.frames);
  } else if (status === "indexing") {
    countEl.classList.add("tick");
    setText(countEl, live ? `${live.toLocaleString()}…` : "…");
  } else {
    countEl.classList.remove("tick");
    setText(countEl, "—");
  }
  const dot = d.querySelector(".sdot");
  const cls = { staged: "staged", indexing: "working",
                loaded: "loaded", error: "error", cancelled: "error" };
  const want = `sdot ${cls[status] ?? "loaded"}${s.error ? " error" : ""}`;
  if (dot.className !== want) dot.className = want;
  dot.title = status === "indexing" && live
    ? `indexing · ${live.toLocaleString()} files so far` : status;
  d.querySelector(".cancelx").hidden =
    !(status === "staged" || status === "indexing");
}

function parentRowEl(g) {
  const d = document.createElement("div");
  d.className = "srow parent";
  d.dataset.path = g.info.path;
  // Y5: groups carry no dot (owner call) — an empty slot keeps the columns
  d.innerHTML = `<button class="chev" data-act="collapse"
      title="collapse / expand this sensor"></button>
    <button class="eye" data-act="toggle-group"
      title="click: show/hide the whole sensor"></button>
    <span class="name parentname"><span class="nm"></span> <small></small></span>
    <span class="count"></span>
    <span></span>
    <span class="acts"><button data-act="cancel-group" class="cancelx" hidden
      title="cancel loading this sensor">✕</button><button data-act="unload"
      title="unload folder">${icon("trash-2")}</button></span>`;
  return d;
}

function updateParentRow(d, g, st) {
  const states = st.session.states;
  d.querySelector(".cancelx").hidden = !g.streams.some(
    (s) => s.status === "staged" || s.status === "indexing");
  // #11: provenance rides as a tooltip — no layout cost until a second
  // provider makes filtering worth building
  const title = g.info.source ? `classified by ${g.info.source}` : "";
  if (d.title !== title) d.title = title;
  setText(d.querySelector(".chev"), collapsed.has(g.info.path) ? "▸" : "▾");
  setIcon(d.querySelector(".eye"),
          g.streams.some((s) => states[s.id].enabled) ? "eye" : "eye-off");
  setText(d.querySelector(".nm"), g.info.kind);
  setText(d.querySelector("small"), g.info.note ?? "");
  setText(d.querySelector(".count"), g.streams.length);
}

function renderRows(el, st) {
  const rowsEl = el.querySelector(".rows");
  const { sensors, bare } = groups(st.session);
  const want = [];
  for (const g of sensors) {
    want.push({ key: `p:${g.info.path}`, g });
    if (!collapsed.has(g.info.path))
      for (const s of g.streams) want.push({ key: `s:${s.id}`, s, indent: 1 });
  }
  for (const s of bare) want.push({ key: `s:${s.id}`, s, indent: 0 });
  const wantKeys = new Set(want.map((w) => w.key));
  for (const [k, d] of rowEls)
    if (!wantKeys.has(k)) { d.remove(); rowEls.delete(k); }
  // review 1.7 (grid.js): appendChild MOVES a node, so re-appending every row
  // on every render would reflow the list and disturb its scroll. Reorder
  // only when the wanted order actually changed (collapse, load, unload).
  const have = [...rowsEl.children].map((c) => c.dataset.rowkey);
  const orderChanged = have.length !== want.length
    || want.some((w, i) => w.key !== have[i]);
  const keep = rowsEl.scrollTop;
  for (const w of want) {
    let d = rowEls.get(w.key);
    if (!d) {
      d = w.g ? parentRowEl(w.g) : streamRowEl(w.s);
      d.dataset.rowkey = w.key;
      rowEls.set(w.key, d);
    }
    if (orderChanged || !d.parentElement) rowsEl.appendChild(d);
    if (w.g) updateParentRow(d, w.g, st);
    else updateStreamRow(d, w.s, st, w.indent);
  }
  if (orderChanged) rowsEl.scrollTop = keep;    // review 1.1: keep the offset
}

export function renderSession(st) {
  const el = document.getElementById("session-rail");
  renderAppbar(st);
  if (!st.session) { if (!built) el.textContent = "loading…"; return; }
  if (!built) { buildShell(el); built = true; }
  // Task 12b convention (never rewrite a focused input) is now MOOT here:
  // the rail carries no input since W5 removed the foot (#5); the browse
  // dialog owns the only path field.
  const states = st.session.states;
  const total = st.session.streams.length;
  const visible = st.session.streams.filter((s) => states[s.id].enabled).length;
  setText(el.querySelector("#bulk-count"), `${visible} visible / ${total}`);
  renderRows(el, st);          // D15: warnings render in the Log tab now
}

// ONE spelling of "load this folder and re-read the session" — the rail's
// Load-stream button and D19's empty state both go through it.
async function addPath(path, frames = null, window = null) {
  // #2 (feedback wave): adding is BACKGROUND now — the request returns at
  // once, the log says loading started, and pollLoad shows streams as they
  // index instead of a silent multi-minute request on big folders.
  try {
    pushLog(`loading ${path}${frames
      ? ` [frames ${frames[0] ?? ""}:${frames[1] ?? ""}]` : ""}${
      window ? ` [window ${window}s]` : ""}…`);
    const st = await api.addFolder(path, true, frames, window);
    // the accept response IS a status snapshot — render it NOW so the grid
    // flips to its loading card without waiting a poll tick
    update({ loadStatus: st });
    const { kickLoad } = await import("../main.js");
    kickLoad();                    // the permanent poll takes over from here
  } catch (e) { pushLog(String(e.message), "error"); }
}

// D19: the empty state's single offer, and since W5 (#5) ALSO the header "+"
// — one flow: show the Session tab (so the result is visible where streams
// live), browse, and load the chosen folder.
export async function openAddFlow() {
  const { setRailCollapsed, showTab } = await import("./rail.js");
  // batch-3 review N6: showing a tab inside a COLLAPSED rail shows nothing.
  // This flow exists to put the user in front of the add field, so it takes
  // the rail's width back first.
  if (state.settings?.railCollapsed) await setRailCollapsed(false);
  showTab("session");
  const { openBrowse } = await import("./browse.js");
  // Z4: the add flow offers the optional frames range; other pickers don't
  openBrowse(async (chosen, frames, window) => {
    await addPath(chosen, frames, window);
  },
             null, null, { range: true });
}

async function act(ev, btn) {
  const actn = btn.dataset.act;
  const rowEl = btn.closest(".srow");
  const sid = rowEl?.dataset.sid;
  const states = state.session.states;
  if (actn === "collapse") {          // client-only: no server round trip
    const path = rowEl.dataset.path;
    if (collapsed.has(path)) collapsed.delete(path);
    else collapsed.add(path);
    return update({});
  }
  try {
    if (actn === "addplus") { await openAddFlow(); return; }
    if (actn === "cancel" && sid) {          // Y2: abort loading this stream
      await api.loadCancel("stream", sid);
      await refreshSession();
      return;
    }
    if (actn === "cancel-group") {
      await api.loadCancel("group", rowEl.dataset.path);
      await refreshSession();
      return;
    }
    if (actn === "clearall") {
      const n = state.session.streams.length;
      if (!n) return;
      if (!window.confirm(`Unload all ${n} streams? (no undo)`)) return;
      await api.clearSession();
      await refreshSession();
      return;
    }
    if (actn === "toggle" && sid) {
      if (ev.altKey) return solo(sid);            // alt-click eye = solo
      await api.patchStream(sid, { enabled: !states[sid].enabled });
    } else if (actn === "toggle-group") {
      const path = rowEl.dataset.path;
      const kids = state.session.streams.filter((s) =>
        s.path.startsWith(path + "/"));
      const anyOn = kids.some((s) => states[s.id].enabled);
      for (const s of kids) await api.patchStream(s.id, { enabled: !anyOn });
    } else if (actn === "showall" || actn === "hideall") {
      for (const s of state.session.streams)
        await api.patchStream(s.id, { enabled: actn === "showall" });
    } else if (actn === "unload") {
      const path = rowEl.dataset.path
        ?? state.session.streams.find((s) => s.id === sid)?.path;
      if (!window.confirm(`Unload ${path}? (no undo)`)) return;
      await api.unloadFolder(path);
    } else if (actn === "solo" && sid) {
      return solo(sid);
    }
    await refreshSession();
  } catch (e) {
    pushLog(String(e.message), "error");
  }
}
