"""Z2 (wave 4): the hydration pool is configurable and bounded.
Concurrency is PROVEN, not assumed: a barrier inside the progress callback
only passes when two workers are hydrating at once. workers=1 must stay the
old sequential contract exactly (submit order)."""
import threading
import time

from fastapi.testclient import TestClient

from rsviewer.core.session import ViewerSession
from rsviewer.loading import effective_workers, load_paths
from rsviewer.server.app import create_app


def test_effective_workers_clamps(monkeypatch):
    import rsviewer.loading as LD
    monkeypatch.setattr(LD.os, "cpu_count", lambda: 8)
    assert effective_workers(1) == 1
    assert effective_workers(4) == 4
    assert effective_workers(99) == 4          # cpu//2
    assert effective_workers(0) == 1           # floor
    assert effective_workers(-3) == 1
    monkeypatch.setattr(LD.os, "cpu_count", lambda: 200)
    assert effective_workers(999) == 61        # Windows wait-handle ceiling
    monkeypatch.setattr(LD.os, "cpu_count", lambda: None)
    assert effective_workers(8) == 1           # unknown cpu count -> 1


def test_cli_default_and_flag():
    from rsviewer.cli import build_parser
    assert build_parser().parse_args([]).load_workers == 4
    assert build_parser().parse_args(["--load-workers", "1"]).load_workers == 1


def test_parallel_hydration_overlaps(thermal_sensor):
    """workers=2: both streams' first indexing tick must be in flight at
    once — a sequential loop would strand the barrier (and fail loud)."""
    barrier = threading.Barrier(2, timeout=10)

    def prog(ph, d):
        if ph == "indexing" and d.get("files") == 0:
            barrier.wait()
    vs = ViewerSession()
    load_paths([str(thermal_sensor)], session=vs, progress=prog, workers=2)
    assert {s.status for s in vs.streams} == {"loaded"}


def test_workers1_keeps_submit_order_and_aggregate_shape(thermal_sensor):
    seen = []
    load_paths([str(thermal_sensor)],
               progress=lambda ph, d: seen.append((ph, dict(d))), workers=1)
    idx = [d for p, d in seen if p == "indexing"]
    starts = [d["stream"] for d in idx if d["files"] == 0]
    assert starts[0].endswith("/raw")          # sorted stream order held
    assert starts[-1].endswith("/raw_colorized")
    assert all("streams" in d for d in idx)    # Z2 aggregate map present
    assert idx[0]["streams"] == {idx[0]["stream"]: 0}
    assert idx[-1]["i"] == idx[-1]["n"] == 2


def test_cancel_all_aborts_parallel_hydration(thermal_sensor, monkeypatch):
    """Both in-flight workers must honour a cancel-all promptly."""
    import rsviewer.loading as LD
    from rsviewer.core.streams import IndexAborted
    started = {"n": 0}
    lk = threading.Lock()
    both = threading.Event()
    real = LD.index_stream

    def gated(path, **kw):
        with lk:
            started["n"] += 1
            if started["n"] == 2:
                both.set()
        sa = kw.get("should_abort")
        for _ in range(100):                   # 10 s ceiling
            if sa is not None and sa():
                raise IndexAborted(str(path))
            time.sleep(0.1)
        return real(path, **kw)
    monkeypatch.setattr(LD, "index_stream", gated)
    app = create_app([], defer_load=True, load_workers=2)
    c = TestClient(app)
    c.post("/api/folders", json={"path": str(thermal_sensor),
                                 "background": True})
    assert both.wait(10), "second worker never started — pool not parallel"
    t0 = time.time()
    r = c.post("/api/load/cancel", json={"scope": "all"})
    assert r.status_code == 200
    app.state.loader.wait()
    assert time.time() - t0 < 5, "abort was not prompt"
    statuses = {s["role"]: s["status"]
                for s in c.get("/api/session").json()["streams"]}
    assert statuses == {"raw": "cancelled", "raw_colorized": "cancelled"}


def test_config_reports_effective_workers(tmp_path):
    app = create_app([], defer_load=True, load_workers=999)
    c = TestClient(app)
    assert c.get("/api/config").json()["load_workers"] \
        == effective_workers(999)
