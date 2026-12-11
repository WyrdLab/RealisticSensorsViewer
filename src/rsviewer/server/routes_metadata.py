"""Per-frame metadata routes.

One stream's bulk timestamp map, and one frame's metadata JSON as the one
reader sees it.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from rsviewer.core.timestamps import capture_time
from rsviewer.server.context import ViewerContext, get_ctx


router = APIRouter()


@router.get("/api/timestamps/{sid:path}")
def timestamps(sid: str, ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/timestamps/{sid}: the bulk stem->ns map for ONE stream.

    The v1.1 recorded debt. The client needs a whole map to render seconds
    during playback; per-(sid,key) /api/metadata calls were the chatty
    stand-in. Keys are the sensor's, not this stream's index — a stem the
    stream dropped still HAS a stamp, and the caller only ever asks about stems
    it is displaying.

    Parameters
    ----------
    sid : str
        The stream id.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``sid`` and ``map``: frame key (as a string) to ``capture_end_ns``.

    Raises
    ------
    HTTPException
        404 for an unknown stream, or when the sensor has no timestamp
        metadata.
    """
    m = ctx.ts(ctx.stream(sid))
    if not m:
        raise HTTPException(404, {"reason": "no timestamp metadata"})
    return {"sid": sid, "map": {str(k): v for k, v in m.items()}}


@router.get("/api/metadata/{sid:path}/{key}")
def metadata(sid: str, key: int, ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/metadata/{sid}/{key}: return one frame's metadata JSON.

    Read from the ``metadata`` dir beside the stream folder. When the one
    reader finds a capture time, ``capture_start_ns`` and
    ``capture_end_ns`` are added beside the file's own fields (never over
    them).

    Parameters
    ----------
    sid : str
        The stream id.
    key : int
        The frame key; the file is ``<key:06d>.json``.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The parsed JSON (returned as parsed even if it is not an object).

    Raises
    ------
    HTTPException
        404 for an unknown stream, or when there is no metadata file for
        the key; 422 when it is not valid JSON.
    """
    s = ctx.stream(sid)
    md_file = Path(s.path).parent / "metadata" / f"{key:06d}.json"
    # P1: the existence check comes FIRST. Loading the map ahead of it
    # made every 404 pay the full metadata walk (2.5 s on the real
    # capture) to answer "that file is not there".
    if not md_file.is_file():
        raise HTTPException(404, {"reason": "no metadata for key"})
    import json
    try:
        md = json.loads(md_file.read_text())
    except json.JSONDecodeError as e:
        raise HTTPException(422, {"reason": f"corrupt metadata: {e}"})
    # The ONE reader decides this file's capture time; an old-form file
    # gains the new names beside its own (the panel shows what is on
    # disk, plus what the viewer syncs on). No map walk — it read this
    # same file.
    ct = capture_time(md) if isinstance(md, dict) else None
    if ct is not None and ct.start is not None:
        md.setdefault("capture_start_ns", ct.start)
        md.setdefault("capture_end_ns", ct.end)
    return md
