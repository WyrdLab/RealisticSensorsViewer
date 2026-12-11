"""Levels — color adjustment as an operation list.

Before this, an ordinary PNG had NO color controls at all: controls_class
returns "rgb" for it, D2 hid pins/normalization/colormap, and _passthrough_media
served the file's own bytes untouched. A levels op is the first thing that
reaches those streams — and the rule that keeps the fast path is that an EMPTY
op list still means passthrough, byte for byte.
"""
import numpy as np
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app
from rsviewer.server.export import run_export


@pytest.fixture
def client(thermal_sensor):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    # Synchronous, as in test_export.py: the export tests below read the files
    # right after POST /api/export returns, and the app's default runner writes
    # them on a background thread. Both export tests lost that race with
    # StopIteration at next(dest.rglob(...)) (2026-10-26): `raw` was reported
    # failing ~2 runs in 6, and `png` failed 6 of 6 with the machine under load.
    c.app.state.export_runner = run_export
    return c


def _sid(client, name):
    d = client.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


LEVELS = {"op": "levels", "black": 0.0, "white": 128.0}


# --- the passthrough rule ---------------------------------------------------

def test_an_empty_op_list_keeps_passthrough_byte_identical(client,
                                                           thermal_sensor):
    """The Task 18 fast path survives untouched for every stream nobody has
    adjusted — that is the whole reason the empty list is the identity."""
    sid = _sid(client, "raw_colorized")
    src = (thermal_sensor / "raw_colorized" / "000001.png").read_bytes()
    assert client.get(f"/api/frame/{sid}/1").content == src
    client.patch(f"/api/streams/{sid}", json={"ops": []})
    assert client.get(f"/api/frame/{sid}/1").content == src


def test_an_op_ends_passthrough_for_that_stream(client, thermal_sensor):
    """You pay only for what you touched: the moment a stream carries an
    operation its bytes can no longer answer for it."""
    sid = _sid(client, "raw_colorized")
    src = (thermal_sensor / "raw_colorized" / "000001.png").read_bytes()
    r = client.patch(f"/api/streams/{sid}", json={"ops": [LEVELS]})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/frame/{sid}/1").content
    assert got != src
    # and clearing it puts the fast path back
    client.patch(f"/api/streams/{sid}", json={"ops": []})
    assert client.get(f"/api/frame/{sid}/1").content == src


def test_an_op_on_one_stream_does_not_touch_another(client, thermal_sensor):
    a, b = _sid(client, "raw_colorized"), _sid(client, "raw")
    before = client.get(f"/api/frame/{b}/1").content
    client.patch(f"/api/streams/{a}", json={"ops": [LEVELS]})
    assert client.get(f"/api/frame/{b}/1").content == before


# --- what levels actually does ---------------------------------------------

def test_levels_reaches_an_ordinary_image(client):
    """The fixture writes (i*10, 0, 0). A white point at 10 takes that red
    channel to full, which is a change the old rgb path could not express."""
    from PIL import Image
    import io as _io
    sid = _sid(client, "raw_colorized")
    client.patch(f"/api/streams/{sid}",
                 json={"ops": [{"op": "levels", "black": 0.0, "white": 10.0}]})
    px = np.asarray(Image.open(_io.BytesIO(
        client.get(f"/api/frame/{sid}/1").content)).convert("RGB"))
    assert px[0, 0, 0] == 255           # 10 -> white point -> saturated
    assert px[0, 0, 1] == 0 and px[0, 0, 2] == 0


def test_per_channel_levels_touch_only_their_channel(client):
    from PIL import Image
    import io as _io
    sid = _sid(client, "raw_colorized")
    client.patch(f"/api/streams/{sid}", json={"ops": [
        {"op": "levels", "black": 0.0, "white": 10.0, "channel": "g"}]})
    px = np.asarray(Image.open(_io.BytesIO(
        client.get(f"/api/frame/{sid}/1").content)).convert("RGB"))
    assert px[0, 0, 0] == 10            # red untouched (frame 1 is (10,0,0))
    assert px[0, 0, 1] == 0             # green was 0 and stays 0


def test_a_float_levels_op_is_the_color_window(client):
    """A float stream's levels window IS its clim — that is what makes
    "levels replaces the pins" true rather than two controls fighting."""
    sid = _sid(client, "raw")
    wide = client.patch(f"/api/streams/{sid}", json={
        "ops": [{"op": "levels", "black": 0.0, "white": 100.0}]})
    assert wide.status_code == 200
    a = client.get(f"/api/frame/{sid}/1").content
    client.patch(f"/api/streams/{sid}", json={
        "ops": [{"op": "levels", "black": 20.0, "white": 22.0}]})
    b = client.get(f"/api/frame/{sid}/1").content
    assert a != b


def test_gamma_changes_the_render_without_moving_the_window(client):
    sid = _sid(client, "raw")
    client.patch(f"/api/streams/{sid}", json={
        "ops": [{"op": "levels", "black": 20.0, "white": 30.0}]})
    plain = client.get(f"/api/frame/{sid}/1").content
    client.patch(f"/api/streams/{sid}", json={
        "ops": [{"op": "levels", "black": 20.0, "white": 30.0, "gamma": 2.2}]})
    assert client.get(f"/api/frame/{sid}/1").content != plain


# --- the histogram ----------------------------------------------------------

