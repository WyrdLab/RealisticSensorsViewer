"""The provider seam: a repo brings ITSELF, rsviewer names nobody.

The providers amendment / the 2026-08-20 design grill (plan
kept in the archive; the contract is `docs/contracts/provider-declaration.md`). These pin the
convention, the two stream classes, extension routing and — the part that
matters most — that a broken provider degrades ITSELF and never the viewer.
"""
import textwrap

import pytest

from rsviewer import adapter
from rsviewer import providers as P

_STATE = ("_configured", "_done", "_added", "_errors", "_loaded_files",
          "_commit_cache")


@pytest.fixture(autouse=True)
def restore_adapter_state():
    saved = {k: getattr(adapter, k) for k in _STATE}
    probe = dict(adapter._probe)
    yield
    for k, v in saved.items():
        setattr(adapter, k, v)
    # 2026-08-24 (review of the shim deletion): re-adding the Provider
    # objects seen at setup resurrects DEAD ones -- a test's configure()
    # strips the sys.path entry a real checkout's lazy imports stand on, so
    # a restored rsforge registers fine and raises on first use. Passed only
    # by test order. Re-resolve instead, as test_discovery_optional does.
    adapter._registry.clear()
    adapter._loaded_files = set()
    adapter._done = False
    adapter._errors = []
    adapter._probe.clear()
    adapter._probe.update(probe)


def _repo(root, body: str):
    """A checkout that declares itself the way any provider repo would."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "rsviewer_provider.py").write_text(textwrap.dedent(body))
    return root


CONT = '''
    import numpy as np

    class Source:
        width, height = 4, 3
        t_start, t_end, count = 0.0, 1.0, 2
        def slice(self, t0, t1):
            return np.zeros((0, 4))

    def open_events(path, cache_dir, progress=None, should_abort=None):
        return Source()

    RSVIEWER_PROVIDER = {
        "name": "%s",
        "classes": {"continuous": {"extensions": [".raw"],
                                   "open": open_events}},
    }
'''


def test_a_configured_repo_declaring_itself_is_resolved(tmp_path):
    """The convention IS the contract: no name, no entry in rsviewer."""
    _repo(tmp_path / "someones-repo", CONT % "someones-repo")
    adapter.configure([str(tmp_path / "someones-repo")])
    names = [p.name for p in adapter.providers()]
    assert "someones-repo" in names
    p = adapter.provider_for(P.CONTINUOUS, ".raw")
    assert p is not None and p.name == "someones-repo"
    assert adapter.extensions_for(P.CONTINUOUS) == (".raw",)


def test_a_configured_path_with_no_provider_is_a_hard_error(tmp_path):
    """R7 generalized: a configured path is a REQUEST, and a typo must not
    look like 'no providers installed'."""
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError) as e:
        adapter.configure([str(tmp_path / "empty")])
    assert str(tmp_path / "empty") in str(e.value)
    assert "rsviewer_provider.py" in str(e.value)


def test_a_malformed_declaration_degrades_itself_not_the_viewer(tmp_path):
    """The adapter-capabilities amendment's independent degradation, per provider now."""
    _repo(tmp_path / "bad", '''
        RSVIEWER_PROVIDER = {"name": "bad",
                             "classes": {"continuous": {"extensions": [".x"]}}}
    ''')
    adapter.configure([str(tmp_path / "bad")])          # must NOT raise
    assert "bad" not in [p.name for p in adapter.providers()]
    assert any("needs a callable 'open'" in e
               for e in adapter.provider_errors())


def test_a_declaration_that_raises_on_import_degrades_itself(tmp_path):
    """A provider that explodes at import time is reported, not fatal — the
    viewer must still start and still load bare streams."""
    _repo(tmp_path / "boom", '''
        raise RuntimeError("provider exploded")
        RSVIEWER_PROVIDER = {"name": "boom", "classes": {}}
    ''')
    adapter.configure([str(tmp_path / "boom")])
    assert "boom" not in [p.name for p in adapter.providers()]
    assert any("provider exploded" in e for e in adapter.provider_errors())


