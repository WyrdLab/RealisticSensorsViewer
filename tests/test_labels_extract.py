"""Seg channel extraction, depth sentinel masking (delta 10),
per-kind value formatting (contract §6b; recorded debt)."""
import io
import json
import threading

import numpy as np
import pytest
from PIL import Image

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app
from rsviewer.server.context import ViewerContext
from tests.conftest import LEAVES


@pytest.fixture
def seg_client(seg_sensor):
    return TestClient(create_app([seg_sensor], ram_budget_bytes=64 << 20))


@pytest.fixture
def depth_client(depth_sensor):
    return TestClient(create_app([depth_sensor], ram_budget_bytes=64 << 20))


def _sid(client, name):
    d = client.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


def test_seg_raw_renders_via_colormap_not_passthrough(seg_client):
    """RGB-mode ID raster must take the 2-D colormap path: the PNG comes back
    RGBA (colormapped), not RGB (passthrough) — the 2026-08-13 near-black fix."""
    r = seg_client.get(f"/api/frame/{_sid(seg_client, 'raw')}/1")
    img = Image.open(io.BytesIO(r.content))
    assert img.mode == "RGBA"


def test_seg_value_formats_class_and_instance(seg_client):
    v = seg_client.get(f"/api/value/{_sid(seg_client, 'raw')}/1",
                       params={"x": 0, "y": 0}).json()
    assert v["value"] == 7 and v["class_name"] == "vehicle"
    assert v["units"] == "class_id"
    v = seg_client.get(f"/api/value/{_sid(seg_client, 'raw_instance')}/1",
                       params={"x": 0, "y": 0}).json()
    assert v["value"] == 41 and v["class_name"] == "vehicle"
    v = seg_client.get(f"/api/value/{_sid(seg_client, 'raw_instance')}/1",
                       params={"x": 7, "y": 5}).json()
    assert v["value"] == 300 and v["class_name"] == "ground"


@pytest.mark.parametrize("drop", LEAVES)
def test_a_reload_drops_the_cached_labels(seg_client, seg_sensor, drop):
    """Labels are cached per sensor dir, which a reload of the same folder
    reuses: unloading the folder and clearing the session must both drop
    them, or the reloaded sensor keeps naming its ids from the instance_map
    that USED to be there."""
    sid = _sid(seg_client, "raw")
    v = seg_client.get(f"/api/value/{sid}/1", params={"x": 0, "y": 0}).json()
    assert v["class_name"] == "vehicle"
    _rename_class(seg_sensor, "vehicle", "truck")
    drop(seg_client, seg_sensor)
    assert seg_client.post("/api/folders",
                           json={"path": str(seg_sensor)}).status_code == 200
    v = seg_client.get(f"/api/value/{_sid(seg_client, 'raw')}/1",
                       params={"x": 0, "y": 0}).json()
    assert v["class_name"] == "truck"



def _rename_class(seg_sensor, old, new):
    f = seg_sensor / "instance_map.json"
    m = json.loads(f.read_text())
    for inst in m["instances"]:
        if inst["class_name"] == old:
            inst["class_name"] = new
    f.write_text(json.dumps(m))


@pytest.mark.parametrize("drop", LEAVES)
def test_a_value_read_in_flight_at_the_unload_cannot_leave_old_labels(
        seg_client, seg_sensor, monkeypatch, drop):
    """A /api/value that has already resolved the stream and its semantics
    when the folder is unloaded reads the labels AFTER the unload dropped
    them, and stores what is on disk then. The capture is then re-recorded
    with a renamed class and loaded again: the reload must name its ids
    from the NEW instance_map.

    Instrument, not an assertion: the request is held on entry to the
    labels read until the unload is done — the moment a thread preempted
    there resumes."""
    sid = _sid(seg_client, "raw")
    labels = ViewerContext.labels
    entered, release = threading.Event(), threading.Event()

    def held(self, s):
        if not entered.is_set():
            entered.set()
            assert release.wait(10)
        return labels(self, s)
    monkeypatch.setattr(ViewerContext, "labels", held)
    late: list = []
    req = threading.Thread(target=lambda: late.append(seg_client.get(
        f"/api/value/{sid}/1", params={"x": 0, "y": 0}).json()))
    req.start()
    assert entered.wait(10)
    drop(seg_client, seg_sensor)
    release.set()
    req.join(10)
    assert not req.is_alive() and late[0]["class_name"] == "vehicle"
    _rename_class(seg_sensor, "vehicle", "truck")
    assert seg_client.post("/api/folders",
                           json={"path": str(seg_sensor)}).status_code == 200
    v = seg_client.get(f"/api/value/{_sid(seg_client, 'raw')}/1",
                       params={"x": 0, "y": 0}).json()
    assert v["class_name"] == "truck"

def test_depth_sentinel_masked_and_reported(depth_client):
    sid = _sid(depth_client, "raw")
    st = depth_client.get(f"/api/stats/{sid}").json()
    assert st["vmax"] == pytest.approx(505.0)        # sentinel excluded;
    assert st["vmin"] == pytest.approx(500.0)        # fixture spread 500..505
    v = depth_client.get(f"/api/value/{sid}/1", params={"x": 0, "y": 0}).json()
    assert v["sentinel"] is True and v["value"] == pytest.approx(65504.0)
    v = depth_client.get(f"/api/value/{sid}/1", params={"x": 0, "y": 3}).json()
    assert v["value"] == pytest.approx(500.0) and v["units"] == "cm"


def test_missing_instance_map_degrades_to_numeric(seg_sensor):
    (seg_sensor / "instance_map.json").unlink()
    client = TestClient(create_app([seg_sensor], ram_budget_bytes=64 << 20))
    v = client.get(f"/api/value/{_sid(client, 'raw')}/1",
                   params={"x": 0, "y": 0}).json()
    assert v["value"] == 7 and v.get("class_name") is None


def test_schema1_instance_map_is_unsupported(seg_sensor):
    """Owner decision 2026-08-14: schema 1 is an older capture format and
    is NOT supported — numeric ids + a plain-language warning, no names
    (supersedes the short-lived version-agnostic reading; re-aligns the
    viewer with the lanes' hazard-13 stance)."""
    import json
    f = seg_sensor / "instance_map.json"
    m = json.loads(f.read_text())
    del m["schema_version"]
    del m["actors"]
    f.write_text(json.dumps(m))
    client = TestClient(create_app([seg_sensor], ram_budget_bytes=64 << 20))
    v = client.get(f"/api/value/{_sid(client, 'raw')}/1",
                   params={"x": 0, "y": 0}).json()
    assert v["value"] == 7 and v.get("class_name") is None   # ids only
    d = client.get("/api/session").json()
    # the warning stays owner-facing prose — pin the plain-language phrase
    assert any("old format" in w for w in d["warnings"])
