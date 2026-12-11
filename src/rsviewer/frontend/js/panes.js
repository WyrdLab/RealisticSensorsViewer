// Split panes. DOM-free (tests/js).
//
// Panes are a CONVENIENCE FOR ARRANGING what you look at. They are client
// state, they share ONE timeline, and they do not affect export.
//
// The load-bearing rule: pane membership is a DIFFERENT thing from `enabled`.
// `enabled` (the eye) decides timeline membership — /api/timeline unions the
// keys of enabled streams — so reusing it for panes would let arranging your
// screen move the frame positions everyone scrubs through. A pane decides only
// whether a stream is DRAWN.
//
// A stream belongs to at most one pane. Showing the same stream twice was
// considered and dropped: it would double every tile bookkeeping (the tiles map
// is keyed by sid, and D10's pacing counts tiles) for a case the owner did not
// ask for — "the group is just what the person unhides in that pane".

export const DEFAULT_PANE = "p0";

export function paneList(settings) {
  const p = settings?.panes;
  if (!Array.isArray(p) || !p.length)
    return [{ id: DEFAULT_PANE, size: 1, collapsed: false }];
  return p.map((x, i) => ({ id: x?.id ?? `p${i}`,
                            size: Number(x?.size) > 0 ? Number(x.size) : 1,
                            collapsed: !!x?.collapsed }));
}

// Which pane a stream is drawn in. An unassigned stream — or one assigned to a
// pane that has since been removed — falls back to the FIRST pane rather than
// vanishing: a stream you cannot see and cannot find is worse than one in the
// wrong place.
export function paneOfSid(settings, sid, panes = paneList(settings)) {
  const want = settings?.paneOf?.[sid];
  return panes.some((p) => p.id === want) ? want : panes[0].id;
}

// The sids DRAWN in one pane, in display order. A collapsed pane draws none —
// which is what makes "prefetch follows tiles" a rule with teeth rather than a
// tidy-up: those streams stay enabled, stay on the timeline, and must stop
// costing anything.
export function paneSids(order, settings, paneId, panes = paneList(settings)) {
  const pane = panes.find((p) => p.id === paneId);
  if (!pane || pane.collapsed) return [];
  return order.filter((sid) => paneOfSid(settings, sid, panes) === paneId);
}

// Every sid that any pane actually draws — the set prefetch and the pacing
// denominator must follow.
export function drawnSids(order, settings) {
  const panes = paneList(settings);
  const out = [];
  for (const p of panes) out.push(...paneSids(order, settings, p.id, panes));
  return out;
}

// CHECK THE DOM, NOT JUST THE FLAG.
//
// Owner report 2026-09-01: enter the single view, leave it, and every tile is
// gone — hide-all, show-all and zoom-reset all fail to bring them back, and
// only emptying the session recovers. `buildFocus` does `grid.innerHTML = ""`,
// which destroys the pane elements; `grid.dataset.panes` is an attribute on
// #grid ITSELF, so it survives the wipe and still claims the panes are built.
// ensurePanes then skipped the rebuild, every `[data-pane] .panegrid` lookup
// returned null, and the tile loop skipped every pane. Nothing recovered it
// because the marker never changed again — clearing the session is the one path
// that deletes it.
//
// The codebase had already learned this twice: renderToolbar carries the same
// note from 2026-08-17 ("focus mode OWNS this bar… check the DOM, not just the
// flag") and ensureStrip checks for #s-readout. ensurePanes was the one guard
// that trusted its marker alone. It is a predicate now so the rule has a name
// and a test rather than only a comment.
export const panesNeedBuild = (marker, wanted, present) =>
  marker !== wanted || !present;

export function addPane(settings) {
  const panes = paneList(settings);
  const ids = new Set(panes.map((p) => p.id));
  let n = panes.length;
  while (ids.has(`p${n}`)) n += 1;
  return [...panes, { id: `p${n}`, size: 1, collapsed: false }];
}

// Removing a pane never orphans a stream: its members fall back to the first
// remaining pane. Removing the LAST pane is refused — there has to be
// somewhere for tiles to be.
export function removePane(settings, paneId) {
  const panes = paneList(settings);
  if (panes.length <= 1) return { panes, paneOf: settings?.paneOf ?? {} };
  const kept = panes.filter((p) => p.id !== paneId);
  const home = kept[0].id;
  const paneOf = { ...(settings?.paneOf ?? {}) };
  for (const [sid, id] of Object.entries(paneOf))
    if (id === paneId) paneOf[sid] = home;
  return { panes: kept, paneOf };
}

export function assignPane(settings, sid, paneId) {
  return { ...(settings?.paneOf ?? {}), [sid]: paneId };
}

export const togglePane = (settings, paneId) =>
  paneList(settings).map((p) =>
    p.id === paneId ? { ...p, collapsed: !p.collapsed } : p);

export const resizePane = (settings, paneId, size) =>
  paneList(settings).map((p) =>
    p.id === paneId ? { ...p, size: Math.max(0.1, Math.min(10, size)) } : p);