def test_resolution_order_is_precedence_order(tmp_path):
    """First match wins, and the roots are searched in the order the record
    sets: a configured REQUEST beats a sibling GUESS at the same extension."""
    _repo(tmp_path / "first", CONT % "first")
    _repo(tmp_path / "second", CONT % "second")
    adapter.configure([str(tmp_path / "first"), str(tmp_path / "second")])
    assert adapter.provider_for(P.CONTINUOUS, ".raw").name == "first"
    adapter.configure([str(tmp_path / "second"), str(tmp_path / "first")])
    assert adapter.provider_for(P.CONTINUOUS, ".raw").name == "second"


def test_frame_per_file_routes_by_extension(tmp_path):
    """load_events picks the provider CLAIMING the extension (P4) — the
    routing that replaces one hard-coded branch."""
    _repo(tmp_path / "csvp", '''
        def decode(path, **kw):
            return ("decoded", str(path))

        RSVIEWER_PROVIDER = {
            "name": "csvp",
            "classes": {"frame_per_file": {"extensions": [".weird"],
                                           "decode": decode}},
        }
    ''')
    adapter.configure([str(tmp_path / "csvp")])
    assert adapter.load_events(tmp_path / "f.weird")[0] == "decoded"
    with pytest.raises(adapter.DiscoveryUnavailable) as e:
        adapter.load_events(tmp_path / "f.unclaimed")
    assert "--provider-path" in str(e.value)


def test_extensions_are_case_insensitive_and_deduped():
    p = P.validate({"name": "n", "classes": {"continuous": {
        "extensions": [".RAW", ".raw", ".Npy"], "open": len}}}, source="t")
    assert p.extensions(P.CONTINUOUS) == (".raw", ".npy")


def test_an_unknown_stream_class_is_refused_by_name():
    """A provider inventing a third class must fail LOUD at declaration, not
    silently never route (P4: two classes, forever)."""
    with pytest.raises(P.ProviderError) as e:
        P.validate({"name": "n", "classes": {"streaming": {"open": len}}},
                   source="t")
    assert "unknown stream class" in str(e.value)


def test_a_class_claiming_no_extensions_is_refused():
    """Nothing would ever route to it — a silent no-op is the worst outcome."""
    with pytest.raises(P.ProviderError) as e:
        P.validate({"name": "n", "classes": {"continuous": {"open": len}}},
                   source="t")
    assert "claims no extensions" in str(e.value)


# --- discovery: a group's streams may live ANYWHERE (2026-08-21) -------------

DISCOVERY = '''
    import pathlib

    ROOT = pathlib.Path(__file__).resolve().parent

    def discover(path, progress=None):
        """The dvs-nav shape: you opened a capture, its derived streams live
        in a parallel tree, and nothing was ever written into the capture."""
        p = pathlib.Path(path)
        out = ROOT / "analysis" / p.name
        if not out.is_dir():
            return []
        return [{
            "path": str(p),
            "label": "lodestar " + p.name,
            "kind": "dvs",
            "streams": [
                {"path": str(out / "03_solver_input"), "role": "raw",
                 "label": "solver input", "order": 2},
                {"path": str(out / "00_raw_accumulation"), "role": "raw",
                 "label": "raw accumulation", "order": 1},
            ],
        }]

    RSVIEWER_PROVIDER = {"name": "synth-disc",
                         "capabilities": {"discovery": discover}}
'''


def _png(p, n):
    import numpy as np
    from PIL import Image
    p.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        Image.fromarray(np.zeros((4, 4), dtype=np.uint8)).save(
            p / f"{i:06d}.png")


