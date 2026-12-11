"""DVS event rasterization: viewer-owned rendering over adapter-decoded events.

W2. PURE numpy on purpose: io may not import the adapter (layering,
test_core_and_io_import_no_rsforge_no_fastapi_no_profiles); the composition
root passes the arrays in.
"""
import numpy as np
from numpy.typing import ArrayLike


def polarity_frame(x: ArrayLike, y: ArrayLike, p: ArrayLike, *, width: int,
                   height: int) -> np.ndarray:
    """Rasterize events into a signed polarity plane.

    +1 where an ON event landed, -1 for OFF, 0 elsewhere. OFF is written,
    then ON, so a pixel carrying BOTH polarities shows ON regardless of which
    one came later — this is ON-over-OFF, not last-write-wins.

    Within one frame FILE a pixel emits one polarity (capture contract
    hazard 12), so the order never matters on that path. A time-slice of a
    continuous source has no such guarantee: at the densities dvs-nav measured
    (~1.1 events per pixel per 33 ms) both polarities land on one pixel
    routinely. What a slice SHOULD show is an open decision recorded in
    a parked idea (density-aware window) with its trigger; the whole-file path
    already sorts events by time, so a time-ordered rule is available if that
    is what gets chosen (dvs-nav open notes 2, 2026-08-24).

    Coordinates outside [0, width) x [0, height) are DROPPED, not wrapped —
    numpy's negative indexing would silently paint the opposite edge, and a
    declared resolution smaller than the coords would raise mid-render
    (review finding 6). A malformed file thus renders its valid events and
    nothing else.

    Parameters
    ----------
    x : ArrayLike
        Event columns, in pixels (cast to int64).
    y : ArrayLike
        Event rows, in pixels (cast to int64).
    p : ArrayLike
        Event polarities: 1 is ON, 0 is OFF; any other value is not drawn.
    width : int
        Plane width, in pixels.
    height : int
        Plane height, in pixels.

    Returns
    -------
    np.ndarray
        float32 height x width plane of -1.0, 0.0 and +1.0.
    """
    x = np.asarray(x).astype(np.int64, copy=False)
    y = np.asarray(y).astype(np.int64, copy=False)
    p = np.asarray(p)
    ok = (x >= 0) & (x < width) & (y >= 0) & (y < height)
    x, y, p = x[ok], y[ok], p[ok]
    img = np.zeros((height, width), dtype=np.float32)
    neg = p == 0
    img[y[neg], x[neg]] = -1.0
    pos = p == 1
    img[y[pos], x[pos]] = 1.0
    return img
