import pytest

from rsviewer.cli import build_parser, main


def test_parser_defaults():
    args = build_parser().parse_args(["/some/path"])
    assert args.paths == ["/some/path"]
    assert args.host == "127.0.0.1" and args.port == 8377
    assert args.ram_budget_gb == 2.0


def test_missing_path_exits_before_serving(capsys):
    with pytest.raises(SystemExit) as e:
        main(["/definitely/not/here"])
    assert e.value.code == 2
    assert "does not exist" in capsys.readouterr().err


# E3 (2026-08-17): the rsforge-dispatcher wiring test died with the extraction
# — `rsforge view` is gone as a concept and there is no delegating stub, so the
# thing it pinned no longer exists. The entry point is `rsview` (pyproject).


def test_open_with_flag_parses_and_validates():
    from rsviewer.cli import parse_open_with
    assert parse_open_with(['.exr=renderdoc {path}']) == {
        ".exr": "renderdoc {path}"}
    import pytest
    with pytest.raises(SystemExit):
        parse_open_with(['exr=no-dot {path}'])
    with pytest.raises(SystemExit):
        parse_open_with(['.exr=missing-placeholder'])


# --- D19: empty launch is legal; NAMED paths keep the fail-loud contract -----

def test_zero_paths_parse():
    """`rsview` with no paths is a deliberate state, not a usage error."""
    assert build_parser().parse_args([]).paths == []


def test_named_empty_dir_serves_and_reports(tmp_path, monkeypatch, capsys):
    """W1 (feedback wave, 2026-08-18) REVISES D19's presentation: a named
    path with nothing viewable no longer refuses to serve — the server
    starts and the error is REPORTED (terminal line, load-status, session
    warnings). The swallow is still absent; the loudness moved. Existence
    errors keep exit-2 (next test)."""
    import uvicorn
    apps = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: apps.append(app))
    # `--port 0` takes an EPHEMERAL port for the probe-bind. Without it this
    # test used the default 8377 and failed with exit 2 whenever the owner had
    # a viewer running — which is exactly when someone is most likely to run
    # the suite. A test that cries wolf on a healthy machine teaches people to
    # ignore it (observed 2026-08-26 and again 2026-09-01).
    main([str(tmp_path), "--port", "0"])      # no SystemExit any more (W1)
    assert apps, "uvicorn.run was not reached"
    apps[0].state.loader.wait()
    st = apps[0].state.loader.status()
    assert st["done"][0]["error"]
    assert "no frame files" in st["done"][0]["error"]
    assert "ERROR" in capsys.readouterr().out   # the terminal line names it


def test_named_missing_path_still_exits_2(capsys):
    with pytest.raises(SystemExit) as e:
        main(["/definitely/not/here"])
    assert e.value.code == 2
    assert "does not exist" in capsys.readouterr().err


def test_empty_session_boots_and_serves():
    """create_app([]) + TestClient: the session is empty and every surface the
    frontend touches at boot answers."""
    fastapi = pytest.importorskip("fastapi")           # noqa: F841
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    c = TestClient(create_app([], ram_budget_bytes=64 << 20))
    assert c.get("/api/session").json()["streams"] == []
    assert c.get("/api/timeline").json()["keys"] == []
    assert c.get("/api/config").status_code == 200
    assert c.get("/api/open-with").status_code == 200
    # /api/browse has no load root to start from — it falls back to $HOME
    assert c.get("/api/browse").status_code == 200
    r = c.get("/")
    assert r.status_code == 200 and "rsviewer" in r.text


def test_load_paths_of_nothing_is_an_empty_session():
    from rsviewer.loading import load_paths
    vs = load_paths([])
    assert vs.streams == [] and vs.sensors == [] and vs.load_roots == []


def test_busy_port_exits_loud(monkeypatch, capsys):
    """Y1 (wave 3): a port collision must refuse loudly, never print the URL
    and die into a zombie-server situation."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    try:
        with pytest.raises(SystemExit) as e:
            main(["--port", str(port)])
        assert e.value.code == 2
        err = capsys.readouterr().err
        assert "already in use" in err and str(port) in err
    finally:
        s.close()


# --- --open (2026-08-31) ----------------------------------------------------
# The flag, the url it hands the browser, and the wait-for-the-port. vnote's
# `server.py:_open_browser` is the prior art for the WSL half; the WSL test
# itself is imported from server/routes_config.py, so there is nothing here to keep in
# sync with it.

def test_open_flag_defaults_off_and_parses():
    assert build_parser().parse_args([]).open is False
    assert build_parser().parse_args(["--open"]).open is True


def test_browser_url_translates_a_wildcard_bind():
    """0.0.0.0 is a listener's word for "everywhere" and a browser's word for
    nothing — the printed URL and --open both go through this."""
    from rsviewer.cli import browser_url
    assert browser_url("0.0.0.0", 8377) == "http://127.0.0.1:8377"
    assert browser_url("", 8377) == "http://127.0.0.1:8377"
    assert browser_url("::", 8377) == "http://[::1]:8377"
    assert browser_url("127.0.0.1", 9) == "http://127.0.0.1:9"
    assert browser_url("somehost", 80) == "http://somehost:80"


def test_open_waits_for_the_port_before_launching():
    import socket

    from rsviewer.cli import open_when_serving
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    seen = []
    try:
        open_when_serving("127.0.0.1", port, "http://served",
                          launch=seen.append, timeout=5.0).join(5)
    finally:
        s.close()
    assert seen == ["http://served"]


def test_open_launches_anyway_when_the_port_never_answers():
    """Silence is the worse failure: a slow start costs one reload, a browser
    that never opens and never says why costs the whole feature."""
    import time

    from rsviewer.cli import open_when_serving
    seen = []
    t0 = time.monotonic()
    open_when_serving("127.0.0.1", 1, "http://late", launch=seen.append,
                      timeout=0.2, poll=0.01).join(5)
    assert seen == ["http://late"]
    # and it WAITED — without this the test passes on a launch that fires
    # instantly, which is the bug the wait exists to prevent
    assert time.monotonic() - t0 >= 0.15


def test_main_opens_a_browser_only_when_asked(monkeypatch):
    import uvicorn

    import rsviewer.cli as climod
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(climod, "open_when_serving",
                        lambda *a, **kw: calls.append(a))
    main(["--port", "0"])
    assert calls == [], "--open absent: nothing may launch"
    main(["--port", "0", "--open"])
    assert len(calls) == 1
    assert calls[0][2] == "http://127.0.0.1:0"     # the same url that printed
