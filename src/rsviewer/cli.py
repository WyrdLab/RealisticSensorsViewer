"""rsview — interactive; NEVER on a lane default path.

Usage errors raise before the server starts (spec §8).
"""
import argparse
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Callable


def parse_frames(spec: str | None):
    """Parse ``--frames A:B`` into ``(lo, hi)`` (Z4).

    Either side may be blank (an open end). Usage errors exit 2 before the
    server starts (spec §8), with the reason on stderr.

    Parameters
    ----------
    spec : str | None
        The flag's value: "A:B", "A:" or ":B"; None when the flag is absent.

    Returns
    -------
    tuple or None
        ``(lo, hi)`` with None for an open end; None when ``spec`` is None.

    Raises
    ------
    SystemExit
        Exit status 2 when ``spec`` has no colon, a side is not an integer,
        both sides are blank, or lo > hi.
    """  # noqa: DOC503 -- the bare `raise ValueError` is caught in place
    if spec is None:
        return None
    a, sep, b = spec.partition(":")
    lo = hi = None
    try:
        if not sep:
            raise ValueError
        lo = int(a) if a.strip() else None
        hi = int(b) if b.strip() else None
    except ValueError:
        print(f"error: --frames must look like A:B, A: or :B "
              f"(frame numbers), got: {spec}", file=sys.stderr)
        raise SystemExit(2) from None
    if lo is None and hi is None:
        print("error: --frames needs at least one bound (A:B, A: or :B)",
              file=sys.stderr)
        raise SystemExit(2)
    if lo is not None and hi is not None and lo > hi:
        print(f"error: --frames range is inverted: {lo} > {hi}",
              file=sys.stderr)
        raise SystemExit(2)
    return (lo, hi)


def parse_open_with(specs: list[str] | None) -> dict[str, str]:
    """Parse ``--open-with .ext=command {path}`` flags into a mapping.

    Parameters
    ----------
    specs : list[str] | None
        The flag values; None when the flag is absent.

    Returns
    -------
    dict[str, str]
        Lowercase extension to command template.

    Raises
    ------
    SystemExit
        Exit status 2 when a spec has no ``=``, its extension lacks a
        leading dot, or its template lacks ``{path}``.
    """
    out: dict[str, str] = {}
    for spec in specs or []:
        ext, sep, tmpl = spec.partition("=")
        if not sep or not ext.startswith(".") or "{path}" not in tmpl:
            print(f"error: --open-with must look like "
                  f"'.ext=command {{path}}', got: {spec}", file=sys.stderr)
            raise SystemExit(2)
        out[ext.lower()] = tmpl
    return out


def reachable_host(host: str) -> str:
    """Translate a wildcard bind address to the loopback it implies.

    A WILDCARD bind is not an address. 0.0.0.0 means "every interface" to a
    listener and nothing at all to a browser or a connect(), so both the
    printed URL and --open have to translate it.

    Parameters
    ----------
    host : str
        The --host value.

    Returns
    -------
    str
        "127.0.0.1" for 0.0.0.0 or empty, "::1" for an IPv6 wildcard, else
        ``host``.
    """
    if host in ("0.0.0.0", ""):
        return "127.0.0.1"
    if host in ("::", "::0", "[::]"):
        return "::1"
    return host


def browser_url(host: str, port: int) -> str:
    """Build the viewer's URL.

    ONE url — the printed line and --open render the same string, so the
    address the terminal offers and the one the browser gets cannot drift.

    Parameters
    ----------
    host : str
        The --host value; a wildcard becomes its loopback.
    port : int
        The --port value.

    Returns
    -------
    str
        ``http://host:port``, with an IPv6 host bracketed.
    """
    h = reachable_host(host)
    return f"http://[{h}]:{port}" if ":" in h else f"http://{h}:{port}"


