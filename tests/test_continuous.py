"""The continuous stream class, end to end (the providers amendment / P4-P8,
P12).

A file that SPANS time rather than holding one frame — the native shape of
real DVS hardware. Exercised against a SYNTHETIC provider written here, never
a real capture (AGENTS.md rule 3), in both forms a provider can take: one that
can only decode whole files (where every decoder starts) and one that can seek.
"""
import io
import textwrap
import time

import numpy as np
import pytest
from PIL import Image
from fastapi.testclient import TestClient

from rsviewer import adapter
from rsviewer.server.app import create_app
from rsviewer.server.export import run_export
from tests.conftest import LEAVES

_STATE = ("_configured", "_done", "_added", "_errors", "_loaded_files",
          "_commit_cache")

W, H = 8, 6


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


_COMMON = '''
    import numpy as np

    W, H = 8, 6

    class _Batch:
        def __init__(self, a):
            self.x, self.y, self.t, self.p = a[:, 0], a[:, 1], a[:, 2], a[:, 3]
            self.width, self.height = W, H

    def _read(path):
        return np.loadtxt(str(path), delimiter=",", ndmin=2)
'''

LOAD_ALL = _COMMON + '''
    def load_all(path):
        return _Batch(_read(path))

    RSVIEWER_PROVIDER = {
        "name": "synth-whole",
        "classes": {"continuous": {"extensions": [".evsyn"],
                                   "load_all": load_all, "kind": "dvs"}},
    }
'''

SEEKING = _COMMON + '''
    OPENED = []

    class _Source:
        def __init__(self, path, cache_dir):
            self._a = _read(path)
            self.width, self.height = W, H
            self.t_start = float(self._a[:, 2].min())
            self.t_end = float(self._a[:, 2].max())
            self.count = int(self._a.shape[0])
            OPENED.append(cache_dir)

        def slice(self, t0, t1):
            a = self._a
            return _Batch(a[(a[:, 2] >= t0) & (a[:, 2] < t1)])

    def open_events(path, cache_dir, progress=None, should_abort=None):
        return _Source(path, cache_dir)

    RSVIEWER_PROVIDER = {
        "name": "synth-seek",
        "classes": {"continuous": {"extensions": [".evsyn"],
                                   "open": open_events, "kind": "dvs"}},
    }
'''


def _provider(tmp_path, body, name="prov"):
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "rsviewer_provider.py").write_text(textwrap.dedent(body))
    return root


