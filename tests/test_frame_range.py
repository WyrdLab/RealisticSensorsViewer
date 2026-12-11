"""Z4 (wave 4): frames-range loading v1 — stem numbers only, filtered at
hydration; default (None) is byte-identical to no range (the rest of the
suite is that regression net). Partial timestamp walks must never write the
shared caches."""
import pytest
from fastapi.testclient import TestClient

from rsviewer.loading import load_paths, normalize_frame_range
from rsviewer.server.app import create_app


def test_normalize_frame_range_shapes():
    assert normalize_frame_range(None) is None
    assert normalize_frame_range([None, None]) is None
    assert normalize_frame_range([2, 3]) == (2, 3)
    assert normalize_frame_range((2, None)) == (2, None)
    assert normalize_frame_range([None, 7]) == (None, 7)
    for bad in ("2:3", [1], [1, 2, 3], [1.5, 2], [True, 2], [3, 1]):
        with pytest.raises(ValueError):
            normalize_frame_range(bad)


def test_range_filters_discovered_load(thermal_sensor):
    # fixture: raw has 1..4, raw_colorized has 1,2,4 (3 is the gap case)
    vs = load_paths([str(thermal_sensor)], frame_range=(2, 3))
    by = {s.stream_role: s for s in vs.streams}
    assert sorted(by["raw"].index) == [2, 3]
    assert sorted(by["raw_colorized"].index) == [2]
    assert by["raw"].meta["frame_range"] == (2, 3)
    assert all(s.status == "loaded" for s in vs.streams)


def test_open_ended_ranges(thermal_sensor):
    vs = load_paths([str(thermal_sensor)], frame_range=(None, 2))
    raw = next(s for s in vs.streams if s.stream_role == "raw")
    assert sorted(raw.index) == [1, 2]
    vs2 = load_paths([str(thermal_sensor)], frame_range=(3, None))
    raw2 = next(s for s in vs2.streams if s.stream_role == "raw")
    assert sorted(raw2.index) == [3, 4]


def test_fully_out_of_range_named_path_fails_loud(thermal_sensor):
    with pytest.raises(ValueError, match="nothing viewable"):
        load_paths([str(thermal_sensor)], frame_range=(10, 20))


def test_bare_folder_respects_range(tmp_path):
    d = tmp_path / "bare"
    d.mkdir()
    for i in range(1, 6):
        (d / f"{i:06d}.png").write_bytes(b"x")
    vs = load_paths([str(d)], frame_range=(2, 3))
    (s,) = vs.streams
    assert sorted(s.index) == [2, 3]
    assert s.meta["frame_range"] == (2, 3)


def test_bare_folder_all_out_of_range_is_loud(tmp_path):
    d = tmp_path / "bare"
    d.mkdir()
    (d / "000001.png").write_bytes(b"x")
    with pytest.raises(ValueError, match="no frames in range 9:"):
        load_paths([str(d)], frame_range=(9, None))


def test_api_folders_accepts_frames(thermal_sensor):
    app = create_app([], defer_load=True)
    c = TestClient(app)
    r = c.post("/api/folders", json={"path": str(thermal_sensor),
                                     "background": True, "frames": [2, 3]})
    assert r.status_code == 200
    app.state.loader.wait()
    frames = {s["role"]: s["frames"]
              for s in c.get("/api/session").json()["streams"]}
    assert frames == {"raw": 2, "raw_colorized": 1}


def test_api_rejects_bad_frames(thermal_sensor):
    app = create_app([], defer_load=True)
    c = TestClient(app)
    for bad in ([3, 1], "2:3", [1, 2, 3]):
        r = c.post("/api/folders", json={"path": str(thermal_sensor),
                                         "background": True, "frames": bad})
        assert r.status_code == 400, bad


def test_cli_parse_frames():
    from rsviewer.cli import parse_frames
    assert parse_frames(None) is None
    assert parse_frames("10:20") == (10, 20)
    assert parse_frames("10:") == (10, None)
    assert parse_frames(":20") == (None, 20)
    for bad in ("10", "a:b", ":", "20:10"):
        with pytest.raises(SystemExit):
            parse_frames(bad)


def test_ranged_ts_walk_never_writes_shared_caches(thermal_sensor, tmp_path):
    from rsviewer.core import timestamps as T
    T.clear_timestamp_cache()
    T.set_persist_dir(tmp_path / "cfg")
    try:
        md = thermal_sensor / "metadata"
        m = T.cached_timestamp_map(md, frame_range=(2, 3))
        assert sorted(m) == [2, 3]
        tsc = tmp_path / "cfg" / "tscache"
        assert not tsc.exists() or not list(tsc.glob("*.json"))
        # a FULL walk afterwards still sees everything (no poisoning)...
        full = T.cached_timestamp_map(md)
        assert sorted(full) == [1, 2, 3, 4]
        assert list(tsc.glob("*.json"))        # ...and IT persists
        # with the full map in hand, a ranged ask serves the superset as-is
        assert T.cached_timestamp_map(md, frame_range=(2, 3)) is full
    finally:
        T.set_persist_dir(None)
        T.clear_timestamp_cache()
