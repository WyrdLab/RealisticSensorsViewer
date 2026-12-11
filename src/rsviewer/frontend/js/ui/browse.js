import { api } from "../api.js";
import { esc } from "../util.js";

// D1: folder picker over the server's own directory listing — a native file
// dialog cannot yield a path on the machine the server runs on. Cold surface:
// built per open, no polling, no reconciliation.
// openBrowse(cb): cb(path) on Select; onClose runs after the sheet is torn
// down (the export dialog uses it to rebuild itself — it owns #overlay-root).
// F1: while the picker is up it OWNS #overlay-root. Every background render
// (img-load pill ticks, stats completions, the 1 s export poll, the seconds
// fetch) re-runs renderOverlays, which would otherwise tear the sheet down
// mid-navigation. renderOverlays yields on this flag.
// D18: opts.files switches it to FILE mode — the external-tool command picker
// chooses a binary, so files are listed and clicking one picks it (there is no
// "select this folder" button in that mode; a folder is not an answer).
let open_ = false;
export const browseOpen = () => open_;

export function openBrowse(cb, startPath = null, onClose = null, opts = {}) {
  const root = document.getElementById("overlay-root");
  const files = !!opts.files;
  const title = files ? "Choose program" : "Choose folder";
  // Z4: opts.range adds optional frame-number bounds to the Select row.
  // The values live HERE so they survive the per-navigation re-render.
  let rlo = "", rhi = "", win = "";
  open_ = true;
  const close = (picked = false) => {
    open_ = false;
    root.innerHTML = "";
    if (!picked && onClose) onClose();   // cancel path only: cb owns a pick
  };
  const render = (d) => {
    const join = (n) => `${d.path.replace(/\/$/, "")}/${n}`;
    root.innerHTML = `<div class="sheet elev-lg"><h6>${esc(title)}</h6>
      <button class="btn btn-icon sheet-x" data-bx title="close">✕</button>
      <input class="input crumb" data-crumb value="${esc(d.path)}"
        title="type a path and press Enter to go there"
        spellcheck="false" autocomplete="off">
      <div class="dirlist">
        ${d.parent ? `<button class="dirrow" data-nav="${esc(d.parent)}"
            >↑ ..</button>` : ""}
        ${d.dirs.map((n) => `<button class="dirrow"
            data-nav="${esc(join(n))}">${esc(n)}</button>`).join("")}
        ${files ? (d.files ?? []).map((n) => `<button class="dirrow filerow"
            data-file="${esc(join(n))}">${esc(n)}</button>`).join("") : ""}
      </div>
      ${files ? "" : `<div class="eactions">
        ${opts.range ? `<span class="rangefield"
            title="load only frames A..B (frame numbers, inclusive); blank =
            all"><label>frames</label>
          <input class="input" data-rlo inputmode="numeric" placeholder="all"
            value="${esc(rlo)}">
          <span>:</span>
          <input class="input" data-rhi inputmode="numeric" placeholder="all"
            value="${esc(rhi)}"></span>
        <span class="rangefield" title="accumulation window for a
          time-spanning source (e.g. a DVS .raw), in seconds; blank =
          0.0333 (30 fps)"><label>window</label>
          <input class="input" data-win inputmode="decimal" placeholder="0.0333"
            value="${esc(win)}"><span>s</span></span>` : ""}
        <button class="btn btn-primary" data-pick>Select this folder</button>
      </div>`}
      <p class="hint">${files
        ? `${esc((d.files ?? []).length)} files · ${esc(d.dirs.length)} folders`
        : `folders on the SERVER (${esc(d.dirs.length)} here)`}</p>
    </div>`;
    root.querySelector("[data-bx]").addEventListener("click", () => close());
    root.querySelector("[data-rlo]")?.addEventListener("input",
      (ev) => { rlo = ev.target.value; });
    root.querySelector("[data-rhi]")?.addEventListener("input",
      (ev) => { rhi = ev.target.value; });
    root.querySelector("[data-win]")?.addEventListener("input",
      (ev) => { win = ev.target.value; });
    root.querySelector("[data-pick]")?.addEventListener("click", () => {
      const num = (v) => /^\d+$/.test(v.trim()) ? Number(v.trim()) : null;
      let lo = num(rlo), hi = num(rhi);
      if (lo !== null && hi !== null && lo > hi) [lo, hi] = [hi, lo];
      const w = Number(String(win).trim());
      close(true);
      cb(d.path, lo !== null || hi !== null ? [lo, hi] : null,
         Number.isFinite(w) && w > 0 ? w : null);
    });
    root.querySelectorAll("[data-nav]").forEach((b) =>
      b.addEventListener("click", () => nav(b.dataset.nav)));
    // D24: the crumb is TYPEABLE — Enter navigates to whatever is in it,
    // through the same nav() the rows use (so an unreadable path lands in the
    // same fail() they would). Click navigation is untouched. Esc must not
    // escape this field into keymap.js's sheet-closing branch mid-edit, and
    // Enter must not bubble either — the field is the whole contract here.
    root.querySelector("[data-crumb]")?.addEventListener("keydown", (ev) => {
      ev.stopPropagation();
      if (ev.key === "Enter") {
        ev.preventDefault();
        const v = ev.target.value.trim();
        if (v) nav(v);
      }
      // v1.2.1 N5: Esc reverts to the listing on screen and blurs — the same
      // contract the pin inputs carry, so an abandoned edit cannot leave the
      // field disagreeing with the folder shown below it.
      if (ev.key === "Escape") {
        ev.target.value = d.path;
        ev.target.blur();
      }
    });
    root.querySelectorAll("[data-file]").forEach((b) =>
      b.addEventListener("click", () => { close(true); cb(b.dataset.file); }));
  };
  const fail = (e) => {
    root.innerHTML = `<div class="sheet elev-lg"><h6>${esc(title)}</h6>
      <button class="btn btn-icon sheet-x" data-bx title="close">✕</button>
      <p class="hint err">${esc(e.message ?? e)}</p></div>`;
    root.querySelector("[data-bx]").addEventListener("click", () => close());
  };
  const nav = (pth) => api.browse(pth, files).then(render).catch(fail);
  api.browse(startPath, files).then(render).catch(fail);
}
