"""Track A (feedback wave W2): live DVS polarity view.
Event fixture is contract-shaped CSV (header x,y,t,p; events start 000002)."""
import io
import json

import numpy as np
import pytest
from PIL import Image

from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


@pytest.fixture
def dvs_sensor(tmp_path):
    root = tmp_path / "Actor" / "DVSSensor"
    (root / "raw").mkdir(parents=True)
    (root / "sensor_config.json").write_text(json.dumps(
        {"sensor_name": "DVSSensor", "sensor_type": "ESensorType::DVSCamera"}))
    (root / "raw" / "000002.csv").write_text(
        "x,y,t,p\n1,2,1000,1\n3,4,2000,0\n0,0,3000,1\n")
    return root


def test_polarity_frame_rasterizes_signed_plane():
    from rsviewer.io.events import polarity_frame
    x = np.array([1, 3, 0])
    y = np.array([2, 4, 0])
    p = np.array([1, 0, 1])
    img = polarity_frame(x, y, p, width=4, height=5)
    assert img.shape == (5, 4) and img.dtype == np.float32
    assert img[2, 1] == 1.0 and img[4, 3] == -1.0 and img[0, 0] == 1.0
    assert img[1, 1] == 0.0


def test_dvs_raw_serves_a_polarity_png(dvs_sensor):
    c = TestClient(create_app([str(dvs_sensor)]))
    d = c.get("/api/session").json()
    raw = next(s for s in d["streams"] if s["name"] == "raw")
    assert raw["kind"] == "dvs" and raw["error"] is None
    # X2 (wave 2) revised this from "float": polarity is its own class
    assert raw["semantics"]["controls"] == "polarity"
    r = c.get(f"/api/frame/{raw['id']}/2")
    assert r.status_code == 200
    assert Image.open(io.BytesIO(r.content)).size == (4, 5)  # max x/y + 1


def test_dvs_raw_degrades_without_events_capability(dvs_sensor, monkeypatch):
    import rsviewer.server.context as S
    # patch the NAME the server calls, and AFTER create_app: create_app runs
    # configure(), which resets the adapter's capability cache — patching the
    # adapter globals first would be undone by that reset.
    # 2026-08-24: absence is now "nobody CLAIMS this extension", not "rsforge
    # does not import" — the server gates per extension, so the fake does too.
    c = TestClient(create_app([str(dvs_sensor)]))
    monkeypatch.setattr(S, "provider_for", lambda cls, ext: None)
    raw = next(s for s in c.get("/api/session").json()["streams"]
               if s["name"] == "raw")
    r = c.get(f"/api/frame/{raw['id']}/2")
    assert r.status_code == 422
    # P2: the message names the FLAG, never a provider — rsviewer names none
    assert "--provider-path" in r.json()["detail"]["reason"]


def test_polarity_frame_drops_out_of_bounds_events():
    """Review finding 6: bad coords are dropped, never wrapped or raised."""
    from rsviewer.io.events import polarity_frame
    img = polarity_frame(np.array([0, 5, -1]), np.array([0, 1, 2]),
                         np.array([1, 1, 0]), width=4, height=3)
    assert img[0, 0] == 1.0
    assert (img != 0).sum() == 1          # x=5 and x=-1 dropped, no wrap


def test_dvs_error_latch_clears_on_recovery(dvs_sensor, monkeypatch):
    """Review finding 5: the capability latch is recoverable — a runtime
    pointer fix (#9) must clear the stale error on the next good decode."""
    import rsviewer.server.context as S
    real = S.provider_for
    c = TestClient(create_app([str(dvs_sensor)]))
    raw_id = next(s for s in c.get("/api/session").json()["streams"]
                  if s["name"] == "raw")["id"]
    monkeypatch.setattr(S, "provider_for", lambda cls, ext: None)
    assert c.get(f"/api/frame/{raw_id}/2").status_code == 422
    assert next(s for s in c.get("/api/session").json()["streams"]
                if s["name"] == "raw")["error"]
    monkeypatch.setattr(S, "provider_for", real)
    assert c.get(f"/api/frame/{raw_id}/2").status_code == 200
    assert next(s for s in c.get("/api/session").json()["streams"]
                if s["name"] == "raw")["error"] is None


def test_polarity_controls_class_and_defaults(dvs_sensor):
    """X2 (wave 2): polarity is its OWN controls class; defaults match the
    exporter (contract §10: positive blue) with a dark zero — never bwr's
    white field."""
    c = TestClient(create_app([str(dvs_sensor)]))
    raw = next(s for s in c.get("/api/session").json()["streams"]
               if s["name"] == "raw")
    assert raw["semantics"]["controls"] == "polarity"
    r = c.get(f"/api/frame/{raw['id']}/2")
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    px = set(img.getdata())
    assert (0, 0, 255) in px          # positive = exporter blue
    assert (255, 0, 0) in px          # negative = red
    assert (10, 10, 10) in px         # zero = near-black
    assert (255, 255, 255) not in px  # the bwr white field is gone


def test_polarity_patch_recolors_and_toggles(dvs_sensor):
    c = TestClient(create_app([str(dvs_sensor)]))
    raw = next(s for s in c.get("/api/session").json()["streams"]
               if s["name"] == "raw")
    r = c.patch(f"/api/streams/{raw['id']}", json={"polarity": {
        "pos": "#00ff00", "show_neg": False}})
    assert r.status_code == 200
    img = Image.open(io.BytesIO(
        c.get(f"/api/frame/{raw['id']}/2").content)).convert("RGB")
    px = set(img.getdata())
    assert (0, 255, 0) in px          # recolored positive
    assert (255, 0, 0) not in px      # hidden negative -> zero color
    # null resets to defaults
    assert c.patch(f"/api/streams/{raw['id']}",
                   json={"polarity": None}).status_code == 200
    # validation refuses junk
    assert c.patch(f"/api/streams/{raw['id']}",
                   json={"polarity": {"pos": "not-a-color"}}).status_code == 400
    assert c.patch(f"/api/streams/{raw['id']}",
                   json={"polarity": {"bogus": 1}}).status_code == 400