def test_a_discovery_group_may_name_streams_outside_the_folder_opened(tmp_path):
    """The whole point: a producer whose derived streams sit in a parallel
    tree can answer "you opened this capture, here is everything about it"
    without writing into the capture."""
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    root = _repo(tmp_path / "prod", DISCOVERY)
    cap = tmp_path / "captures" / "2026-07-30T22-21-18"
    cap.mkdir(parents=True)
    (cap / "events.raw").write_bytes(b"not decoded here")
    _png(tmp_path / "prod" / "analysis" / cap.name / "00_raw_accumulation", 3)
    _png(tmp_path / "prod" / "analysis" / cap.name / "03_solver_input", 3)

    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    d = c.get("/api/session").json()
    names = [s["name"] for s in d["streams"]]
    assert names == ["raw accumulation", "solver input"], names   # `order` held
    assert all(s["kind"] == "dvs" for s in d["streams"])
    assert all(s["error"] is None for s in d["streams"])
    assert [s["frames"] for s in d["streams"]] == [3, 3]
    # nothing was written beside the data
    assert sorted(p.name for p in cap.iterdir()) == ["events.raw"]
    # the group is reported, and says WHICH provider answered
    assert d["sensors"][0]["label" if "label" in d["sensors"][0] else "actor"] \
        == "lodestar " + cap.name
    assert d["sensors"][0]["source"] == "synth-disc"


def test_a_group_naming_no_streams_still_scans_subdirs(tmp_path):
    """Backward compatible by construction: every rsforge capture has always
    meant "my streams are my immediate subdirectories", and omitting the key
    keeps exactly that."""
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    body = '''
        import pathlib
        def discover(path, progress=None):
            return [{"path": str(path), "label": "plain", "kind": None}]
        RSVIEWER_PROVIDER = {"name": "synth-plain",
                             "capabilities": {"discovery": discover}}
    '''
    root = _repo(tmp_path / "plain", body)
    cap = tmp_path / "cap"
    _png(cap / "rgb", 2)
    _png(cap / "depth", 2)
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    d = c.get("/api/session").json()
    assert sorted(s["name"] for s in d["streams"]) == ["depth", "rgb"]


def test_every_provider_is_asked_not_just_the_first(tmp_path):
    """Two producers can know different things about one folder. First-match
    would hide one of them."""
    from rsviewer import adapter

    def body(name, label):
        return f'''
            def discover(path, progress=None):
                return [{{"path": str(path) + "/{name}", "label": "{label}"}}]
            RSVIEWER_PROVIDER = {{"name": "{name}",
                                 "capabilities": {{"discovery": discover}}}}
        '''
    a = _repo(tmp_path / "a", body("aaa", "from A"))
    b = _repo(tmp_path / "b", body("bbb", "from B"))
    adapter.configure([str(a), str(b)])
    got = adapter.discover(str(tmp_path))
    assert sorted(g["label"] for g in got) == ["from A", "from B"]


def test_a_discovery_provider_that_raises_degrades_itself(tmp_path):
    """The adapter-capabilities amendment's rule, per provider: one bad answer must not blind the
    viewer to the good one."""
    from rsviewer import adapter

    good = _repo(tmp_path / "good", '''
        def discover(path, progress=None):
            return [{"path": str(path), "label": "fine"}]
        RSVIEWER_PROVIDER = {"name": "good",
                             "capabilities": {"discovery": discover}}
    ''')
    bad = _repo(tmp_path / "bad", '''
        def discover(path, progress=None):
            raise RuntimeError("discovery exploded")
        RSVIEWER_PROVIDER = {"name": "bad",
                             "capabilities": {"discovery": discover}}
    ''')
    adapter.configure([str(bad), str(good)])
    got = adapter.discover(str(tmp_path))
    assert [g["label"] for g in got] == ["fine"]
    assert any("discovery exploded" in e for e in adapter.provider_errors())


# --- stems: the producer names its files, so it may name its rule too --------

STEMS = '''
    import pathlib

    ROOT = pathlib.Path(__file__).resolve().parent

    def discover(path, progress=None):
        out = ROOT / "analysis"
        if not out.is_dir():
            return []
        return [{"path": str(path), "label": "grp", "kind": None, "streams": [
            {"path": str(out / "iso"),      "role": "a", "stems": "ordinal"},
            {"path": str(out / "prefixed"), "role": "b", "stems": "trailing"},
            {"path": str(out / "awkward"),  "role": "c",
             "stems": "frame_{n}_of_1200.png"},
        ]}]

    RSVIEWER_PROVIDER = {"name": "synth-stems",
                         "capabilities": {"discovery": discover}}
'''


