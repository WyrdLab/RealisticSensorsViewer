"""D17 / M1: "Open in… → Containing folder", and the WSL→Windows path
translation both launch actions need.

ARGV CONSTRUCTION ONLY. The spawn is monkeypatched in every test — a suite
that launched a file manager or a Windows binary would be unrunnable, and the
real launches are owner-verified at close-out (plan Task 16).
"""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server import routes_config
from rsviewer.server.app import create_app


@pytest.fixture
def client(thermal_sensor):
    app = create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                     open_with={".exr": r'"C:\tools\view.exe" {path}'})
    return TestClient(app)


def _sid(client, name):
    d = client.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


def _launches(client):
    got = []
    client.app.state.assume_local = True
    client.app.state.launcher = lambda cmd: got.append(cmd)
    return got


# --- WSL detection -----------------------------------------------------------

def test_is_wsl_reads_the_kernel_marker(monkeypatch, tmp_path):
    f = tmp_path / "version"
    f.write_text("Linux version 6.18 (Microsoft@WSL2) #1 SMP")
    monkeypatch.setattr(routes_config, "_PROC_VERSION", f)
    assert routes_config._is_wsl() is True
    f.write_text("Linux version 6.8.0-generic (buildd@lcy02) #1 SMP")
    assert routes_config._is_wsl() is False


def test_is_wsl_false_when_proc_version_is_unreadable(monkeypatch, tmp_path):
    monkeypatch.setattr(routes_config, "_PROC_VERSION", tmp_path / "nope")
    assert routes_config._is_wsl() is False


# --- wslpath -----------------------------------------------------------------

def test_to_windows_path_calls_wslpath(monkeypatch):
    seen = {}

    class R:
        returncode, stdout = 0, "C:\\cap\\raw\n"

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return R()

    monkeypatch.setattr(routes_config.subprocess, "run", fake_run)
    assert routes_config._to_windows_path("/mnt/c/cap/raw") == r"C:\cap\raw"
    assert seen["cmd"] == ["wslpath", "-w", "/mnt/c/cap/raw"]


def test_to_windows_path_falls_back_to_the_input_on_failure(monkeypatch):
    class R:
        returncode, stdout = 1, ""

    monkeypatch.setattr(routes_config.subprocess, "run", lambda cmd, **kw: R())
    assert routes_config._to_windows_path("/mnt/c/x") == "/mnt/c/x"
    monkeypatch.setattr(routes_config.subprocess, "run",
                        lambda cmd, **kw: (_ for _ in ()).throw(OSError()))
    assert routes_config._to_windows_path("/mnt/c/x") == "/mnt/c/x"


# --- /api/open-folder --------------------------------------------------------

def test_open_folder_refused_when_not_local(client):
    # batch-3 review N11: the launcher is stubbed HERE too. This test's claim is
    # that the gate holds, and a sabotage that drops the gate must red it — not
    # open a real file manager on the developer's desktop.
    client.app.state.launcher = lambda cmd: pytest.fail(f"launched {cmd}")
    r = client.post("/api/open-folder", json={"sid": _sid(client, "raw")})
    assert r.status_code == 403
    assert "not on this machine" in r.json()["detail"]["reason"]
    assert r.json()["detail"]["path"].endswith("raw")   # still copyable


def test_open_folder_off_wsl_uses_xdg_open(client, monkeypatch):
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: False)
    monkeypatch.setattr(routes_config.sys, "platform", "linux")
    got = _launches(client)
    r = client.post("/api/open-folder",
                    json={"sid": _sid(client, "raw"), "key": 1})
    assert r.status_code == 200
    assert got[0][0] == "xdg-open" and got[0][1].endswith("/raw")


def test_open_folder_on_wsl_uses_explorer_with_a_windows_path(client,
                                                              monkeypatch):
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: True)
    monkeypatch.setattr(routes_config, "_to_windows_path",
                        lambda p: r"D:\cap\raw")
    got = _launches(client)
    assert client.post("/api/open-folder",
                       json={"sid": _sid(client, "raw"),
                             "key": 1}).status_code == 200
    assert got[0] == ["explorer.exe", r"D:\cap\raw"]


def test_open_folder_without_a_key_uses_the_stream_folder(client, monkeypatch):
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: False)
    monkeypatch.setattr(routes_config.sys, "platform", "linux")
    got = _launches(client)
    assert client.post("/api/open-folder",
                       json={"sid": _sid(client, "raw")}).status_code == 200
    assert got[0][1].endswith("/raw")


# --- open-external path translation -----------------------------------------

def test_open_external_translates_for_an_exe_on_wsl(client, monkeypatch):
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: True)
    monkeypatch.setattr(routes_config, "_to_windows_path",
                        lambda p: r"D:\f\1.exr")
    got = _launches(client)
    assert client.post("/api/open-external",
                       json={"sid": _sid(client, "raw"),
                             "key": 1}).status_code == 200
    assert got[0] == [r"C:\tools\view.exe", r"D:\f\1.exr"]


@pytest.mark.parametrize("binary", [r"C:\tools\view.exe", r"C:\tools\go.bat",
                                    r"C:\tools\go.cmd", r"C:\tools\go.COM"])
def test_open_external_translates_every_windows_interop_suffix(
        thermal_sensor, monkeypatch, binary):
    """batch-3 review N8: .bat/.cmd/.com reach Windows through interop exactly
    as .exe does, so each of them wants a Windows path for the same reason.
    The uppercase entry pins that the suffix test stays case-insensitive."""
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: True)
    monkeypatch.setattr(routes_config, "_to_windows_path",
                        lambda p: r"D:\f\1.exr")
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              open_with={".exr": f'"{binary}" {{path}}'}))
    got = _launches(c)
    assert c.post("/api/open-external",
                  json={"sid": _sid(c, "raw"), "key": 1}).status_code == 200
    assert got[0] == [binary, r"D:\f\1.exr"]


def test_open_external_leaves_a_posix_tool_alone_on_wsl(thermal_sensor,
                                                        monkeypatch):
    """The BINARY decides, not the host: a posix tool on WSL still wants the
    posix path, so a blanket translation would break every existing config."""
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: True)
    monkeypatch.setattr(routes_config, "_to_windows_path",
                        lambda p: pytest.fail("translated a posix tool"))
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              open_with={".exr": "mpv {path}"}))
    got = _launches(c)
    assert c.post("/api/open-external",
                  json={"sid": _sid(c, "raw"), "key": 1}).status_code == 200
    assert got[0][0] == "mpv" and got[0][1].endswith("000001.exr")


def test_open_external_leaves_an_exe_alone_off_wsl(client, monkeypatch):
    monkeypatch.setattr(routes_config, "_is_wsl", lambda: False)
    monkeypatch.setattr(routes_config, "_to_windows_path",
                        lambda p: pytest.fail("translated off WSL"))
    got = _launches(client)
    assert client.post("/api/open-external",
                       json={"sid": _sid(client, "raw"),
                             "key": 1}).status_code == 200
    assert got[0][1].endswith("000001.exr")
