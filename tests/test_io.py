import io as _io

import numpy as np
from PIL import Image

from rsviewer.io.decode import DecodeError, decode_frame
from rsviewer.io.render import render_tile


def test_decode_exr_preserves_nan(thermal_sensor):
    arr = decode_frame(thermal_sensor / "raw" / "000001.exr")
    assert arr.dtype == np.float32 and arr.shape == (6, 8)
    assert np.isnan(arr[0, 0])                    # thermal no-hit stays NaN
    assert np.nanmax(arr) > np.nanmin(arr)


def test_decode_png_returns_rgb(thermal_sensor):
    arr = decode_frame(thermal_sensor / "raw_colorized" / "000001.png")
    assert arr.dtype == np.uint8 and arr.shape == (6, 8, 3)


def test_decode_error_is_loud(tmp_path):
    bad = tmp_path / "000001.exr"
    bad.write_bytes(b"not an exr")
    try:
        decode_frame(bad)
    except DecodeError as e:
        assert "000001.exr" in str(e)
    else:
        raise AssertionError("expected DecodeError")


def test_render_float_tile_is_png_with_nan_hole():
    arr = np.array([[0.0, 1.0], [np.nan, 2.0]], dtype=np.float32)
    png = render_tile(arr, clim=(0.0, 2.0), cmap="viridis")
    img = Image.open(_io.BytesIO(png))
    assert img.size == (2, 2) and img.mode == "RGBA"
    assert img.getpixel((0, 1))[3] == 0           # NaN -> transparent


def test_render_rgb_tile_passthrough():
    arr = np.zeros((2, 2, 3), dtype=np.uint8)
    png = render_tile(arr, clim=None, cmap=None)
    assert Image.open(_io.BytesIO(png)).size == (2, 2)


def test_render_valid_pixels_are_opaque():
    # pins alpha-written-AFTER-scale: under the wrong reorder every valid
    # pixel gets alpha (255*255) % 256 == 1 and this fails
    arr = np.array([[0.0, 1.0], [np.nan, 2.0]], dtype=np.float32)
    png = render_tile(arr, clim=(0.0, 2.0), cmap="viridis")
    img = Image.open(_io.BytesIO(png))
    assert img.getpixel((1, 0))[3] == 255


def test_decode_single_channel_png_stays_2d(tmp_path):
    # class-ID rasters (contract §3 segmentation raw) are mode L/P: must
    # decode 2D so IDs colormap and interrogate exactly, never RGB-flattened
    p = tmp_path / "000001.png"
    Image.fromarray(np.arange(4, dtype=np.uint8).reshape(2, 2), mode="L").save(p)
    arr = decode_frame(p)
    assert arr.shape == (2, 2) and arr.dtype == np.float32
    assert arr[1, 1] == 3.0
