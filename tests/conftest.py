"""Synthetic viewer fixtures. Tiny arrays; no real captures (standing rule 2)."""
import json

import numpy as np
import OpenEXR
import Imath
import pytest
from PIL import Image, PngImagePlugin

H, W = 6, 8  # tiny on purpose

PNG_WITNESS = "rsviewer-passthrough-witness"


@pytest.fixture(autouse=True)
def _clients_browse_to_localhost(monkeypatch):
    """Every TestClient speaks as a browser at http://localhost would.

    1.5-F19: the app refuses a Host header that is not loopback or its
    configured --host, and TestClient's default base_url sends
    ``Host: testserver``. A test that needs another Host passes
    ``headers={"host": ...}`` (tests/test_host_check.py).
    """
    try:
        from starlette.testclient import TestClient
    except ImportError:                    # the suite skips server tests then
        return
    init = TestClient.__init__

    def local_init(self, *args, **kwargs):
        if len(args) < 2:                  # base_url not given positionally
            kwargs.setdefault("base_url", "http://localhost")
        init(self, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", local_init)


def png_witness():
    """A tEXt chunk any re-encode drops — see thermal_sensor below."""
    info = PngImagePlugin.PngInfo()
    info.add_text("rsviewer", PNG_WITNESS)
    return info


def write_exr(path, arr):
    hdr = OpenEXR.Header(W, H)
    hdr["channels"] = {"R": Imath.Channel(Imath.PixelType(Imath.PixelType.FLOAT))}
    out = OpenEXR.OutputFile(str(path), hdr)
    out.writePixels({"R": arr.astype(np.float32).tobytes()})
    out.close()


def thermal_frame(i):
    """Gradient + NaN no-hit corner (thermal contract: no-hit = NaN)."""
    arr = np.full((H, W), 20.0 + i, dtype=np.float32)
    arr[:, -1] += np.arange(H)          # gradient so min != max
    arr[0, 0] = np.nan
    return arr


@pytest.fixture
def thermal_sensor(tmp_path):
    """Sensor folder per contract: sensor_config.json + raw/ + raw_colorized/ + metadata/.
    Frames 1..4; raw_colorized deliberately MISSING frame 3 (gap case)."""
    root = tmp_path / "Actor" / "ThermalSensor"
    for sub in ("raw", "raw_colorized", "metadata"):
        (root / sub).mkdir(parents=True)
    (root / "sensor_config.json").write_text(json.dumps(
        {"sensor_name": "ThermalSensor",
         "sensor_type": "ESensorType::ThermalCamera"}))
    for i in range(1, 5):
        write_exr(root / "raw" / f"{i:06d}.exr", thermal_frame(i))
        if i != 3:
            # Task 18: a PNG written with PIL's defaults is BYTE-IDENTICAL to
            # what a PIL re-encode of it produces — a fixture that cannot
            # differ, and the passthrough's byte-identity test passed against
            # a deliberately re-encoding server on it (measured 2026-08-17).
            # The tEXt chunk is what a re-encode drops, so the fixture can now
            # fail in the direction the bug points.
            Image.new("RGB", (W, H), (i * 10, 0, 0)).save(
                root / "raw_colorized" / f"{i:06d}.png", pnginfo=png_witness())
        # RS ADR-0034: an instant sensor's end == start.
        t = 200_000_000 + i * 50_000_000
        (root / "metadata" / f"{i:06d}.json").write_text(json.dumps(
            {"frame": i, "capture_start_ns": t, "capture_end_ns": t}))
    return root


@pytest.fixture
def thermal_sensor_old(thermal_sensor):
    """The SAME sensor with its metadata rewritten in the pre-ADR-0034 form
    (plan 2026-09-25 §3 — the one fixture that proves the old-data reader),
    shaped like real RS output: `delta_time` is the float32 step widened to
    double (0.05 -> 0.05000000074505806) and `timestamp_ns` = start +
    int64(dt·1e9), TRUNCATED — so these decode to exactly `thermal_sensor`'s
    capture_start_ns, and a round() reader would be 1 ns early on each."""
    dt = 0.05000000074505806
    for i in range(1, 5):
        start = 200_000_000 + i * 50_000_000
        (thermal_sensor / "metadata" / f"{i:06d}.json").write_text(json.dumps(
            {"frame": i, "timestamp_ns": start + int(dt * 1e9),
             "delta_time": dt, "world_time": start / 1e9}))
    return thermal_sensor


@pytest.fixture
def bare_folder(tmp_path):
    """No sensor_config.json; non-numeric prefixes; a gap at 3."""
    d = tmp_path / "renders"
    d.mkdir()
    for i in (1, 2, 4, 5):
        Image.new("RGB", (W, H), (0, i * 20, 0)).save(d / f"shot_{i}.png")
    (d / "notes.txt").write_text("not a frame")
    return d


@pytest.fixture
def seg_sensor(tmp_path):
    """Segmentation per the capture contract: ID rasters are RGB-mode on disk (class id
    replicated across channels); raw_instance R=class, G/B=instance uint16 LE
    (contract §6b). instance_map.json schema 2 with names."""
    root = tmp_path / "Actor" / "SemanticSegmentationSensor"
    for sub in ("raw", "raw_instance"):
        (root / sub).mkdir(parents=True)
    (root / "sensor_config.json").write_text(json.dumps(
        {"sensor_name": "SemanticSegmentationSensor",
         # code-canonical: common/sensor_discovery TYPE_TO_KIND maps
         # SemanticCamera -> segmentation (execution fix 2026-08-14 — the
         # guessed "SemanticSegmentation" string does not classify)
         "sensor_type": "ESensorType::SemanticCamera"}))
    (root / "instance_map.json").write_text(json.dumps({
        "schema_version": 2, "instance_unit": "component",
        "encoding": {"R": "class_id", "G": "instance_id_high",
                     "B": "instance_id_low",
                     "decode": "instance_id = G * 256 + B"},
        "actors": [],
        "instances": [
            {"instance_id": 41, "class_id": 7, "class_name": "vehicle"},
            {"instance_id": 300, "class_id": 2, "class_name": "ground"},
        ]}))
    cls = np.zeros((H, W, 3), dtype=np.uint8)
    cls[..., :] = 2                                  # ground everywhere
    cls[0:2, 0:2, :] = 7                             # a vehicle patch
    Image.fromarray(cls, "RGB").save(root / "raw" / "000001.png")
    inst = np.zeros((H, W, 3), dtype=np.uint8)
    inst[..., 0] = 2                                 # R = class
    inst[..., 1], inst[..., 2] = 300 // 256, 300 % 256
    inst[0:2, 0:2, 0] = 7
    inst[0:2, 0:2, 1], inst[0:2, 0:2, 2] = 41 // 256, 41 % 256
    Image.fromarray(inst, "RGB").save(root / "raw_instance" / "000001.png")
    return root


@pytest.fixture
def depth_sensor(tmp_path):
    """Depth: EXR planar optical-z cm, 65504 = sky sentinel (contract §3)."""
    root = tmp_path / "Actor" / "DepthSensor"
    (root / "raw").mkdir(parents=True)
    (root / "sensor_config.json").write_text(json.dumps(
        # code-canonical: TYPE_TO_KIND maps RGBDepthCamera -> depth
        # (execution fix 2026-08-14 — "Depth" does not classify)
        {"sensor_name": "DepthSensor",
         "sensor_type": "ESensorType::RGBDepthCamera"}))
    arr = np.full((H, W), 500.0, dtype=np.float32)
    # execution fix 2026-08-14: a spread is REQUIRED — uniform finite values
    # trip the degenerate-range guard (vmin==vmax expands ±1%) and make any
    # exact-vmax assertion unreachable (measured: 495/505 on uniform 500)
    arr[:, -1] += np.arange(H)                       # last col: 500..505
    arr[0, :] = 65504.0                              # sky row
    write_exr(root / "raw" / "000001.exr", arr)
    return root


@pytest.fixture
def bmp_folder(tmp_path):
    """An rgb-class stream whose files are NOT browser-native (Task 18).

    A bare folder of BMPs: no profile, no extraction, no sentinel — so
    controls_class() calls it "rgb" exactly like a PNG scene capture, while
    the suffix is one no browser will display. The passthrough must refuse it
    and render through the pipeline instead.
    """
    d = tmp_path / "bmps"
    d.mkdir()
    for i in (1, 2):
        Image.new("RGB", (W, H), (0, 0, i * 30)).save(d / f"{i:06d}.bmp")
    return d


def _gradient(mode):
    """A 2-D-decoding PNG with a real spread (a flat plane trips the
    degenerate-range guard and makes any rendered-vs-source claim weak)."""
    arr = np.tile(np.arange(W, dtype=np.uint8) * 8, (H, 1))
    return Image.fromarray(arr, "L").convert(mode)


@pytest.fixture
def gray_folder(tmp_path):
    """v1.2.1 F2: a bare folder of GRAYSCALE PNGs — controls-rgb (no extract,
    no sentinel, no float ext) and browser-native, so Task 18 passed it
    through as flat 8-bit gray. It decodes to 2-D and must keep the
    normalize+colormap pipeline."""
    d = tmp_path / "grays"
    d.mkdir()
    for i in (1, 2):
        _gradient("L").save(d / f"{i:06d}.png")
    return d


@pytest.fixture
def palette_folder(tmp_path):
    """The same regression in PNG colour type 3 (palette)."""
    d = tmp_path / "palette"
    d.mkdir()
    for i in (1, 2):
        _gradient("P").save(d / f"{i:06d}.png")
    return d


@pytest.fixture
def jpeg_folder(tmp_path):
    """v1.2.1 N4: .jpg keeps passthrough — no IHDR to read, and JPEG is
    3-channel in capture practice."""
    d = tmp_path / "jpegs"
    d.mkdir()
    for i in (1, 2):
        Image.new("RGB", (W, H), (i * 30, 40, 50)).save(d / f"{i:06d}.jpg")
    return d


# --- the two ways a folder leaves the session --------------------------------
# A reload test runs once through each: anything cached for a stream must be
# gone after either, because the reloaded stream has the same id.

def unload(client, folder):
    assert client.request("DELETE", "/api/folders",
                          json={"path": str(folder)}).status_code == 200


def clear_session(client, _folder):
    assert client.delete("/api/session").status_code == 200


LEAVES = [pytest.param(unload, id="unload-folder"),
          pytest.param(clear_session, id="clear-session")]
