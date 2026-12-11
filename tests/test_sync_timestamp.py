"""Timestamp sync (spec Decision 4). Fixture metadata: key i -> 200M + i*50M ns."""
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.core.timestamps import clear_timestamp_cache
from rsviewer.server.app import create_app


@pytest.fixture
def client(thermal_sensor):
    return TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))


def test_patch_session_sync_validates(client):
    assert client.patch("/api/session", json={"sync": "bogus"}).status_code == 400
    r = client.patch("/api/session", json={"sync": "timestamp"})
    assert r.status_code == 200 and r.json()["sync"] == "timestamp"


def test_timeline_in_timestamp_mode_is_ts_union(client):
    client.patch("/api/session", json={"sync": "timestamp"})
    t = client.get("/api/timeline").json()
    assert t["sync"] == "timestamp"
    assert t["keys"] == [250_000_000, 300_000_000, 350_000_000, 400_000_000]
    assert t["no_timestamp"] == []


def test_resolve_maps_ts_to_stem_keys(client):
    client.patch("/api/session", json={"sync": "timestamp"})
    d = client.get("/api/session").json()
    r = client.get("/api/resolve", params={"ts": 310_000_000}).json()
    for s in d["streams"]:
        # re-baselined with D12: resolve returns {key, dt_ns}, not a bare int
        assert r["resolved"][s["id"]]["key"] == 2   # nearest: 300M -> key 2


def test_timestamp_mode_needs_metadata(bare_folder):
    c = TestClient(create_app([bare_folder], ram_budget_bytes=64 << 20))
    assert c.patch("/api/session", json={"sync": "timestamp"}).status_code == 400


def test_patch_session_rejects_unknown_fields(client):
    """Review finding 9: consistency with patch_stream's 400 contract."""
    assert client.patch("/api/session", json={}).status_code == 400
    assert client.patch("/api/session", json={"bogus": 1}).status_code == 400


def test_resolve_returns_key_and_delta(client):
    """D12: tau needs the DISTANCE, not just the nearest key — the client
    cannot judge 'within tolerance' from a bare stem number."""
    client.patch("/api/session", json={"sync": "timestamp"})
    r = client.get("/api/resolve", params={"ts": 310_000_000}).json()
    for sid, hit in r["resolved"].items():
        assert hit["key"] == 2                       # nearest 300M
        assert hit["dt_ns"] == 10_000_000            # |310M - 300M|


def test_resolve_skips_frames_the_stream_does_not_have(client):
    """F2: sensor metadata stamps EVERY frame, including ones a given stream
    dropped. Resolving against the bare stamp map hands back a key whose file
    does not exist — the frozen/blank lie D12 was meant to kill. Filter the
    map to keys the stream's INDEX actually holds."""
    client.patch("/api/session", json={"sync": "timestamp"})
    d = client.get("/api/session").json()
    col = next(s["id"] for s in d["streams"] if s["name"] == "raw_colorized")
    r = client.get("/api/resolve", params={"ts": 350_000_000}).json()
    hit = r["resolved"][col]
    assert hit["key"] != 3                       # frame 3 does not exist
    assert hit["dt_ns"] == 50_000_000            # honest delta to 2 or 4


# — P1: the /api/metadata flat tax (v1.2 Task 1) —

