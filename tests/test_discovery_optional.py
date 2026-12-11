"""Discovery is an optional capability, not a requirement (R5-R7, O2).

rsforge classifies a capture folder into a canonical `kind`; everything the
viewer does with that string is its own. So the viewer must run without it —
every folder simply arrives bare, and the owner picks the profile per stream
("treat as", D2 as revised). These tests pin the four resolution outcomes, the
request-vs-guess distinction, and the fact that importing the loader does not
drag a provider in. Generalized 2026-08-24 with the bundled shim's deletion:
they run against a SYNTHETIC provider declaring itself the way any repo does,
and name no provider except where a real sibling checkout is the premise.
"""
import json
import os
import subprocess
import sys
import textwrap

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from rsviewer import adapter
from rsviewer.loading import load_paths
from rsviewer.server.app import create_app

_STATE = ("_configured", "_done", "_added", "_errors", "_loaded_files",
          "_commit_cache")


@pytest.fixture(autouse=True)
def restore_adapter_state():
    """The resolver caches in module globals — every test gets a clean one.

    Teardown RE-RESOLVES (registry emptied, `_done` back to False) rather than
    re-adding the Provider objects seen at setup. 2026-08-24: a test's
    configure() purges the sys.path entries a checkout's imports stand on
    (`_forget_checkout_imports`), and a real provider whose callables import
    LAZILY — rsforge's discover does — is dead the moment that happens. Put
    back verbatim, it registers fine and then raises on first use.
    """
    saved = {k: getattr(adapter, k) for k in _STATE}
    yield
    for k, v in saved.items():
        setattr(adapter, k, v)
    adapter._registry.clear()
    adapter._loaded_files = set()
    adapter._done = False
    adapter._errors = []            # else the re-resolve appends to the restored list


@pytest.fixture
def fake_checkout(tmp_path, monkeypatch):
    """A real checkout declaring itself the way any provider repo does — so
    the file-location import and the sys.path handling are genuinely
    exercised rather than mocked. The two monkeypatches keep the machine's
    REAL siblings (rsforge, dvs-nav) out of these outcomes."""
    src = tmp_path / "forge" / "src"
    src.mkdir(parents=True)
    (src / "rsviewer_provider.py").write_text(textwrap.dedent("""
        RSVIEWER_PROVIDER = {
            "name": "fake",
            "capabilities": {"discovery": lambda path, progress=None: []},
            "classes": {},
        }
    """))
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    return tmp_path / "forge"


@pytest.fixture
def no_provider(monkeypatch):
    """Nothing installed, nothing configured, no sibling — outcome 4."""
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    adapter.configure(None)


# --- the four resolution outcomes -------------------------------------------

def test_an_installed_provider_wins(fake_checkout, monkeypatch):
    """Order matters: an INSTALLED provider beats any path guess, so a future
    PyPI release does not need this machinery turned off."""
    monkeypatch.setattr(
        adapter, "_from_entry_points",
        lambda: adapter._declare(
            {"name": "inst",
             "capabilities": {"discovery": lambda p, progress=None: []},
             "classes": {}}, "installed"))
    adapter.configure(fake_checkout)
    assert adapter.discovery_source() == "installed"
    assert adapter.discovery_available() is True


def test_a_configured_path_resolves_a_checkout(fake_checkout):
    adapter.configure(fake_checkout)
    assert adapter.discovery_available() is True
    assert adapter.discovery_source() == str(fake_checkout)
    assert adapter.discover(fake_checkout) == []


def test_a_sibling_checkout_resolves_and_is_reported(fake_checkout, monkeypatch):
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [fake_checkout])
    adapter.configure(None)                          # nothing configured
    assert adapter.discovery_available() is True
    assert adapter.discovery_source() == str(fake_checkout)


def test_nothing_found_is_silent_and_unavailable(no_provider):
    assert adapter.discovery_available() is False
    assert adapter.discovery_source() is None


def test_the_same_repo_through_two_roots_registers_once(fake_checkout,
                                                        monkeypatch):
    """One checkout can be BOTH a configured pointer and a sibling — the
    owner's persisted --provider-path at a repo next door is exactly that.
    2026-08-24: with the bundled shim still present, rsforge registered twice
    and every sensor in every capture appeared twice. Same repo twice is not
    an error, so it is silent."""
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [fake_checkout])
    adapter.configure(fake_checkout)
    assert [p.name for p in adapter.providers()] == ["fake"]
    assert adapter.provider_errors() == ()