def _capture(tmp_path, n=50, step=0.01, t0=0.005):
    """One time-spanning file: n events, one every `step` seconds."""
    d = tmp_path / "recording"
    d.mkdir(parents=True, exist_ok=True)
    rows = [(i % W, (i // W) % H, t0 + i * step, i % 2) for i in range(n)]
    (d / "events.evsyn").write_text(
        "\n".join(f"{x},{y},{t:.6f},{p}" for x, y, t, p in rows))
    return d


def _app(tmp_path, provider_body, **kw):
    """create_app() runs configure() itself, so the provider path goes THROUGH
    it — configuring the adapter beforehand would simply be undone."""
    root = _provider(tmp_path, provider_body)
    cap = _capture(tmp_path, **kw)
    return TestClient(create_app([str(cap)],
                                 provider_paths=[str(root)])), cap


def _stream(c):
    d = c.get("/api/session").json()
    assert len(d["streams"]) == 1, d["streams"]
    return d["streams"][0]


# --- the shape ---------------------------------------------------------------

def test_a_folder_that_used_to_be_no_frame_files_now_loads(tmp_path):
    """Before the continuous class this folder raised "no frame files" and
    died there — one file spanning 40 s looked like a broken frame folder."""
    c, _ = _app(tmp_path, LOAD_ALL)
    s = _stream(c)
    assert s["name"] == "events"
    assert s["error"] is None
    assert s["frames"] > 1


def test_many_keys_point_at_one_file_and_the_timeline_is_ordinary(tmp_path):
    """P6: the whole trick. Timeline, scrubber and coverage bands need no
    knowledge of the class because a continuous stream presents as the same
    dict[int, Path]."""
    c, _ = _app(tmp_path, LOAD_ALL)
    s = _stream(c)
    # 50 events one per 10 ms => span 0.49 s; default window 33.3 ms => 15
    assert s["frames"] == 15
    keys = c.get("/api/timeline").json()["keys"]
    assert keys == list(range(15))


def test_a_provider_kind_hint_sets_the_profile_but_treat_as_still_wins(tmp_path):
    """Grill Q4: a hint may set the DEFAULT; the user's choice overrides."""
    c, _ = _app(tmp_path, LOAD_ALL)
    s = _stream(c)
    assert s["kind"] == "dvs"
    assert s["semantics"]["controls"] == "polarity"
    r = c.patch(f"/api/streams/{s['id']}", json={"kind_override": "depth"})
    assert r.status_code == 200
    assert _stream(c)["semantics"]["controls"] != "polarity"


# --- the windows are real ----------------------------------------------------

def test_each_window_rasterizes_only_its_own_events(tmp_path):
    """The point of the class: frame k shows what happened in window k."""
    c, _ = _app(tmp_path, LOAD_ALL)
    s = _stream(c)
    imgs = []
    for k in (0, 7, 14):
        r = c.get(f"/api/frame/{s['id']}/{k}")
        assert r.status_code == 200, r.text
        img = Image.open(io.BytesIO(r.content))
        assert img.size == (W, H)
        imgs.append(np.asarray(img.convert("RGB")))
    assert not np.array_equal(imgs[0], imgs[1])
    assert not np.array_equal(imgs[1], imgs[2])


def test_changing_the_window_reindexes_and_never_serves_stale_pixels(tmp_path):
    """P7 + feedback wave 4 c3: the window changes how many frames EXIST, so it is a
    re-index; and it joins the cache key, or frame 0 at 100 ms would be served
    the 33 ms pixels still sitting under the old key."""
    c, _ = _app(tmp_path, LOAD_ALL)
    s = _stream(c)
    before = c.get(f"/api/frame/{s['id']}/0").content
    assert c.patch(f"/api/streams/{s['id']}",
                   json={"window": 0.1}).status_code == 200
    after = c.get(f"/api/frame/{s['id']}/0").content
    assert _stream(c)["frames"] == 5             # 0.49 s / 0.1 s
    assert after != before, "stale pixels served under a changed window"


def test_a_window_must_be_a_positive_number(tmp_path):
    c, _ = _app(tmp_path, LOAD_ALL)
    sid = _stream(c)["id"]
    for bad in (0, -1, "wide", True, None):
        assert c.patch(f"/api/streams/{sid}",
                       json={"window": bad}).status_code == 400


def test_a_window_patch_refused_on_another_field_leaves_the_stream_alone(
        tmp_path):
    """A PATCH is all or nothing: one that 400s on a later field must not
    re-index the stream on the way. It did (15 -> 5 frames) while the window
    was applied before the other fields were validated."""
    c, _ = _app(tmp_path, LOAD_ALL)
    sid = _stream(c)["id"]
    r = c.patch(f"/api/streams/{sid}",
                json={"window": 0.1, "cmap": "no-such-cmap"})
    assert r.status_code == 400
    assert _stream(c)["frames"] == 15
    assert c.get("/api/timeline").json()["keys"] == list(range(15))


# --- the seeking provider ----------------------------------------------------

def test_a_seeking_provider_reports_its_span_at_hydration(tmp_path):
    """P5: open() carries span + geometry, so the timeline is right before a
    single frame has been drawn."""
    c, _ = _app(tmp_path, SEEKING)
    s = _stream(c)
    assert s["frames"] == 15
    r = c.get(f"/api/frame/{s['id']}/3")
    assert r.status_code == 200
    assert Image.open(io.BytesIO(r.content)).size == (W, H)


def test_a_provider_may_write_only_into_the_cache_dir_we_hand_it(tmp_path):
    """P10: 'never write into a capture' is a property of the INTERFACE."""
    root = _provider(tmp_path, SEEKING)
    cap = _capture(tmp_path)
    cfg = tmp_path / "cfg"
    c = TestClient(create_app([str(cap)], config_dir=str(cfg),
                              provider_paths=[str(root)]))
    assert c.get(f"/api/frame/{_stream(c)['id']}/0").status_code == 200
    assert (cfg / "srccache").is_dir()
    # nothing landed beside the data
    assert sorted(p.name for p in cap.iterdir()) == ["events.evsyn"]


# --- degradation (P12) -------------------------------------------------------

def test_a_file_too_big_for_the_share_says_it_needs_a_seeking_provider(tmp_path):
    """The whole-file path CANNOT be made safe for large files — load_all is
    the provider's function and returns a finished array, so there is nothing
    to abort mid-flight. A conservative pre-gate names the limit and the fix
    instead of thrashing invisibly."""
    root = _provider(tmp_path, LOAD_ALL)
    cap = _capture(tmp_path)
    # a 1 KB budget: the sources share cannot hold a 6x-expanded file
    c = TestClient(create_app([str(cap)], ram_budget_bytes=1024,
                              provider_paths=[str(root)]))
    s = _stream(c)
    r = c.get(f"/api/frame/{s['id']}/0")
    assert r.status_code == 422
    assert "needs a provider that can seek" in r.json()["detail"]["reason"]
    assert c.get("/api/session").json()["streams"][0]["error"]


def test_no_provider_at_all_leaves_the_folder_alone(tmp_path):
    """Degradation, not failure: with nothing claiming .evsyn the folder is
    just a folder with no frames — the pre-class behaviour, unchanged."""
    cap = _capture(tmp_path)
    with pytest.raises(ValueError):
        create_app([str(cap)])


EMPTY_DECLARED = _COMMON + '''
    def load_all(path):
        return _Batch(np.zeros((0, 4)))

    RSVIEWER_PROVIDER = {
        "name": "synth-empty",
        "classes": {"continuous": {"extensions": [".evsyn"],
                                   "load_all": load_all, "kind": "dvs"}},
    }
'''


def test_an_empty_file_with_a_declared_size_renders_a_blank_frame(tmp_path):
    """The provider's declared resolution wins over the events', so a file
    with no events still has one. Every frame used to 422 "no events —
    resolution unknown" here; the frame-per-file class already drew a blank
    plane for an empty file with a declared size, and now both do."""
    c, _ = _app(tmp_path, EMPTY_DECLARED)
    s = _stream(c)
    r = c.get(f"/api/frame/{s['id']}/0")
    assert r.status_code == 200, r.text
    img = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))
    assert img.shape[:2] == (H, W)
    assert len(np.unique(img.reshape(-1, 3), axis=0)) == 1    # blank


# --- open-folder (D17 / M1) --------------------------------------------------

def test_open_folder_without_a_frame_reveals_the_recordings_folder(tmp_path):
    """Open in -> Containing folder: a continuous stream's path is its source
    FILE, and without a frame at the key that file used to be handed to the
    file manager. The endpoint reveals a folder, so it reveals the file's."""
    c, cap = _app(tmp_path, LOAD_ALL)
    sid = _stream(c)["id"]
    got = []
    c.app.state.assume_local = True
    c.app.state.launcher = got.append
    r = c.post("/api/open-folder", json={"sid": sid})
    assert r.status_code == 200
    assert r.json()["path"] == str(cap)
    assert len(got) == 1 and got[0][-1].endswith(cap.name)


# --- export (P6) -------------------------------------------------------------

def test_raw_export_copies_the_time_spanning_source_once(tmp_path):
    """Many keys, one file: copying per key would write the same source N
    times into a single colliding name."""
    c, cap = _app(tmp_path, LOAD_ALL)
    # Synchronous, as in test_levels.py (0345814): the files are read right
    # after POST /api/export returns, and the app's default runner writes them
    # on a background thread. The loop this replaced polled for a "finished"
    # key ExportJob.status() never returns, so it never waited at all.
    c.app.state.export_runner = run_export
    s = _stream(c)
    dest = tmp_path / "out"
    r = c.post("/api/export", json={"dest": str(dest), "format": "raw",
                                    "streams": [s["id"]],
                                    "from_key": 0, "to_key": 14})
    assert r.status_code in (200, 202), r.text
    written = sorted(p.name for p in dest.rglob("*") if p.is_file())
    assert written == ["events.evsyn"], written
    # The file list alone cannot tell one copy from fifteen onto one name.
    st = c.get("/api/export/status").json()
    assert (st["status"], st["done"], st["outputs"]) == ("done", 15, 1), st


# --- progressive load (P8, P11) ----------------------------------------------

COUNTING = _COMMON + '''
    import pathlib

    LOG = pathlib.Path(__file__).parent / "opens.log"

    class _Source:
        def __init__(self, path, cache_dir, progress, should_abort):
            with LOG.open("a") as fh:
                fh.write("open\\n")
            self._a = _read(path)
            self.width, self.height = W, H
            self.t_start = float(self._a[:, 2].min())
            self.t_end = float(self._a[:, 2].max())
            self.count = int(self._a.shape[0])
            for i in range(1, 4):               # a sweep that reports and can abort
                if progress:
                    progress(i * 10)
                if should_abort and should_abort():
                    raise _Abort()

        def slice(self, t0, t1):
            a = self._a
            return _Batch(a[(a[:, 2] >= t0) & (a[:, 2] < t1)])

    class _Abort(Exception):
        pass

    def open_events(path, cache_dir, progress=None, should_abort=None):
        return _Source(path, cache_dir, progress, should_abort)

    RSVIEWER_PROVIDER = {
        "name": "synth-count",
        "classes": {"continuous": {"extensions": [".evsyn"],
                                   "open": open_events, "kind": "dvs"}},
    }
'''

GROWING = _COMMON + '''
    class _Source:
        """A provider that cannot report t_end cheaply: it sweeps, and the
        span it admits to grows each time it is asked."""
        def __init__(self, path):
            self._a = _read(path)
            self.width, self.height = W, H
            self.t_start = float(self._a[:, 2].min())
            self._full = float(self._a[:, 2].max())
            self._seen = self.t_start + 0.05
            self.count = 0
            self.sweeping = True

        @property
        def t_end(self):
            if self._seen >= self._full:
                self.sweeping = False
                return self._full
            self._seen = min(self._full, self._seen + 0.05)
            return self._seen

        def slice(self, t0, t1):
            a = self._a
            return _Batch(a[(a[:, 2] >= t0) & (a[:, 2] < t1)])

    def open_events(path, cache_dir, progress=None, should_abort=None):
        s = _Source(path)
        s.t_end_initial = None
        return s

    RSVIEWER_PROVIDER = {
        "name": "synth-grow",
        "classes": {"continuous": {"extensions": [".evsyn"],
                                   "open": open_events, "kind": "dvs"}},
    }
'''


def test_a_source_is_opened_once_not_once_per_stage(tmp_path):
    """open() can sweep a multi-GB file for 30 s. Hydration resolving the span
    and the first frame request opening again would pay that TWICE."""
    root = _provider(tmp_path, COUNTING)
    c, _ = None, None
    cap = _capture(tmp_path)
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    s = _stream(c)
    for k in (0, 1, 2):
        assert c.get(f"/api/frame/{s['id']}/{k}").status_code == 200
    assert (root / "opens.log").read_text().count("open") == 1



def test_adding_a_folder_that_is_already_loaded_opens_nothing_again(tmp_path):
    """The stream is already in the session, so a re-add must not hydrate a
    second copy of it: that copy opened the file again (a sweep can take
    30 s) and its cleanup dropped the LIVE stream's handle, so the next
    frame opened it a third time."""
    root = _provider(tmp_path, COUNTING)
    cap = _capture(tmp_path)
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    s = _stream(c)
    assert c.get(f"/api/frame/{s['id']}/0").status_code == 200
    assert c.post("/api/folders", json={"path": str(cap)}).status_code == 200
    assert _stream(c)["id"] == s["id"]
    for k in (0, 10):                         # cached, then a new window
        assert c.get(f"/api/frame/{s['id']}/{k}").status_code == 200
    assert (root / "opens.log").read_text().count("open") == 1

def test_a_provisional_span_grows_instead_of_blocking(tmp_path):
    """P8's fallback: a provider that cannot report t_end cheaply gets a
    timeline that GROWS as its sweep proceeds, marked provisional — not one
    that blocks, and not a partial span presented as final."""
    root = _provider(tmp_path, GROWING)
    cap = _capture(tmp_path)
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    seen = []
    for _ in range(8):
        s = _stream(c)
        seen.append(s["frames"])
    assert seen[0] < seen[-1], f"timeline never grew: {seen}"
    assert seen == sorted(seen), f"timeline went backwards: {seen}"
    assert _stream(c)["continuous"]["provisional"] is False   # sweep finished


def test_the_descriptor_carries_the_window_and_span(tmp_path):
    c, _ = _app(tmp_path, LOAD_ALL)
    cont = _stream(c)["continuous"]
    assert cont["window"] == pytest.approx(0.0333)
    assert cont["t_end"] > cont["t_start"]
    assert cont["provisional"] is False


# --- the window at load time (P7) --------------------------------------------

def test_the_window_can_be_set_at_load_and_defaults_to_30fps(tmp_path):
    root = _provider(tmp_path, LOAD_ALL)
    cap = _capture(tmp_path)
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)]))
    assert _stream(c)["continuous"]["window"] == pytest.approx(0.0333)
    assert _stream(c)["frames"] == 15
    c = TestClient(create_app([str(cap)], provider_paths=[str(root)],
                              window=0.1))
    assert _stream(c)["frames"] == 5


