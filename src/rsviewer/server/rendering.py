"""THE render path (array + resolved view -> PNG bytes) and what feeds it.

The live view of a stream, a frozen export snapshot, and the passthrough
test that lets a browser-native file skip rendering entirely.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from rsviewer.core.registry import controls_class
from rsviewer.core.streams import Stream
from rsviewer.io.render import render_polarity, render_tile

if TYPE_CHECKING:
    # type-only: importing context at runtime pulls in the adapter, FastAPI
    # and the rest of the server (226 -> 499 modules for this module alone)
    from rsviewer.server.context import ViewerContext


# Task 18: encodings a browser displays as-is. An rgb-class stream gets no
# transform at all (D2), so decoding one and re-encoding it was pure tax —
# measured 136.3 ms/frame on the real capture's scene capture against 33.6 ms
# for a thermal EXR that actually needs the work. When the file on disk is
# already one of these, it IS the answer.
_BROWSER_NATIVE = {".png": "image/png", ".jpg": "image/jpeg",
                   ".jpeg": "image/jpeg"}


def _png_is_truecolor(path: Path) -> bool:
    """v1.2.1 F2: the PNG IHDR colour type, READ (26 bytes) not decoded.

    Layout is fixed by the spec: 8-byte signature + 4-byte length + 4-byte
    "IHDR" + width 4 + height 4 + bit depth 1, so the colour type is byte 25.
    Types 2 (truecolor) and 6 (truecolor+alpha) are the genuinely
    multi-channel ones passthrough was built for. Types 0/3/4 (gray, palette,
    gray+alpha) DECODE TO 2-D — decode.py maps L/P to a float plane — and
    must keep the normalize+colormap pipeline they had before Task 18; a bare
    folder of gray PNGs came back as flat near-black bytes otherwise.
    """
    with path.open("rb") as fh:
        head = fh.read(26)
    return len(head) == 26 and head[25] in (2, 6)


def render_view(arr: np.ndarray, view: dict) -> bytes:
    """Render an array through a resolved view to PNG: THE render path.

    It existed twice: once inline in /api/frame reading live state, once in
    render_snapshot reading a frozen copy. Two spellings of one rule — and
    the rule is about to grow an operation list (levels), which would
    have had to be added to both or silently apply to only one of live view
    and export.

    `global_clim` is a CALLABLE, not a value, and that is load-bearing:
    the float branch is the only one that needs stats, and a stats scan on a
    non-viewable stream latches a DecodeError over the profile's friendly
    note (Task 17b). Deciding by controls class instead would be wrong in
    the other direction — a gray PNG is controls-rgb and still decodes 2-D,
    so only the ARRAY can say which branch applies.

    Parameters
    ----------
    arr : np.ndarray
        The decoded frame.
    view : dict
        ``controls``, ``norm_mode``, ``ops``, ``cmap``, ``polarity`` and
        ``global_clim`` (a callable returning (lo, hi)).

    Returns
    -------
    bytes
        The PNG.
    """
    ops = view.get("ops") or []
    if view["controls"] == "polarity":             # X2: own pipeline
        return render_polarity(arr, view.get("polarity"))
    if arr.ndim == 3:
        return render_tile(arr, clim=None, cmap=None, ops=ops)
    # The levels op list: a float stream's levels window IS its color limits, so
    # the op supplies the clim rather than sitting on top of one. That is
    # what makes "levels replaces the pins" true instead of two controls
    # fighting over the same mapping.
    lv = next((o for o in ops if o.get("op") == "levels"), None)
    if lv is not None:
        clim = (lv["black"], lv["white"])
    elif view["norm_mode"] == "frame":
        clim = (float(np.nanmin(arr)), float(np.nanmax(arr)))
    else:
        clim = view["global_clim"]()
    return render_tile(arr, clim=clim, cmap=view["cmap"], ops=ops)


def live_view(ctx: ViewerContext, s: Stream) -> dict:
    """Build the current view of a stream, as render_view wants it.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state.
    s : Stream
        A loaded stream.

    Returns
    -------
    dict
        Its live view state; ``global_clim`` reads the stream's stats only
        when called.
    """
    stt = ctx.vs.states[s.stream_id]
    sem = ctx.semantics(s)   # D2: honours `treat as`
    return {"controls": controls_class(sem, s.ext),
            "norm_mode": stt.norm_mode,
            "ops": stt.ops,
            "cmap": stt.cmap or sem.cmap,
            "polarity": stt.polarity,
            "global_clim": lambda: (ctx.stats(s).vmin, ctx.stats(s).vmax)}


def passthrough_media(ctx: ViewerContext, s: Stream, path: Path) -> str | None:
    """Decide whether a frame file can be served as its own bytes.

    Task 18's two conditions, F2's third, and the levels op list's fourth.

    The levels op list: an EMPTY op list means passthrough, unchanged — the fast
    path Task 18 bought for playback survives untouched for every stream
    nobody has adjusted. The moment a stream carries an operation its bytes
    can no longer answer for it, so it decodes and renders like any other.
    You pay only for what you touched, and the empty list is the identity
    element the op model needs anyway.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state; caches the PNG colour-type probe.
    s : Stream
        A loaded stream.
    path : Path
        The frame file.

    Returns
    -------
    str or None
        The media type to stream the bytes as, or None to render.
    """
    if ctx.vs.states[s.stream_id].ops:
        return None
    media = _BROWSER_NATIVE.get(path.suffix.lower())
    if not media or controls_class(ctx.semantics(s), s.ext) != "rgb":
        return None
    if path.suffix.lower() != ".png":
        # JPEG is 3-channel in practice (a grayscale JPEG exists in the
        # spec and is vanishingly rare in capture output); there is no
        # cheap fixed-offset component count to read the way PNG's IHDR
        # gives one, so .jpg/.jpeg keep unconditional passthrough.
        return media
    hit = ctx.png_truecolor.get(s.stream_id)
    if hit is None or hit[0] != s.gen:
        hit = ctx.png_truecolor[s.stream_id] = (s.gen,
                                                _png_is_truecolor(path))
    return media if hit[1] else None


def render_snapshot(ctx: ViewerContext, s: Stream, key: int,
                    snap: dict) -> bytes:
    """Render one export frame through a frozen view.

    The export half of the ONE render path — a frozen view, by design
    (export.py: settings are snapshotted at Go).

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state, for the decoded array.
    s : Stream
        The stream.
    key : int
        The frame key.
    snap : dict
        The view snapshotted at Go; its ``global_clim`` is a (lo, hi) pair.

    Returns
    -------
    bytes
        The PNG.
    """
    return render_view(ctx.array(s, key), {
        "controls": snap.get("controls"),
        "norm_mode": snap.get("norm_mode"),
        "ops": snap.get("ops"),
        "cmap": snap.get("cmap"),
        "polarity": snap.get("polarity"),
        "global_clim": lambda: tuple(snap["global_clim"])})
