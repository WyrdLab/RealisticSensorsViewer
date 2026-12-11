"""Unload (no undo — owner decision 2026-08-14) + snap closest."""
import io
import threading
import types
from pathlib import Path

import pytest
from PIL import Image

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.core.streams import Stream
from rsviewer.core.timeline import resolve
import rsviewer.server.context as context_module
from rsviewer.server.app import create_app
import rsviewer.server.routes_stats as routes_stats
from tests.conftest import LEAVES, thermal_frame, write_exr


def test_direction_zero_is_closest_tie_prev():
    # HOSTILE insertion order: higher key first — the old implicit tie-break
    # (min fallback on dict order) returns 4 here; the explicit (abs, k)
    # tie-break must return 2. Reachable: index_stream sorts by FILENAME,
    # so unpadded stems insert 10 before 9.
    s = Stream(path=Path("/x"), name="x", ext=".png",
               index={4: Path("/x/4.png"), 2: Path("/x/2.png")})
    assert resolve(s, 3, nearest=True, direction=0) == Path("/x/2.png")
    assert resolve(s, 5, nearest=True, direction=0) == Path("/x/4.png")


@pytest.fixture
def client(thermal_sensor, bare_folder):
    return TestClient(create_app([thermal_sensor, bare_folder],
                                 ram_budget_bytes=64 << 20))


def test_unload_folder_removes_streams(client, bare_folder):
    r = client.request("DELETE", "/api/folders", json={"path": str(bare_folder)})
    assert r.status_code == 200
    names = {s["name"] for s in r.json()["streams"]}
    assert "renders" not in names and "raw" in names


def test_unload_sensor_folder_removes_all_its_streams(client, thermal_sensor):
    r = client.request("DELETE", "/api/folders", json={"path": str(thermal_sensor)})
    d = r.json()
    assert {s["name"] for s in d["streams"]} == {"renders"}
    assert d["sensors"] == []


def test_unload_unknown_is_loud(client):
    r = client.request("DELETE", "/api/folders", json={"path": "/nope"})
    assert r.status_code == 404


