"""Serve-first loading (feedback wave W1). The loader is a thread; tests
always wait() it — no sleeps, no flakes."""
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


def test_defer_load_serves_before_load_and_converges(thermal_sensor):
    app = create_app([str(thermal_sensor)], defer_load=True)
    c = TestClient(app)
    # the API is up regardless of load state
    assert c.get("/api/config").status_code == 200
    app.state.loader.wait()
    st = c.get("/api/load-status").json()
    assert st["active"] is False
    assert st["done"] and st["done"][0]["error"] is None
    assert c.get("/api/session").json()["streams"]


def test_defer_load_content_error_reports_not_raises(tmp_path):
    empty = tmp_path / "nothing"
    empty.mkdir()
    app = create_app([str(empty)], defer_load=True)   # would raise if sync
    c = TestClient(app)
    app.state.loader.wait()
    st = c.get("/api/load-status").json()
    assert st["done"][0]["error"]
    assert any("nothing" in w or "no frame files" in w
               for w in c.get("/api/session").json()["warnings"])


def test_background_add_folder_accepts_and_loads(thermal_sensor):
    app = create_app([], defer_load=True)
    c = TestClient(app)
    r = c.post("/api/folders", json={"path": str(thermal_sensor),
                                     "background": True})
    assert r.status_code == 200 and r.json()["accepted"] is True
    app.state.loader.wait()
    assert c.get("/api/session").json()["streams"]


def test_background_add_folder_missing_path_400(tmp_path):
    app = create_app([], defer_load=True)
    c = TestClient(app)
    r = c.post("/api/folders", json={"path": str(tmp_path / "gone"),
                                     "background": True})
    assert r.status_code == 400


def test_loader_survives_any_exception(tmp_path, monkeypatch):
    """Review finding 1: a non-ValueError from a load must be recorded, not
    kill the worker (a dead worker strands the queue, active stays true)."""
    import rsviewer.server.loader as L

    def boom(paths, session=None, progress=None, should_abort=None, **kw):
        raise PermissionError("unreadable subtree")
    monkeypatch.setattr(L, "load_paths", boom)
    bad = tmp_path / "bad"
    bad.mkdir()
    app = create_app([str(bad)], defer_load=True)
    c = TestClient(app)
    app.state.loader.wait()
    st = c.get("/api/load-status").json()
    assert st["active"] is False
    assert "unreadable subtree" in st["done"][0]["error"]
    assert any("unreadable" in w
               for w in c.get("/api/session").json()["warnings"])


def test_clear_cancels_pending_and_inflight(thermal_sensor, tmp_path,
                                            monkeypatch):
    """Review finding 2: clear-all drains the queue AND undoes the one
    in-flight path via the session epoch — the emptied session must not
    silently repopulate."""
    import threading

    import rsviewer.server.loader as L
    gate = threading.Event()
    real = L.load_paths

    def gated(paths, session=None, progress=None, should_abort=None, **kw):
        r = real(paths, session=session)
        gate.wait(timeout=10)          # hold the in-flight path open
        return r
    monkeypatch.setattr(L, "load_paths", gated)
    app = create_app([], defer_load=True)
    c = TestClient(app)
    other = tmp_path / "second"
    other.mkdir()
    c.post("/api/folders", json={"path": str(thermal_sensor),
                                 "background": True})
    c.post("/api/folders", json={"path": str(other), "background": True})
    r = c.delete("/api/session")
    assert r.json()["streams"] == []
    gate.set()
    app.state.loader.wait()
    st = c.get("/api/load-status").json()
    assert st["active"] is False
    errs = {d["path"]: d["error"] for d in st["done"]}
    assert errs[str(other)] == "cancelled by clear"
    assert "cancelled" in (errs[str(thermal_sensor)] or "")
    assert c.get("/api/session").json()["streams"] == []


def test_load_paths_reports_progress_phases(thermal_sensor):
    """X4/Y4: walking (discovery's own hook, fires at least at walk end),
    then per-STREAM indexing with a stream id, i/n and a live file count."""
    from rsviewer.loading import load_paths
    seen = []
    load_paths([str(thermal_sensor)],
               progress=lambda ph, d: seen.append((ph, dict(d))))
    phases = [p for p, _ in seen]
    assert "walking" in phases and "indexing" in phases
    idx = [d for p, d in seen if p == "indexing"]
    assert idx[0]["i"] == 1 and idx[0]["n"] == 2      # raw, raw_colorized
    assert idx[0]["stream"].endswith("/raw")
    assert idx[-1]["files"] > 0                       # the count arrived


def test_warming_phase_is_visible_but_not_active(thermal_sensor):
    """X4: during the prewarm the streams are USABLE — status shows phase
    "warming" with active false; idle clears the phase."""
    import threading
    gate, release = threading.Event(), threading.Event()

    def slow_prewarm(path):
        gate.set()
        release.wait(timeout=10)
    app = create_app([], defer_load=True)
    app.state.loader._on_path_done = slow_prewarm
    c = TestClient(app)
    c.post("/api/folders", json={"path": str(thermal_sensor),
                                 "background": True})
    assert gate.wait(timeout=10)
    st = c.get("/api/load-status").json()
    assert st["phase"] == "warming"
    assert st["active"] is False
    assert st["done"] and st["done"][0]["streams"] > 0
    assert c.get("/api/session").json()["streams"]    # usable while warming
    release.set()
    app.state.loader.wait()
    st = c.get("/api/load-status").json()
    assert st["phase"] is None and st["active"] is False