def launch_browser(url: str) -> None:
    """Open ``url`` in a browser, best-effort and never fatal.

    Under WSL the page belongs in the WINDOWS browser: Python's own
    `webbrowser` picks a Linux (often text-mode) one from inside WSL, which
    is never what you want. vnote hit this first
    (`vnote/server.py:_open_browser`, 2026); the WSL test itself is IMPORTED
    from the server module rather than copied, so the two cannot drift.
    When nothing opens, the URL is printed to stderr.

    Parameters
    ----------
    url : str
        The page to open.
    """
    from rsviewer.server.routes_config import _is_wsl
    if _is_wsl():
        for exe in ("cmd.exe", "/mnt/c/Windows/System32/cmd.exe"):
            try:
                subprocess.Popen([exe, "/c", "start", "", url],
                                 stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return
            except OSError:
                continue
    try:
        if webbrowser.open(url):
            return
    except Exception:                      # every backend, every platform
        pass
    print(f"rsviewer: could not open a browser here — visit {url}",
          file=sys.stderr)


def open_when_serving(host: str, port: int, url: str, *,
                      launch: Callable[[str], None] = launch_browser,
                      timeout: float = 10.0,
                      poll: float = 0.05) -> threading.Thread:
    """Launch the browser once the server's port accepts, from a daemon thread.

    `uvicorn.run()` BLOCKS, and a browser opened before the socket answers
    lands on a connection error the user then has to reload past. On timeout
    launch ANYWAY: a slow start costs one reload, a browser that never opens
    and never says why costs the whole feature.

    Parameters
    ----------
    host : str
        The bind address; a wildcard is probed on its loopback.
    port : int
        The port to wait for.
    url : str
        The page to open.
    launch : Callable[[str], None]
        Opens the page (default ``launch_browser``).
    timeout : float
        How long to wait for the port, in seconds (default 10).
    poll : float
        The pause between connection attempts, in seconds (default 0.05).

    Returns
    -------
    threading.Thread
        The started thread.
    """
    target = reachable_host(host)

    def wait() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                socket.create_connection((target, port), timeout=0.25).close()
                break
            except OSError:
                time.sleep(poll)
        launch(url)

    t = threading.Thread(target=wait, daemon=True, name="rsview-open")
    t.start()
    return t


def build_parser() -> argparse.ArgumentParser:
    """Build the ``rsview`` argument parser.

    Returns
    -------
    argparse.ArgumentParser
        The parser for every rsview flag.
    """
    p = argparse.ArgumentParser(
        prog="rsview",
        description="Serve the results viewer over one or more stream folders.")
    # D19: zero paths is a DELIBERATE state — the viewer opens empty and the
    # owner points it at folders from inside (browse picker / Add stream).
    # NAMED paths keep the fail-loud contract below, unchanged.
    p.add_argument("paths", nargs="*",
                   help="sensor folders (autoload) or bare frame folders; "
                        "omit them to start with an empty session")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8377)
    p.add_argument("--ram-budget-gb", type=float, default=2.0)
    # Z2 (wave 4): the hydration pool is an experiment knob — 1 restores the
    # sequential load; the clamp (cpu//2, max 61) lives in loading.py.
    p.add_argument("--load-workers", type=int, default=4, metavar="N",
                   help="parallel stream-index workers per path (default 4; "
                        "1 = sequential; capped at min(cpu/2, 61))")
    # Z4 (wave 4): stem-number range; applies to the paths given here.
    p.add_argument("--frames", default=None, metavar="A:B",
                   help="load only frames A..B (frame numbers, inclusive; "
                        "either side may be blank: 'A:' or ':B'); "
                        "default: all frames")
    # P7 (the providers amendment): accumulation window for CONTINUOUS streams, in seconds.
    # Symmetric with --frames: both decide what a load turns into, and both
    # are loud before the server starts.
    p.add_argument("--window", type=float, default=None, metavar="SECONDS",
                   help="accumulation window for time-spanning sources "
                        "(e.g. a DVS .raw), in seconds; default 0.0333 (30 fps)")
    p.add_argument("--open-with", action="append", metavar=".EXT=CMD {path}",
                   help="external tool per extension, e.g. "
                        "'.exr=renderdoc {path}' (same-host only)")
    p.add_argument("--export-dir", default=None,
                   help="suggested export destination (dialog prefill)")
    p.add_argument("--open", action="store_true",
                   help="open the viewer in a browser once the server is "
                        "answering (from WSL: the Windows browser)")
    # R6: rsviewer resolves rsforge itself (uv cannot hold the pointer -- see
    # adapter.py). Set once at clone time; persisted next to the open-with
    # config; `none` clears it back to the sibling/installed lookup.
    # The providers amendment: rsviewer names no provider — it publishes an interface and a
    # convention, and a repo brings itself. Repeatable: one flag, N providers.
    p.add_argument("--provider-path", default=None, metavar="PATH",
                   action="append",
                   help="where a provider's checkout lives (a repo shipping "
                        "rsviewer_provider.py); "
                        "repeatable, persisted, so set it once. 'none' clears "
                        "them. Without it the viewer looks for installed "
                        "providers, then siblings of this checkout, and "
                        "otherwise loads every folder as a bare stream")
    p.add_argument("--config-dir",
                   default=str(Path.home() / ".config" / "rsviewer"),
                   help="where the viewer persists UI config (open-with); "
                        "a SERVED instance always persists, while bare "
                        "create_app() calls in tests never do (D7)")
    return p


