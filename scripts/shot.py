#!/usr/bin/env python3
"""Produce the README's hero screenshot.

Run it under an interpreter that has playwright; it starts `rsview` itself as a
subprocess, waits for the port, shoots, and stops the server.

    python scripts/shot.py --capture /path/to/Capture/SensorSystem \
                           --out docs/images/rsviewer.png

The capture is an ARGUMENT on purpose: no capture data is stored in this repo,
and the folder the shot was taken from is expected to move. Whoever regenerates
the image supplies their own — the script pins the viewport and the wait, not
the subject.

Defaults match the shot in the README: 1720x1000, the default grid, every tile
given time to decode before the shutter.
"""
import argparse
import subprocess
import sys
import time
import urllib.error
import urllib.request


def wait_for(url: str, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--capture", required=True, help="capture or sensor folder")
    ap.add_argument("--out", default="docs/images/rsviewer.png")
    ap.add_argument("--port", type=int, default=8399)
    ap.add_argument("--width", type=int, default=1720)
    ap.add_argument("--height", type=int, default=1000)
    ap.add_argument("--rsview", default="rsview",
                    help="how to launch the viewer (e.g. a venv's rsview)")
    ap.add_argument("--settle", type=float, default=12.0,
                    help="seconds to let tiles decode before the shot")
    a = ap.parse_args()

    from playwright.sync_api import sync_playwright   # imported late: --help works without it

    srv = subprocess.Popen([*a.rsview.split(), a.capture, "--port", str(a.port)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        if not wait_for(f"http://127.0.0.1:{a.port}/api/config", 120):
            print("server did not come up", file=sys.stderr)
            return 1
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page(viewport={"width": a.width, "height": a.height})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(f"http://127.0.0.1:{a.port}/", wait_until="networkidle")
            pg.wait_for_timeout(int(a.settle * 1000))
            tiles = pg.locator(".tile").count()
            decoded = pg.evaluate(
                "Array.from(document.querySelectorAll('.tile img'))"
                ".filter(i => i.naturalWidth > 0).length")
            pg.screenshot(path=a.out)
            b.close()
        print(f"{a.out}: {tiles} tiles, {decoded} decoded, "
              f"{len(errs)} page errors")
        return 0 if tiles and not errs else 1
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