def test_float_histogram_is_over_the_streams_global_range(client):
    """The axis must NOT rescale as the handles move — a histogram whose axis
    follows the control is unreadable."""
    sid = _sid(client, "raw")
    h = client.get(f"/api/histogram/{sid}/1").json()
    assert h["kind"] == "float"
    assert len(h["counts"]) == 64
    assert h["hi"] > h["lo"]
    before = (h["lo"], h["hi"])
    client.patch(f"/api/streams/{sid}", json={
        "ops": [{"op": "levels", "black": 20.5, "white": 21.0}]})
    h2 = client.get(f"/api/histogram/{sid}/1").json()
    assert (h2["lo"], h2["hi"]) == before
    # the fixture's (0,0) is NaN, so exactly one cell of 6x8 is a no-hit
    assert h["no_hit_pct"] == pytest.approx(100.0 / 48, rel=1e-6)


def test_rgb_histogram_is_per_channel_over_the_byte_range(client):
    sid = _sid(client, "raw_colorized")
    h = client.get(f"/api/histogram/{sid}/1", params={"bins": 8}).json()
    assert h["kind"] == "rgb" and (h["lo"], h["hi"]) == (0.0, 255.0)
    assert set(h["channels"]) == {"r", "g", "b"}
    for counts in h["channels"].values():
        assert len(counts) == 8
        assert sum(counts) == 48        # 6x8 pixels, every one counted


def test_histogram_follows_the_frame_you_are_looking_at(client):
    """Of the FRAME, not of the stream's sampled reservoir: a levels window is
    judged against the picture in front of you and should move when you scrub."""
    sid = _sid(client, "raw")
    a = client.get(f"/api/histogram/{sid}/1").json()["counts"]
    b = client.get(f"/api/histogram/{sid}/4").json()["counts"]
    assert a != b


def test_histogram_refuses_a_silly_bin_count(client):
    sid = _sid(client, "raw")
    for bins in (1, 0, -3, 513, 10_000):
        r = client.get(f"/api/histogram/{sid}/1", params={"bins": bins})
        assert r.status_code == 400, bins


# --- export -----------------------------------------------------------------

def test_png_export_carries_the_ops(client, tmp_path):
    sid = _sid(client, "raw_colorized")
    client.patch(f"/api/streams/{sid}",
                 json={"ops": [{"op": "levels", "black": 0.0, "white": 10.0}]})
    dest = tmp_path / "out"
    r = client.post("/api/export", json={
        "format": "png", "streams": [sid], "from_key": 1, "to_key": 1,
        "dest": str(dest)})
    assert r.status_code == 200, r.text
    from PIL import Image
    out = next(dest.rglob("*.png"))
    assert np.asarray(Image.open(out).convert("RGB"))[0, 0, 0] == 255


def test_raw_export_does_NOT_carry_the_ops(client, tmp_path, thermal_sensor):
    """A named limitation, pinned so it is discovered here and not later:
    `raw` copies the source file, which is the entire point of raw. Color
    adjustments reach the PNG export and nothing else."""
    sid = _sid(client, "raw_colorized")
    client.patch(f"/api/streams/{sid}",
                 json={"ops": [{"op": "levels", "black": 0.0, "white": 10.0}]})
    dest = tmp_path / "rawout"
    client.post("/api/export", json={
        "format": "raw", "streams": [sid], "from_key": 1, "to_key": 1,
        "dest": str(dest)})
    out = next(dest.rglob("*.png"))
    assert out.read_bytes() == (
        thermal_sensor / "raw_colorized" / "000001.png").read_bytes()


# --- black/white are ABSOLUTE (owner ruling, 2026-09-28) ----------

def test_one_window_means_one_physical_range_on_every_stream(tmp_path):
    """The owner ruled levels black/white stay in the stream's own units, not
    fractions of each stream's range: pinning the same physical window on two
    sensors must make the same value the same color, whatever else each one
    holds. Under fractions a window of 20..30 would not even be legal, and a
    fractional window on these two ranges would put 25 at different grays."""
    import io as _io
    import json as _json
    from PIL import Image
    from tests.conftest import H, W, write_exr

    def sensor(name, lo, hi):
        root = tmp_path / "Actor" / name
        (root / "raw").mkdir(parents=True)
        (root / "sensor_config.json").write_text(_json.dumps(
            {"sensor_name": name,
             "sensor_type": "ESensorType::ThermalCamera"}))
        arr = np.full((H, W), lo, dtype=np.float32)
        arr[0, -1] = hi                              # the streams' ranges differ
        arr[1, 1], arr[1, 2], arr[1, 3] = 20.0, 25.0, 30.0   # shared values
        for i in (1, 2):
            write_exr(root / "raw" / f"{i:06d}.exr", arr)
        return root

    narrow, wide = sensor("Narrow", 20.0, 30.0), sensor("Wide", 0.0, 100.0)
    client = TestClient(create_app([narrow, wide], ram_budget_bytes=64 << 20))
    streams = client.get("/api/session").json()["streams"]
    sids = [next(s["id"] for s in streams
                 if s["name"] == "raw" and name in s["id"])
            for name in ("Narrow", "Wide")]
    px = []
    for sid in sids:
        r = client.patch(f"/api/streams/{sid}", json={
            "ops": [{"op": "levels", "black": 20.0, "white": 30.0}]})
        assert r.status_code == 200, r.text
        img = np.asarray(Image.open(_io.BytesIO(
            client.get(f"/api/frame/{sid}/1").content)).convert("RGB"))
        px.append([tuple(img[1, c]) for c in (1, 2, 3)])
    assert px[0] == px[1], "the same value renders differently per stream"
    lo, mid, hi = px[0]
    assert len({lo, mid, hi}) == 3, "25 must sit INSIDE the 20..30 window"
