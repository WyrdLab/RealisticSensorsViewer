# rsviewer

A stream-first results viewer for **RealisticSensors** captures. Point it at
folders of per-frame sensor output and inspect them in a browser: every stream
is a tile on one shared timeline, with per-kind colour and normalisation
controls, a pixel probe, overlays and export. Thermal, depth, segmentation,
optical flow, DVS, lidar, IMU, scene capture. The frontend is plain HTML/CSS/JS
served by the same process — no build step, no toolchain, no network access.

![rsviewer showing 22 sensor streams on one timeline](docs/images/rsviewer.png)

## Status: no releases yet

There are no releases. A consumer pins a commit (a submodule pin, or a checked-out commit id) and moves the pin on
purpose: anything can change from one commit to the next, names, layouts and file formats included.

## Clone

```bash
git clone <repo URL> RealisticSensorsViewer
cd RealisticSensorsViewer
```

## Install and run

Requires Python >= 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                 # or: pip install .
rsview /path/to/frames                  # any folder of per-frame files
rsview /path/to/Capture/SensorSystem    # a capture root — sensors autoload
rsview                                  # empty session — add folders from the UI
```

Then open <http://127.0.0.1:8377>. Flags: `--port`, `--ram-budget-gb`,
`--export-dir`, `--config-dir`, `--open-with '.exr=renderdoc {path}'`.

The server answers only to `localhost`, `127.0.0.1`, `[::1]` and the `--host`
it was started with: any other name in a request's Host header gets a 403, so
a web page that points its own domain at your machine (DNS rebinding) cannot
drive it. Bound to a LAN address with `--host`, it answers to that address; a
wildcard bind (`0.0.0.0`) still answers only to the loopback names. Opening a
file in an external tool, and changing which tool or which providers it uses,
work only over a loopback connection (`localhost`, `127.0.0.1` or `[::1]`),
because the check is on the client's IP address. With a LAN `--host`, the
open-with and provider settings cannot be changed from the UI at the LAN
address, even on the server's own machine: use a loopback address or the
command-line flags.

A *stream* is one folder of per-frame files (`.png`, `.exr`, `.jpg`, …) whose
frame number is the **trailing integer in the stem** — and purely numeric stems
(`000123.png`) on every discovered path, matching the capture contract. Point at
one, or at a folder whose subfolders are streams. A named path with nothing
viewable fails before the server starts; zero paths is a deliberate empty
state.

## Providers are optional

rsviewer names no producer. A repo that writes data rsviewer should read
declares itself by shipping `rsviewer_provider.py` (the contract:
`docs/contracts/provider-declaration.md`) — sensor discovery, event decoding
and continuous-stream sources all arrive that way. The
RealisticSensorsForge
toolkit declares itself since 2026-08-24; with it next door, a capture root
opens classified — a thermal stream arrives with thermal semantics. Without
any provider every folder loads unclassified and you pick a profile per stream
with **"treat as"** in the inspector.

rsviewer looks in exactly three places: installed entry points, every
`--provider-path` you give (repeatable, persisted; clear the field in Settings
to fall back), and the directories beside this checkout. Never at a path
derived from data you opened.

```bash
rsview --provider-path /path/to/RealisticSensorsForge
```

Settings reports every resolved provider with its version and checkout commit.

## Tests

```bash
uv run pytest -q
```

172 tests, all synthetic fixtures — the suite never reads a real capture.

## License and provenance

Apache-2.0 OR MIT, at your option (`LICENSE-APACHE`, `LICENSE-MIT`, `COPYRIGHT`, `NOTICE`).
Built inside RealisticSensors Forge and extracted here on 2026-08-17; `docs/plans/` and
`docs/specs/` carry the design record.
Correction 2026-11-02: that design record, `docs/plans/` and `docs/specs/`, is archived and is not in the public repository.

The viewer's two founding decisions are rsforge's: ADR 0005 (the unit is the stream, not the sensor) and
ADR 0006 (a local web app, logic in the server), in RealisticSensorsForge `docs/decisions/`.
