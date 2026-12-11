"""Export: snapshot-at-Go immunity, cancel-keeps-files, dest fence, 409."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.io.render import render_tile
from rsviewer.server.app import create_app
from rsviewer.server.export import run_export
from tests.conftest import thermal_frame


@pytest.fixture
def client(thermal_sensor):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    c.app.state.export_runner = run_export        # synchronous in tests
    return c


def _sid(client, name):
    d = client.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


def _body(client, tmp_path, **over):
    body = {"streams": [_sid(client, "raw")], "format": "png",
            "from_key": 1, "to_key": 2, "dest": str(tmp_path / "out")}
    body.update(over)
    return body


def test_png_export_uses_snapshot_settings(client, tmp_path):
    sid = _sid(client, "raw")
    client.patch(f"/api/streams/{sid}",
                 json={"ops": [{"op": "levels", "black": 20.0,
                                "white": 30.0}]})
    r = client.post("/api/export", json=_body(client, tmp_path))
    assert r.status_code == 200 and r.json()["status"] in ("done", "running")
    st = client.get("/api/export/status").json()
    assert st["status"] == "done" and st["done"] == 2
    out = list((tmp_path / "out").rglob("*.png"))
    assert len(out) == 2
    expected = render_tile(thermal_frame(1), clim=(20.0, 30.0), cmap="inferno")
    got = next(p for p in out if p.name == "000001.png").read_bytes()
    assert got == expected


def test_snapshot_is_immune_to_mid_export_patch(client, tmp_path):
    # Mutate the LIVE session state directly between frames (a nested
    # TestClient call from inside a running request can deadlock the portal
    # — do not PATCH over HTTP here; app.state.viewer_session is the seam).
    sid = _sid(client, "raw")
    client.patch(f"/api/streams/{sid}",
                 json={"ops": [{"op": "levels", "black": 20.0,
                                "white": 30.0}]})

    def mutating_runner(job, write_frame):
        vs = client.app.state.viewer_session
        flag = {"first": True}

        def wf(entry, key):
            if flag["first"]:
                flag["first"] = False
                vs.states[sid].ops = [{"op": "levels", "black": 0.0,
                                       "white": 1.0, "gamma": 1.0,
                                       "channel": None}]   # live-state change
            return write_frame(entry, key)
        run_export(job, wf)

    client.app.state.export_runner = mutating_runner
    client.post("/api/export", json=_body(client, tmp_path))
    expected2 = render_tile(thermal_frame(2), clim=(20.0, 30.0), cmap="inferno")
    got2 = (tmp_path / "out").rglob("000002.png")
    assert next(got2).read_bytes() == expected2     # frame 2 used the SNAPSHOT


def test_cancel_stops_and_keeps_files(client, tmp_path):
    def cancelling_runner(job, write_frame):
        def wf(entry, key):
            out = write_frame(entry, key)
            job.cancelled = True                     # cancel after frame 1
            return out
        run_export(job, wf)

    client.app.state.export_runner = cancelling_runner
    client.post("/api/export", json=_body(client, tmp_path))
    st = client.get("/api/export/status").json()
    assert st["status"] == "cancelled" and st["done"] == 1
    assert len(list((tmp_path / "out").rglob("*.png"))) == 1   # files KEPT


def test_raw_export_copies_source_bytes(client, tmp_path, thermal_sensor):
    client.post("/api/export", json=_body(client, tmp_path, format="raw"))
    src = (thermal_sensor / "raw" / "000001.exr").read_bytes()
    out = next((tmp_path / "out").rglob("000001.exr"))
    assert out.read_bytes() == src


def test_dest_inside_loaded_folder_is_refused(client, thermal_sensor, tmp_path):
    r = client.post("/api/export", json=_body(
        client, tmp_path, dest=str(thermal_sensor / "raw" / "exports")))
    assert r.status_code == 400


def test_second_export_while_running_is_409(client, tmp_path):
    client.app.state.export_runner = lambda job, wf: None    # never finishes
    client.post("/api/export", json=_body(client, tmp_path))
    r = client.post("/api/export", json=_body(client, tmp_path))
    assert r.status_code == 409


def test_convert_skips_gracefully_without_ffmpeg(client, tmp_path, monkeypatch):
    import rsviewer.server.export as ex
    monkeypatch.setattr(ex.shutil, "which", lambda _: None)
    client.post("/api/export", json=_body(client, tmp_path,
                                          convert="mp4", fps=10))
    st = client.get("/api/export/status").json()
    assert st["status"] == "done" and any("ffmpeg" in n for n in st["notes"])


def test_dest_inside_any_loaded_folder_is_refused(thermal_sensor, bare_folder,
                                                  tmp_path):
    """Review finding 1: the fence covered only SELECTED streams — an export
    could write inside an unselected loaded folder (demonstrated) and inside
    the capture root. Decision 6: never write inside a loaded folder."""
    from rsviewer.server.app import create_app
    from rsviewer.server.export import run_export
    c = TestClient(create_app([thermal_sensor, bare_folder],
                              ram_budget_bytes=64 << 20))
    c.app.state.export_runner = run_export
    body = {"streams": [_sid(c, "raw")], "format": "png",
            "from_key": 1, "to_key": 2}
    r = c.post("/api/export", json={**body, "dest": str(bare_folder)})
    assert r.status_code == 400                      # unselected loaded folder
    # execution fix 2026-08-14 (plan defect 6): the load-root case must LOAD
    # the root — with the sensor dir itself as the loaded path, the actor
    # dir is a sibling of every loaded folder and refusing it would
    # over-widen the fence. Load the parent as the root instead:
    c2 = TestClient(create_app([thermal_sensor.parent],
                               ram_budget_bytes=64 << 20))
    c2.app.state.export_runner = run_export
    r = c2.post("/api/export", json={
        "streams": [_sid(c2, "raw")], "format": "png",
        "from_key": 1, "to_key": 2,
        "dest": str(thermal_sensor.parent / "exports")})
    assert r.status_code == 400              # inside the LOAD ROOT (capture)


def test_two_actor_export_does_not_collide(tmp_path):
    """Review finding 2: Drone1/ThermalSensor/raw and Drone2/ThermalSensor/raw
    exported to ONE subdir — silent overwrite (2 files where 4 expected)."""
    import json as _json
    from tests.conftest import thermal_frame, write_exr
    from rsviewer.server.app import create_app
    from rsviewer.server.export import run_export
    roots = []
    for actor in ("Drone1", "Drone2"):
        root = tmp_path / actor / "ThermalSensor"
        (root / "raw").mkdir(parents=True)
        (root / "sensor_config.json").write_text(_json.dumps(
            {"sensor_name": "ThermalSensor",
             "sensor_type": "ESensorType::ThermalCamera"}))
        for i in (1, 2):
            write_exr(root / "raw" / f"{i:06d}.exr", thermal_frame(i))
        roots.append(root)
    c = TestClient(create_app(roots, ram_budget_bytes=64 << 20))
    c.app.state.export_runner = run_export
    sids = [s["id"] for s in c.get("/api/session").json()["streams"]]
    r = c.post("/api/export", json={
        "streams": sids, "format": "png", "from_key": 1, "to_key": 2,
        "dest": str(tmp_path / "out")})
    assert r.status_code == 200
    files = sorted(p.relative_to(tmp_path / "out")
                   for p in (tmp_path / "out").rglob("*.png"))
    assert len(files) == 4                           # nothing overwritten
    assert len({f.parts[0] for f in files}) == 2     # two distinct subdirs


def test_global_export_with_failed_stats_is_loud(thermal_sensor):
    """Review finding 10: a failed approx scan left global_clim=[inf,-inf] —
    frames would render with an infinite clim. Fail loud at Go instead."""
    from rsviewer.server.app import create_app
    from rsviewer.server.export import run_export
    (thermal_sensor / "raw" / "000001.exr").write_bytes(b"not an exr")
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    c.app.state.export_runner = run_export
    r = c.post("/api/export", json={
        "streams": [_sid(c, "raw")], "format": "png",
        "from_key": 1, "to_key": 2, "dest": "/tmp/viewer-export-loud"})
    assert r.status_code == 422
    assert "stats" in r.json()["detail"]["reason"]
