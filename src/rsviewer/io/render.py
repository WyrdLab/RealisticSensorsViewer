"""Float array -> colormapped PNG bytes.

matplotlib LUTs only — no pyplot, no figure, no GUI backend (ADR 0006:
rendering is server logic).
"""
import io
from typing import Optional, Sequence, cast

import numpy as np
from PIL import Image


_POLARITY_DEFAULTS = {"pos": "#0000ff", "neg": "#ff0000",
                      "zero": "#0a0a0a", "show_pos": True, "show_neg": True}


def render_polarity(arr: np.ndarray,
                    overrides: Optional[dict] = None) -> bytes:
    """Render a signed -1/0/+1 plane as a 3-color PNG (X2, wave 2).

    Defaults MATCH THE EXPORTER's raw_colorized convention (capture contract
    §10: positive = blue) with a dark zero. A hidden polarity falls back to
    the zero color.

    Parameters
    ----------
    arr : np.ndarray
        A polarity plane; positive values draw as ``pos``, negative as
        ``neg``, zero as ``zero``.
    overrides : Optional[dict]
        Any of ``pos``, ``neg``, ``zero`` ('#rrggbb') and ``show_pos``,
        ``show_neg`` (bool) over the defaults; None keeps every default.

    Returns
    -------
    bytes
        The RGB PNG.
    """
    p = {**_POLARITY_DEFAULTS, **(overrides or {})}

    def rgb(h):
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    out = np.empty((*arr.shape, 3), dtype=np.uint8)
    out[:] = rgb(p["zero"])
    if p["show_pos"]:
        out[arr > 0] = rgb(p["pos"])
    if p["show_neg"]:
        out[arr < 0] = rgb(p["neg"])
    buf = io.BytesIO()
    Image.fromarray(out, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


# --- the levels operation list -------------------------------------------------
#
# ONE operation so far: `levels`. The state is a LIST from the first one,
# because that is the shape a second operation needs and retrofitting a list
# over a single stored object is the migration this avoids. There is no
# pipeline abstraction yet, and there should not be one until operation #2
# exists — a `for op in ops` with one branch is the honest amount of machinery.
#
#   {"op": "levels", "black", "white", "gamma", "channel": None|"r"|"g"|"b"}
#
# black/white are ABSOLUTE, in the stream's own units for a float stream and
# 0..255 for an rgb one. Fractions of each stream's range would have been
# tidier, and wrong: two streams pinned to the same fraction would show
# different absolute windows, and pinning the SAME physical range across
# streams is the thing this tool is for.
#
# gamma follows the image-tool convention: output = t ** (1 / gamma), so a
# gamma above 1 brightens the midtones. It is applied AFTER the black/white
# window, on the already-normalized 0..1.


def _gamma_of(ops) -> float:
    g = 1.0
    for o in ops or ():
        if o.get("op") == "levels" and o.get("channel") in (None, "all"):
            g *= float(o.get("gamma", 1.0) or 1.0)
    return g


def _apply_gamma(norm01: np.ndarray, gamma: float) -> np.ndarray:
    if gamma == 1.0 or not np.isfinite(gamma) or gamma <= 0:
        return norm01
    return norm01 ** (1.0 / gamma)


_CHANNELS = {"r": 0, "g": 1, "b": 2}


def apply_rgb_ops(arr: np.ndarray,
                  ops: Optional[Sequence[dict]]) -> np.ndarray:
    """Apply the op list to an RGB image.

    This is the path that gives ORDINARY IMAGES color controls for the first
    time: before the levels op list an rgb stream had no pins, no normalization and no
    colormap, and its bytes were served untouched.

    Parameters
    ----------
    arr : np.ndarray
        uint8 HxWx3.
    ops : Optional[Sequence[dict]]
        Operations; only ``levels`` is applied. Its black and white are
        0-255, gamma follows the image-tool convention, and ``channel`` (r,
        g or b) limits it to one channel. A window with white <= black is
        skipped.

    Returns
    -------
    np.ndarray
        uint8 HxWx3; ``arr`` itself when ``ops`` is empty or None.
    """
    if not ops:
        return arr
    a = arr.astype(np.float32) / 255.0
    for o in ops or ():
        if o.get("op") != "levels":
            continue
        black = float(o.get("black", 0.0)) / 255.0
        white = float(o.get("white", 255.0)) / 255.0
        gamma = float(o.get("gamma", 1.0) or 1.0)
        span = white - black
        if span <= 0:
            continue                      # a degenerate window renders nothing
        ch = o.get("channel")
        idx = _CHANNELS.get(ch) if ch in _CHANNELS else None
        sl = (Ellipsis, idx) if idx is not None else Ellipsis
        t = np.clip((a[sl] - black) / span, 0.0, 1.0)
        a[sl] = _apply_gamma(t, gamma)
    return (np.clip(a, 0.0, 1.0) * 255.0).round().astype(np.uint8)


def render_tile(arr: np.ndarray, *, clim: Optional[tuple[float, float]],
                cmap: Optional[str], ops: Sequence[dict] = ()) -> bytes:
    """Render a frame to PNG bytes.

    A 3-D array is RGB and goes through ``apply_rgb_ops``. A 2-D array is
    normalized over ``clim``, gamma-corrected by the levels ops and mapped
    through ``cmap``; NaN is transparent.

    Parameters
    ----------
    arr : np.ndarray
        uint8 HxWx3, or a float HxW plane.
    clim : Optional[tuple[float, float]]
        (lo, hi) for a 2-D array, in its units; a non-finite or equal pair
        falls back to (0, 1). Unused for RGB.
    cmap : Optional[str]
        A matplotlib colormap name, for a 2-D array. Unused for RGB.
    ops : Sequence[dict]
        The op list (default empty).

    Returns
    -------
    bytes
        An RGB PNG for a 3-D array, RGBA for a 2-D one.
    """
    if arr.ndim == 3:                            # uint8 RGB
        img = Image.fromarray(apply_rgb_ops(arr, ops))
    else:
        from matplotlib import colormaps
        lo, hi = cast(tuple[float, float], clim)
        if not (np.isfinite(lo) and np.isfinite(hi)) or lo == hi:
            lo, hi = 0.0, 1.0
        norm = np.clip((arr - lo) / (hi - lo), 0.0, 1.0)
        # black/white were consumed UPSTREAM as the clim for this path — a
        # float stream's levels window and its color limits are the same
        # thing, which is exactly why levels replaces the old manual pins
        # rather than sitting on top of them. Only gamma is left to apply.
        norm = _apply_gamma(norm, _gamma_of(ops))
        rgba = (colormaps[cast(str, cmap)](norm) * 255).astype(np.uint8)
        rgba[..., 3] = np.where(np.isnan(arr), 0, 255)   # NaN -> transparent
        img = Image.fromarray(rgba, mode="RGBA")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
