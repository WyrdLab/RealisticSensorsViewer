"""Session routes.

The session descriptor and sync policy, timestamp resolution and the
timeline, loading (status, cancel, folders, clear), and a stream's view
state (PATCH /api/streams).
"""
import math
import re
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from rsviewer.core.registry import PROFILES, controls_class
from rsviewer.core.streams import is_continuous, window_count
from rsviewer.core.timeline import master_keys
from rsviewer.core.timestamps import nearest_key
from rsviewer.loading import (load_paths, normalize_frame_range,
                              normalize_window)
from rsviewer.server.context import ViewerContext, get_ctx


router = APIRouter()


@router.get("/api/session")
def session(ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/session: return the session descriptor.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``ViewerContext.descriptor()``.
    """
    return ctx.descriptor()


@router.patch("/api/session")
def patch_session(body: dict, ctx: ViewerContext = Depends(get_ctx)):
    """PATCH /api/session: set the sync policy.

    Parameters
    ----------
    body : dict
        ``{"sync": "stem" | "timestamp"}``; no other field is accepted.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The updated session descriptor.

    Raises
    ------
    HTTPException
        400 for an empty patch, an unknown field, a sync value other than
        stem or timestamp, or timestamp sync when no enabled stream has
        timestamp metadata.
    """
    unknown = set(body) - {"sync"}
    if unknown or not body:
        raise HTTPException(
            400, {"reason": f"unknown fields: {sorted(unknown)}"
                  if unknown else "empty patch"})
    if "sync" in body:
        if body["sync"] not in ("stem", "timestamp"):
            raise HTTPException(400, {"reason": "sync must be stem|timestamp"})
        if body["sync"] == "timestamp" and not any(
                ctx.ts(s) for s in ctx.vs.enabled_streams()):
            raise HTTPException(
                400, {"reason": "no enabled stream has timestamp metadata"})
        ctx.vs.sync = body["sync"]
    return ctx.descriptor()


@router.get("/api/resolve")
def resolve_ts(ts: int, ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/resolve: find each enabled stream's frame nearest a time.

    Only keys the stream's own index holds can win (F2).

    Parameters
    ----------
    ts : int
        The time to resolve, as ``capture_end_ns`` (integer ns).
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``{"resolved": {sid: {"key", "dt_ns"} or None}}``: the nearest key
        and its distance from ``ts`` in ns; None for a stream without
        timestamps on any frame it holds.
    """
    out: dict[str, Optional[dict]] = {}
    for s in ctx.vs.enabled_streams():
        m = ctx.ts(s)
        # F2: sensor metadata stamps every frame of the SENSOR, including
        # ones this stream dropped. Resolving against the bare stamp map
        # returns a key with no file behind it — the frozen/blank lie D12
        # exists to kill. Only keys the stream's index holds may win.
        m2 = {k: t for k, t in (m or {}).items() if k in s.index} \
            if m else None
        if not m2:
            out[s.stream_id] = None
            continue
        m = m2
        k = nearest_key(m, ts)
        # D12: the DELTA rides along — the client's tolerance tau decides
        # clean vs gap, and a bare key cannot say how far off it was.
        out[s.stream_id] = {"key": k, "dt_ns": abs(m[k] - ts)}
    return {"resolved": out}


@router.get("/api/timeline")
def timeline(ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/timeline: return the shared timeline's keys.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        Stem sync: ``keys`` (the union of the enabled streams' frame keys)
        and ``sync``. Timestamp sync: ``keys`` (the sorted union of their
        ``capture_end_ns`` values), ``sync`` and ``no_timestamp`` (names of
        the enabled streams without timestamp metadata).
    """
    if ctx.vs.sync == "timestamp":
        keys: set[int] = set()
        missing = []
        for s in ctx.vs.enabled_streams():
            m = ctx.ts(s)
            if m:
                keys.update(m.values())
            else:
                missing.append(s.name)
        return {"keys": sorted(keys), "sync": "timestamp",
                "no_timestamp": missing}
    return {"keys": master_keys(ctx.vs.enabled_streams()), "sync": "stem"}


@router.get("/api/load-status")
def load_status(ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/load-status: return the background loader's status.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``BackgroundLoader.status()``.
    """
    return ctx.loader.status()


@router.post("/api/load/cancel")
def load_cancel(body: dict, ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/load/cancel: abort loading work (Y2).

    One stream, a sensor group (its dir), or everything. Cancelled rows stay
    in the session, marked (a cancel is a state, not an un-discovery);
    clear-all is the remover.

    Parameters
    ----------
    body : dict
        ``scope`` ("stream", "group" or "all") and, unless "all", ``target``
        (the stream id or sensor dir).
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The loader's status after the cancel.

    Raises
    ------
    HTTPException
        400 for another scope, or a missing target.
    """
    scope = body.get("scope")
    if scope not in ("stream", "group", "all"):
        raise HTTPException(400, {"reason": "scope must be stream|group|all"})
    target = body.get("target")
    if scope != "all" and not target:
        raise HTTPException(400, {"reason": f"scope {scope} needs a target"})
    ctx.loader.cancel(scope, target)
    return ctx.loader.status()


@router.post("/api/folders")
def add_folder(body: dict, ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/folders: load a folder, now or in the background.

    Parameters
    ----------
    body : dict
        ``path``, and optionally ``frames`` ([lo, hi], Z4), ``window``
        (seconds, P7) and ``background`` (W1: queue it and return at once).
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        In the background: ``accepted`` (True) plus the loader's status.
        Otherwise the session descriptor after the load.

    Raises
    ------
    HTTPException
        400 for a missing path, a bad frames or window value, a path that is
        not a directory (background), or a load that fails.
    """
    path = body.get("path")
    if not path:
        raise HTTPException(400, {"reason": "body needs a path"})
    try:                                   # Z4: optional [lo, hi]
        rng = normalize_frame_range(body.get("frames"))
        win = normalize_window(body.get("window"))   # P7: optional
    except ValueError as e:
        raise HTTPException(400, {"reason": str(e)})
    if body.get("background"):
        # W1: same existence-loud/content-deferred split as startup
        if not Path(path).is_dir():
            raise HTTPException(400, {"reason":
                f"path does not exist or is not a directory: {path}"})
        ctx.loader.submit([path], frames=rng, window=win)
        return {"accepted": True, **ctx.loader.status()}
    try:
        load_paths([path], session=ctx.vs, frame_range=rng, window=win)
    except ValueError as e:
        raise HTTPException(400, {"reason": str(e)})
    return ctx.descriptor()


@router.delete("/api/folders")
def unload_folder(body: dict, ctx: ViewerContext = Depends(get_ctx)):
    """DELETE /api/folders: unload every stream at or under a folder.

    Their caches are dropped too (see ViewerContext.forget).

    Parameters
    ----------
    body : dict
        ``path``: the folder to unload.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The session descriptor after the unload.

    Raises
    ------
    HTTPException
        400 for a missing path; 404 when nothing is loaded there.
    """
    path = body.get("path")
    if not path:
        raise HTTPException(400, {"reason": "body needs a path"})
    removed = ctx.vs.remove_folder(path)
    if not removed:                       # named target: loud (spec §8)
        raise HTTPException(404, {"reason": f"no loaded folder at {path}"})
    # NOTE: the timestamp map is not dropped (see ViewerContext.forget)
    ctx.forget(removed)
    return ctx.descriptor()


@router.delete("/api/session")
def clear_session(ctx: ViewerContext = Depends(get_ctx)):
    """DELETE /api/session: empty the session and its caches.

    #8 (feedback wave): one confirmed action empties the session (streams,
    sensors, roots, warnings) and the per-stream caches keyed off them.
    Pending background loads are cancelled; the one in-flight path is
    undone by the loader's epoch check when it finishes (W1 review finding
    2).

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The (empty) session descriptor.
    """
    ctx.loader.cancel_pending()
    ctx.vs.clear()
    ctx.forget()                          # no stream remains: wipe them all
    return ctx.descriptor()


_PATCHABLE = {"enabled", "norm_mode", "cmap", "ops",
              "kind_override", "polarity"}


_RENDER_FIELDS = {"norm_mode", "cmap", "ops", "kind_override",
                  "polarity"}


_POLARITY_KEYS = {"pos", "neg", "zero", "show_pos", "show_neg"}
_LEVELS_KEYS = {"op", "black", "white", "gamma", "channel"}
_CHANNELS = (None, "all", "r", "g", "b")


def _validate_ops(ctx, ops, s0) -> list:
    """Validate a PATCH's op list (the levels op list).

    Loud about every way an op can be malformed — this is render state that
    reaches both the live tile and the export, so a silently-dropped field is a
    picture that disagrees with its controls.
    """
    if ops is None:
        return []
    if not isinstance(ops, list):
        raise HTTPException(400, {"reason": "ops must be a list"})
    rgb = controls_class(ctx.semantics(s0), s0.ext) == "rgb"
    out = []
    levels_seen = 0
    for o in ops:
        if not isinstance(o, dict) or o.get("op") != "levels":
            raise HTTPException(400, {"reason":
                "the only operation is {'op': 'levels', ...}"})
        bad = set(o) - _LEVELS_KEYS
        if bad:
            raise HTTPException(400, {"reason":
                f"unknown levels fields: {sorted(bad)}"})
        ch = o.get("channel")
        if ch not in _CHANNELS:
            raise HTTPException(400, {"reason":
                "channel must be null, 'all', 'r', 'g' or 'b'"})
        if ch in ("r", "g", "b") and not rgb:
            raise HTTPException(400, {"reason":
                "per-channel levels need an rgb stream"})
        nums = {}
        for k, default in (("black", 0.0), ("white", 1.0),
                           ("gamma", 1.0)):
            v = o.get(k, default)
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(v):
                raise HTTPException(400, {"reason":
                    f"levels {k} must be a finite number"})
            nums[k] = float(v)
        if nums["white"] <= nums["black"]:
            raise HTTPException(400, {"reason":
                "levels white must be greater than black"})
        if nums["gamma"] <= 0:
            raise HTTPException(400, {"reason":
                "levels gamma must be positive"})
        levels_seen += 1
        # A float stream has ONE window and one colormap, so a second
        # levels op there would be an unstated composition rule. The list
        # stays a list because operation #2 will not be levels.
        if not rgb and levels_seen > 1:
            raise HTTPException(400, {"reason":
                "a float stream takes one levels op"})
        out.append({"op": "levels", "channel": ch, **nums})
    return out


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


@router.patch("/api/streams/{sid:path}")
def patch_stream(sid: str, body: dict, ctx: ViewerContext = Depends(get_ctx)):
    """PATCH /api/streams/{sid}: change one stream's view state.

    Every field is validated before any is applied, so a 400 leaves the
    stream as it was (the window's re-index included), and ``view_rev`` is
    bumped when a rendering field changes. A changed
    ``kind_override`` also clears a role-mismatch error the override caused.

    Parameters
    ----------
    sid : str
        The stream id.
    body : dict
        Any of ``enabled`` (bool), ``norm_mode`` ("global" or "frame"),
        ``cmap`` (a matplotlib name, or None for the kind default), ``ops``
        (the op list), ``kind_override`` (a kind, or None), ``polarity``
        (overrides, or None) and, on a continuous stream, ``window`` (P7:
        seconds; re-indexes the stream).
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The session descriptor after the change.

    Raises
    ------
    HTTPException
        400 for an empty patch, an unknown field, or an invalid value; 404
        for an unknown stream.
    """
    s0 = ctx.stream(sid)
    unknown = set(body) - (_PATCHABLE | ({"window"} if is_continuous(s0)
                                         else set()))
    if unknown or not body:
        raise HTTPException(
            400, {"reason": f"unknown fields: {sorted(unknown)}"
                  if unknown else "empty patch"})
    changes: dict[str, Any] = {}
    window: float | None = None
    if "window" in body:
        # P7: the window is a RE-INDEX knob, not a render knob — changing
        # it changes how many frames exist, so it changes the shared
        # timeline. Closer to --frames A:B than to a colormap, which is
        # why it re-indexes here rather than only re-rendering.
        w = body["window"]
        if not isinstance(w, (int, float)) or isinstance(w, bool) \
                or not math.isfinite(w) or w <= 0:
            raise HTTPException(
                400, {"reason": "window must be a positive number of "
                                "seconds"})
        window = float(w)
    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            raise HTTPException(400, {"reason": "enabled must be a bool"})
        changes["enabled"] = body["enabled"]
    if "norm_mode" in body:
        # The levels op list: "manual" is gone — a levels op IS a manual window,
        # and two ways to say it meant a decision on every stream.
        if body["norm_mode"] not in ("global", "frame"):
            raise HTTPException(
                400, {"reason": "norm_mode must be global|frame "
                                "(a manual window is a levels op)"})
        changes["norm_mode"] = body["norm_mode"]
    if "cmap" in body:
        if body["cmap"] is not None:
            from matplotlib import colormaps
            if body["cmap"] not in colormaps:
                raise HTTPException(
                    400, {"reason": f"unknown cmap {body['cmap']!r}"})
        changes["cmap"] = body["cmap"]     # None resets to kind default
    if "ops" in body:
        changes["ops"] = _validate_ops(ctx, body["ops"], s0)
    if "polarity" in body:
        # X2: partial overrides; None resets to the render defaults
        pol = body["polarity"]
        if pol is not None:
            if not isinstance(pol, dict):
                raise HTTPException(400, {"reason":
                    "polarity must be an object or null"})
            bad = set(pol) - _POLARITY_KEYS
            if bad:
                raise HTTPException(400, {"reason":
                    f"unknown polarity fields: {sorted(bad)}"})
            for k in ("pos", "neg", "zero"):
                if k in pol and not (isinstance(pol[k], str)
                                     and _HEX.match(pol[k])):
                    raise HTTPException(400, {"reason":
                        f"polarity.{k} must be '#rrggbb'"})
            for k in ("show_pos", "show_neg"):
                if k in pol and not isinstance(pol[k], bool):
                    raise HTTPException(400, {"reason":
                        f"polarity.{k} must be a bool"})
        changes["polarity"] = pol
    if "kind_override" in body:
        # R8 (2026-08-18) revises D2: "treat as" applied to BARE streams
        # only, so discovery was authoritative and un-overridable. With
        # discovery optional (R5) every stream can arrive unclassified, and
        # a rule that says "the tool won't let you" is the wrong answer to
        # a thermal stream someone wants to read as raw floats. Any stream
        # may be overridden; null restores the discovered kind (the reset),
        # and the tile badge says an override is live so a mislabeled tile
        # is self-evident — the mitigation D2's caution was really after.
        ov = body["kind_override"]
        if ov is not None and ov not in PROFILES:
            raise HTTPException(
                400, {"reason": f"unknown kind {ov!r}; "
                      f"known: {sorted(PROFILES)}"})
        changes["kind_override"] = ov
        if ov != ctx.vs.states[sid].kind_override:
            # the override CAUSED the role-mismatch 422, so changing it is
            # the fix the message named — and the next frame is a cache hit
            # that would never reach the clearing code in ctx.array. ONLY this
            # error: index-time notes (key collisions) are never erased by
            # a runtime change (review finding 5).
            if ctx.stream(sid).meta.pop("role_mismatch", False):
                ctx.stream(sid).error = None
    # apply ONLY after full validation: a 400 above must leave the stream
    # exactly as it was, its frame count included
    if window is not None:
        c = s0.meta["continuous"]
        c["window"] = window
        s0.index = {k: s0.path for k in
                    range(window_count(c["t_start"], c["t_end"], window))}
    state = ctx.vs.states[sid]
    for k, v in changes.items():
        setattr(state, k, v)
    if _RENDER_FIELDS & changes.keys():
        state.view_rev += 1
    return ctx.descriptor()