def test_staged_streams_appear_before_hydration(thermal_sensor):
    """Y4: the tree exists the moment staging runs; ids are stable across
    hydration; sync callers end all-loaded."""
    from rsviewer.core.session import ViewerSession
    from rsviewer.loading import load_paths
    staged_ids = []

    def spy(ph, d):
        if ph == "indexing" and d.get("files") == 0 and not staged_ids:
            # first indexing tick: EVERY stream is already in the session
            staged_ids.extend(s.stream_id for s in vs.streams)
    vs = ViewerSession()
    load_paths([str(thermal_sensor)], session=vs, progress=spy)
    assert len(staged_ids) == 2          # both staged before the first index
    assert [s.stream_id for s in vs.streams] == staged_ids   # ids stable
    assert all(s.status == "loaded" for s in vs.streams)
    d = vs.to_descriptor()
    assert all(e["status"] == "loaded" for e in d["streams"])


def test_should_abort_marks_cancelled_rows(thermal_sensor):
    """Y2: an abort mid-load leaves marked rows, never silent drops."""
    from rsviewer.core.session import ViewerSession
    from rsviewer.loading import load_paths
    hit = []

    def abort_second(stream):
        return stream.stream_role == "raw_colorized"
    vs = ViewerSession()
    load_paths([str(thermal_sensor)], session=vs, should_abort=abort_second)
    by_role = {s.stream_role: s.status for s in vs.streams}
    assert by_role == {"raw": "loaded", "raw_colorized": "cancelled"}


def test_cancel_stream_via_api_aborts_inflight(thermal_sensor, monkeypatch):
    """Y2: POST /api/load/cancel {scope: stream} aborts the running index
    within one progress tick; other streams load normally."""
    import threading
    import time
    from pathlib import Path

    import rsviewer.loading as LD
    from rsviewer.core.streams import IndexAborted
    started = threading.Event()
    real = LD.index_stream

    def gated(path, **kw):
        if str(path).endswith("/raw"):
            started.set()
            sa = kw.get("should_abort")
            for _ in range(100):                 # 10 s ceiling
                if sa is not None and sa():
                    raise IndexAborted(str(path))
                time.sleep(0.1)
        return real(path, **kw)
    monkeypatch.setattr(LD, "index_stream", gated)
    app = create_app([], defer_load=True)
    c = TestClient(app)
    c.post("/api/folders", json={"path": str(thermal_sensor),
                                 "background": True})
    assert started.wait(10)
    sid = (Path(thermal_sensor).resolve() / "raw").as_posix()
    r = c.post("/api/load/cancel", json={"scope": "stream", "target": sid})
    assert r.status_code == 200
    app.state.loader.wait()
    by = {s["role"]: s["status"]
          for s in c.get("/api/session").json()["streams"]}
    assert by == {"raw": "cancelled", "raw_colorized": "loaded"}


def test_clear_all_aborts_inflight_scan(thermal_sensor, monkeypatch):
    """Y2 tightens wave-2: clear-all ABORTS the in-flight scan promptly —
    no waiting for the path to finish, no zombie repopulation."""
    import threading
    import time

    import rsviewer.loading as LD
    from rsviewer.core.streams import IndexAborted
    started = threading.Event()
    real = LD.index_stream

    def gated(path, **kw):
        if str(path).endswith("/raw"):
            started.set()
            sa = kw.get("should_abort")
            for _ in range(100):
                if sa is not None and sa():
                    raise IndexAborted(str(path))
                time.sleep(0.1)
        return real(path, **kw)
    monkeypatch.setattr(LD, "index_stream", gated)
    app = create_app([], defer_load=True)
    c = TestClient(app)
    c.post("/api/folders", json={"path": str(thermal_sensor),
                                 "background": True})
    assert started.wait(10)
    t0 = time.time()
    c.delete("/api/session")
    app.state.loader.wait()
    assert time.time() - t0 < 5, "abort was not prompt"
    assert c.get("/api/session").json()["streams"] == []


def test_adding_a_sensor_that_is_already_loaded_indexes_nothing_again(
        thermal_sensor, monkeypatch):
    """Its streams are already in the session: a re-add must not hydrate
    second copies of them (the continuous form of this re-opened the file;
    see test_continuous). Counted at the index scan, which every staged
    frame stream goes through."""
    import rsviewer.loading as LD
    c = TestClient(create_app([str(thermal_sensor)]))
    before = c.get("/api/session").json()
    scans: list = []
    real = LD.index_stream

    def counted(path, **kw):
        scans.append(path)
        return real(path, **kw)
    monkeypatch.setattr(LD, "index_stream", counted)
    after = c.post("/api/folders", json={"path": str(thermal_sensor)}).json()
    assert scans == []
    assert [s["id"] for s in after["streams"]] == \
        [s["id"] for s in before["streams"]]