def test_frame_direction_zero_accepted(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw_colorized")
    r = client.get(f"/api/frame/{sid}/3", params={"nearest": 1, "direction": 0})
    assert r.status_code == 200
    r = client.get(f"/api/frame/{sid}/3", params={"nearest": 1, "direction": 5})
    assert r.status_code == 400


def test_unload_parent_path_clears_sensor_entries(thermal_sensor):
    """Review finding 6: unloading a PARENT path removed streams but
    exact-matched sensors — a ghost sensor card survived."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    r = c.request("DELETE", "/api/folders",
                  json={"path": str(thermal_sensor.parent)})
    assert r.status_code == 200
    d = r.json()
    assert d["streams"] == [] and d["sensors"] == []


@pytest.mark.parametrize("drop", LEAVES)
def test_a_reload_reads_a_frame_rewritten_on_disk(thermal_sensor, drop):
    """The stream id is the folder's path, so a reload of the same folder
    reuses it, and the RS runner clears nothing: a capture re-recorded at the
    same path is a real case. After an unload or a clear, the reload must read
    the file as it is NOW — its value, its rendered frame and the stream's
    stats — exactly as a fresh process does.

    The rewrite is flipped as well as shifted, so the rendered frame changes
    under any normalization, not only a fixed one."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))

    def sid():
        return next(s["id"] for s in c.get("/api/session").json()["streams"]
                    if s["name"] == "raw")
    old = sid()
    assert c.get(f"/api/value/{old}/1",
                 params={"x": 1, "y": 1}).json()["value"] == 21.0
    old_png = c.get(f"/api/frame/{old}/1").content
    assert c.get(f"/api/stats/{old}").json()["vmax"] < 100
    write_exr(thermal_sensor / "raw" / "000001.exr",
              thermal_frame(1)[::-1] + 100)
    drop(c, thermal_sensor)
    assert c.post("/api/folders",
                  json={"path": str(thermal_sensor)}).status_code == 200
    new = sid()
    assert c.get(f"/api/value/{new}/1",
                 params={"x": 1, "y": 1}).json()["value"] == 121.0
    png = c.get(f"/api/frame/{new}/1").content
    fresh = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    assert png != old_png
    assert png == fresh.get(f"/api/frame/{new}/1").content
    assert c.get(f"/api/stats/{new}").json()["vmax"] > 100


@pytest.mark.parametrize("drop", LEAVES)
def test_a_reload_reads_a_png_rewritten_in_another_encoding(thermal_sensor,
                                                            drop):
    """A truecolor PNG is served as its own bytes; any other colour type is
    decoded and re-rendered. That answer is probed once per stream, so after
    a reload it must be probed again: a capture re-recorded as palette PNGs
    is drawn the way a fresh process draws it."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    sid = next(s["id"] for s in c.get("/api/session").json()["streams"]
               if s["name"] == "raw_colorized")
    f = thermal_sensor / "raw_colorized" / "000001.png"
    assert c.get(f"/api/frame/{sid}/1").content == f.read_bytes()
    for p in (thermal_sensor / "raw_colorized").glob("*.png"):
        Image.open(p).convert("P", palette=Image.ADAPTIVE).save(p)
    drop(c, thermal_sensor)
    assert c.post("/api/folders",
                  json={"path": str(thermal_sensor)}).status_code == 200
    png = c.get(f"/api/frame/{sid}/1").content
    fresh = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    assert Image.open(io.BytesIO(png)).mode == "RGBA"
    assert png == fresh.get(f"/api/frame/{sid}/1").content


@pytest.mark.parametrize("drop", LEAVES)
def test_a_scan_running_at_the_unload_cannot_serve_old_frames_after_a_reload(
        thermal_sensor, monkeypatch, drop):
    """The exact-stats scan runs on its own thread with the stream it
    started on. Unloaded while it is mid-frame, it still stores that frame
    after the unload has emptied the caches, under the same stream id the
    reload gets. Then the RS runner re-records the capture at the same path
    and the folder is loaded again: every frame must read the new file.

    Instruments, not assertions: the decode of frame 3 is held open (its OLD
    bytes already read) until the unload is done, and the scan thread is
    joined rather than slept on. The budget holds ONE frame, so the exact
    scan has to decode frame 3 again instead of finding it cached."""
    frame_bytes = thermal_frame(1).nbytes
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=frame_bytes))
    sid = next(s["id"] for s in c.get("/api/session").json()["streams"]
               if s["name"] == "raw")
    assert c.get(f"/api/stats/{sid}").json()["status"] == "approx"

    decode = context_module.decode_frame
    decoded, release = threading.Event(), threading.Event()

    def held(path):
        arr = decode(path)
        if path.name == "000003.exr" and not decoded.is_set():
            decoded.set()
            assert release.wait(10)
        return arr
    monkeypatch.setattr(context_module, "decode_frame", held)
    scans: list[threading.Thread] = []

    class Recorded(threading.Thread):
        def start(self):
            scans.append(self)
            super().start()
    monkeypatch.setattr(routes_stats, "threading",
                        types.SimpleNamespace(Thread=Recorded))

    assert c.post(f"/api/stats/{sid}/exact").status_code == 200
    assert decoded.wait(10)
    drop(c, thermal_sensor)
    release.set()
    assert len(scans) == 1                # the scan this test is about
    for t in scans:
        t.join(10)
        assert not t.is_alive()
    for i in range(1, 5):
        write_exr(thermal_sensor / "raw" / f"{i:06d}.exr",
                  thermal_frame(i) + 100)
    assert c.post("/api/folders",
                  json={"path": str(thermal_sensor)}).status_code == 200
    vals = {k: c.get(f"/api/value/{sid}/{k}",
                     params={"x": 1, "y": 1}).json()["value"]
            for k in (3, 1, 2, 4)}            # frame 3 first: the late one
    assert vals == {1: 121.0, 2: 122.0, 3: 123.0, 4: 124.0}