def test_metadata_404_does_not_read_sibling_jsons(client, thermal_sensor,
                                                  monkeypatch):
    """P1: `metadata()` loaded the WHOLE stamp map before checking whether the
    asked-for file exists — 427 JSONs over DrvFs, measured 2.50-2.56 s, just
    to answer 'not there'. The existence check must come first.

    Sabotage-proved: put the `_ts(s)` call back above the `is_file()` guard
    and this count goes 0 -> 4."""
    clear_timestamp_cache()
    md_dir = thermal_sensor / "metadata"
    siblings = sorted(md_dir.glob("*.json"))
    assert len(siblings) == 4          # the sabotage target must EXIST
    reads: list[str] = []
    real_read_text = Path.read_text

    def counting(self, *a, **kw):
        reads.append(str(self))
        return real_read_text(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", counting)
    sid = client.get("/api/session").json()["streams"][0]["id"]
    # batch-1 review F5: scope the counter STRICTLY to the /api/metadata
    # request. The warm-up GET above is not the subject, and a future JSON
    # read inside /api/session would red this test for the wrong reason.
    reads.clear()
    assert client.get(f"/api/metadata/{sid}/999").status_code == 404
    assert [r for r in reads if r.endswith(".json")] == []


def test_metadata_present_key_carries_capture_time(client):
    """The fast 404 must not cost the hit path."""
    sid = client.get("/api/session").json()["streams"][0]["id"]
    md = client.get(f"/api/metadata/{sid}/2").json()
    assert md["frame"] == 2
    assert md["capture_start_ns"] == md["capture_end_ns"] == 300_000_000


# — old-form captures (plan 2026-09-25 §3: old data, not old code) —

@pytest.fixture
def old_client(thermal_sensor_old):
    clear_timestamp_cache()
    return TestClient(create_app([thermal_sensor_old],
                                 ram_budget_bytes=64 << 20))


def test_metadata_old_form_gains_capture_time(old_client):
    """An old file shows what is on disk PLUS the converted names the viewer
    syncs on: timestamp_ns 350M - int(float32 50 ms) = start 300M."""
    sid = old_client.get("/api/session").json()["streams"][0]["id"]
    md = old_client.get(f"/api/metadata/{sid}/2").json()
    assert md["timestamp_ns"] == 350_000_000            # the file, untouched
    assert md["capture_start_ns"] == md["capture_end_ns"] == 300_000_000


def test_old_form_timeline_matches_new_and_warns_once(old_client,
                                                     thermal_sensor_old):
    """The old fixture decodes to the SAME timeline as the new one, and the
    conversion is said once per metadata dir however often it is read."""
    old_client.patch("/api/session", json={"sync": "timestamp"})
    t = old_client.get("/api/timeline").json()
    assert t["keys"] == [250_000_000, 300_000_000, 350_000_000, 400_000_000]
    old_client.get("/api/timeline")
    old_client.get("/api/resolve", params={"ts": 310_000_000})
    w = [x for x in old_client.get("/api/session").json()["warnings"]
         if "old-form metadata" in x]
    capture = thermal_sensor_old.parent.parent.name
    assert w == [f"{capture}/Actor/ThermalSensor: old-form metadata "
                 "(timestamp_ns) converted to capture_start_ns/capture_end_ns"]


def test_unconvertible_old_metadata_is_said(thermal_sensor_old):
    """Old sensor records with no delta_time have no capture time: timestamp
    mode is refused, and the load warnings say why."""
    import json
    for f in (thermal_sensor_old / "metadata").glob("*.json"):
        rec = json.loads(f.read_text())
        del rec["delta_time"]
        f.write_text(json.dumps(rec))
    clear_timestamp_cache()
    c = TestClient(create_app([thermal_sensor_old], ram_budget_bytes=64 << 20))
    assert c.patch("/api/session", json={"sync": "timestamp"}).status_code == 400
    w = c.get("/api/session").json()["warnings"]
    assert any("without a finite delta_time" in x for x in w)


def test_new_form_capture_does_not_warn(client):
    clear_timestamp_cache()
    client.patch("/api/session", json={"sync": "timestamp"})
    client.get("/api/timeline")
    assert not [x for x in client.get("/api/session").json()["warnings"]
                if "old-form" in x]


def test_timestamps_bulk_endpoint_shape(client):
    sid = client.get("/api/session").json()["streams"][0]["id"]
    r = client.get(f"/api/timestamps/{sid}")
    assert r.status_code == 200
    body = r.json()
    assert body["sid"] == sid
    assert body["map"] == {"1": 250_000_000, "2": 300_000_000,
                           "3": 350_000_000, "4": 400_000_000}


def test_timestamps_404_without_metadata(bare_folder):
    c = TestClient(create_app([bare_folder], ram_budget_bytes=64 << 20))
    sid = c.get("/api/session").json()["streams"][0]["id"]
    assert c.get(f"/api/timestamps/{sid}").status_code == 404


def test_timestamps_404_on_unknown_stream(client):
    assert client.get("/api/timestamps/nope").status_code == 404


# — the join key is capture_end_ns (plan 2026-09-25 correction) —

@pytest.fixture
def window_client(thermal_sensor):
    """An instant sensor (thermal_sensor: start == end == 200M + i*50M) beside
    a DVS-shaped WINDOW sensor: frame i spans the previous render to this
    one, [200M + (i-1)*50M, 200M + i*50M]. Same frames, same render
    instants — so each frame must resolve to the SAME key in both."""
    import json
    import shutil
    win = thermal_sensor.parent / "WindowSensor"
    shutil.copytree(thermal_sensor, win)
    (win / "sensor_config.json").write_text(json.dumps(
        {"sensor_name": "WindowSensor",
         "sensor_type": "ESensorType::ThermalCamera"}))
    for i in range(1, 5):
        (win / "metadata" / f"{i:06d}.json").write_text(json.dumps(
            {"frame": i, "capture_start_ns": 200_000_000 + (i - 1) * 50_000_000,
             "capture_end_ns": 200_000_000 + i * 50_000_000}))
    clear_timestamp_cache()
    return TestClient(create_app([thermal_sensor, win],
                                 ram_budget_bytes=64 << 20))


def test_window_stream_aligns_with_instant_stream_on_end(window_client):
    """Keyed on capture_start_ns this FAILS: the window's frame 3 starts at
    300M, so resolving 300M would hand the window stream frame 3 against
    the instant stream's frame 2, and the timeline would gain a 200M key
    no instant frame has."""
    c = window_client
    c.patch("/api/session", json={"sync": "timestamp"})
    t = c.get("/api/timeline").json()
    assert t["keys"] == [250_000_000, 300_000_000, 350_000_000, 400_000_000]
    streams = c.get("/api/session").json()["streams"]
    raw = {s["id"] for s in streams if s["name"] == "raw"}
    assert len(raw) == 2                          # one per sensor
    for frame in (1, 2, 3, 4):
        r = c.get("/api/resolve",
                  params={"ts": 200_000_000 + frame * 50_000_000}).json()
        for sid in raw:
            assert r["resolved"][sid] == {"key": frame, "dt_ns": 0}
