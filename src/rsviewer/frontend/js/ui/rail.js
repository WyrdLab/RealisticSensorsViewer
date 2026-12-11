import { state, update } from "../state.js";
import { esc } from "../util.js";

// D15 (S5): the two side rails merge into ONE tabbed rail. The existing
// renderers keep their containers (#session-rail, #inspector-rail) and become
// tab BODIES — no logic moved, so the per-container focused-input guards in
// session.js / inspector.js still name the elements they guard. The third tab
// is new: a Log that collects what used to be scattered (the session rail's
// warnings block, the open-external notes, export errors), newest first.
//
// The grid takes the freed left-rail width: #layout is two columns now, and
// the rail's own width is a CSS var (Task 12 makes it draggable).

const TABS = [["session", "Session", "▤"],
              ["inspector", "Inspector", "◎"],
              ["log", "Log", "⚠"]];

// S3: the rail is draggable between these bounds and collapses to a slim icon
// strip. Both live in settings (localStorage) — the width because a rail you
// resized every session is a rail that forgot, the collapsed flag because it
// is a working MODE, not a momentary view.
const RAIL_MIN = 220, RAIL_MAX = 480, RAIL_COLLAPSED = 44;
export const railWidth = (s) =>
  Math.max(RAIL_MIN, Math.min(RAIL_MAX, Number(s?.railWidth) || 320));

// saveSetting lives in overlays.js, which imports pushLog from here. Reached
// by dynamic import at EVENT time (the shape session.js already uses) rather
// than a static cycle — nothing here runs at module evaluation.
async function saveRail(patch) {
  const { saveSetting } = await import("./overlays.js");
  saveSetting(patch);
}
export const setRailCollapsed = async (v) => {
  await saveRail({ railCollapsed: !!v });
  // batch-3 review F3: the badge clears when the log BODY becomes visible, and
  // expanding a collapsed rail whose active tab is Log is one of the ways that
  // happens (chevron, dblclick, and the collapsed strip's own tab click).
  if (!v && state.railTab === "log" && state.logUnread) update({ logUnread: 0 });
};

// ---- log store ------------------------------------------------------------
// Entries are append-front (newest first) with a monotone id, so a render can
// tell "same list" from "changed list" by ids alone. `seen` survives a clear:
// the server re-sends its warnings on EVERY /api/session, and a cleared
// warning that came straight back would make the clear button a lie.
let logId = 0;
const seen = new Set();
// batch-3 review N10: a session that runs for hours logs unboundedly (the
// export poll alone can restate). Both stores are capped at the same number,
// oldest first — a warning whose `seen` entry aged out gets logged once more,
// which is a far cheaper lie than a Set that grows for the page's life.
const LOG_MAX = 500;

// batch-3 review F3: the badge counts what the user has not SEEN, and a
// collapsed rail shows no body at all — `t` cycling tabs behind a collapsed
// rail is a peek at the badge (Task 12), not a read of the log.
const logBodyVisible = () =>
  state.railTab === "log" && !state.settings?.railCollapsed;

// Returns a PATCH rather than calling update(), so refreshSession can fold the
// new entries into its single update — pushing from inside a render would loop.
export function logPatch(entries) {
  if (!entries.length) return {};
  const add = entries.map((e) => ({ id: ++logId, t: Date.now(), ...e }));
  add.reverse();                       // newest of the batch ends up first
  return { log: [...add, ...state.log].slice(0, LOG_MAX),
           logUnread: logBodyVisible() ? 0 : state.logUnread + add.length };
}

export function pushLog(text, kind = "note") {
  update(logPatch([{ text: String(text), kind }]));
}

// Server warnings arrive re-stated on every session refresh — log each ONCE.
export function newWarnings(warnings) {
  const fresh = (warnings ?? []).filter((w) => !seen.has(w));
  for (const w of fresh) seen.add(w);
  // A Set iterates in insertion order, so this drops the OLDEST seen warnings.
  while (seen.size > LOG_MAX) seen.delete(seen.values().next().value);
  return fresh.map((w) => ({ text: w, kind: "warning" }));
}

