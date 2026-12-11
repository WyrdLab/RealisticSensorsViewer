import { esc } from "../util.js";

// D14 — an in-page colour picker. A native `<input type=color>` opens an OS
// dialog that script cannot close, and both places that offered one sat
// inside markup that rebuilds on every render: the reveal was swallowed by
// the settings sheet's focused-input guard (click the radio, focus lands on
// an INPUT, the render that would show the picker never runs). This popover
// is a SINGLETON in <body>, outside every rebuilding container, so nothing
// can pull it out from under the pointer.
//
// Open state is module-local with an exported predicate — the same shape
// browse.js uses for the folder picker. It is keyed by the anchor's
// `data-colorpop` ID, never the node: the anchor button itself is destroyed
// and recreated by background renders, so node identity would make the
// toggle miss and the popover would only ever open.
const PRESETS = ["#ff00ff", "#ff0000", "#ff8800", "#ffff00", "#00ff00",
                 "#00ffff", "#0088ff", "#0000ff", "#ffffff", "#000000"];

let el = null;            // the singleton, built on first use
let openFor = null;       // data-colorpop id of the anchor it belongs to
let onPick = null;

export const colorPopOpen = () => openFor !== null;

export function normalizeHex(v) {
  const s = String(v ?? "").trim().toLowerCase();
  const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/.exec(s);
  if (!m) return null;
  const h = m[1];
  return `#${h.length === 3 ? h[0] + h[0] + h[1] + h[1] + h[2] + h[2] : h}`;
}

export function closeColorPop() {
  openFor = null;
  onPick = null;
  if (el) el.hidden = true;
}

function pick(v) {
  const hex = normalizeHex(v);
  const field = el.querySelector(".cp-hex");
  if (!hex) { field.classList.add("bad"); field.focus(); return; }
  const cb = onPick;
  closeColorPop();
  cb?.(hex);
}

function build() {
  el = document.createElement("div");
  el.className = "colorpop elev-lg";
  el.hidden = true;
  el.innerHTML = `
    <div class="cp-grid">${PRESETS.map((c) =>
      `<button class="cp-sw" data-color="${esc(c)}" title="${esc(c)}"
        style="background:${esc(c)}"></button>`).join("")}</div>
    <div class="cp-row"><input class="input cp-hex" spellcheck="false"
      maxlength="7" placeholder="#ff00ff">
      <button class="btn btn-secondary cp-ok">apply</button></div>`;
  document.body.appendChild(el);
  el.addEventListener("click", (ev) => {
    const sw = ev.target.closest("[data-color]");
    if (sw) return pick(sw.dataset.color);
    if (ev.target.closest(".cp-ok")) return pick(el.querySelector(".cp-hex").value);
  });
  el.querySelector(".cp-hex").addEventListener("keydown", (ev) => {
    ev.stopPropagation();                 // never reach the global keymap
    if (ev.key === "Enter") pick(ev.target.value);
    // batch-2 review F7: no Escape branch here — the window CAPTURE listener
    // below runs first and has already closed the popover, so a branch here
    // would be dead code claiming to do the work.
  });
  // batch-2 review F7: a rejected hex marks the field, and the mark has to
  // come off while the user fixes it — otherwise it reads as still-invalid.
  el.querySelector(".cp-hex").addEventListener("input", (ev) =>
    ev.target.classList.remove("bad"));
  // Outside-click closes. A click on ANY colorpop anchor is exempt so its own
  // toggle still decides (otherwise close-then-open would make the swatch
  // impossible to close by clicking it again).
  document.addEventListener("mousedown", (ev) => {
    if (!openFor || el.contains(ev.target)
        || ev.target.closest("[data-colorpop]")) return;
    closeColorPop();
  });
  // CAPTURE phase: keymap.js's Escape (bubble, on window) would otherwise
  // close the whole sheet out from under an open popover.
  window.addEventListener("keydown", (ev) => {
    if (openFor && ev.key === "Escape") { ev.stopPropagation(); closeColorPop(); }
  }, true);
}

function position(anchor) {
  const r = anchor.getBoundingClientRect();
  el.style.visibility = "hidden";        // measure before placing
  el.hidden = false;
  const w = el.offsetWidth, h = el.offsetHeight;
  const left = Math.max(6, Math.min(window.innerWidth - w - 6, r.left));
  const below = r.bottom + 6;
  el.style.left = `${left}px`;
  el.style.top = `${below + h > window.innerHeight - 6
    ? Math.max(6, r.top - h - 6) : below}px`;
  el.style.visibility = "";
}

/** Toggle the popover for `anchor` (a button carrying data-colorpop).
 *  Returns true if it is now open. */
export function toggleColorPop(anchor, value, cb) {
  if (!el) build();
  const id = anchor.dataset.colorpop;
  if (openFor === id) { closeColorPop(); return false; }
  openFor = id;
  onPick = cb;
  const field = el.querySelector(".cp-hex");
  field.value = normalizeHex(value) ?? "#ff00ff";
  field.classList.remove("bad");
  position(anchor);
  return true;
}