def main(argv: list[str] | None = None) -> None:
    """Run ``rsview``: check the arguments, build the app and serve it.

    Usage errors exit before serving and before a URL is printed.

    Parameters
    ----------
    argv : list[str] | None
        The arguments; None reads ``sys.argv``.

    Raises
    ------
    SystemExit
        Exit status 2 for a bad --window, a path that is not a directory,
        missing viewer dependencies, a port already in use, or a
        ValueError from ``create_app`` (a bad --provider-path).
        ``parse_frames`` and ``parse_open_with`` exit the same way.
    """
    args = build_parser().parse_args(argv)
    frames = parse_frames(args.frames)         # loud, BEFORE any serving
    if args.window is not None and (args.window <= 0
                                    or args.window != args.window):
        print(f"error: --window must be a positive number of seconds, got: "
              f"{args.window}", file=sys.stderr)
        raise SystemExit(2)
    for p in args.paths:
        if not Path(p).is_dir():
            print(f"error: path does not exist or is not a directory: {p}",
                  file=sys.stderr)
            raise SystemExit(2)
    try:
        from rsviewer.server.app import create_app
        import uvicorn
    except ImportError:
        print("error: viewer dependencies missing — install them:\n"
              "  uv sync   (or pip install rsviewer)", file=sys.stderr)
        raise SystemExit(2)
    # Y1 (wave 3): a port collision used to print the URL and die quietly —
    # the OLD server kept serving old code and a fresh pull "didn't take".
    # Probe-bind first and fail LOUD. SO_REUSEADDR lets uvicorn rebind the
    # probed port immediately after.
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind((args.host, args.port))
    except OSError:
        print(f"error: port {args.port} on {args.host} is already in use — "
              f"is another rsviewer running? (choose one with --port)",
              file=sys.stderr)
        raise SystemExit(2) from None
    finally:
        probe.close()
    # W1 (feedback wave #3): serve-first — content errors surface in the
    # terminal + UI log instead of refusing to serve (revises the spec §8
    # presentation for defer mode); existence errors above stay loud.
    from rsviewer.loading import effective_workers
    workers = effective_workers(args.load_workers)
    if workers != args.load_workers:           # say when the clamp bites
        print(f"rsviewer: --load-workers {args.load_workers} capped to "
              f"{workers} (cpu/2, max 61)")
    try:
        app = create_app(args.paths,
                         provider_paths=args.provider_path,
                         ram_budget_bytes=int(args.ram_budget_gb * (1 << 30)),
                         open_with=parse_open_with(args.open_with),
                         export_dir=args.export_dir,
                         config_dir=args.config_dir,
                         defer_load=True,
                         load_workers=workers,
                         frames=frames,
                         window=args.window,
                         host=args.host)
    except ValueError as e:
        # a bad --provider-path is still a usage error (R7): exit like one,
        # WITHOUT having printed a URL that will never serve (review N18)
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(2) from None
    url = browser_url(args.host, args.port)
    print(f"rsviewer: {url}  (open in a browser; API under /api)")
    if args.open:
        open_when_serving(args.host, args.port, url)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
