"""Frame decoders.

Float data keeps NaN (thermal no-hit — reductions must be nan-aware, capture
contract / mind.md residual).
"""
from pathlib import Path

import numpy as np


class DecodeError(Exception):
    """A frame file that could not be decoded; the message names the file."""

    pass


# The COMMON image formats decode_frame renders itself — EXR through its own
# path, the rest through PIL (which opens more than these: .webp, .gif, .ppm
# ...). Deliberately conservative: the server uses this set to tell "an image
# we draw as-is" from "a file some role wants decoded", and a format left off
# the list falls through to the provider's own "no provider claims this file"
# message, never to a wrong role-mismatch 422.
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif",
                              ".tiff", ".exr"})


def _decode_exr(path: Path) -> np.ndarray:
    import OpenEXR
    import Imath
    try:
        f = OpenEXR.InputFile(str(path))
    except Exception as e:                      # OpenEXR raises bare Exception
        raise DecodeError(f"{path.name}: {e}") from e
    hdr = f.header()
    dw = hdr["dataWindow"]
    w, h = dw.max.x - dw.min.x + 1, dw.max.y - dw.min.y + 1
    channel = "R" if "R" in hdr["channels"] else sorted(hdr["channels"])[0]
    raw = f.channel(channel, Imath.PixelType(Imath.PixelType.FLOAT))
    return np.frombuffer(raw, dtype=np.float32).reshape(h, w).copy()


def _decode_image(path: Path) -> np.ndarray:
    from PIL import Image
    try:
        with Image.open(path) as img:
            if img.mode in ("L", "P", "I", "I;16"):     # ID/gray rasters: 2D
                return np.asarray(img, dtype=np.float32)
            return np.asarray(img.convert("RGB"))
    except Exception as e:
        raise DecodeError(f"{path.name}: {e}") from e


def decode_frame(path: str | Path) -> np.ndarray:
    """Decode one frame file into an array.

    EXR reads its R channel (else the first channel by name); other formats
    go through PIL. A file that cannot be opened or decoded raises
    DecodeError naming it.

    Parameters
    ----------
    path : str | Path
        The frame file.

    Returns
    -------
    np.ndarray
        float32 HxW for EXR and single-channel images (L/P/I/I;16); uint8
        HxWx3 for every other image (converted to RGB).
    """
    p = Path(path)
    if p.suffix.lower() == ".exr":
        return _decode_exr(p)
    return _decode_image(p)


def extract_channels(arr: np.ndarray, mode: str | None) -> np.ndarray:
    """Extract the data channels a kind's semantics name (semantics.extract).

    RGB-mode ID rasters carry data, not colors (contract §6b).

    Parameters
    ----------
    arr : np.ndarray
        A decoded frame.
    mode : str | None
        None, "r_as_ids" (the R channel) or "gb_as_instance"
        (G * 256 + B).

    Returns
    -------
    np.ndarray
        ``arr`` unchanged when ``mode`` is None or the array is not 3-D;
        otherwise a float32 HxW plane.

    Raises
    ------
    ValueError
        If ``mode`` is another string and the array is 3-D.
    """
    if mode is None or arr.ndim != 3:
        return arr
    a = arr.astype(np.float32)
    if mode == "r_as_ids":
        return a[..., 0]
    if mode == "gb_as_instance":                  # instance_id = G*256 + B
        return a[..., 1] * 256.0 + a[..., 2]
    raise ValueError(f"unknown extract mode {mode!r}")
