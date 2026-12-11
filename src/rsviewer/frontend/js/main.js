import { api } from "./api.js";
import { setRenderer, state, update } from "./state.js";
import { ensureStats, renderGrid } from "./ui/grid.js";
import { pruneNormSnapshot, renderInspector } from "./ui/inspector.js";
import { logPatch, newWarnings, renderRail } from "./ui/rail.js";
import { renderSession } from "./ui/session.js";
import { renderOverlays, applySettings, loadSettings } from "./ui/overlays.js";
import { pruneTsMaps, renderTransport } from "./ui/transport.js";
import { installKeymap } from "./keymap.js";

export function render() {
  renderRail(state);            // D15: tab strip + Log body + body visibility
  renderSession(state);
  renderGrid(state);
  renderTransport(state);
  renderInspector(state);
  renderOverlays(state);
}
setRenderer(render);

// X3 (wave 2): stream errors are Log entries — one per (stream, error),
// like the server-warning dedup in rail.js. Lives for the page.
const errSeen = new Set();

export async function refreshSession() {
  const [session, timeline] = await Promise.all([api.session(),
                                                 api.timeline()]);
  const errEntries = [];
  for (const s of session.streams) {
    if (!s.error) continue;
    const k = `${s.id} ${s.error}`;
    if (errSeen.has(k)) continue;
    errSeen.add(k);
    errEntries.push({ text: `${s.name}: ${s.error}`, kind: "error" });
  }
  // findings 4 + 7: prune view state against the LIVE session — a selected
  // or focused stream that was unloaded/hidden must not survive as a stale id
  const live = new Set(session.streams
    .filter((s) => session.states[s.id].enabled).map((s) => s.id));
  const selected = state.selected.filter((sid) => live.has(sid));
  const focusedSid = state.focusedSid && live.has(state.focusedSid)
    ? state.focusedSid : null;
  // F3: the stem->ns memos are keyed by sid and never expire — prune them
  // against every LOADED stream (hidden ones keep theirs; unloading drops it).
  // batch-2 review F3: the alt-click restore snapshots are keyed by sid too,
  // and sids are path-stable — same prune, same set.
  const loaded = new Set(session.streams.map((s) => s.id));
  pruneTsMaps(loaded);
  pruneNormSnapshot(loaded);
  // D15: the server re-states its warnings on every refresh; newWarnings keeps
  // only the ones never logged, and the patch folds into THIS update (pushing
  // from here through update() would render twice for nothing).
  update({ session, timeline, selected, focusedSid,
           cursor: Math.min(state.cursor,
                            Math.max(0, timeline.keys.length - 1)),
           ...logPatch([...newWarnings(session.warnings), ...errEntries]) });
  for (const s of session.streams)              // lazy badges, fire-and-forget
    if (session.states[s.id].enabled) ensureStats(s.id);
}

// W1/X4: ONE permanent status loop — 1 s while the loader works (streams
// appear as they index; appbar/grid show phase), 5 s idle heartbeat so a
// load started by ANOTHER tab or client still surfaces here (the phases
// probe caught the kicked-only version showing "Add stream" over a live
// load). kickLoad() wakes the idle sleep for same-tab adds.
let polling = false;
let wake = null;
const napFor = (ms) => new Promise((r) => { wake = r; setTimeout(r, ms); });
export const kickLoad = () => { if (wake) { const w = wake; wake = null; w(); } };

export async function pollLoad() {
  if (polling) return;
  polling = true;
  let last = "";
  let wasBusy = false;
  for (;;) {
    // fast-load race (wave-4 probe): a tiny folder can finish before the
    // FIRST poll tick, so busy/wasBusy both read false and the session
    // never refreshed — the only busy signal ever shown was the add
    // response's snapshot. What the UI last showed counts as busy too.
    const shownBusy = !!(state.loadStatus?.active || state.loadStatus?.phase);
    const ls = await api.loadStatus().catch(() => null);
    if (ls) {
      const sig = JSON.stringify(ls);
      if (sig !== last) { last = sig; update({ loadStatus: ls }); }
      const busy = !!(ls.active || ls.phase);
      // refresh WHILE busy and ONCE MORE on the busy->idle transition —
      // without that last one the rows freeze mid-"indexing" forever
      // (staged-probe finding: server done at t+7, page stale at t+25)
      if (busy || wasBusy || shownBusy) await refreshSession().catch(() => {});
      wasBusy = busy;
      if (busy) { await napFor(1000); continue; }
    }
    await napFor(5000);
  }
}

(async function boot() {
  applySettings(loadSettings());
  update({ tileZoom: state.settings?.defaultZoom ?? 200 });   // BOOT only
  installKeymap();
  const config = await api.config().catch(() => null);
  const openWith = await api.openWith().catch(() => ({}));
  update({ config, openWith });
  await refreshSession();
  // batch-2 D-2 (pre-existing v1 bug): nothing resolved timestamps at boot,
  // so a server already in timestamp mode showed EVERY tile as a gap until
  // the first seek — and Task 9's note blamed the tolerance for it.
  if (state.timeline.sync === "timestamp") {
    const { seek } = await import("./ui/transport.js");
    seek(state.cursor);            // populates state.resolved via syncResolve
  }
  pollLoad();                      // harmless when the load was synchronous
})();
