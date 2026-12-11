import json
import os

import pytest

from rsviewer.core.timestamps import (BAD_END, BAD_START, CONVERTED,
                                      UNCONVERTIBLE, cached_timestamp_map,
                                      capture_time, clear_timestamp_cache,
                                      load_timestamp_map, nearest_key,
                                      walk_notes)


def test_load_map_from_metadata(thermal_sensor):
    m = load_timestamp_map(thermal_sensor / "metadata")
    assert m[1] == 250_000_000
    assert len(m) == 4


def test_missing_metadata_returns_none(tmp_path):
    assert load_timestamp_map(tmp_path / "metadata") is None


def test_nearest_key_by_timestamp():
    m = {1: 100, 2: 200, 4: 400}
    assert nearest_key(m, 210) == 2
    assert nearest_key(m, 390) == 4


def test_cached_map_serves_from_cache_and_invalidates_on_mtime(thermal_sensor):
    """P1: the cache is the whole fix — it must HIT (no re-read) and it must
    let a changed dir through. Both halves are asserted; a cache that never
    invalidated would pass the first and fail the second."""
    md = thermal_sensor / "metadata"
    clear_timestamp_cache()
    first = cached_timestamp_map(md)
    assert first[1] == 250_000_000
    # a hit returns the SAME object — proof no second walk happened
    assert cached_timestamp_map(md) is first
    (md / "000005.json").write_text(
        json.dumps({"frame": 5, "capture_start_ns": 450_000_000,
                    "capture_end_ns": 450_000_000}))
    os.utime(md, (0, first_mtime := os.stat(md).st_mtime + 10))
    assert os.stat(md).st_mtime == first_mtime          # the bump landed
    second = cached_timestamp_map(md)
    assert second is not first and second[5] == 450_000_000


def test_cached_map_absent_dir_is_none(tmp_path):
    clear_timestamp_cache()
    assert cached_timestamp_map(tmp_path / "metadata") is None


def test_persistent_cache_roundtrip_and_stale_mtime(tmp_path, thermal_sensor):
    """W4 (feedback wave): one file per metadata dir under the CONFIG dir,
    mtime-validated; never written into a capture."""
    import os
    from rsviewer.core import timestamps as T
    md = thermal_sensor / "metadata"
    T.clear_timestamp_cache()
    T.set_persist_dir(tmp_path / "cfg")
    try:
        first = T.cached_timestamp_map(md)
        assert first
        cached = list((tmp_path / "cfg" / "tscache").glob("*.json"))
        assert len(cached) == 1
        # a fresh process (cleared in-memory cache) hits the FILE, not the walk
        T.clear_timestamp_cache()
        assert T.cached_timestamp_map(md) == first
        # mtime moves -> rebuilt
        (md / "999999.json").write_text('{"capture_start_ns": 1}')
        os.utime(md)
        T.clear_timestamp_cache()
        assert 999999 in T.cached_timestamp_map(md)
    finally:
        T.set_persist_dir(None)
        T.clear_timestamp_cache()


def test_timestamp_walk_reports_progress(thermal_sensor):
    """Y3 (wave 3): the walk knows its total — the final call is
    (total, total); cache hits stay silent."""
    from rsviewer.core import timestamps as T
    calls = []
    T.load_timestamp_map(thermal_sensor / "metadata",
                         progress=lambda r, t: calls.append((r, t)))
    assert calls and calls[-1] == (4, 4)
    T.clear_timestamp_cache()
    T.cached_timestamp_map(thermal_sensor / "metadata")   # warm it
    silent = []
    T.cached_timestamp_map(thermal_sensor / "metadata",
                           progress=lambda r, t: silent.append((r, t)))
    assert silent == []


# --- capture time (RS ADR-0034; the thermal host project's plan 2026-09-25 §3) ---

# Real RS steps: a float32 step widened to double.
DT_02 = 0.20000000298023224        # float32(0.2)
DT_005 = 0.05000000074505806       # float32(0.05)


@pytest.mark.parametrize("record, want", [
    # new form: an instant sensor (end == start) and a windowed one (DVS/IMU)
    ({"capture_start_ns": 100, "capture_end_ns": 100}, (100, 100, None)),
    ({"capture_start_ns": 100, "capture_end_ns": 133}, (100, 133, None)),
    # end absent defaults to start (an instant)
    ({"capture_start_ns": 100}, (100, 100, None)),
    # the new field wins over a stray old one — it is never re-derived
    ({"capture_start_ns": 100, "timestamp_ns": 999, "delta_time": 0.5},
     (100, 100, None)),
    # old sensor metadata, the REAL record: M2Demo_1790327525 M1RGB frame 1.
    # RS stamped start + int64(double(float32 dt)*1e9), TRUNCATED; round()
    # would say ...023, one ns early. 20101487024 is that frame's
    # TrackedActors timestamp_ns.
    ({"frame": 1, "timestamp_ns": 20_301_487_026, "delta_time": DT_02,
      "world_time": 20.101486206054688},
     (20_101_487_024, 20_101_487_024, CONVERTED)),
    ({"timestamp_ns": 7_000_000_000 + int(DT_005 * 1e9),
      "delta_time": DT_005}, (7_000_000_000, 7_000_000_000, CONVERTED)),
    # old TrackedActors, identified by SHAPE: it carries delta_time too, and
    # was stamped at start — subtracting the step would be a step early
    ({"frame": 1, "timestamp_ns": 20_101_487_024, "delta_time": DT_02,
      "world_time": 20.101486206054688, "actors": []},
     (20_101_487_024, 20_101_487_024, CONVERTED)),
    # an old SENSOR record without a usable delta_time is not guessed at
    ({"timestamp_ns": 500}, (None, None, UNCONVERTIBLE)),
    ({"timestamp_ns": 500, "delta_time": float("nan")},
     (None, None, UNCONVERTIBLE)),
    ({"timestamp_ns": 500, "delta_time": float("inf")},
     (None, None, UNCONVERTIBLE)),
    ({"timestamp_ns": 500, "delta_time": "0.2"}, (None, None, UNCONVERTIBLE)),
    ({"timestamp_ns": 500, "delta_time": True}, (None, None, UNCONVERTIBLE)),
    # malformed NEW fields are said, never silently repaired: a bad start
    # has no time (and never falls through to the old path) ...
    ({"capture_start_ns": 1.5e9}, (None, None, BAD_START)),
    ({"capture_start_ns": True}, (None, None, BAD_START)),
    ({"capture_start_ns": None, "timestamp_ns": 500, "delta_time": DT_02},
     (None, None, BAD_START)),
    # ... and a bad end has no JOIN key: start in its place would shift a
    # window stream by one frame
    ({"capture_start_ns": 100, "capture_end_ns": 133.0},
     (100, None, BAD_END)),
    ({"capture_start_ns": 100, "capture_end_ns": None}, (100, None, BAD_END)),
    # no time at all: nothing to say
    ({"frame": 1}, (None, None, None)),
    ({"timestamp_ns": 1.5e9, "delta_time": DT_02}, (None, None, None)),
])
def test_capture_time_reader(record, want):
    assert tuple(capture_time(record)) == want


