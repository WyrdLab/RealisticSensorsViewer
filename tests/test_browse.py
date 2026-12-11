"""D1: server-side directory browse (revisits spec Decision 7; v1 shipped)."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


def test_browse_lists_directories(thermal_sensor, tmp_path):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    r = c.get("/api/browse", params={"path": str(thermal_sensor)})
    assert r.status_code == 200
    d = r.json()
    assert d["path"] == str(thermal_sensor)
    assert d["parent"] == str(thermal_sensor.parent)
    assert set(d["dirs"]) == {"raw", "raw_colorized", "metadata"}


def test_browse_default_starts_at_load_root_parent(thermal_sensor):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    d = c.get("/api/browse").json()
    assert d["path"] == str(thermal_sensor.parent)


def test_browse_missing_path_is_400(thermal_sensor):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    assert c.get("/api/browse", params={"path": "/nope"}).status_code == 400


def test_browse_omits_files_by_default(thermal_sensor):
    """D18: folder picking never pays for a file listing (DrvFs stat per
    entry). `files` is absent, not empty — absent means "not asked for"."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    d = c.get("/api/browse", params={"path": str(thermal_sensor)}).json()
    assert "files" not in d
    assert "sensor_config.json" not in d["dirs"]


def test_browse_files_param_lists_regular_files(thermal_sensor):
    """D18: the external-tool command picker chooses a BINARY — a file."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    d = c.get("/api/browse",
              params={"path": str(thermal_sensor), "files": 1}).json()
    assert d["files"] == ["sensor_config.json"]
    assert set(d["dirs"]) == {"raw", "raw_colorized", "metadata"}


def test_browse_sorts_names_case_insensitively(thermal_sensor, tmp_path):
    """Owner report 2026-08-26: "d things at the very bottom" of the picker.
    `sorted()` on raw names is byte order — every capital sorts before every
    lowercase letter, so `Projects`/`UnrealProjects` came first and
    a lowercase project folder and `docs` fell below them. A picker is read by a person:
    order must be the one a person expects, and it must not depend on the
    case the OS happened to keep. Files get the same rule (D18 picker)."""
    root = tmp_path / "pick"                 # the fixture owns tmp_path itself
    root.mkdir()
    for n in ("UnrealProjects", "data", "Projects", "docs", "Zed"):
        (root / n).mkdir()
    for n in ("Readme.md", "app.exe", "Makefile", "zz.txt"):
        (root / n).write_text("")
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    d = c.get("/api/browse", params={"path": str(root), "files": 1}).json()
    assert d["dirs"] == ["data", "docs", "Projects", "UnrealProjects",
                         "Zed"]
    assert d["files"] == ["app.exe", "Makefile", "Readme.md", "zz.txt"]