def test_a_nonsense_window_is_refused_before_anything_loads(tmp_path):
    """Spec §8: usage errors are loud, and loud BEFORE serving."""
    from rsviewer.loading import normalize_window
    for bad in (-1, 0, float("nan"), float("inf"), True, "wide"):
        with pytest.raises(ValueError):
            normalize_window(bad)
    assert normalize_window(None) is None
    assert normalize_window(0.05) == 0.05


def test_adding_a_folder_carries_its_window(tmp_path):
    root = _provider(tmp_path, LOAD_ALL)
    cap = _capture(tmp_path)
    c = TestClient(create_app([], provider_paths=[str(root)]))
    assert c.post("/api/folders",
                  json={"path": str(cap), "window": -1}).status_code == 400
    r = c.post("/api/folders", json={"path": str(cap), "window": 0.1})
    assert r.status_code == 200, r.text
    assert _stream(c)["frames"] == 5


# --- a recording re-recorded at the same path --------------------------------

def _rerecord(cap):
    """The RS runner clears nothing: a new recording lands at the same path,
    with a longer span and different events (120 events, one per 30 ms)."""
    rows = [(W - 1 - i % W, H - 1 - (i // W) % H, 0.002 + i * 0.03, 1 - i % 2)
            for i in range(120)]
    (cap / "events.evsyn").write_text(
        "\n".join(f"{x},{y},{t:.6f},{p}" for x, y, t, p in rows))


@pytest.mark.parametrize("drop", LEAVES)
@pytest.mark.parametrize("body", [LOAD_ALL, SEEKING],
                         ids=["load-all", "seeking"])
def test_a_reloaded_recording_reads_the_file_as_it_is_now(tmp_path, body,
                                                          drop):
    """The decoded file (load_all) and the open handle (seeking) are kept
    per stream, and the stream id is the path: a reload must open the new
    recording, so its timeline and its frames are what a fresh process
    shows."""
    c, cap = _app(tmp_path, body)
    assert _stream(c)["frames"] == 15
    _rerecord(cap)
    drop(c, cap)
    assert c.post("/api/folders", json={"path": str(cap)}).status_code == 200
    s = _stream(c)
    fresh = TestClient(create_app([str(cap)],
                                  provider_paths=[str(tmp_path / "prov")]))
    assert s["frames"] == _stream(fresh)["frames"] == 108   # 3.57 s / 33.3 ms
    assert (c.get(f"/api/frame/{s['id']}/0").content
            == fresh.get(f"/api/frame/{s['id']}/0").content)


@pytest.mark.parametrize("drop", LEAVES)
def test_unloading_a_recording_releases_its_decoded_events(tmp_path, drop):
    """A decoded file is the largest thing the viewer holds; once its stream
    is gone, the sources share the meter reads must be empty again."""
    c, cap = _app(tmp_path, LOAD_ALL)
    sid = _stream(c)["id"]
    assert c.get(f"/api/frame/{sid}/0").status_code == 200
    sources = c.get("/api/session").json()["ram"]["shares"]["sources"]
    assert sources["items"] == 1 and sources["used"] > 0
    drop(c, cap)
    sources = c.get("/api/session").json()["ram"]["shares"]["sources"]
    assert sources["items"] == 0 and sources["used"] == 0


# a load_all provider that holds its decode until the test says go: the file
# is decoded AFTER whatever the test does while it is held
HELD = LOAD_ALL.replace('''
    def load_all(path):
        return _Batch(_read(path))
''', '''
    import time

    def load_all(path):
        (path.parent / "started").write_text("")
        for _ in range(1000):
            if (path.parent / "go").exists():
                break
            time.sleep(0.01)
        return _Batch(_read(path))
''')


def test_a_clear_landing_mid_decode_releases_what_the_load_decoded(tmp_path):
    """Clearing the session while a background load is decoding a file: the
    stream already left the session with the clear, and the decode stores
    its result AFTER the clear emptied the caches. That result must not stay
    behind, holding the sources share with no stream left to show it."""
    assert HELD != LOAD_ALL
    root = _provider(tmp_path, HELD)
    cap = _capture(tmp_path)
    app = create_app([], defer_load=True, provider_paths=[str(root)])
    c = TestClient(app)
    assert c.post("/api/folders", json={"path": str(cap),
                                        "background": True}).status_code == 200
    for _ in range(1000):
        if (cap / "started").exists():
            break
        time.sleep(0.01)
    assert (cap / "started").exists()
    assert c.delete("/api/session").status_code == 200
    (cap / "go").write_text("")
    app.state.loader.wait()
    done = c.get("/api/load-status").json()["done"]
    assert "cancelled" in (done[-1]["error"] or "")
    d = c.get("/api/session").json()
    assert d["streams"] == []
    assert d["ram"]["shares"]["sources"]["items"] == 0


def test_a_clear_landing_before_the_load_stages_releases_what_it_decoded(
        tmp_path, monkeypatch):
    """The other order: the clear lands before the in-flight path has staged
    anything, so the load adds its streams to the EMPTIED session and the
    loader removes them afterwards (the epoch check). The file they decoded
    must go with them. Instrument: the load is held at its start and run
    without its abort hook, as the loader's own clear test does."""
    import threading

    import rsviewer.server.loader as L
    entered, gate = threading.Event(), threading.Event()
    real = L.load_paths

    def held(paths, session=None, progress=None, should_abort=None, **kw):
        entered.set()
        assert gate.wait(10)
        return real(paths, session=session, **kw)
    monkeypatch.setattr(L, "load_paths", held)
    root = _provider(tmp_path, LOAD_ALL)
    cap = _capture(tmp_path)
    app = create_app([], defer_load=True, provider_paths=[str(root)])
    c = TestClient(app)
    assert c.post("/api/folders", json={"path": str(cap),
                                        "background": True}).status_code == 200
    assert entered.wait(10)               # the path is in flight
    assert c.delete("/api/session").status_code == 200
    gate.set()
    app.state.loader.wait()
    done = c.get("/api/load-status").json()["done"]
    assert done[-1]["error"] == "cancelled by clear"
    d = c.get("/api/session").json()
    assert d["streams"] == []
    assert d["ram"]["shares"]["sources"]["items"] == 0


# --- the budget meter's data (P14) -------------------------------------------

def test_the_session_poll_carries_ram_state_for_the_meter(tmp_path):
    """The meter rides the SESSION poll — /api/config is fetched on change,
    so a meter reading it would be stale exactly when pressure matters."""
    c, _ = _app(tmp_path, LOAD_ALL)
    ram = c.get("/api/session").json()["ram"]
    assert ram["budget"] > 0
    assert set(ram["shares"]) == {"frames", "sources"}
    assert all(v["refused"] is None for v in ram["shares"].values())


def test_the_gate_bounds_the_decode_PEAK_not_just_the_array(tmp_path):
    """dvs-nav's S69 measurement (2026-08-21), confirmed independently here:
    a vectorised EVT3 decoder peaks at ~21-24x FILE size while returning an
    array only ~2-6x it, because it holds arrays the length of the word
    stream rather than the event list.

    Bounding only the retained array — what this did until 2026-08-21 — was
    ~4x too permissive: a 2 GB budget admitted a 341 MB file whose decode
    would peak near 7 GB. This pins the peak bound by choosing a budget that
    the ARRAY estimate clears comfortably and the PEAK estimate does not.
    """
    root = _provider(tmp_path, LOAD_ALL)
    cap = _capture(tmp_path)
    size = (cap / "events.evsyn").stat().st_size
    budget = int(size * 12)           # 6x array fits; 28x peak does not
    c = TestClient(create_app([str(cap)], ram_budget_bytes=budget,
                              provider_paths=[str(root)]))
    r = c.get(f"/api/frame/{_stream(c)['id']}/0")
    assert r.status_code == 422
    reason = r.json()["detail"]["reason"]
    assert "needs a provider that can seek" in reason
    assert "peak near" in reason, reason          # the PEAK bound, not the array
    assert "memory budget" in reason, reason


def test_the_peak_bound_does_not_swing_with_frame_occupancy(tmp_path):
    """The peak bound is against the whole BUDGET, not the sources share:
    the share says what may be RETAINED, the budget what may briefly be
    SPENT. Conflating them made the practical ceiling move depending on how
    many frames happened to be cached."""
    from rsviewer.server.continuous import _RAW_PEAK_FACTOR
    from rsviewer.core.cache import FRAMES, SOURCES, RamCache
    import numpy as np
    c = RamCache(1 << 20)
    before = c.usage()["budget"]
    c.put("f", np.zeros(1000, dtype=np.uint8), FRAMES)
    c.put("s", np.zeros(1000, dtype=np.uint8), SOURCES)
    assert c.usage()["budget"] == before          # the budget is invariant
    assert c.usage()["shares"][SOURCES]["cap"] < before   # the share is not
    assert _RAW_PEAK_FACTOR > 20                  # above both measurements


def test_the_pre_gate_fires_before_the_post_check_ever_can(tmp_path):
    """The two caps are not redundant, but the pre-gate is strictly the
    tighter one: it refuses at 6x FILE size, while the post-check refuses at
    actual decoded size, and 6x is the worst expansion measured. So the
    post-check is a backstop for a provider that expands MORE than any file
    in the sample corpus did — it is not reachable by ordinary data, and that
    is the intended relationship, not dead code."""
    root = _provider(tmp_path, LOAD_ALL)
    cap = _capture(tmp_path)
    c = TestClient(create_app([str(cap)], ram_budget_bytes=1024,
                              provider_paths=[str(root)]))
    r = c.get(f"/api/frame/{_stream(c)['id']}/0")
    assert r.status_code == 422
    assert "needs a provider that can seek" in r.json()["detail"]["reason"]
    # nothing was ever handed to the cache, so no share reports a refusal
    assert all(v["refused"] is None
               for v in c.get("/api/session").json()["ram"]["shares"].values())
