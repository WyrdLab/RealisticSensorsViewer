"""Export routes: start an export (one job at a time), its status, cancel."""
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException

from rsviewer.core.registry import controls_class
from rsviewer.core.streams import is_continuous
from rsviewer.server.context import ViewerContext, get_app_state, get_ctx
from rsviewer.server.export import (ExportEntry, ExportJob, run_export,
                                    safe_dirname)
from rsviewer.server.rendering import render_snapshot


router = APIRouter()


def threaded_runner(job: ExportJob,
                    write_frame: Callable[[ExportEntry, int], Optional[Path]]):
    """Run an export on a daemon thread (the served ``export_runner``).

    Parameters
    ----------
    job : ExportJob
        The job to run.
    write_frame : Callable[[ExportEntry, int], Optional[Path]]
        Writes one frame (see ``run_export``).
    """
    threading.Thread(target=run_export, args=(job, write_frame),
                     daemon=True).start()


def _keys_in_range(ctx, s, lo: int, hi: int) -> list[int]:
    if ctx.vs.sync == "timestamp":
        m = ctx.ts(s)
        return sorted(k for k, t in (m or {}).items() if lo <= t <= hi)
    return [k for k in sorted(s.index) if lo <= k <= hi]


@router.post("/api/export")
def start_export(body: dict, ctx: ViewerContext = Depends(get_ctx),
                 app_state: Any = Depends(get_app_state)):
    """POST /api/export: snapshot the selection's view and start one export.

    View settings are frozen now; the job runs through
    ``app_state.export_runner``. In timestamp sync the range is in
    ``capture_end_ns``, otherwise in frame keys.

    Parameters
    ----------
    body : dict
        ``format`` ("raw" or "png"), ``convert`` (None, "mp4" or "gif"; png
        only), ``fps`` (1 to 120, default 15), ``from_key`` and ``to_key``
        (the inclusive range), ``dest`` (the destination folder) and
        ``streams`` (stream ids).
    ctx : ViewerContext
        The app's shared state (injected).
    app_state : Any
        ``app.state`` (injected), for its ``export_runner``.

    Returns
    -------
    dict
        The new job's status.

    Raises
    ------
    HTTPException
        400 for an invalid format, convert, fps, body or range, a ``dest``
        inside a loaded folder, or no frames in range; 404 for an unknown
        stream; 409 while another export runs; 422 when a global-normalized
        stream without a levels op has no usable stats.
    """
    fmt = body.get("format")
    if fmt not in ("raw", "png"):
        raise HTTPException(400, {"reason": "format must be raw|png"})
    convert = body.get("convert")
    if convert not in (None, "mp4", "gif"):
        raise HTTPException(400, {"reason": "convert must be mp4|gif"})
    if convert and fmt != "png":
        raise HTTPException(400, {"reason": "convert needs format=png"})
    fps = body.get("fps", 15)
    if not (isinstance(fps, int) and 1 <= fps <= 120):
        raise HTTPException(400, {"reason": "fps must be 1..120"})
    try:
        lo, hi = int(body["from_key"]), int(body["to_key"])
        dest = Path(body["dest"]).resolve()
        sids = list(body["streams"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(
            400, {"reason": "body needs streams, from_key, to_key, dest"})
    if lo > hi or not sids:
        raise HTTPException(400, {"reason": "empty selection or range"})
    streams = [ctx.stream(sid) for sid in sids]        # 404s on unknown
    fences = ({s.path.resolve() for s in ctx.vs.streams}
              | {Path(x["path"]).resolve() for x in ctx.vs.sensors}
              | {Path(r) for r in ctx.vs.load_roots})
    for f in fences:                  # never write inside a loaded folder
        if dest == f or f in dest.parents:
            raise HTTPException(
                400, {"reason": f"dest is inside loaded folder {f}"})
    job = ExportJob(fmt=fmt, dest=dest, convert=convert, fps=fps)
    used: dict[str, int] = {}
    for s in streams:
        state = ctx.vs.states[s.stream_id]
        sem = ctx.semantics(s)   # D2: honours `treat as`
        if controls_class(sem, s.ext) == "polarity":
            # X2: no stats/clim gate — polarity needs neither
            entry = ExportEntry(stream=s,
                                snapshot={"controls": "polarity",
                                          "polarity": state.polarity},
                                subdir=safe_dirname(s))
            n = used.get(entry.subdir, 0)
            used[entry.subdir] = n + 1
            if n:
                entry.subdir = f"{entry.subdir}__{n + 1}"
            job.work.extend((entry, k) for k in _keys_in_range(ctx, s, lo, hi))
            continue
        st = ctx.stats(s)
        snap_stats = st.snapshot()
        # A levels op carries its own absolute window, so unusable
        # global stats are not a blocker in that case — the export can
        # render exactly what the screen is showing.
        has_levels = any(o.get("op") == "levels" for o in state.ops)
        if (state.norm_mode == "global" and not has_levels
                and (snap_stats["vmin"] is None
                     or snap_stats["vmax"] is None)):
            raise HTTPException(422, {
                "reason": f"stats unavailable for {s.name} "
                          f"({snap_stats['error']}) — fix the stream or "
                          "pin a manual range before a global export"})
        snap = {"norm_mode": state.norm_mode,
                "ops": [dict(o) for o in state.ops],   # frozen at Go
                "cmap": state.cmap or sem.cmap,
                "global_clim": [snap_stats["vmin"], snap_stats["vmax"]]}
        subdir = safe_dirname(s)
        n = used.get(subdir, 0)
        used[subdir] = n + 1
        if n:
            subdir = f"{subdir}__{n + 1}"
        entry = ExportEntry(stream=s, snapshot=snap, subdir=subdir)
        job.work.extend((entry, k) for k in _keys_in_range(ctx, s, lo, hi))
    if not job.work:
        raise HTTPException(400, {"reason": "no frames in range"})

    copied_sources: set = set()

    def write_frame(entry, key):
        s = entry.stream
        outdir = job.dest / entry.subdir
        outdir.mkdir(parents=True, exist_ok=True)
        if job.fmt == "raw":
            src = s.index[key]
            if is_continuous(s):
                # P6: many keys point at ONE file. Copying per key would
                # write the same multi-GB source N times into a single
                # colliding name. "Raw" for a time-spanning stream means
                # the source itself — copy it once; later keys wrote
                # nothing, which write_frame already expresses as None.
                if s.stream_id in copied_sources:
                    return None
                copied_sources.add(s.stream_id)
            out = outdir / src.name
            shutil.copy2(src, out)
            return out
        out = outdir / f"{key:06d}.png"
        out.write_bytes(render_snapshot(ctx, s, key, entry.snapshot))
        return out

    with ctx.export_lock:
        j0 = ctx.export_state["job"]
        if j0 is not None and not j0.finished:
            raise HTTPException(409, {"reason":
                                      "an export is already running"})
        ctx.export_state["job"] = job
    app_state.export_runner(job, write_frame)
    return job.status()


@router.get("/api/export/status")
def export_status(ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/export/status: report the current or last export.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The job's status, or ``{"status": "idle"}`` when none has run.
    """
    job = ctx.export_state["job"]
    return job.status() if job else {"status": "idle"}


@router.post("/api/export/cancel")
def export_cancel(ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/export/cancel: stop the running export between frames.

    Written files are kept.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The job's status as the request leaves. The job only stops at the
        next frame, so this usually still says "running"; "cancelled"
        appears in ``status()`` once the job has finished.

    Raises
    ------
    HTTPException
        404 when no export is running.
    """
    job = ctx.export_state["job"]
    if job is None or job.finished:
        raise HTTPException(404, {"reason": "no export running"})
    job.cancelled = True
    return job.status()
