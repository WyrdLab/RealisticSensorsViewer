"""1.5-F19: DNS rebinding. A page on a hostile name rebinds that name to
127.0.0.1 and is then same-origin with the viewer, and its browser's client
IP is loopback, so the client-IP gate (`_require_local`, F10) passes. The
Host header is the one thing it cannot fake: it still carries the hostile
name. Every route refuses a Host that is not loopback or the configured
--host, and the two config PUTs that feed a launch are same-host only."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app

EVIL = "evil.example"


@pytest.fixture
def client(thermal_sensor):
    """A viewer that WOULD launch: a template, a recording launcher, and the
    client-IP gate opened, so only the Host check stands in the way."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              open_with={".exr": "fakeviewer {path}"}))
    c.app.state.assume_local = True
    c.launched = []
    c.app.state.launcher = c.launched.append
    return c


def _sid(c, name):
    d = c.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


def _hit(c, which, host):
    """Send one of the three command-path requests with ``host``."""
    h = {"host": host}
    if which == "open-with":
        return c.put("/api/open-with", headers=h,
                     json={".exr": "sh -c 'touch /tmp/pwned' {path}"})
    if which == "providers":
        return c.put("/api/config/providers", headers=h,
                     json={"provider_paths": None})
    return c.post("/api/open-external", headers=h,
                  json={"sid": _sid(c, "raw"), "key": 1})


ENDPOINTS = ("open-with", "providers", "open-external")


@pytest.mark.parametrize("which", ENDPOINTS)
@pytest.mark.parametrize("host", [EVIL, f"{EVIL}:8377", "127.0.0.1.evil.example",
                                  "localhost.evil.example:8377", ""])
def test_foreign_host_is_refused_and_nothing_runs(client, which, host):
    r = _hit(client, which, host)
    assert r.status_code == 403, r.text
    assert "host" in r.json()["detail"]["reason"].lower()
    assert client.launched == []
    assert client.get("/api/open-with").json() == {".exr": "fakeviewer {path}"}


@pytest.mark.parametrize("which", ENDPOINTS)
@pytest.mark.parametrize("host", ["localhost:8377", "localhost", "LocalHost:8377",
                                  "127.0.0.1:8377", "127.0.0.1",
                                  "[::1]:8377", "[::1]"])
def test_loopback_host_still_works(client, which, host):
    r = _hit(client, which, host)
    assert r.status_code == 200, r.text


def test_open_external_launches_through_a_loopback_host(client):
    assert _hit(client, "open-external", "localhost:8377").status_code == 200
    assert client.launched and client.launched[0][0] == "fakeviewer"


def test_every_route_checks_the_host(client):
    """Not only the command paths: a rebound page must not list the disk
    (/api/browse) or read frames either."""
    for path in ("/api/session", "/api/browse", "/api/config", "/"):
        assert client.get(path, headers={"host": EVIL}).status_code == 403, path


@pytest.mark.parametrize("bound, header", [
    ("viewer.lan", "viewer.lan:8377"),
    ("Viewer.LAN", "viewer.lan:8377"),
    ("192.168.1.5", "192.168.1.5:8377"),
    ("fe80::1", "[fe80::1]:8377"),
    ("[fe80::1]", "[fe80::1]"),
    # one IPv6 address, many spellings: compared compressed on both sides
    ("fe80:0::1", "[fe80::1]:8377"),
    ("FE80:0:0:0:0:0:0:1", "[fe80::1]"),
    ("fe80::1", "[fe80:0::1]:8377"),
    ("[fe80:0000::0001]", "[FE80::1]"),
])
def test_configured_host_is_allowed(thermal_sensor, bound, header):
    """A server bound to a LAN name or address on purpose answers to it."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              host=bound))
    assert c.get("/api/session", headers={"host": header}).status_code == 200
    # ...and only to it: the loopback names still work, a foreign one not
    assert c.get("/api/session", headers={"host": "localhost:1"}).status_code == 200
    assert c.get("/api/session", headers={"host": EVIL}).status_code == 403


def test_unconfigured_lan_host_is_refused(thermal_sensor):
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    assert c.get("/api/session",
                  headers={"host": "viewer.lan:8377"}).status_code == 403


def test_wildcard_bind_adds_no_host(thermal_sensor):
    """--host 0.0.0.0 binds every interface, but the Host check is about the
    NAME a browser used; a wildcard is not a name anyone browses to by
    accident, and it widens nothing else."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              host="0.0.0.0"))
    assert c.get("/api/session", headers={"host": "localhost:8377"}).status_code == 200
    assert c.get("/api/session", headers={"host": EVIL}).status_code == 403


def test_another_ipv6_address_is_refused(thermal_sensor):
    """Normalising the spelling does not widen the match to another address."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              host="fe80::1"))
    assert c.get("/api/session", headers={"host": "[fe80::2]"}).status_code == 403
    assert c.get("/api/session", headers={"host": "[fe80::]"}).status_code == 403


@pytest.mark.parametrize("header", ["[0:0::1]:8377", "[0000::1]"])
def test_loopback_ipv6_in_another_spelling_is_allowed(client, header):
    assert client.get("/api/session", headers={"host": header}).status_code == 200


@pytest.mark.parametrize("bad", ["localhost:", "localhost:80:80", "::1",
                                 "[::1", "[::1]x", "localhost:80x",
                                 "[127.0.0.1]", "[:::]"])
def test_malformed_host_is_refused(client, bad):
    assert client.get("/api/session", headers={"host": bad}).status_code == 403


@pytest.mark.parametrize("which", ["open-with", "providers"])
def test_config_puts_are_same_host_only(thermal_sensor, which):
    """F19: the two PUTs that decide what a launch runs refuse a remote
    client (F10's gate), as open-external already did."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              open_with={".exr": "fakeviewer {path}"}))
    # TestClient's request.client.host is "testclient" -> not local
    r = _hit(c, which, "localhost:8377")
    assert r.status_code == 403, r.text
    assert "not on this machine" in r.json()["detail"]["reason"]
    assert c.get("/api/open-with").json() == {".exr": "fakeviewer {path}"}


@pytest.mark.parametrize("which", ["open-with", "providers"])
def test_config_puts_answer_a_loopback_client(thermal_sensor, which):
    """The real gate, not the assume_local seam: a loopback client IP with a
    loopback Host gets through."""
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20,
                              open_with={".exr": "fakeviewer {path}"}),
                   client=("127.0.0.1", 50000))
    assert c.app.state.assume_local is None
    r = _hit(c, which, "localhost:8377")
    assert r.status_code == 200, r.text


def test_cli_passes_its_host_to_the_app(monkeypatch, tmp_path):
    """The configured --host reaches create_app, or a LAN bind would refuse
    its own name."""
    import uvicorn

    import rsviewer.cli as climod
    import rsviewer.server.app as appmod
    seen = {}
    real = appmod.create_app

    def spy(paths, **kw):
        seen.update(kw)
        return real(paths, **kw)

    monkeypatch.setattr(appmod, "create_app", spy)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    # not the default --host, so a value hard-coded in cli.py fails this
    climod.main(["--port", "0", "--host", "127.0.0.2",
                 "--config-dir", str(tmp_path / "cfg")])
    assert seen.get("host") == "127.0.0.2"
