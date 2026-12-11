#!/usr/bin/env python3
"""Synthetic capture for probes/perf — NEVER real captures (standing rule 3).

Writes <out>/Actor/ThermalSensor (sensor_config + raw EXRs, optional
metadata) at any frame count, mirroring tests/conftest.thermal_sensor.

    uv run python scripts/make_synth_capture.py \
        --out /tmp/synthcap --frames 6 --metadata
"""
import argparse
import json
from pathlib import Path

import numpy as np
import OpenEXR
import Imath

H, W = 6, 8


def write_exr(path, arr):
    hdr = OpenEXR.Header(W, H)
    hdr["channels"] = {"R": Imath.Channel(Imath.PixelType(Imath.PixelType.FLOAT))}
    out = OpenEXR.OutputFile(str(path), hdr)
    out.writePixels({"R": arr.astype(np.float32).tobytes()})
    out.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--frames", type=int, default=6)
    ap.add_argument("--metadata", action="store_true")
    a = ap.parse_args()
    root = Path(a.out) / "Actor" / "ThermalSensor"
    (root / "raw").mkdir(parents=True, exist_ok=True)
    (root / "sensor_config.json").write_text(json.dumps(
        {"sensor_name": "ThermalSensor",
         "sensor_type": "ESensorType::ThermalCamera"}))
    if a.metadata:
        (root / "metadata").mkdir(exist_ok=True)
    for i in range(1, a.frames + 1):
        arr = np.full((H, W), 20.0 + (i % 40), np.float32)
        arr[:, -1] += np.arange(H)
        write_exr(root / "raw" / f"{i:06d}.exr", arr)
        if a.metadata:
            (root / "metadata" / f"{i:06d}.json").write_text(json.dumps(
                {"frame": i, "capture_start_ns": i * 33_000_000,
                 "capture_end_ns": i * 33_000_000}))
    print(root)


if __name__ == "__main__":
    main()