export function cycleRailTab(d = 1) {
  const i = TABS.findIndex(([k]) => k === state.railTab);
  const next = TABS[((i < 0 ? 0 : i) + d + TABS.length) % TABS.length][0];
  showTab(next);
}

export function showTab(name) {
  // F3: showing the Log tab while the rail is COLLAPSED reveals nothing, so it
  // must not clear the badge. The clear happens on the expand instead
  // (setRailCollapsed), which is the moment the body actually becomes visible.
  const seenNow = name === "log" && !state.settings?.railCollapsed;
  update({ railTab: name, logUnread: seenNow ? 0 : state.logUnread });
}

// ---- render ---------------------------------------------------------------
// Build-once + delegate, the convention batch-1/2 settled on: the tab strip and
// the log's clear button are pointer targets that must survive a render landing
// between mousedown and mouseup. Every build-once flag also checks the DOM it
// claims (nothing wipes these containers today, but the focus-mode lesson was
// that a flag alone lies the moment something does).
// batch-3 review N9: the SKELETON and its delegated listener have different
// lifetimes. The DOM re-check above can rebuild the markup, but the container
// itself persists — re-binding there would stack one handler per rebuild (the
// batch-2 grid.js `toolbarBound` bug, in a second place). Bind once per page.
let tabsBuilt = false, tabsBound = false;
let logBuilt = false, logBound = false, resizeBuilt = false;

function buildTabs(el) {
  el.innerHTML = TABS.map(([k, label, glyph]) =>
    `<button class="railtab" data-tab="${k}" title="${label} — t cycles tabs">
       <span class="tabicon">${glyph}</span
       ><span class="tablabel">${label}</span
       ><span class="tabbadge" hidden></span></button>`).join("")
    + `<button class="railcollapse" data-rail-collapse></button>`;
  if (tabsBound) return;
  tabsBound = true;
  el.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-rail-collapse]"))
      return setRailCollapsed(!state.settings?.railCollapsed);
    const b = ev.target.closest("[data-tab]");
    if (!b || !el.contains(b)) return;
    // S3: a tab click on the collapsed strip is a request to SEE that tab.
    // (The `t` key deliberately does not expand — cycling is a peek at the
    // badge, not an intent to give the rail its width back.)
    if (state.settings?.railCollapsed) setRailCollapsed(false);
    showTab(b.dataset.tab);
  });
}

// S3: the drag writes --rail-w directly and SAVES ONCE on release — a save per
// pointermove would hit localStorage at pointer rate (the same event-driven-
// presentation-write exception the focus divider and the crosshair carry).
let dragging = false;

function wireResize() {
  const h = document.getElementById("rail-resize");
  h.addEventListener("pointerdown", (ev) => {
    if (state.settings?.railCollapsed) return;
    ev.preventDefault();
    dragging = true;
    h.setPointerCapture(ev.pointerId);
    let w = railWidth(state.settings);
    const move = (e) => {
      w = Math.max(RAIL_MIN, Math.min(RAIL_MAX,
        Math.round(window.innerWidth - e.clientX)));
      document.documentElement.style.setProperty("--rail-w", `${w}px`);
    };
    const up = () => {
      dragging = false;
      h.removeEventListener("pointermove", move);
      h.removeEventListener("pointerup", up);
      h.removeEventListener("pointercancel", up);
      saveRail({ railWidth: w });
    };
    h.addEventListener("pointermove", move);
    h.addEventListener("pointerup", up);
    h.addEventListener("pointercancel", up);
  });
  h.addEventListener("dblclick",
    () => setRailCollapsed(!state.settings?.railCollapsed));
}

