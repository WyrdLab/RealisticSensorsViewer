// The ONE answer to "what order are the tiles in" (plan Task 1.1).
//
// Four places used to compute this inline — renderGrid, the shift-click range
// select, the focus filmstrip, and the number keys — each by filtering
// session.streams on `enabled`. They agreed only by coincidence, and tile drag
// is about to make the order a user-owned thing, so it becomes one function
// here that every consumer reads.
//
// DOM-free ON PURPOSE (tests/js). It takes the session descriptor and nothing
// else, so it can never depend on what happens to be rendered.
//
// NOT the export order: export and "Open in…" deliberately walk
// session.streams (load order) so that arranging your screen never reorders
// your output — tile drag's load-bearing reason for keeping tile order
// client-side. `scopeFor` in overlays.js is the other side of that promise.

export function displayOrder(session, tileOrder) {
  if (!session) return [];
  const enabled = session.streams
    .filter((s) => session.states[s.id]?.enabled)
    .map((s) => s.id);
  if (!Array.isArray(tileOrder) || !tileOrder.length) return enabled;
  // tile drag: the saved arrangement leads, everything it does not name
  // follows in session order. An id the session no longer has is DROPPED
  // rather than resurrected — that is what lets an unloaded stream cost
  // nothing without an explicit prune, and it is why a newly added stream
  // lands at the end instead of wherever a stale entry once put it.
  const live = new Set(enabled);
  const named = tileOrder.filter((id) => live.has(id));
  const seen = new Set(named);
  return named.concat(enabled.filter((id) => !seen.has(id)));
}

export function orderedStreams(session, tileOrder) {
  if (!session) return [];
  const by = new Map(session.streams.map((s) => [s.id, s]));
  return displayOrder(session, tileOrder).map((id) => by.get(id))
    .filter(Boolean);
}

// The result of one drag, as a whole order to persist. `before` is the sid the
// dragged tile lands in FRONT of, or null to send it to the end. Returning the
// complete order (not a delta) is what makes the stored value self-describing
// and self-healing: displayOrder drops what no longer exists and appends what
// is new, so no migration is ever needed.
// One drag, resolved. `target` is the tile the pointer is over and `after`
// says which half of it; dropping on the far half means "in front of whatever
// comes next", which at the end of the row is `null`. Everything geometric
// stays in grid.js, everything that can be wrong stays here.
//
// No pre-filter of `moved`: `rest[i + 1]` can BE the dragged tile, and
// moveInOrder treats moved === before as a no-op — which is the right answer,
// since a tile dropped just after its own left neighbour is already there. An
// earlier draft filtered first and carried a comment claiming that was
// load-bearing; sabotaging the filter changed no result, so the filter and the
// claim both went.
export function orderAfterDrop(order, moved, target, after) {
  if (!target || target === moved) return order.slice();
  const i = order.indexOf(target);
  if (i === -1) return order.filter((id) => id !== moved).concat(moved);
  return moveInOrder(order, moved, after ? (order[i + 1] ?? null) : target);
}

export function moveInOrder(order, moved, before) {
  if (moved === before) return order.slice();
  const rest = order.filter((id) => id !== moved);
  if (before === null || before === undefined) return rest.concat(moved);
  const at = rest.indexOf(before);
  if (at === -1) return rest.concat(moved);
  return rest.slice(0, at).concat(moved, rest.slice(at));
}

// The two forms every UI call site actually wants. Still pure — `st` is the
// plain state object — and it keeps `settings?.tileOrder` from being spelled
// out at seven call sites that would each have to change together.
export const tileIds = (st) => displayOrder(st.session, st.settings?.tileOrder);
export const tilesOf = (st) => orderedStreams(st.session, st.settings?.tileOrder);

// stream stepping: the neighbour in display order, or null at the ends. CLAMPS
// rather than wraps — a wrap makes "am I at the last stream" invisible, and
// the filmstrip already shows position.
export function stepStream(order, current, delta) {
  const i = order.indexOf(current);
  if (i === -1) return order.length ? order[delta > 0 ? 0 : order.length - 1]
                                    : null;
  const j = i + delta;
  return j >= 0 && j < order.length ? order[j] : null;
}