def test_two_repos_with_one_name_report_the_second(tmp_path, monkeypatch):
    """Two DIFFERENT repos claiming one name is the other half of that
    incident: the first stands, the second is reported (Settings' "not
    loaded: ..."), never silently added beside it."""
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    body = 'RSVIEWER_PROVIDER = {"name": "twin", "classes": {}}\n'
    roots = []
    for name in ("one", "two"):
        r = tmp_path / name
        r.mkdir()
        (r / "rsviewer_provider.py").write_text(body)
        roots.append(str(r))
    adapter.configure(roots)
    assert [p.name for p in adapter.providers()] == ["twin"]
    assert any("already registered" in e for e in adapter.provider_errors())


# --- request vs guess (R7) ---------------------------------------------------

def test_a_configured_path_that_does_not_resolve_raises_naming_it(
        tmp_path, monkeypatch):
    """A configured path is a REQUEST: a typo must not look like 'no sensors'."""
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    with pytest.raises(ValueError) as e:
        adapter.configure(tmp_path / "nowhere")
    assert str(tmp_path / "nowhere") in str(e.value)


def test_the_bad_configured_path_keeps_raising(tmp_path, monkeypatch):
    """The failure is not cached away as 'unavailable' on the second call."""
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    with pytest.raises(ValueError):
        adapter.configure(tmp_path / "nowhere")
    with pytest.raises(ValueError):
        adapter.discovery_available()


def test_a_missing_sibling_is_not_an_error(tmp_path, monkeypatch):
    """A sibling is a GUESS: its absence is ordinary, not a failure."""
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots",
                        lambda: [tmp_path / "not-there"])
    adapter.configure(None)
    assert adapter.discovery_available() is False


# --- loading degrades instead of crashing (R5, O2) ---------------------------

def test_a_bare_folder_still_loads_without_discovery(bare_folder, no_provider):
    vs = load_paths([bare_folder])
    assert len(vs.streams) == 1
    assert vs.streams[0].kind is None                # unclassified, still usable


def test_a_sensor_folder_loads_one_level_bare_without_discovery(
        thermal_sensor, no_provider):
    """O2: the sensor dir itself does not index, so its stream subdirs do —
    the same folders discovery would have decorated, minus the kind."""
    vs = load_paths([thermal_sensor])
    roles = sorted(s.stream_role for s in vs.streams)
    assert roles == ["raw", "raw_colorized"]         # metadata/ is not a stream
    assert all(s.kind is None for s in vs.streams)


def test_a_capture_root_without_discovery_fails_naming_the_flag(
        thermal_sensor, no_provider):
    """Two levels up nothing indexes. That is a real limit of running without
    discovery, so it is stated rather than papered over."""
    root = thermal_sensor.parent.parent
    with pytest.raises(ValueError) as e:
        load_paths([root])
    assert "--provider-path" in str(e.value)


def test_the_same_folder_loads_the_same_way_with_discovery_present(
        thermal_sensor):
    """With rsforge available the sensor folder is classified — the bare path
    is a degrade, not a replacement."""
    vs = load_paths([thermal_sensor])
    assert {s.kind for s in vs.streams} == {"thermal"}


# --- the state is never invisible (R7) ---------------------------------------

def test_api_config_reports_discovery(bare_folder):
    app = create_app([bare_folder])
    c = TestClient(app)
    d = c.get("/api/config").json()["discovery"]
    # PREMISE: rsforge is a sibling checkout on this machine, so discovery
    # resolves with nothing configured.
    assert set(d) >= {"available", "source", "configured", "providers",
                      "errors"}
    assert d["available"] is True
    assert d["source"]
    for prov in d["providers"]:                      # per provider since the
        assert set(prov) >= {"name", "source", "classes",  # shim's deletion
                             "capabilities", "version", "commit"}


# --- the import itself must not need rsforge --------------------------------