def test_old_form_capture_reads_the_same_map_and_is_flagged(
        thermal_sensor_old):
    """The old-data reader: the RS-shaped old fixture must decode to EXACTLY
    the new fixture's capture_start_ns — and say it converted."""
    clear_timestamp_cache()
    md = thermal_sensor_old / "metadata"
    m = cached_timestamp_map(md)
    assert m == {1: 250_000_000, 2: 300_000_000,
                 3: 350_000_000, 4: 400_000_000}
    assert walk_notes(md) == {CONVERTED}


def test_new_form_capture_is_not_flagged(thermal_sensor):
    clear_timestamp_cache()
    md = thermal_sensor / "metadata"
    assert cached_timestamp_map(md)[1] == 250_000_000
    assert walk_notes(md) == frozenset()


def test_notes_are_recomputed_per_walk(thermal_sensor_old):
    """A dir rewritten in the new form walks clean: the old walk's notes are
    REPLACED, not accumulated."""
    clear_timestamp_cache()
    md = thermal_sensor_old / "metadata"
    cached_timestamp_map(md)
    assert walk_notes(md) == {CONVERTED}
    for f in md.glob("*.json"):
        rec = json.loads(f.read_text())
        t = rec["timestamp_ns"] - int(rec["delta_time"] * 1e9)
        f.write_text(json.dumps({"frame": rec["frame"],
                                 "capture_start_ns": t, "capture_end_ns": t}))
    os.utime(md, (0, os.stat(md).st_mtime + 10))
    assert cached_timestamp_map(md)[1] == 250_000_000
    assert walk_notes(md) == frozenset()


def test_unconvertible_frames_leave_the_map_and_are_noted(thermal_sensor_old):
    """An old sensor record with no delta_time is dropped from the map (it has
    no capture time), never read as a TrackedActors stamp."""
    clear_timestamp_cache()
    md = thermal_sensor_old / "metadata"
    (md / "000002.json").write_text(json.dumps(
        {"frame": 2, "timestamp_ns": 350_000_000}))
    m = load_timestamp_map(md)
    assert 2 not in m and m[1] == 250_000_000
    assert walk_notes(md) == {CONVERTED, UNCONVERTIBLE}


def test_persisted_map_without_the_form_marker_is_ignored(
        tmp_path, thermal_sensor_old):
    """A tscache file written before ADR-0034 holds `timestamp_ns` values
    under a dir whose mtime has not moved; served as-is it would put an old
    capture 50 ms late forever. The form marker rejects it."""
    from rsviewer.core import timestamps as T
    md = thermal_sensor_old / "metadata"
    T.clear_timestamp_cache()
    T.set_persist_dir(tmp_path / "cfg")
    try:
        T.cached_timestamp_map(md)                     # writes the file
        (f,) = (tmp_path / "cfg" / "tscache").glob("*.json")
        d = json.loads(f.read_text())
        assert d["form"] == "capture_end_ns" and d["notes"] == [CONVERTED]
        # a fresh process restores the notes from the file
        T.clear_timestamp_cache()
        assert T.cached_timestamp_map(md)[1] == 250_000_000
        assert T.walk_notes(md) == {CONVERTED}
        # the pre-ADR file: same mtime, old values, no marker -> re-walked
        del d["form"], d["notes"]
        d["map"] = {k: v + 50_000_000 for k, v in d["map"].items()}
        f.write_text(json.dumps(d))
        T.clear_timestamp_cache()
        assert T.cached_timestamp_map(md)[1] == 250_000_000
    finally:
        T.set_persist_dir(None)
        T.clear_timestamp_cache()


def test_map_is_keyed_on_capture_end(tmp_path):
    """The join key is `capture_end_ns` (plan 2026-09-25 correction): a
    DVS/IMU window starts at the PREVIOUS render, so only end is shared."""
    md = tmp_path / "metadata"
    md.mkdir()
    for i in (1, 2):
        (md / f"{i:06d}.json").write_text(json.dumps(
            {"frame": i, "capture_start_ns": i * 100 - 100,
             "capture_end_ns": i * 100}))
    (md / "000003.json").write_text(json.dumps(
        {"frame": 3, "capture_start_ns": 200, "capture_end_ns": "300"}))
    assert load_timestamp_map(md) == {1: 100, 2: 200}      # 3: no join key
    assert walk_notes(md) == {BAD_END}
