"""Stats routes.

A stream's stats snapshot, the clipped share of a window, and the exact
(full-scan) refinement.
"""
import threading

from fastapi import APIRouter, Depends

from rsviewer.server.context import ViewerContext, get_ctx


router = APIRouter()


@router.get("/api/stats/{sid:path}/clipped")
def clipped(sid: str, lo: float, hi: float,
            ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/stats/{sid}/clipped: estimate how much a window clips.

    Parameters
    ----------
    sid : str
        The stream id.
    lo : float
        The window's lower bound, in the stream's units.
    hi : float
        The window's upper bound, in the stream's units.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``clipped_pct``: the percentage of sampled finite values outside
        [lo, hi].

    Raises
    ------
    HTTPException
        404 for an unknown stream.
    """  # noqa: DOC502 -- raised by ctx.stream
    st = ctx.stats(ctx.stream(sid))
    return {"clipped_pct": st.clipped(lo, hi)}


@router.get("/api/stats/{sid:path}")
def get_stats(sid: str, ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/stats/{sid}: return a stream's stats.

    Parameters
    ----------
    sid : str
        The stream id.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``StreamStats.snapshot()``.

    Raises
    ------
    HTTPException
        404 for an unknown stream.
    """  # noqa: DOC502 -- raised by ctx.stream
    return ctx.stats(ctx.stream(sid)).snapshot()


@router.post("/api/stats/{sid:path}/exact")
def exact(sid: str, ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/stats/{sid}/exact: start the exact (full-scan) refinement.

    It runs on a background thread unless the stats are already exact or
    refining.

    Parameters
    ----------
    sid : str
        The stream id.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The stats snapshot as the request leaves (status "refining" while
        the scan runs).

    Raises
    ------
    HTTPException
        404 for an unknown stream.
    """  # noqa: DOC502 -- raised by ctx.stream
    st = ctx.stats(ctx.stream(sid))
    if st.status != "exact" and st.begin_refining():
        threading.Thread(target=st.finish_exact, daemon=True).start()
    return st.snapshot()