def test_importing_the_loader_does_not_require_rsforge():
    """The architecture claim, run for real in a subprocess: with every rsforge
    import blocked, the loader and the resolver still import."""
    code = textwrap.dedent("""
        import sys
        from importlib.abc import MetaPathFinder

        class Blocked(MetaPathFinder):
            def find_spec(self, name, path, target=None):
                if name == "rsforge" or name.startswith("rsforge."):
                    raise ModuleNotFoundError("blocked: " + name)
                return None

        sys.meta_path.insert(0, Blocked())
        import rsviewer.adapter, rsviewer.loading, rsviewer.server.app
        from rsviewer.adapter import discovery_available
        rsviewer.adapter._sibling_roots = lambda: []
        rsviewer.adapter._from_entry_points = lambda: None
        rsviewer.adapter.configure(None)
        assert discovery_available() is False
        print("IMPORTED-WITHOUT-RSFORGE")
    """)
    r = subprocess.run([sys.executable, "-c", code],
                       capture_output=True, text=True)
    assert "IMPORTED-WITHOUT-RSFORGE" in r.stdout, r.stderr


def test_put_discovery_good_path_persists_and_activates(tmp_path, fake_checkout):
    """#9 (feedback wave): the pointer is settable at runtime and persists."""
    from fastapi.testclient import TestClient
    from rsviewer.server.app import create_app
    from rsviewer.server.uiconfig import load_provider_paths
    cfg = tmp_path / "cfg"
    c = TestClient(create_app([], config_dir=str(cfg)))
    c.app.state.assume_local = True        # 1.5-F19: the PUT is same-host only
    r = c.put("/api/config/providers",
              json={"provider_paths": [str(fake_checkout)]})
    assert r.status_code == 200
    assert r.json()["discovery"]["available"] is True
    assert r.json()["discovery"]["source"] == str(fake_checkout)
    assert load_provider_paths(str(cfg)) == [str(fake_checkout)]


def test_put_discovery_bad_path_400_and_state_unchanged(tmp_path, no_provider):
    """#9: a bad path must not poison the adapter (R7's loud request,
    restored)."""
    from fastapi.testclient import TestClient
    from rsviewer.server.app import create_app
    c = TestClient(create_app([], config_dir=str(tmp_path / "cfg")))
    c.app.state.assume_local = True
    before = c.get("/api/config").json()["discovery"]
    r = c.put("/api/config/providers",
              json={"provider_paths": [str(tmp_path / "nope")]})
    assert r.status_code == 400
    assert "does not contain a provider" in r.json()["detail"]["reason"]
    assert c.get("/api/config").json()["discovery"] == before


def test_config_reports_each_providers_version_and_commit(tmp_path, monkeypatch):
    """X5 (wave 2): the .evt2 incident was an un-synced server checkout —
    invisible because nothing reported WHICH code resolved, so a stale
    checkout looked exactly like a broken viewer. Since 2026-08-24 that is
    reported PER PROVIDER: a declared `version`, and for a provider resolved
    from a path, its checkout's short commit.

    Hermetic (review of the shim deletion): a throwaway `git init` repo, so
    the assertion is the exact sha rather than "something non-empty" — which
    would also have failed on a machine without git, where `_commit()` is
    documented to return None."""
    import shutil
    import subprocess
    from fastapi.testclient import TestClient
    from rsviewer.server.app import create_app
    if shutil.which("git") is None:
        pytest.skip("git is not on PATH; _commit() returns None by design")
    repo = tmp_path / "hermit"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "rsviewer_provider.py").write_text(
        'RSVIEWER_PROVIDER = {"name": "hermit", "version": "9.9.9", '
        '"classes": {}, "capabilities": {}}\n')
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "HOME": str(tmp_path)}
    for cmd in (["git", "init", "-q"], ["git", "add", "."],
                ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x"]):
        subprocess.run(cmd, cwd=repo, check=True, env={**os.environ, **env})
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo,
                         capture_output=True, text=True, check=True).stdout.strip()
    monkeypatch.setattr(adapter, "_from_entry_points", lambda: None)
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    c = TestClient(create_app([], provider_paths=[str(repo)]))
    d = c.get("/api/config").json()["discovery"]
    rows = {p["name"]: p for p in d["providers"]}
    assert set(rows) == {"hermit"}
    assert rows["hermit"]["version"] == "9.9.9"
    assert rows["hermit"]["commit"] == sha
    assert rows["hermit"]["source"] == str(repo)
