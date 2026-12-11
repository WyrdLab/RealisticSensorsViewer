"""F10: same-host external-open + /api/config."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


@pytest.fixture
def client(thermal_sensor):
    app = create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                     open_with={".exr": "fakeviewer {path}"},
                     export_dir="/tmp/exports")
    return TestClient(app)


def _sid(client, name):
    d = client.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


def test_config_reports_capabilities(client):
    c = client.get("/api/config").json()
    assert c["open_with"] == [".exr"]
    assert c["export_dir"] == "/tmp/exports"
    assert isinstance(c["has_ffmpeg"], bool)


def test_open_external_refused_when_not_local(client):
    # TestClient's request.client.host is "testclient" -> not local
    r = client.post("/api/open-external",
                    json={"sid": _sid(client, "raw"), "key": 1})
    assert r.status_code == 403
    assert "not on this machine" in r.json()["detail"]["reason"]
    assert r.json()["detail"]["path"].endswith("000001.exr")   # path for copy


def test_open_external_launches_when_local(client):
    launched = []
    client.app.state.assume_local = True
    client.app.state.launcher = lambda cmd: launched.append(cmd)
    r = client.post("/api/open-external",
                    json={"sid": _sid(client, "raw"), "key": 1})
    assert r.status_code == 200
    assert launched and launched[0][0] == "fakeviewer"
    assert launched[0][1].endswith("000001.exr")


def test_open_external_no_template_is_400(client):
    client.app.state.assume_local = True
    r = client.post("/api/open-external",
                    json={"sid": _sid(client, "raw_colorized"), "key": 1})
    assert r.status_code == 400            # .png has no template configured


def test_open_external_survives_spaces_in_path(tmp_path):
    """Review finding 3: format-then-split fragmented the argv on paths
    with spaces while still answering 200 launched."""
    from PIL import Image
    d = tmp_path / "has space" / "renders"
    d.mkdir(parents=True)
    Image.new("RGB", (8, 6), (1, 2, 3)).save(d / "shot_1.png")
    from rsviewer.server.app import create_app
    app = create_app([d], ram_budget_bytes=64 << 20,
                     open_with={".png": "viewer {path}"})
    c = TestClient(app)
    launched = []
    c.app.state.assume_local = True
    c.app.state.launcher = lambda cmd: launched.append(cmd)
    sid = c.get("/api/session").json()["streams"][0]["id"]
    assert c.post("/api/open-external",
                  json={"sid": sid, "key": 1}).status_code == 200
    assert launched[0] == ["viewer", str(d / "shot_1.png")]   # ONE path token


# --- D18: how a Windows-style command template is handled --------------------
# Probe of record (2026-08-17, python 3.12):
#   shlex.split(r'C:\Program Files\x.exe {path}')
#       -> ['C:Program', 'Filesx.exe', '{path}']      backslashes EATEN
#   shlex.split(..., posix=False)
#       -> ['C:\\Program', 'Files\\x.exe', '{path}']  still split on the space
#   shlex.split(r'"C:\Program Files\x.exe" {path}')
#       -> ['C:\\Program Files\\x.exe', '{path}']     CORRECT
# Chosen behaviour: keep the POSIX split (every existing template is unchanged)
# and refuse the one broken shape at EDIT time. These two tests pin that choice
# — flipping the split to posix=False reds the second one.

def test_open_with_windows_template_unquoted_is_400(client):
    client.app.state.assume_local = True   # 1.5-F19: the PUT is same-host only
    r = client.put("/api/open-with",
                   json={".exr": r"C:\Program Files\x.exe {path}"})
    assert r.status_code == 400
    assert "double-quoted" in r.json()["detail"]["reason"]


def test_open_with_windows_forward_slash_template_is_400(client):
    """batch-3 review N7: `C:/...` keeps its slashes through the posix split
    but still splits on the space, so the unquoted forward-slash spelling is
    broken in exactly the way `C:\\...` is — and refused the same way."""
    client.app.state.assume_local = True   # 1.5-F19: the PUT is same-host only
    r = client.put("/api/open-with",
                   json={".exr": "C:/Program Files/x.exe {path}"})
    assert r.status_code == 400
    assert "double-quoted" in r.json()["detail"]["reason"]


def test_open_with_windows_forward_slash_quoted_round_trips(client):
    client.app.state.assume_local = True   # 1.5-F19: the PUT is same-host only
    tmpl = '"C:/Program Files/x.exe" {path}'
    assert client.put("/api/open-with", json={".exr": tmpl}).status_code == 200
    assert client.get("/api/open-with").json()[".exr"] == tmpl


def test_open_with_windows_template_quoted_round_trips(client, tmp_path):
    client.app.state.assume_local = True   # 1.5-F19: the PUT is same-host only
    tmpl = r'"C:\Program Files\x.exe" {path}'
    assert client.put("/api/open-with", json={".exr": tmpl}).status_code == 200
    assert client.get("/api/open-with").json()[".exr"] == tmpl
    launched = []
    client.app.state.launcher = lambda cmd: launched.append(cmd)
    sid = _sid(client, "raw")
    assert client.post("/api/open-external",
                       json={"sid": sid, "key": 1}).status_code == 200
    # ONE token for the binary, backslashes intact, path its own token
    assert launched[0][0] == r"C:\Program Files\x.exe"
    assert launched[0][1].endswith("000001.exr")
    assert len(launched[0]) == 2
