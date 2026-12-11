"""D7: open-with persisted server-side; editable via the API; CLI seeds it."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


def _app(thermal_sensor, tmp_path, **kw):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              config_dir=str(tmp_path / "cfg"), **kw))
    c.app.state.assume_local = True        # 1.5-F19: the PUT is same-host only
    return c


def test_open_with_persists_across_apps(thermal_sensor, tmp_path):
    c = _app(thermal_sensor, tmp_path)
    r = c.put("/api/open-with", json={".exr": "viewer {path}"})
    assert r.status_code == 200
    c2 = _app(thermal_sensor, tmp_path)
    assert c2.get("/api/open-with").json() == {".exr": "viewer {path}"}


def test_open_with_put_validates(thermal_sensor, tmp_path):
    c = _app(thermal_sensor, tmp_path)
    for bad in ({"exr": "x {path}"}, {".exr": "no-placeholder"}):
        assert c.put("/api/open-with", json=bad).status_code == 400


def test_cli_flag_seeds_config(thermal_sensor, tmp_path):
    c = _app(thermal_sensor, tmp_path,
             open_with={".png": "p {path}"})
    got = c.get("/api/open-with").json()
    assert got[".png"] == "p {path}"


def test_no_config_dir_never_touches_disk(thermal_sensor, tmp_path,
                                          monkeypatch):
    """Test-pollution guard: without an explicit config_dir the mapping is
    purely in-memory — a bare create_app must never read or write the
    developer's real ~/.config/rsforge-viewer/."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              open_with={".exr": "v {path}"}))
    c.app.state.assume_local = True
    assert c.put("/api/open-with", json={".png": "q {path}"}).status_code == 200
    assert not (home / ".config").exists()


def test_open_with_rejects_untemplatable_commands(thermal_sensor, tmp_path):
    """F6: a template that cannot be rendered fails at LAUNCH time, far from
    the edit that broke it. Dry-run it on PUT instead."""
    c = _app(thermal_sensor, tmp_path)
    for bad in ({".exr": "v --f={path},{frames}"},   # unknown placeholder
                {".exr": "v '{path}"}):              # unbalanced quote
        r = c.put("/api/open-with", json=bad)
        assert r.status_code == 400, bad
        assert r.json()["detail"]["reason"]


def test_open_with_bounds(thermal_sensor, tmp_path):
    c = _app(thermal_sensor, tmp_path)
    many = {f".x{i}": "v {path}" for i in range(65)}
    assert c.put("/api/open-with", json=many).status_code == 400
    assert c.put("/api/open-with",
                 json={".exr": "v " + "a" * 500 + " {path}"}).status_code == 400
