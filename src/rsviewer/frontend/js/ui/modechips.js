import { update } from "../state.js";

// the condensed transport (option A + C, owner 2026-09-01) — key mode and snap, moved out of
// the transport's third row and into the fused status line.
//
// They belong beside the hover readout: "why is this tile showing frame 41" is
// asked OF the readout and answered BY these two controls. In the transport
// they sat under a hint line, three rows down from the picture they explain.
//
// The markup is STATIC — a constant, not a function of state — because the
// status line's skeleton is built once per mode and only the readout's content
// changes after that. Checked/disabled state is applied by syncModeChips on
// every render instead. That is what keeps a control the pointer is travelling
// toward from being replaced under it (S1), which the focus strip in
// particular would do on every hover.

const SNAP_LABEL = { off: "off", prev: "≤ prev",
                     next: "≥ next", closest: "closest" };

export const MODE_CHIPS_HTML =
  `<span class="seg" id="keymode-seg">${["stem", "timestamp"].map((m) =>
    `<label class="seg-opt"><input type="radio" name="keymode"
      data-mode="${m}">${m === "stem" ? "filename #" : "timestamp"}</label>`
    ).join("")}</span>
  <span class="seg" id="snap-seg">${["off", "prev", "next", "closest"]
    .map((v) => `<label class="seg-opt"><input type="radio" name="snap"
      data-snap="${v}">${SNAP_LABEL[v]}</label>`).join("")}</span>`;

// ST3a: the chips show the STATE's mode and nothing else, and are dead while a
// switch is in flight. Between click and landing the control used to display
// the mode the user asked for while the state was still the old one — and a
// background render then snapped it back, which the owner read as "it
// reverted".
export function syncModeChips(root, st) {
  for (const r of root.querySelectorAll("[data-mode]")) {
    r.checked = r.dataset.mode === st.timeline.sync;
    r.disabled = !!st.syncSwitching;
  }
  root.querySelector("#keymode-seg")?.classList
    .toggle("pending", !!st.syncSwitching);
  for (const r of root.querySelectorAll("[data-snap]"))
    r.checked = r.dataset.snap === st.snap;
}

// ONE delegated listener, bound once for the page. #grid-strip the ELEMENT
// outlives every rebuild of its contents — entering and leaving focus replaces
// the children, never the container — so nothing here can go stale.
let bound = false;

export function wireModeChips() {
  if (bound) return;
  bound = true;
  document.getElementById("grid-strip").addEventListener("change", (ev) => {
    const t = ev.target;
    if (t.dataset?.mode !== undefined) {
      // Dynamic, for two reasons: it keeps this module free of the DOM at
      // import time (so tests/js can exercise the markup and ST3a's sync
      // directly), and it breaks what would otherwise be a static three-way
      // cycle — grid imports these chips, these chips import the transport,
      // the transport imports grid.
      import("./transport.js").then((m) => m.switchKeyMode(t.dataset.mode));
      return;
    }
    if (t.dataset?.snap !== undefined) update({ snap: t.dataset.snap });
  });
}