def test_a_producer_may_declare_how_its_filenames_carry_the_number(tmp_path):
    """Three naming shapes that the default purely-numeric rule would drop
    entirely — the restriction the `stems` field exists to lift."""
    import numpy as np
    from PIL import Image
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    root = _repo(tmp_path / "prod", STEMS)
    names = {
        "iso": ["2026-07-30T22-21-18.png", "2026-07-30T22-22-05.png",
                "2026-07-30T22-23-40.png"],
        "prefixed": ["frame_000007.png", "frame_000008.png"],
        "awkward": ["frame_0001_of_1200.png", "frame_0002_of_1200.png"],
    }
    for sub, files in names.items():
        d = tmp_path / "prod" / "analysis" / sub
        d.mkdir(parents=True)
        for f in files:
            Image.fromarray(np.zeros((4, 4), dtype=np.uint8)).save(d / f)
    cap = tmp_path / "cap"
    cap.mkdir()

    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    got = {s["role"]: s for s in c.get("/api/session").json()["streams"]}
    assert [s["error"] for s in got.values()] == [None, None, None]
    # ordinal: three ISO names that carry no frame number at all -> 0,1,2
    assert got["a"]["keys_runs"] == [[0, 2]]
    # trailing: the number at the end of the stem is the key
    assert got["b"]["keys_runs"] == [[7, 8]]
    # template: `trailing` would have keyed ALL of these on 1200
    assert got["c"]["keys_runs"] == [[1, 2]]


def test_the_default_rule_is_unchanged(tmp_path):
    """Omitting `stems` keeps purely-numeric stems — the capture contract's
    rule, and what every existing stream relies on."""
    from rsviewer.core.streams import index_stream
    d = tmp_path / "s"
    d.mkdir()
    for n in ("000001.png", "frame_000002.png", "whatever.png"):
        (d / n).write_bytes(b"x")
    assert sorted(index_stream(d, strict=True).index) == [1]
    assert sorted(index_stream(d, stems="numeric").index) == [1]
    assert sorted(index_stream(d, stems="trailing").index) == [1, 2]
    assert sorted(index_stream(d, stems="ordinal").index) == [0, 1, 2]


def test_a_nonsense_stems_rule_fails_at_declaration_naming_the_provider(tmp_path):
    """Discovered at hydration it would be an empty stream with no cause."""
    from rsviewer import adapter

    root = _repo(tmp_path / "bad", '''
        def discover(path, progress=None):
            return [{"path": str(path), "streams": [
                {"path": str(path) + "/x", "role": "a", "stems": "whatever"}]}]
        RSVIEWER_PROVIDER = {"name": "bad-stems",
                             "capabilities": {"discovery": discover}}
    ''')
    adapter.configure([str(root)])
    assert adapter.discover(str(tmp_path)) == []
    assert any("bad-stems" in e and "stems must be" in e
               for e in adapter.provider_errors())


# --- a role that expects events, pointed at already-rendered images ----------
# dvs-nav open notes -1, 2026-08-24: declaring a folder of PNGs under `raw`
# failed every frame with the event-capability message, which blames the
# provider. The 422 must name the ROLE and the fix (`raw_colorized`).

_ROLES = '''
    import pathlib

    ROOT = pathlib.Path(__file__).resolve().parent

    def discover(path, progress=None):
        out = ROOT / "frames"
        if not out.is_dir():
            return []
        return [{"path": str(path), "label": "grp", "kind": "dvs", "streams": [
            {"path": str(out), "role": "%s"}]}]

    RSVIEWER_PROVIDER = {"name": "synth-roles",
                         "capabilities": {"discovery": discover}}
'''

# the same declaration, plus an explicit CLAIM on .png as an event file:
# a claim wins over the viewer's "this is an image" guess (contract §3).
_ROLES_CLAIMING_PNG = '''
    import pathlib

    ROOT = pathlib.Path(__file__).resolve().parent

    class Batch:
        width, height = 4, 3
        x, y, p = [0, 1], [0, 2], [1, 0]

    def decode(path, **kw):
        return Batch()

    def discover(path, progress=None):
        out = ROOT / "frames"
        if not out.is_dir():
            return []
        return [{"path": str(path), "label": "grp", "kind": "dvs", "streams": [
            {"path": str(out), "role": "raw"}]}]

    RSVIEWER_PROVIDER = {
        "name": "synth-png-events",
        "capabilities": {"discovery": discover},
        "classes": {"frame_per_file": {"extensions": [".png"],
                                       "decode": decode}},
    }
'''


