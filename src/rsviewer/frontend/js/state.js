// THE state->render convention (binding, owner-agreed 2026-08-14):
// one state object, one render entry point. Event handlers call update();
// they never touch the DOM. Region renderers reconcile from state alone.
// This shape is deliberately what a framework port would consume.
export const state = {
  session: null,          // /api/session descriptor — server-owned truth
  timeline: { keys: [], sync: "stem", no_timestamp: [] },
  config: null,
  cursor: 0,              // index into timeline.keys
  playing: false, fps: 15, loop: true, actualFps: null,
  snap: "prev",           // off | prev | next | closest
  loopIn: null, loopOut: null,   // D3: loop markers, in the ACTIVE key domain
  bandTall: false,        // coverage band: 26 px | 60 px with labels (DH 1D)
  resolved: {},           // timestamp mode: sid -> stem key
  syncSwitching: false,   // ST3a: a key-mode switch is in flight (radios off)
  selected: [],           // sids in selection order; last drives inspector
  focusedSid: null,
  tileZoom: 200, fitMode: "none",   // none | all | width | height
  tileViews: {},          // region zoom: sid -> {zoom, cx, cy} per-tile region
                          //   zoom. Absent = fitted, which is the old
                          //   behaviour. Deliberately NOT persisted: a
                          //   magnified region surviving a reload would be a
                          //   confusing thing to come back to.
  linkZoom: false,        // a region drag writes EVERY tile, not just its own
  // pinned probes. EXPLICITLY activated (probeOn) and never driven
  // by hover — a hover-driven cross-frame window would re-fetch N frames x M
  // streams on every mouse move, which is the one shape that cannot work.
  probeOn: false,
  probes: [],             // [{id, u, v}] in normalized image coordinates
  probeWindow: 5,         // frames either side of the cursor
  probeData: null,        // the last /api/probe response
  levelsChannel: "all",   // the levels op list: which channel the levels panel edits
                          //   ("all" | "r" | "g" | "b"); rgb streams only
  cleanView: false,       // D4: tile headers fully hidden, dense gap
  hover: null,            // {sid, x, y, res} — res = /api/value payload
  stats: {},              // sid -> stats snapshot
  nanRender: "checker",   // D14: checker | solid (tile well background;
                          //      the solid colour is settings.nanColor)
  visSnapshot: null,      // pre-solo visibility set (Task 15)
  railTab: "session",     // D15: session | inspector | log (the ONE rail)
  log: [],                // D15: {id, t, kind, text}, NEWEST FIRST
  logUnread: 0,           // badge on the Log tab; cleared by opening it
  openInMenu: false,      // M1/D17: the app bar's "Open in…" menu is showing
  panels: { metadata: false, settings: false, keymap: false,
            export: false, probes: false },
  exportJob: null,        // /api/export/status payload while polling
  settings: null,         // Task 15 (localStorage)
  openWith: null,         // D7: server-persisted {".ext": "cmd {path}"}
};

let renderFn = () => {};
export const setRenderer = (fn) => { renderFn = fn; };
export function update(patch) { Object.assign(state, patch); renderFn(); }
export const currentKey = () => state.timeline.keys[state.cursor] ?? null;
export const inspectorSid = () =>
  state.selected.length ? state.selected[state.selected.length - 1] : null;
export const streamById = (sid) =>
  state.session?.streams.find((s) => s.id === sid) ?? null;
