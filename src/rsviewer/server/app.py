"""Composition root (ADR 0006).

Imports profiles (registration), builds the shared state and mounts the
routes; the server package owns all logic. The frontend is static files
mounted beside this — never logic.

The routes live in ``routes_*.py``, one ``APIRouter`` per group, and reach the
state they share (``context.ViewerContext``) through ``app.state.ctx``.
"""
import subprocess
from pathlib import Path
from typing import Sequence

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import rsviewer.profiles  # noqa: F401 — registers kind profiles
from rsviewer.adapter import configure
from rsviewer.core.cache import RamCache
from rsviewer.core.session import ViewerSession
from rsviewer.core.timestamps import set_persist_dir
from rsviewer.loading import (effective_workers, load_paths,
                              normalize_frame_range)
from rsviewer.server import (routes_config, routes_export, routes_frames,
                             routes_metadata, routes_session, routes_stats)
from rsviewer.server.context import ViewerContext
from rsviewer.server.continuous import ContinuousSources
from rsviewer.server.hostcheck import allowed_hosts, host_allowed
from rsviewer.server.loader import BackgroundLoader
from rsviewer.server.uiconfig import (load_open_with, load_provider_paths,
                                      save_open_with, save_provider_paths)


def _source_cache_dir(config_dir):
    """Make and return the one dir a provider may write its index into (P10).

    None without a config_dir. Same rule as every other persistence in this
    server — a SERVED instance (config_dir given) writes, a bare create_app
    in a test never does (D7/W4) — which is what makes "never write into a
    capture" a property of the INTERFACE rather than a request we hope
    providers honour.
    """
    if not config_dir:
        return None
    d = Path(config_dir) / "srccache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_app(paths: Sequence[str | Path], *, ram_budget_bytes: int = 2 << 30,
               open_with: dict | None = None,
               export_dir: str | None = None,
               config_dir: str | None = None,
               provider_paths: list | str | None = None,
               defer_load: bool = False,
               load_workers: int = 1,
               frames: tuple | None = None,
               window: float | None = None,
               host: str | None = None) -> FastAPI:
    """Build the viewer app: providers, shared state, initial load and routes.

    Configuring providers, normalizing ``frames`` and (unless
    ``defer_load``) loading ``paths`` all raise ValueError on a usage error,
    before any app exists.

    Parameters
    ----------
    paths : Sequence[str | Path]
        Folders to load at startup; may be empty.
    ram_budget_bytes : int
        The cache budget, in bytes (default 2 GiB).
    open_with : dict | None
        Extension to command template; merged over the persisted mapping.
    export_dir : str | None
        The suggested export destination (dialog prefill).
    config_dir : str | None
        Where UI config, provider pointers, the timestamp cache and the
        provider source cache persist. None (tests) persists nothing.
    provider_paths : list | str | None
        --provider-path pointers; they win over the persisted ones and are
        saved. ``["none"]`` clears them; None or empty uses the persisted
        pointers.
    defer_load : bool
        W1: serve first and load in the background (default False: load
        before returning; content errors then raise).
    load_workers : int
        Requested hydration workers per path (clamped, default 1).
    frames : tuple | None
        Z4: ``(lo, hi)`` stem range applied to ``paths``; None loads all.
    window : float | None
        P7: the accumulation window for continuous streams, in seconds;
        None uses the default.
    host : str | None
        The configured --host. Requests must name it or a loopback name in
        their Host header (1.5-F19); None (tests, embedding) allows the
        loopback names only.

    Returns
    -------
    FastAPI
        The app, with ``app.state.ctx`` (the shared ViewerContext), the
        background loader and the test seams on ``app.state``.
    """
    # R6/R7: point at providers BEFORE any loading, and fail loud here if a
    # CONFIGURED path does not resolve — that is a request, not a guess. An
    # explicit flag wins over the persisted pointers and reseeds them; "none"
    # clears them back to the entry-point/sibling lookup.
    if isinstance(provider_paths, str):
        provider_paths = [provider_paths]
    if provider_paths and [p.lower() for p in provider_paths] == ["none"]:
        provider_paths = []
        if config_dir:
            save_provider_paths(config_dir, [])
    elif provider_paths and config_dir:
        save_provider_paths(config_dir, provider_paths)
    configure(provider_paths or (load_provider_paths(config_dir)
                                 if config_dir else None))
    # W4: the persistent ts-map cache follows the same rule as every other
    # persistence here — only a SERVED instance (config_dir given) writes.
    set_persist_dir(config_dir if config_dir else None)

    # created BEFORE the initial load: resolving a load_all provider's span
    # spends the SOURCES share, and that happens inside load_paths()
    cache = RamCache(ram_budget_bytes)
    vs = ViewerSession()
    vs.source_cache_dir = _source_cache_dir(config_dir)   # P10: ONLY here
    continuous = ContinuousSources(vs, cache)
    vs.materialize_source = continuous.materialized   # P8 (see session)
    vs.open_source = continuous.open_source   # P8: hydration opens through it

    workers = effective_workers(load_workers)   # Z2: one clamp, one place
    ctx = ViewerContext(vs=vs, cache=cache, continuous=continuous,
                        workers=workers, config_dir=config_dir,
                        export_dir=export_dir)
    loader = BackgroundLoader(vs, on_path_done=ctx.prewarm,
                              on_removed=ctx.forget, workers=workers)
    ctx.loader = loader
    frames = normalize_frame_range(frames)      # Z4: loud on nonsense
    if defer_load:
        loader.submit(paths, frames=frames,  # W1: serve first, index behind
                      window=window)
    else:
        # named paths: loud (spec §8, unchanged)
        load_paths(paths, session=vs, workers=workers, frame_range=frames,
                   window=window)
    app = FastAPI(title="rsviewer")
    # D7: the mapping is EDITABLE at runtime, so it must be one live dict —
    # `open_external` reads it through ctx, and a PUT mutates it in place.
    # Persistence only with an explicit config_dir (test-pollution guard: a
    # bare create_app never touches the developer's real config).
    ctx.open_with = {**(load_open_with(config_dir) if config_dir else {}),
                     **(open_with or {})}
    if config_dir and ctx.open_with:      # seed the file from a CLI flag
        save_open_with(config_dir, ctx.open_with)
    # Y1 (wave 3): without Cache-Control the browser's heuristic freshness
    # served DAYS-old JS from cache after a pull — "the app keeps picking up
    # old code". no-cache forces revalidation; the ETag makes that a 304.
    @app.middleware("http")
    async def _no_cache_static(request: Request, call_next):
        resp = await call_next(request)
        if not request.url.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    # 1.5-F19: DNS rebinding. Registered last, so it is the outermost
    # middleware: it wraps the router and every other middleware, and a
    # request naming a foreign host reaches no route, so nothing it asks for
    # runs. Being outermost is what protects; its order against the cache
    # middleware above changes nothing.
    # NOTE: @app.middleware("http") is a BaseHTTPMiddleware, which sees only
    # http requests, never websocket ones. A future websocket route gets no
    # Host check from this: give it its own, or make this pure ASGI.
    hosts = allowed_hosts(host)

    @app.middleware("http")
    async def _known_host_only(request: Request, call_next):
        if not host_allowed(request.headers.get("host", ""), hosts):
            return JSONResponse(status_code=403, content={"detail": {
                "reason": "unknown Host header; open the viewer at "
                          "localhost or the address it was started with"}})
        return await call_next(request)

    app.state.ctx = ctx                   # what every route shares (get_ctx)
    app.state.assume_local = None         # test seam; None = check request
    app.state.loader = loader             # W1: tests wait() it; UI polls status
    app.state.launcher = lambda cmd: subprocess.Popen(
        cmd, start_new_session=True)
    app.state.viewer_session = vs         # test seam (snapshot-immunity test)
    # tests: swap for the synchronous run_export
    app.state.export_runner = routes_export.threaded_runner

    # In the order the routes were declared before the split: none of these
    # paths shadows another group's, and within a group the order is kept
    # (/api/stats/{sid}/clipped before /api/stats/{sid}).
    for group in (routes_session, routes_frames, routes_stats, routes_export,
                  routes_config, routes_metadata):
        app.include_router(group.router)

    frontend = Path(__file__).resolve().parents[1] / "frontend"
    if frontend.is_dir():                 # mounted LAST: /api routes win
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=frontend, html=True),
                  name="frontend")

    return app
