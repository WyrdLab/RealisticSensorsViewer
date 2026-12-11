"""Frame and value routes.

A rendered frame, one pixel's value, a probe across streams and frames, and
a frame's histogram.
"""
import math

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Response

from rsviewer.core.timeline import resolve
from rsviewer.server.context import ViewerContext, get_ctx
from rsviewer.server.rendering import live_view, passthrough_media, render_view


router = APIRouter()


@router.get("/api/frame/{sid:path}/{key}")
def frame(sid: str, key: int, nearest: int = 0, direction: int = 1,
          ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/frame/{sid}/{key}: return one frame as an image.

    A browser-native file the stream does not transform is served as its
    own bytes; anything else is decoded and rendered to PNG through the
    stream's live view.

    Parameters
    ----------
    sid : str
        The stream id.
    key : int
        The frame key.
    nearest : int
        Non-zero snaps a missing key to the nearest one (default 0).
    direction : int
        With ``nearest``: 0 takes the closest key, 1 (the default) or -1
        breaks a tie toward the higher or lower key.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    Response
        The image: the file's own bytes with its media type, or a PNG.

    Raises
    ------
    HTTPException
        400 for a direction outside -1, 0, 1; 404 when there is no frame at
        the key; 422 when the file cannot be read or decoded (the stream's
        error says why).
    """
    if direction not in (-1, 0, 1):
        raise HTTPException(400, {"reason": "direction must be -1, 0 or 1"})
    s = ctx.stream(sid)
    path = resolve(s, key, nearest=bool(nearest), direction=direction)
    if path is None:
        raise HTTPException(404, {"reason": "no frame at key"})
    # Task 18 (+ v1.2.1 F2): rgb passthrough. THREE conditions, each
    # load-bearing and each with its own proof in tests.
    # The CONTROLS CLASS is the same source of truth the descriptor
    # publishes (registry + profiles, honouring `treat as`) — never a
    # suffix guess, because a .png can perfectly well be an ID raster that
    # must go through extraction. The SUFFIX decides only whether the
    # browser can read what is on disk: this capture's DVS `raw` is
    # controls-rgb and a .csv. The PNG COLOUR TYPE decides whether the
    # file is genuinely multi-channel: controls-rgb is a controls verdict,
    # not a channel count, and a bare folder of gray/palette PNGs is
    # controls-rgb while decoding to 2-D. `?v=` (view_rev) is untouched;
    # an rgb stream's rev never moves anyway, since nothing renders it.
    # v1.2.1 F1: the read is latched like the decode below is — an
    # unreadable source file degrades to the 422 the frontend already
    # handles (F11) instead of a 500. Corrupt-but-READABLE bytes still
    # pass through: detecting that would need a decode, which is the
    # whole cost this path exists to skip (named cost, Task 18).
    try:
        media = passthrough_media(ctx, s, path)
        if media:
            return Response(path.read_bytes(), media_type=media)
    except OSError as e:
        s.error = f"{path.name}: {e}"
        raise HTTPException(422, {"reason": s.error})
    # NOTE (P6): the fallback is a reverse path->key lookup, and for a
    # continuous stream many keys share one path, so it would return the
    # LOWEST. Unreachable today — passthrough_media never matches a
    # time-spanning source (it is not an image encoding), so this line is
    # only hit by frame-per-file streams — but it is a trap for the next
    # reader, who will not have that context.
    arr = ctx.array(s, key if key in s.index else
                 next(k for k, v in s.index.items() if v == path))
    return Response(render_view(arr, live_view(ctx, s)),
                    media_type="image/png")


def _pixel_payload(ctx, s, arr, x: int, y: int) -> dict:
    """Describe one pixel of a frame: ONE vocabulary for a probed pixel.

    /api/value and /api/probe answer the same shape from the same code — two
    spellings of "what is at this pixel" would drift, and the frontend renders
    both through the same hoverParts().
    """
    sem = ctx.semantics(s)   # D2: honours `treat as`
    v = arr[y, x]
    if arr.ndim == 3:
        return {"value": [int(c) for c in v], "units": sem.units}
    out: dict = {"units": sem.units}
    if math.isnan(float(v)):
        if sem.sentinel is not None:
            # depth EXR carries no true NaN (contract §3): a masked NaN
            # here IS the sentinel — report the real number
            out.update(value=sem.sentinel, sentinel=True,
                       note="no-hit sentinel — excluded from stats")
        else:
            out.update(value=None, no_hit=True)
        return out
    out["value"] = float(v)
    lab = ctx.labels(s)
    if lab is not None and sem.units == "class_id":
        out["class_name"] = lab.class_names.get(int(v))
    elif lab is not None and sem.units == "instance_id":
        out["class_name"] = lab.instance_class.get(int(v))
    return out


@router.get("/api/value/{sid:path}/{key}")
def value(sid: str, key: int, x: int, y: int,
          ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/value/{sid}/{key}: return one pixel's value.

    Parameters
    ----------
    sid : str
        The stream id.
    key : int
        The frame key.
    x : int
        The column, in pixels.
    y : int
        The row, in pixels.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``value`` and ``units``. ``value`` is an RGB list for an RGB
        frame, else a number. A NaN pixel instead gets either ``value`` =
        the role's sentinel with ``sentinel`` True and a ``note`` (a role
        with a sentinel), or ``value`` None with ``no_hit`` True (any other
        role). A finite value in a class_id or instance_id raster with
        labels also gets ``class_name`` (None for an unknown id).

    Raises
    ------
    HTTPException
        400 when (x, y) is outside the frame; 404 for an unknown stream or
        no frame at the key; 422 when the frame cannot be decoded.
    """
    s = ctx.stream(sid)
    arr = ctx.array(s, key)
    if not (0 <= y < arr.shape[0] and 0 <= x < arr.shape[1]):
        raise HTTPException(400, {"reason": "out of bounds"})
    return _pixel_payload(ctx, s, arr, x, y)


# Pinned probes: comparing one point across streams and across a window of
# frames. /api/value answers one pixel of one frame of one stream, so a
# comparison built on it would be a request per cell.
#
# Coordinates arrive NORMALIZED and are mapped to pixels HERE: the mapping
# differs per stream (they are not the same size) and a client-side copy
# would be a second spelling of a rule that has to agree with the server's
# own for the answer to mean anything.
#
# The caller names the exact (stream, key) pairs it wants, rather than
# sending timeline positions for the server to resolve. Snap mode and
# stem-vs-timestamp keying live in the client's resolveKey; re-deriving
# them here would be a second implementation that could disagree with what
# the tiles are actually showing.
PROBE_MAX_POINTS = 16
PROBE_MAX_DECODES = 512


@router.post("/api/probe")
def probe(body: dict, ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/probe: read points across streams and frames (pinned probes).

    Parameters
    ----------
    body : dict
        ``points``: up to 16 ``{"u", "v"}`` in [0, 1), mapped to each
        stream's own pixels; ``targets``: stream id to the list of keys to
        read, at most 512 decodes in all.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``values``: per stream, per key (as a string), a pixel payload per
        point (as /api/value), or None for a key the stream lacks (a gap).
        ``pixels``: per stream, the [x, y] each point landed on, or None
        when no key was read.

    Raises
    ------
    HTTPException
        400 for missing or malformed points or targets, too many points, a
        coordinate outside [0, 1), or too many decodes; 404 for an unknown
        stream; 422 when a frame cannot be decoded.
    """
    points = body.get("points")
    targets = body.get("targets")
    if not isinstance(points, list) or not points:
        raise HTTPException(400, {"reason": "body needs a points list"})
    if not isinstance(targets, dict) or not targets:
        raise HTTPException(400, {"reason": "body needs a targets map"})
    if len(points) > PROBE_MAX_POINTS:
        raise HTTPException(400, {"reason":
            f"at most {PROBE_MAX_POINTS} points, got {len(points)}"})
    uv = []
    for p in points:
        try:
            u, v = float(p["u"]), float(p["v"])
        except (TypeError, KeyError, ValueError):
            raise HTTPException(400, {"reason":
                "each point needs numeric u and v"}) from None
        if not (0.0 <= u < 1.0 and 0.0 <= v < 1.0):
            raise HTTPException(400, {"reason":
                f"u and v are normalized to [0, 1), got {u}, {v}"})
        uv.append((u, v))
    # The window is the caller's and must not be trusted: this is the one
    # endpoint whose cost is a product of two caller-chosen numbers.
    # Refuse LOUDLY over the bound rather than melting quietly.
    decodes = sum(len(v) for v in targets.values()
                  if isinstance(v, list))
    if decodes > PROBE_MAX_DECODES:
        raise HTTPException(400, {"reason":
            f"probe asks for {decodes} frame decodes; the limit is "
            f"{PROBE_MAX_DECODES} — narrow the window or the streams"})
    out: dict = {}
    pixels: dict = {}
    for sid, keys in targets.items():
        if not isinstance(keys, list):
            raise HTTPException(400, {"reason":
                f"targets[{sid}] must be a list of keys"})
        s = ctx.stream(sid)
        per: dict = {}
        pixels[sid] = None
        for key in keys:
            # A key this stream does not have is a GAP, reported as null.
            # Falling back to a neighbouring frame would put a number in
            # the table that belongs to a different moment.
            if key not in s.index:
                per[str(key)] = None
                continue
            arr = ctx.array(s, key)
            h, w = arr.shape[0], arr.shape[1]
            xy = [(min(w - 1, int(u * w)), min(h - 1, int(v * h)))
                  for u, v in uv]
            # WHICH pixel a normalized point landed on, per stream. The
            # same u,v is a different pixel on every differently-sized
            # stream, and a table of values whose coordinates are invisible
            # invites reading two streams as if they were registered.
            pixels[sid] = [list(t) for t in xy]
            per[str(key)] = [_pixel_payload(ctx, s, arr, x, y) for x, y in xy]
        out[sid] = per
    return {"values": out, "pixels": pixels}


@router.get("/api/histogram/{sid:path}/{key}")
def histogram(sid: str, key: int, bins: int = 64,
              ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/histogram/{sid}/{key}: bin one frame's values.

    The levels op list: the distribution a levels control is drawn over.

    Of the FRAME IN FRONT OF YOU, not of the stream's sampled reservoir.
    The reservoir would have been cheaper and would have answered a
    different question — a levels window is judged against the picture
    being looked at, and it should move when you scrub. One decode, through
    the cache the frame request already warmed.

    The browser draws the bars it is given and computes nothing (the
    frontend brief's hard constraint 2, which names a browser-computed
    histogram by example).

    Parameters
    ----------
    sid : str
        The stream id.
    key : int
        The frame key.
    bins : int
        The bin count, 2 to 512 (default 64).
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        RGB: ``kind`` "rgb", ``lo`` 0, ``hi`` 255, ``bins`` and ``channels``
        (r, g, b counts). Float: ``kind`` "float", ``lo`` and ``hi`` (the
        stream's global range, else the frame's), ``bins``, ``counts`` and
        ``no_hit_pct``; a frame with no finite value has ``lo`` and ``hi``
        None, no counts and ``no_hit_pct`` 100.

    Raises
    ------
    HTTPException
        400 when ``bins`` is outside 2..512; 404 for an unknown stream or
        no frame at the key; 422 when the frame cannot be decoded.
    """
    if not (2 <= bins <= 512):
        raise HTTPException(400, {"reason": "bins must be 2..512"})
    s = ctx.stream(sid)
    arr = ctx.array(s, key)
    if arr.ndim == 3:                       # rgb: one series per channel
        return {"kind": "rgb", "lo": 0.0, "hi": 255.0, "bins": bins,
                "channels": {
                    name: np.histogram(arr[..., i], bins=bins,
                                       range=(0, 255))[0].tolist()
                    for i, name in enumerate(("r", "g", "b"))}}
    finite = arr[np.isfinite(arr)]
    if not finite.size:
        return {"kind": "float", "lo": None, "hi": None, "bins": bins,
                "counts": [], "no_hit_pct": 100.0}
    st = ctx.stats(s)
    # The stream's GLOBAL range, so the bars do not rescale under the
    # handles as you drag them — a histogram whose axis moves with the
    # control is unreadable.
    lo = st.vmin if np.isfinite(st.vmin) else float(finite.min())
    hi = st.vmax if np.isfinite(st.vmax) else float(finite.max())
    if not (hi > lo):
        hi = lo + 1.0
    counts, _ = np.histogram(finite, bins=bins, range=(float(lo),
                                                       float(hi)))
    return {"kind": "float", "lo": float(lo), "hi": float(hi),
            "bins": bins, "counts": counts.tolist(),
            "no_hit_pct": 100.0 * (arr.size - finite.size) / arr.size}
