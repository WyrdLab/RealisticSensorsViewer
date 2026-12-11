"""Headless API smoke — proves the UI is optional (spec N3, ADR 0006 guard)."""
import io

import numpy as np
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app

from .conftest import PNG_WITNESS


@pytest.fixture
def client(thermal_sensor):
    return TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))


def test_session_lists_decorated_streams(client):
    d = client.get("/api/session").json()
    assert {s["name"] for s in d["streams"]} == {"raw", "raw_colorized"}
    assert all(s["kind"] == "thermal" for s in d["streams"])


def test_timeline_is_union(client):
    assert client.get("/api/timeline").json()["keys"] == [1, 2, 3, 4]


def test_frame_tile_and_gap(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw_colorized")
    ok = client.get(f"/api/frame/{sid}/1")
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/png"
    gap = client.get(f"/api/frame/{sid}/3")        # fixture's deliberate gap
    assert gap.status_code == 404
    assert gap.json()["detail"]["reason"] == "no frame at key"
    near = client.get(f"/api/frame/{sid}/3", params={"nearest": 1, "direction": 1})
    assert near.status_code == 200


def test_pixel_value_is_float_and_nan_capable(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    v = client.get(f"/api/value/{sid}/1", params={"x": 0, "y": 0}).json()
    assert v["value"] is None                       # NaN serialized as null
    v = client.get(f"/api/value/{sid}/1", params={"x": 1, "y": 0}).json()
    assert v["value"] == pytest.approx(21.0)


def test_stats_badge_and_exact(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    st = client.get(f"/api/stats/{sid}").json()
    assert st["status"] == "approx"
    # re-baselined 2026-08-14: /exact is fire-and-poll (spec Decision 5;
    # plan Task 2) — the ONE intended drift from the v1 synchronous pin
    st = client.post(f"/api/stats/{sid}/exact").json()
    assert st["status"] in ("refining", "exact")
    import time
    for _ in range(200):
        st = client.get(f"/api/stats/{sid}").json()
        if st["status"] == "exact":
            break
        time.sleep(0.01)
    assert st["status"] == "exact"
    # fixture frame 4 is full(24.0) with +0..5 gradient on the last column
    assert st["vmax"] == pytest.approx(29.0)
    assert st["vmin"] == pytest.approx(21.0)      # frame 1 base 20+1


def test_metadata_panel(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    md = client.get(f"/api/metadata/{sid}/2").json()
    assert md["capture_start_ns"] == 300_000_000


def test_add_folder_and_toggle(client, bare_folder):
    r = client.post("/api/folders", json={"path": str(bare_folder)})
    assert r.status_code == 200
    d = client.get("/api/session").json()
    assert len(d["streams"]) == 3
    assert client.get("/api/timeline").json()["keys"] == [1, 2, 3, 4, 5]
    sid = next(s["id"] for s in d["streams"] if s["name"] == "renders")
    client.patch(f"/api/streams/{sid}", json={"enabled": False})
    d = client.get("/api/session").json()
    assert d["states"][sid]["enabled"] is False


def test_add_missing_folder_is_client_error(client):
    r = client.post("/api/folders", json={"path": "/definitely/not/here"})
    assert r.status_code == 400


def test_patch_validates_and_kind_default_cmap_applies(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    assert d["states"][sid]["cmap"] is None          # None = kind default
    assert client.patch(f"/api/streams/{sid}",
                        json={"cmap": "vridis"}).status_code == 400
    assert client.patch(f"/api/streams/{sid}",
                        json={"norm_mode": "bogus"}).status_code == 400
    assert client.patch(f"/api/streams/{sid}",
                        json={"enabled": "yes"}).status_code == 400
    assert client.get(f"/api/frame/{sid}/1").status_code == 200  # inferno path


def test_a_levels_op_overrides_the_normalization_mode(client):
    """The levels op list replaces norm_mode "manual" with a levels op: a float
    stream's levels window IS its colour limits, so an op present wins over
    whatever norm_mode would have chosen. Same assertion as the old
    manual-mode test, in the new vocabulary."""
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    client.patch(f"/api/streams/{sid}", json={"norm_mode": "frame"})
    frame_png = client.get(f"/api/frame/{sid}/1").content
    r = client.patch(f"/api/streams/{sid}",
                     json={"ops": [{"op": "levels", "black": 0.0,
                                    "white": 1.0}]})
    assert r.status_code == 200, r.text
    levels_png = client.get(f"/api/frame/{sid}/1").content
    # 21..26 degC: a 0..1 window saturates, per-frame normalization does not
    assert frame_png != levels_png


def test_folders_without_path_is_400(client):
    assert client.post("/api/folders", json={"nope": 1}).status_code == 400


def test_corrupt_metadata_is_422(client, thermal_sensor):
    (thermal_sensor / "metadata" / "000001.json").write_text("not json{")
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    assert client.get(f"/api/metadata/{sid}/1").status_code == 422


def test_stats_exact_is_async_and_extended(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    r = client.post(f"/api/stats/{sid}/exact").json()
    assert r["status"] in ("refining", "exact")     # returns immediately
    import time
    for _ in range(200):
        st = client.get(f"/api/stats/{sid}").json()
        if st["status"] == "exact":
            break
        time.sleep(0.01)
    assert st["status"] == "exact"
    assert st["vmax"] == pytest.approx(29.0)
    assert st["vmin"] == pytest.approx(21.0)
    assert st["mean"] is not None and st["no_hit_pct"] > 0.0
    assert {"p1", "p5", "p95", "p99"} <= st.keys()


def test_clipped_endpoint(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    r = client.get(f"/api/stats/{sid}/clipped", params={"lo": -1e9, "hi": 1e9})
    assert r.status_code == 200 and r.json()["clipped_pct"] == pytest.approx(0.0)


def test_patch_bumps_view_rev_and_validates_ops(client):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    r = client.patch(f"/api/streams/{sid}",
                     json={"ops": [{"op": "levels", "black": 5.0,
                                    "white": 40.0}]})
    assert r.json()["states"][sid]["view_rev"] == 1
    bad_ops = [
        [{"op": "levels", "black": 40.0, "white": 5.0}],   # inverted window
        [{"op": "levels", "black": 0.0, "white": 1.0, "gamma": 0}],
        [{"op": "levels", "black": 0.0, "white": 1.0, "gamma": -2}],
        [{"op": "levels", "black": "a", "white": 1.0}],
        [{"op": "levels", "black": 0.0, "white": 1.0, "nope": 1}],
        [{"op": "curves"}],                                # not an operation
        [{"op": "levels", "channel": "r"}],                # float has no channels
        [{"op": "levels", "black": 0, "white": 1},         # two on a float
         {"op": "levels", "black": 0, "white": 2}],
        "levels",
        [42],
    ]
    for bad in bad_ops:
        r = client.patch(f"/api/streams/{sid}", json={"ops": bad})
        assert r.status_code == 400, bad
        assert r.json()["detail"]["reason"]
    # execution fix 2026-08-14: NaN/Infinity are UNSENDABLE via httpx json=
    # (allow_nan=False raises client-side) — send raw bytes. Server-side
    # json.loads DOES accept NaN/Infinity, which is exactly why the
    # math.isfinite guard exists.
    for bad in ('{"ops": [{"op": "levels", "black": 0.0, "white": NaN}]}',
                '{"ops": [{"op": "levels", "black": 0.0, "white": Infinity}]}'):
        r = client.patch(f"/api/streams/{sid}", content=bad,
                         headers={"content-type": "application/json"})
        assert r.status_code == 400, bad
    # and the whole list clears
    r = client.patch(f"/api/streams/{sid}", json={"ops": []})
    assert r.status_code == 200 and r.json()["states"][sid]["ops"] == []


def test_norm_mode_manual_is_gone(client):
    """The levels op list: a manual window is a levels op. Accepting "manual" as well
    would be the second way to say one thing that this replaced."""
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    r = client.patch(f"/api/streams/{sid}", json={"norm_mode": "manual"})
    assert r.status_code == 400
    assert "levels op" in r.json()["detail"]["reason"]


def test_stats_on_corrupt_stream_degrades_not_500(thermal_sensor):
    """Review finding 1, endpoint-level: corrupt first frame -> 200 with
    error field, never a 500."""
    (thermal_sensor / "raw" / "000001.exr").write_bytes(b"not an exr")
    from rsviewer.server.app import create_app
    c = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    d = c.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    r = c.get(f"/api/stats/{sid}")
    assert r.status_code == 200
    body = r.json()
    assert body["error"] and body["vmin"] is None


def test_patch_is_atomic_and_rejects_unknown_fields(client):
    """Review findings 2+5: a 400 must leave NO field applied and NOT bump
    view_rev; unknown-only bodies are a 400, not a silent no-op."""
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    r = client.patch(f"/api/streams/{sid}",
                     json={"cmap": "magma", "manual_clim": [1.0]})
    assert r.status_code == 400
    st = client.get("/api/session").json()["states"][sid]
    assert st["cmap"] is None                   # cmap NOT applied
    assert st["view_rev"] == 0                  # rev NOT bumped
    assert client.patch(f"/api/streams/{sid}",
                        json={"bogus": 1}).status_code == 400
    # enabled-only PATCH succeeds and does NOT bump the render cache-buster
    r = client.patch(f"/api/streams/{sid}", json={"enabled": True})
    assert r.status_code == 200
    assert r.json()["states"][sid]["view_rev"] == 0


def test_descriptor_carries_semantics_summary(client):
    """D2: the inspector adapts per stream — the descriptor says how. The
    summary is injected at the SERVER layer; core stays profile-free."""
    d = client.get("/api/session").json()
    raw = next(s for s in d["streams"] if s["name"] == "raw")
    assert raw["semantics"] == {"controls": "float", "units": "degC",
                                "cmap": "inferno"}
    col = next(s for s in d["streams"] if s["name"] == "raw_colorized")
    assert col["semantics"]["controls"] == "rgb"


def test_kind_override_applies_to_any_stream(thermal_sensor, bare_folder):
    """R8 (2026-08-18) revises D2: the override is no longer bare-only.

    The old rule made discovery authoritative — a discovered stream returned
    400. With discovery optional (R5) that is the wrong default: every stream
    can arrive unclassified, and a thermal stream someone wants to read as raw
    floats is a real request, not a mistake to be blocked.
    """
    client = TestClient(create_app([thermal_sensor, bare_folder],
                                   ram_budget_bytes=64 << 20))
    d = client.get("/api/session").json()
    bare = next(s["id"] for s in d["streams"] if s["kind"] is None)
    sensor = next(s["id"] for s in d["streams"]
                  if s["kind"] == "thermal" and s["name"] == "raw")
    r = client.patch(f"/api/streams/{bare}", json={"kind_override": "thermal"})
    assert r.status_code == 200
    s = next(x for x in r.json()["streams"] if x["id"] == bare)
    assert s["semantics"]["units"] == "degC"    # override maps to kind "raw"
    # the case the old rule refused
    r = client.patch(f"/api/streams/{sensor}", json={"kind_override": "depth"})
    assert r.status_code == 200
    s = next(x for x in r.json()["streams"] if x["id"] == sensor)
    assert s["semantics"]["units"] == "cm"      # depth's raw semantics now
    assert client.patch(f"/api/streams/{bare}",
                        json={"kind_override": "nope"}).status_code == 400


def test_kind_override_null_resets_to_the_discovered_kind(thermal_sensor):
    """The reset: null is not "make it bare", it is "give discovery back"."""
    client = TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    before = next(s for s in d["streams"] if s["id"] == sid)["semantics"]
    client.patch(f"/api/streams/{sid}", json={"kind_override": "depth"})
    r = client.patch(f"/api/streams/{sid}", json={"kind_override": None})
    after = next(s for s in r.json()["streams"] if s["id"] == sid)
    assert after["semantics"] == before                  # exactly as discovered
    assert r.json()["states"][sid]["kind_override"] is None


# --- Task 18: rgb frames stream as source bytes ---------------------------
# D2 says no transform ever applies to an rgb stream, so re-encoding one
# through PIL was pure tax (measured: 136.6 ms/frame on the real capture's
# scene capture, against 35.1 ms for a thermal EXR that actually needs work).
# The pin is a golden one: BYTE-IDENTICAL to the file on disk.

def test_rgb_png_frame_is_the_source_file_byte_for_byte(client, thermal_sensor):
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw_colorized")
    assert next(s for s in d["streams"]
                if s["id"] == sid)["semantics"]["controls"] == "rgb"
    src = (thermal_sensor / "raw_colorized" / "000001.png").read_bytes()
    # the fixture must be able to FAIL this: a PIL-default PNG re-encodes to
    # itself byte for byte, so the source carries a tEXt chunk a re-encode
    # drops. Assert the sabotage target exists before trusting the compare.
    assert PNG_WITNESS.encode() in src
    r = client.get(f"/api/frame/{sid}/1")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content == src                     # no decode, no re-encode


def test_float_stream_still_renders_through_the_pipeline(client, thermal_sensor):
    """A thermal EXR carries no browser-native encoding at all — it must come
    back as a RENDERED png, unlike its EXR source."""
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    src = (thermal_sensor / "raw" / "000001.exr").read_bytes()
    r = client.get(f"/api/frame/{sid}/1")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert r.content != src


def test_rgb_stream_with_a_non_browser_suffix_still_renders(bmp_folder):
    """controls == "rgb" is NOT sufficient: the suffix decides whether the
    browser can display the bytes. A BMP goes through the pipeline."""
    client = TestClient(create_app([bmp_folder], ram_budget_bytes=64 << 20))
    d = client.get("/api/session").json()
    s = d["streams"][0]
    assert s["semantics"]["controls"] == "rgb" and s["ext"] == ".bmp"
    src = (bmp_folder / "000001.bmp").read_bytes()
    r = client.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert r.content != src


# --- v1.2.1 F2: passthrough is for genuinely MULTI-CHANNEL sources ---------
# controls_class() answers "which controls does this stream get", not "how
# many channels does this file have": a bare folder of gray or palette PNGs
# is controls-rgb and browser-native, so Task 18 streamed it as-is and the
# owner lost the normalize+viridis rendering those folders had before. The
# PNG IHDR colour type (byte 25, a read not a decode) is the discriminator.

def _mode_of(content):
    from PIL import Image
    with Image.open(io.BytesIO(content)) as img:
        return img.mode


def test_gray_png_folder_renders_through_the_pipeline(gray_folder):
    """Colour type 0. The response must be a RENDERED png — not the source
    bytes — and RGBA, which only the colormap path produces."""
    client = TestClient(create_app([gray_folder], ram_budget_bytes=64 << 20))
    s = client.get("/api/session").json()["streams"][0]
    assert s["semantics"]["controls"] == "rgb"    # the trap: rgb by controls
    src = (gray_folder / "000001.png").read_bytes()
    assert src[25] == 0                           # assert the target exists
    r = client.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 200
    assert r.content != src
    assert _mode_of(r.content) == "RGBA"


def test_palette_png_folder_renders_through_the_pipeline(palette_folder):
    """Colour type 3 — same claim, the other 2-D-decoding encoding."""
    client = TestClient(create_app([palette_folder], ram_budget_bytes=64 << 20))
    s = client.get("/api/session").json()["streams"][0]
    src = (palette_folder / "000001.png").read_bytes()
    assert src[25] == 3
    r = client.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 200
    assert r.content != src
    assert _mode_of(r.content) == "RGBA"


def test_jpeg_frame_is_the_source_file_byte_for_byte(jpeg_folder):
    """N4: .jpg keeps passthrough (no IHDR to read; 3-channel in practice)."""
    client = TestClient(create_app([jpeg_folder], ram_budget_bytes=64 << 20))
    s = client.get("/api/session").json()["streams"][0]
    src = (jpeg_folder / "000001.jpg").read_bytes()
    r = client.get(f"/api/frame/{s['id']}/1")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == src


# --- v1.2.1 F1: the passthrough read latches like the decode does ----------

def test_unreadable_passthrough_source_is_a_latched_422(client, thermal_sensor,
                                                        monkeypatch):
    """An OSError on the source read must degrade to the F11 422 with a
    reason and a latched stream.error — not an uncaught 500."""
    from pathlib import Path
    target = thermal_sensor / "raw_colorized" / "000001.png"
    real = Path.read_bytes

    def boom(self):
        if self == target:
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", boom)
    sid = next(s["id"] for s in client.get("/api/session").json()["streams"]
               if s["name"] == "raw_colorized")
    r = client.get(f"/api/frame/{sid}/1")
    assert r.status_code == 422
    assert "Permission denied" in r.json()["detail"]["reason"]
    monkeypatch.undo()                        # the LATCH outlives the fault
    err = next(s["error"] for s in
               client.get("/api/session").json()["streams"]
               if s["id"] == sid)
    assert err and "Permission denied" in err


def test_clear_session_empties_everything(client, thermal_sensor):
    """#8 (feedback wave): one confirmed action empties the whole session."""
    assert client.get("/api/session").json()["streams"]
    r = client.delete("/api/session")
    assert r.status_code == 200
    d = r.json()
    assert d["streams"] == [] and d["sensors"] == []
    # the session is REUSABLE after a clear
    r2 = client.post("/api/folders", json={"path": str(thermal_sensor)})
    assert r2.status_code == 200 and r2.json()["streams"]


def test_static_is_no_cache_api_is_not(client):
    """Y1 (wave 3): heuristic browser caching served stale JS after pulls —
    static responses force revalidation; the API keeps its defaults."""
    assert client.get("/js/main.js").headers.get("cache-control") == "no-cache"
    assert client.get("/").headers.get("cache-control") == "no-cache"
    assert "cache-control" not in client.get("/api/config").headers


def test_a_manual_range_reaches_the_LIVE_frame_too(client):
    """Plan Task 7: /api/frame and the exporter share one render path. The
    export side already had this test; the live side did not, so sabotaging
    the shared manual-clim branch failed only half the call sites it should
    have. Found by that sabotage, 2026-08-31.
    """
    d = client.get("/api/session").json()
    sid = next(s["id"] for s in d["streams"] if s["name"] == "raw")
    before = client.get(f"/api/frame/{sid}/2").content
    r = client.patch(f"/api/streams/{sid}",
                     json={"ops": [{"op": "levels", "black": 21.0,
                                    "white": 21.5}]})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/frame/{sid}/2").content
    assert after != before, "a pinned range did not change the rendered frame"
    # and back: clearing the op gives byte-identical pixels, so the difference
    # above is the WINDOW and not some incidental re-encode
    client.patch(f"/api/streams/{sid}", json={"ops": []})
    assert client.get(f"/api/frame/{sid}/2").content == before