function buildLog(el) {
  el.innerHTML = `<div class="rail-head">Log
      <span class="headacts">
        <button class="btn btn-ghost" data-log-copyall
          title="copy every entry to the clipboard">copy all</button>
        <button class="btn btn-ghost" data-log-dl
          title="download the log as a text file">download</button>
        <button class="btn btn-ghost" data-log-clear
          title="drop every entry (warnings already seen do not come back)"
          >clear</button></span></div>
    <div class="logrows"></div>
    <p class="hint logempty">nothing logged — session warnings, stream
      errors, external-tool notes and export errors land here</p>`;
  if (logBound) return;                 // N9: same split, same reason
  logBound = true;
  // X3: one dump format for copy-all and download — oldest first, so it
  // reads as a chronology
  const dump = () => [...state.log].reverse()
    .map((e) => `[${new Date(e.t).toISOString()}] ${e.kind}: ${e.text}`)
    .join("\n");
  el.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-log-clear]"))
      return update({ log: [], logUnread: 0 });
    if (ev.target.closest("[data-log-copyall]"))
      return navigator.clipboard?.writeText(dump());
    if (ev.target.closest("[data-log-dl]")) {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([dump()],
        { type: "text/plain" }));
      a.download = `rsviewer-log-${new Date().toISOString()
        .slice(0, 19).replaceAll(":", "-")}.txt`;
      a.click();
      URL.revokeObjectURL(a.href);
      return;
    }
    const row = ev.target.closest("[data-log-copy]");
    if (row) {
      const e = state.log.find((x) => String(x.id) === row.dataset.logCopy);
      if (e) navigator.clipboard?.writeText(`${e.kind}: ${e.text}`);
    }
  });
}

function renderLog(st) {
  const el = document.getElementById("log-rail");
  if (!logBuilt || !el.querySelector(".logrows")) {
    buildLog(el);
    logBuilt = true;
  }
  const rows = el.querySelector(".logrows");
  const sig = st.log.map((e) => e.id).join(",");
  if (rows.dataset.sig !== sig) {       // ids only change when the list does
    rows.dataset.sig = sig;
    rows.innerHTML = st.log.map((e) =>
      `<div class="logrow log-${esc(e.kind)}"><span class="logkind">${
        esc(e.kind)}</span><span class="logtext">${esc(e.text)}</span>
        <button class="logcopy" data-log-copy="${esc(e.id)}"
          title="copy this entry">⧉</button></div>`)
      .join("");
  }
  el.querySelector("[data-log-clear]").disabled = !st.log.length;
  el.querySelector(".logempty").hidden = !!st.log.length;
}

export function renderRail(st) {
  const tabs = document.getElementById("rail-tabs");
  if (!tabsBuilt || !tabs.querySelector("[data-tab]")) {
    buildTabs(tabs);
    tabsBuilt = true;
  }
  if (!resizeBuilt) { wireResize(); resizeBuilt = true; }
  // S3: width + collapsed are settings, so the CSS var is derived from them on
  // every render — EXCEPT mid-drag, where the pointer owns the var and a
  // render would snap the rail back to the last saved width under the hand.
  const rail = document.getElementById("rail");
  const collapsed = !!st.settings?.railCollapsed;
  rail.classList.toggle("collapsed", collapsed);
  if (!dragging) {
    const px = `${collapsed ? RAIL_COLLAPSED : railWidth(st.settings)}px`;
    const root = document.documentElement;
    if (root.style.getPropertyValue("--rail-w") !== px)
      root.style.setProperty("--rail-w", px);
  }
  const cb = tabs.querySelector("[data-rail-collapse]");
  cb.textContent = collapsed ? "›" : "‹";
  cb.title = collapsed ? "expand the rail" : "collapse the rail to icons";
  for (const [k] of TABS) {
    const btn = tabs.querySelector(`[data-tab="${k}"]`);
    btn.classList.toggle("on", st.railTab === k);
    const body = document.getElementById(
      k === "log" ? "log-rail" : `${k}-rail`);
    body.classList.toggle("on", st.railTab === k);
    if (k === "log") {
      const badge = btn.querySelector(".tabbadge");
      badge.hidden = !st.logUnread;
      badge.textContent = st.logUnread > 99 ? "99+" : String(st.logUnread);
    }
  }
  renderLog(st);
}
