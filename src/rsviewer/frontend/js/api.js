// Thin fetch layer. The server owns ALL logic (ADR 0006); this file may
// contain no computation beyond URL building and JSON plumbing.
const J = async (r) => {
  if (!r.ok) {
    let detail = null;
    try { detail = (await r.json()).detail; } catch { /* not JSON */ }
    const err = new Error(detail?.reason || `${r.status}`);
    err.status = r.status; err.detail = detail;
    throw err;
  }
  return r.json();
};
const jbody = (m, body) => ({ method: m,
  headers: { "content-type": "application/json" },
  body: JSON.stringify(body) });
const sidUrl = (sid) => encodeURI(sid);           // keep "/" literal

export const api = {
  session: () => fetch("/api/session").then(J),
  patchSession: (body) => fetch("/api/session", jbody("PATCH", body)).then(J),
  timeline: () => fetch("/api/timeline").then(J),
  config: () => fetch("/api/config").then(J),
  putProviders: (provider_paths) =>
    fetch("/api/config/providers", jbody("PUT", { provider_paths })).then(J),
  browse: (path, files) => {          // D18: files=1 also lists regular files
    const q = new URLSearchParams();
    if (path) q.set("path", path);
    if (files) q.set("files", "1");
    const s = q.toString();
    return fetch(`/api/browse${s ? `?${s}` : ""}`).then(J);
  },
  addFolder: (path, background, frames = null, window = null) =>
    fetch("/api/folders", jbody("POST", {
      path,
      ...(background ? { background: true } : {}),
      ...(frames ? { frames } : {}),
      ...(window ? { window } : {}) })).then(J),
  loadStatus: () => fetch("/api/load-status").then(J),
  loadCancel: (scope, target) =>
    fetch("/api/load/cancel", jbody("POST", { scope, target })).then(J),
  clearSession: () => fetch("/api/session", { method: "DELETE" }).then(J),
  unloadFolder: (path) =>
    fetch("/api/folders", jbody("DELETE", { path })).then(J),
  patchStream: (sid, body) =>
    fetch(`/api/streams/${sidUrl(sid)}`, jbody("PATCH", body)).then(J),
  frameUrl: (sid, key, rev) => `/api/frame/${sidUrl(sid)}/${key}?v=${rev}`,
  value: (sid, key, x, y) =>
    fetch(`/api/value/${sidUrl(sid)}/${key}?x=${x}&y=${y}`).then(J),
  // pinned probes: one point, many streams, a window of frames — one request.
  // The caller names exact (stream, key) pairs; snap mode and stem-vs-timestamp
  // keying stay in resolveKey rather than being re-derived server-side.
  probe: (points, targets) =>
    fetch("/api/probe", jbody("POST", { points, targets })).then(J),
  // the levels op list: of the FRAME, not of the stream's sampled reservoir — a levels
  // window is judged against the picture in front of you.
  histogram: (sid, key, bins = 64) =>
    fetch(`/api/histogram/${sidUrl(sid)}/${key}?bins=${bins}`).then(J),
  stats: (sid) => fetch(`/api/stats/${sidUrl(sid)}`).then(J),
  statsExact: (sid) =>
    fetch(`/api/stats/${sidUrl(sid)}/exact`, { method: "POST" }).then(J),
  clipped: (sid, lo, hi) =>
    fetch(`/api/stats/${sidUrl(sid)}/clipped?lo=${lo}&hi=${hi}`).then(J),
  metadata: (sid, key) =>
    fetch(`/api/metadata/${sidUrl(sid)}/${key}`).then(J),
  timestamps: (sid) => fetch(`/api/timestamps/${sidUrl(sid)}`).then(J),
  resolve: (ts) => fetch(`/api/resolve?ts=${ts}`).then(J),
  exportStart: (body) => fetch("/api/export", jbody("POST", body)).then(J),
  exportStatus: () => fetch("/api/export/status").then(J),
  exportCancel: () => fetch("/api/export/cancel", { method: "POST" }).then(J),
  openWith: () => fetch("/api/open-with").then(J),
  putOpenWith: (map) => fetch("/api/open-with", jbody("PUT", map)).then(J),
  openExternal: (sid, key) =>
    fetch("/api/open-external", jbody("POST", { sid, key })).then(J),
  openFolder: (sid, key) =>
    fetch("/api/open-folder", jbody("POST", { sid, key })).then(J),
};