def _png_stream(tmp_path, body):
    """A provider repo declaring one stream over two tiny real PNGs."""
    import numpy as np
    from PIL import Image

    root = _repo(tmp_path / "prod", body)
    frames = root / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    for n in ("000001.png", "000002.png"):
        Image.fromarray(np.zeros((4, 4), dtype=np.uint8)).save(frames / n)
    cap = tmp_path / "cap"
    cap.mkdir()
    return root, cap


def test_a_role_wanting_events_over_images_says_so(tmp_path):
    """The 422 names the role and the declaration that fixes it — never the
    provider, which is not what is wrong here."""
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    root, cap = _png_stream(tmp_path, _ROLES % "raw")
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    s = next(s for s in c.get("/api/session").json()["streams"]
             if s["role"] == "raw")
    r = c.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 422
    reason = r.json()["detail"]["reason"]
    assert "'raw'" in reason and "raw_colorized" in reason
    assert "needs a provider" not in reason
    # W2's latch: the reason is on the stream too, so the row explains itself
    again = next(x for x in c.get("/api/session").json()["streams"]
                 if x["id"] == s["id"])
    assert again["error"] == reason


def test_the_same_images_under_raw_colorized_serve(tmp_path):
    """Control: the fix the message names actually works."""
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    root, cap = _png_stream(tmp_path, _ROLES % "raw_colorized")
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    s = next(s for s in c.get("/api/session").json()["streams"]
             if s["role"] == "raw_colorized")
    assert c.get(f"/api/frame/{s['id']}/1").status_code == 200


def test_a_providers_claim_on_png_beats_the_image_guess(tmp_path, monkeypatch):
    """Recognition is by CLAIM, never by guessing (provider contract §3): a
    provider that declares .png a frame-per-file event file gets to decode it,
    and the role-mismatch check must not pre-empt that.

    Hiding the siblings proves the second half of the rule too: until
    2026-08-24 the server gated event decoding on `events_available()` — "is
    a frame-per-file decoder next door" — so a third-party provider's claim
    was honoured only when that neighbour happened to be there. With the gate
    per-EXTENSION, an absent neighbour is irrelevant.
    """
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    # no siblings: nobody but this test's provider is resolvable
    monkeypatch.setattr(adapter, "_sibling_roots", lambda: [])
    root, cap = _png_stream(tmp_path, _ROLES_CLAIMING_PNG)
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    # the premise, stated: nobody claims the neighbour's extensions
    assert adapter.provider_for("frame_per_file", ".csv") is None
    s = next(s for s in c.get("/api/session").json()["streams"]
             if s["role"] == "raw")
    r = c.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 200, r.json()


def test_treat_as_dvs_over_images_names_the_override(tmp_path):
    """The other way in: no declaration at all, a `treat as dvs` override maps
    the stream to role 'raw'. The user cannot re-declare a role here, so the
    message points at the override instead."""
    from fastapi.testclient import TestClient

    from rsviewer.server.app import create_app

    root, cap = _png_stream(tmp_path, _ROLES % "frames")
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    s = next(s for s in c.get("/api/session").json()["streams"]
             if s["role"] == "frames")
    assert c.get(f"/api/frame/{s['id']}/1").status_code == 200   # before
    assert c.patch(f"/api/streams/{s['id']}",
                   json={"kind_override": "dvs"}).status_code == 200
    r = c.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 422
    reason = r.json()["detail"]["reason"]
    assert "'raw'" in reason and "needs a provider" not in reason
    # and the fix the message names must actually clear the row: the next
    # frame after the reset is a CACHE HIT, so nothing in _array would.
    assert c.patch(f"/api/streams/{s['id']}",
                   json={"kind_override": None}).status_code == 200
    assert c.get(f"/api/frame/{s['id']}/1").status_code == 200
    assert next(x for x in c.get("/api/session").json()["streams"]
                if x["id"] == s["id"])["error"] is None
