"""Path loading: sensor folders autoload their streams with kind decoration.

Bare folders load undecorated (ADR 0005).

Failure semantics (spec §8): a NAMED path fails loud — including the case
where discovery recognizes sensors but every stream dir is empty, and the
case where the only sensor is unclassifiable (the discovery warning becomes
part of the error instead of dying unseen). DISCOVERED problems degrade:
recognized kinds with nothing viewable are listed in session.sensors with a
note (spec F12), never silently dropped.

DISCOVERY IS OPTIONAL (R5): when rsforge cannot be resolved every path is
taken bare — the path itself as one stream, else each immediate subdirectory
that indexes (O2). That covers a stream folder and a sensor folder; a whole
capture root does NOT load without discovery, and says so rather than
pretending. The bare walk is deliberately ONE level: re-deriving a structural
walk would be reimplementing the classifier this repo declined to vendor (R4).
"""
import os
import threading
import warnings as _warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence, cast

from .adapter import (discover, discovery_available, discovery_source,
                      extensions_for, provider_for)
from .core.registry import semantics_for
from .core.session import ViewerSession
from .core.streams import (DEFAULT_WINDOW_S, IndexAborted, Stream,
                           continuous_stream, index_stream,
                           is_continuous, window_count)

_NON_STREAM_DIRS = {"metadata"}
_EMPTY_NOTE = "all stream dirs empty"


def normalize_window(w: Any):
    """Validate an accumulation window (P7).

    Loud BEFORE serving, like every other usage error (spec §8).

    Parameters
    ----------
    w : Any
        The requested window, in seconds; None means the default.

    Returns
    -------
    float or None
        The window as a float, or None for the default.

    Raises
    ------
    ValueError
        If ``w`` is not a positive, finite number (a bool is refused).
    """
    if w is None:
        return None
    if isinstance(w, bool) or not isinstance(w, (int, float)) \
            or w != w or w in (float("inf"), float("-inf")) or w <= 0:
        raise ValueError(f"window must be a positive number of seconds, "
                         f"got: {w!r}")
    return float(w)


def normalize_frame_range(frames: Any):
    """Validate and normalize a stem-number range (Z4, wave 4).

    The ValueError carries a usable message: the API 400s it and the CLI
    exits on it.

    Parameters
    ----------
    frames : Any
        None, or a 2-sequence ``[lo, hi]`` of int-or-None (None = open).

    Returns
    -------
    tuple or None
        ``(lo, hi)``, or None when ``frames`` is None or both bounds are
        None.

    Raises
    ------
    ValueError
        If ``frames`` is not a pair, a bound is not an integer (a bool is
        refused), or lo > hi.
    """
    if frames is None:
        return None
    try:
        lo, hi = frames
    except (TypeError, ValueError):
        raise ValueError("frames must be a [lo, hi] pair") from None
    if not all(v is None or isinstance(v, int) and not isinstance(v, bool)
               for v in (lo, hi)):
        raise ValueError("frames bounds must be integers (or null for open)")
    if lo is None and hi is None:
        return None
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(f"frames range is inverted: {lo} > {hi}")
    return (lo, hi)


def _in_range(key: int, frame_range) -> bool:
    lo, hi = frame_range
    return (lo is None or key >= lo) and (hi is None or key <= hi)


def _range_text(frame_range) -> str:
    lo, hi = frame_range
    return f"{'' if lo is None else lo}:{'' if hi is None else hi}"


def effective_workers(requested: int) -> int:
    """Clamp a requested hydration pool size (Z2, wave 4).

    The pool is configurable — 1 restores the old sequential load; the cap
    is min(cpu//2, 61) (the 61 mirrors the Windows wait-handle ceiling
    rsforge clamps to). RAM is deliberately NOT gated:
    hydration and warming hold metadata only (index dicts, ts maps) — the N
    in-flight partials are objects a sequential load builds anyway.

    Parameters
    ----------
    requested : int
        The requested worker count.

    Returns
    -------
    int
        The count, clamped to [1, min(cpu//2, 61)].
    """
    cap = min(max(1, (os.cpu_count() or 2) // 2), 61)
    return max(1, min(int(requested), cap))


def _stream_specs(entry: dict) -> list[dict]:
    """List the stream specs of a discovery group.

    The streams the group names, or — when it names none — the immediate
    subdirectories of its path, which is what every rsforge capture has
    always meant. Sorted by the provider's `order` first, then by role, so
    "raw accumulation" can be made to sort before "solver input".
    """
    specs = entry.get("streams")
    if specs is None:
        try:
            specs = [{"path": str(c), "role": c.name}
                     for c in sorted(Path(entry["path"]).iterdir())
                     if c.is_dir() and c.name not in _NON_STREAM_DIRS]
        except OSError:
            specs = []
    return sorted(specs, key=lambda s: (s.get("order", 0),
                                        s.get("role") or Path(s["path"]).name))


def stage_sensor(vs: ViewerSession, entry: dict,
                 window: float = DEFAULT_WINDOW_S) -> list[Stream]:
    """Stage a discovery group's streams in the session without indexing them.

    Y4 (wave 3): cheap staging — one iterdir, no per-file work. The rows
    (and their placeholder tiles) exist in the session NOW; hydrate_stream()
    fills each in later. Ids are stable: a Stream's id is its resolved path,
    identical before and after hydration.

    2026-08-21: takes a discovery GROUP (adapter.discover) rather than an
    rsforge SensorInstance. A group's streams may live ANYWHERE on disk —
    that is what lets a producer whose derived streams sit in a parallel tree
    answer "you opened this capture, and here is everything about it" without
    writing into the capture. A named stream path may be a directory (a
    frame-per-file stream) or a file (a continuous source).

    A named path that is missing, or a file no provider claims, becomes an
    error row rather than a silence; so does a non-viewable role. The group
    is also appended to ``vs.sensors``.

    Parameters
    ----------
    vs : ViewerSession
        The session to stage into.
    entry : dict
        A discovery group, as ``adapter.discover`` returns it.
    window : float
        The accumulation window for continuous sources, in seconds (default
        ``DEFAULT_WINDOW_S``).

    Returns
    -------
    list[Stream]
        The streams staged for hydration: every stream the group names,
        except one whose id the session already holds.
    """
    staged: list[Stream] = []
    group: list[Stream] = []     # the sensor row counts what it names
    kind = entry.get("kind")
    for spec in _stream_specs(entry):
        pth = Path(spec["path"])
        role = spec.get("role") or pth.stem
        name = spec.get("label") or (pth.name if pth.is_dir() else pth.stem)
        if pth.is_dir():
            s = Stream(path=pth, name=name, index={}, ext="", status="staged")
        elif pth.is_file() and pth.suffix.lower() in extensions_for("continuous"):
            s = continuous_stream(pth, t_start=0.0, t_end=0.0, window=window,
                                  name=name, provisional=True)
            s.status = "staged"
        else:                       # named but unusable: a row, not a silence
            s = Stream(path=pth, name=name, index={}, ext=pth.suffix.lower(),
                       status="error")
            s.error = ("no provider claims this file"
                       if pth.is_file() else "not found")
        s.kind = kind
        s.stream_role = role
        s.meta["sensor_dir"] = entry["path"]
        if spec.get("stems"):
            # P: the producer named this stream, so it may also say how its
            # filenames carry the frame number (default stays purely numeric)
            s.meta["stems"] = spec["stems"]
        sem = semantics_for(kind, role)
        if not sem.viewable and not s.error:
            s.error = sem.note or "not viewable in v1"
        if vs.add_stream(s):     # already loaded: not staged, so never
            staged.append(s)     # hydrated (see add_stream)
        group.append(s)
    live = [s for s in group if s.status != "error"]
    vs.sensors.append({"path": entry["path"], "actor": entry["label"],
                       "kind": kind, "streams": len(live),
                       "note": entry.get("note")
                       or (None if live else "no viewable streams yet"),
                       # #11 (feedback wave): provenance — WHICH provider
                       # said so, now that several may answer for one path
                       "source": entry.get("source") or discovery_source()})
    return staged


def hydrate_stream(
        vs: ViewerSession, s: Stream, *,
        progress: Optional[Callable[[int], None]] = None,
        should_abort: Optional[Callable[[], bool]] = None,
        frame_range: Optional[tuple[Optional[int], Optional[int]]] = None,
) -> None:
    """Index one staged stream IN PLACE.

    The status goes indexing -> loaded, or error (empty/unreadable dir), or
    cancelled (IndexAborted). A pre-set error (non-viewable profile note)
    survives hydration. A continuous stream resolves its span instead
    (``resolve_span``); any exception there is an error row, never fatal.

    Parameters
    ----------
    vs : ViewerSession
        The session; its continuous hooks resolve a continuous span.
    s : Stream
        The staged stream.
    progress : Optional[Callable[[int], None]]
        Called with the live file (or event) count.
    should_abort : Optional[Callable[[], bool]]
        Polled during the scan; True cancels it.
    frame_range : Optional[tuple[Optional[int], Optional[int]]]
        Z4, frame-per-file streams only: drops out-of-range stem keys before
        the index lands (the scan itself costs the same — everything
        downstream shrinks); filtered-to-empty is an error row, same as an
        empty dir.
    """
    s.status = "indexing"
    if is_continuous(s):
        try:
            resolve_span(s,
                         cache_dir=cast(Optional[Path], vs.source_cache_dir),
                         materialize=cast(Optional[Callable[[Stream], Any]],
                                          vs.materialize_source),
                         opener=cast(Optional[Callable[..., Any]],
                                     vs.open_source),
                         progress=progress, should_abort=should_abort)
        except IndexAborted:
            # P11: a cancelled sweep DISCARDS its partial index, matching
            # wave 3's terminal cancel. Resumable partials are an idea, not
            # a v1 promise — resuming needs the same decoder state as seeking.
            s.status = "cancelled"
            return
        except Exception as e:                  # degrade, never fatal (P12)
            s.error = str(e)
            s.status = "error"
            return
        s.status = "loaded"
        return
    try:
        fresh = index_stream(s.path, strict=True,
                             stems=s.meta.get("stems"),
                             progress=progress, should_abort=should_abort)
    except IndexAborted:
        s.status = "cancelled"
        return
    except ValueError as e:
        if not s.error:
            s.error = str(e)
        s.status = "error"
        return
    if frame_range is not None:
        s.meta["frame_range"] = tuple(frame_range)   # _ts() reads this (W4)
        fresh.index = {k: v for k, v in fresh.index.items()
                       if _in_range(k, frame_range)}
        if not fresh.index:
            if not s.error:
                s.error = f"no frames in range {_range_text(frame_range)}"
            s.status = "error"
            return
    s.index, s.ext = fresh.index, fresh.ext
    if fresh.error and not s.error:
        s.error = fresh.error              # key-collision note
    s.status = "loaded"


def _hydrate_all(vs, flat, *, workers=1, progress=None,
                 should_abort=None, frame_range=None) -> None:
    """Hydrate staged streams through a bounded pool (Z2, wave 4).

    workers=1 is the old sequential loop (a one-worker map runs in submit
    order). Progress detail is AGGREGATE now: ``i`` = streams completed
    (+1 while any is running), ``streams`` = {sid: live file count} so
    several rows can tick at once; ``stream``/``files`` still name the
    latest reporter (the pre-wave shape). Emits never run under the lock —
    a blocking progress callback (tests gate on one) must not deadlock the
    other workers.
    """
    n = len(flat)
    lock = threading.Lock()
    agg = {"done": 0, "live": {}}

    def emit(sid, files):
        with lock:
            agg["live"][sid] = files
            detail = {"stream": sid, "files": files,
                      "i": min(agg["done"] + 1, n), "n": n,
                      "streams": dict(agg["live"])}
        progress("indexing", detail)

    def one(s):
        if should_abort is not None and should_abort(s):
            s.status = "cancelled"
        else:
            cb = ((lambda nf, _s=s: emit(_s.stream_id, nf))
                  if progress else None)
            ab = ((lambda _s=s: should_abort(_s))
                  if should_abort is not None else None)
            if cb:
                cb(0)
            hydrate_stream(vs, s, progress=cb, should_abort=ab,
                           frame_range=frame_range)
        with lock:
            agg["done"] += 1
            agg["live"].pop(s.stream_id, None)

    if workers <= 1:
        for s in flat:
            one(s)
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(one, flat))


def load_paths(paths: Iterable[str | Path], *,
               session: Optional[ViewerSession] = None,
               progress: Optional[Callable[[str, dict], None]] = None,
               should_abort: Optional[Callable[[Stream], bool]] = None,
               workers: int = 1,
               frame_range: Optional[Sequence[Optional[int]]] = None,
               window: Optional[float] = None) -> ViewerSession:
    """Load folders into a session: discover, stage, then hydrate.

    With a discovery provider, each path's groups are staged and hydrated;
    without one, or when no provider recognizes the path, it loads bare
    (the path as one stream, else each immediate subdirectory). Sync
    callers get stage+hydrate back-to-back — indistinguishable from the old
    inline load. A failed bare load raises the ValueError of ``_load_bare``.

    Parameters
    ----------
    paths : Iterable[str | Path]
        The folders, loaded strictly in order.
    session : Optional[ViewerSession]
        The session to load into; None makes a new one.
    progress : Optional[Callable[[str, dict], None]]
        X4/Y4: ``progress(phase, detail)`` — "walking" (discovery: scanned
        and sensors counts), then "indexing" (stream id, i/n, live file
        counts).
    should_abort : Optional[Callable[[Stream], bool]]
        Y2: consulted before AND during each stream's hydration — aborted
        streams are marked cancelled, never silently dropped.
    workers : int
        Z2: bounds the hydration pool per path (default 1); paths themselves
        stay strictly sequential.
    frame_range : Optional[Sequence[Optional[int]]]
        Z4: keep only stem keys in [lo, hi] (either bound None = open) for
        EVERY path in this call; None (the default) loads everything.
    window : Optional[float]
        P7: the accumulation window for CONTINUOUS streams found on these
        paths, in seconds; None uses the default.

    Returns
    -------
    ViewerSession
        ``session``, or the new session.

    Raises
    ------
    ValueError
        If a path is not a directory, or if a discovered path has nothing
        that indexed and every sensor note says its stream dirs are empty.
        ``frame_range`` that does not normalize raises too.
    """
    vs = session or ViewerSession()
    frame_range = normalize_frame_range(frame_range)
    for p in paths:
        p = Path(p)
        if not p.is_dir():
            raise ValueError(f"path does not exist or is not a directory: {p}")
        vs.load_roots.append(str(p.resolve()))
        if not discovery_available():
            _load_bare(vs, p, frame_range, workers=workers,   # R5: no
                       progress=progress,      # classification without a
                       should_abort=should_abort,         # discovery provider
                       window=window)
            continue
        with _warnings.catch_warnings(record=True) as caught:
            _warnings.simplefilter("always")
            # 2026-08-21: ALL providers are asked, and each answers in the
            # general group shape. What used to be here — rsforge's warn flag
            # and its analysis_output exclusion — lives in rsforge's own
            # declaration (src/rsviewer_provider.py there) since 2026-08-24,
            # which is where provider knowledge belongs.
            instances = discover(
                p, progress=(lambda scanned, found: progress(
                    "walking", {"scanned": scanned, "sensors": found}))
                if progress else None)
        vs.load_warnings.extend(str(w.message) for w in caught)
        if instances:
            # Y4: stage EVERYTHING first — the whole tree is visible before
            # the first slow index starts — then hydrate stream by stream.
            staged_by_sensor = [
                (inst, stage_sensor(vs, inst, window or DEFAULT_WINDOW_S))
                for inst in instances]
            flat = [s for _, group in staged_by_sensor for s in group]
            _hydrate_all(vs, flat, workers=workers, progress=progress,
                         should_abort=should_abort, frame_range=frame_range)
            # the fail-loud aggregate keeps its OLD meaning: a named path
            # where nothing indexed. Empty dirs are error ROWS now (they
            # stay visible, Y5-red) — the sensors note carries the summary.
            added = sum(1 for s in flat if s.status == "loaded")
            for inst, group in staged_by_sensor:
                entry = next(x for x in vs.sensors
                             if x["path"] == inst["path"])
                # stage_sensor gave every stream of the group a role
                dead = [cast(str, s.stream_role) for s in group
                        if s.status == "error"]
                if group and dead and not any(
                        s.status == "loaded" for s in group):
                    entry["note"] = f"{_EMPTY_NOTE}: {', '.join(dead)}"
            if added == 0 and flat and all(
                    s.status in ("error", "cancelled") for s in flat):
                notes = [x["note"] for x in vs.sensors if x["note"]]
                if notes and all(n.startswith(_EMPTY_NOTE)
                                 for n in notes if n != "no viewable streams yet"):
                    detail = "; ".join(
                        f"{x['kind']}: {x['note']}" for x in vs.sensors
                        if x["note"] and x["note"].startswith(_EMPTY_NOTE))
                    raise ValueError(f"nothing viewable under {p} ({detail})")
        else:
            _load_bare(vs, p, frame_range, workers=workers,
                       progress=progress, should_abort=should_abort,
                       window=window)
    return vs


def _continuous_streams(p: Path, window: float) -> list[Stream]:
    """Files in ``p`` a continuous provider claims (P4/P12).

    Recognition is by EXTENSION CLAIM, not by guessing: the provider that
    wrote the format is the honest source of "these are events". Staged with
    a provisional one-frame span — the real span costs an open(), which is
    hydration's job, not discovery's (P8: something usable immediately,
    correctness filling in behind).
    """
    exts = extensions_for("continuous")
    if not exts:
        return []
    out: list[Stream] = []
    try:
        entries = sorted(p.iterdir())
    except OSError:
        return []
    for f in entries:
        if not f.is_file() or f.suffix.lower() not in exts:
            continue
        s = continuous_stream(f, t_start=0.0, t_end=0.0, window=window,
                              provisional=True)
        s.status = "staged"
        prov = provider_for("continuous", f.suffix)
        hint = prov.classes["continuous"].get("kind") if prov else None
        if hint:
            # grill Q4: a provider hint sets the DEFAULT profile; `treat as`
            # still overrides it, always.
            s.kind, s.stream_role = hint, "raw"
        out.append(s)
    return out


def resolve_span(s: Stream, *, cache_dir: Optional[Path] = None,
                 materialize: Optional[Callable[[Stream], Any]] = None,
                 opener: Optional[Callable[..., Any]] = None,
                 progress: Optional[Callable[[int], None]] = None,
                 should_abort: Optional[Callable[[], bool]] = None) -> None:
    """Give a staged continuous stream its real timeline (P8).

    A provider that can seek reports its span from ``open()``; one that can
    only ``load_all`` pays a whole-file decode, which is exactly why the span
    is resolved during HYDRATION, on the staged-row machinery with its live
    ticker and working cancel, rather than at discovery.

    A provider that cannot report ``t_end`` cheaply leaves the stream
    provisional: the timeline then GROWS as its sweep proceeds instead of
    blocking, which is the fallback, not a failure.

    Parameters
    ----------
    s : Stream
        A staged continuous stream.
    cache_dir : Optional[Path]
        P10: the only directory the provider may write its index into.
    materialize : Optional[Callable[[Stream], Any]]
        For a load_all-only provider: decodes and caches the whole file,
        which sets the span. None leaves the span to the first frame
        request.
    opener : Optional[Callable[..., Any]]
        Opens the source through the session, so the handle is reused; None
        calls the provider's ``open`` directly.
    progress : Optional[Callable[[int], None]]
        Passed to the provider's ``open``.
    should_abort : Optional[Callable[[], bool]]
        Passed to the provider's ``open``.

    Raises
    ------
    ValueError
        If no provider claims the stream's extension.
    """
    c = s.meta["continuous"]
    prov = provider_for("continuous", s.ext)
    if prov is None:
        raise ValueError(f"no provider claims {s.ext}")
    seek = prov.call("continuous", "open")
    if seek is None:
        # load_all only: the span costs a whole-file decode, which spends the
        # SOURCES budget — so the composition root does it and caches it, and
        # this stream is loaded once that returns. Without the hook (a bare
        # session) the span arrives with the first frame request instead.
        if materialize is not None:
            materialize(s)
        return
    # P8: open() may take 30 s on a multi-GB file. It rides the SAME machinery
    # wave 3 built for the 100k-JSON walk — a climbing count (no total is
    # knowable mid-sweep, feedback wave 3 c4) and a cancel that actually aborts.
    # Through the session's opener when there is one, so the handle survives
    # to serve frames instead of being swept a second time.
    if opener is not None:
        src = opener(s, progress=progress, should_abort=should_abort)
    else:
        src = seek(s.path, cache_dir,
                   progress=progress, should_abort=should_abort)
    t0 = float(getattr(src, "t_start", 0.0) or 0.0)
    t1 = getattr(src, "t_end", None)
    # `sweeping` is how a provider says "t_end is how far I have got, not the
    # end" — P8's fallback needed a name. Absent means the span is final,
    # which is the common case and costs an unaware provider nothing.
    sweeping = bool(getattr(src, "sweeping", False))
    c.update({"t_start": t0, "width": int(getattr(src, "width", 0)),
              "height": int(getattr(src, "height", 0)),
              "count": int(getattr(src, "count", 0) or 0)})
    if t1 is None:
        c["provisional"] = True         # nothing to draw a timeline from yet
        return
    c.update({"t_end": float(t1), "provisional": sweeping})
    s.index = {k: s.path for k in range(window_count(t0, float(t1),
                                                     c["window"]))}


def _apply_range(s: Stream, frame_range) -> bool:
    """Z4 for bare streams: filter in place; False = nothing left."""
    if frame_range is None:
        return True
    s.meta["frame_range"] = tuple(frame_range)
    s.index = {k: v for k, v in s.index.items() if _in_range(k, frame_range)}
    return bool(s.index)


def _load_bare(vs: ViewerSession, p: Path, frame_range=None, *,
               workers=1, progress=None, should_abort=None,
               window=None) -> None:
    """Load the path as one stream, else each immediate subdir that indexes.

    O2: one level only. Applied whether or not discovery ran — a folder that
    discovery does not recognize behaves the same either way, which is the
    point: with rsforge absent EVERY folder arrives here.
    """
    cont = _continuous_streams(p, window or DEFAULT_WINDOW_S)
    if cont:
        # a folder holding a claimed time-spanning file is NOT a broken frame
        # folder — before this it raised "no frame files" and died there.
        #
        # P8: these go through STAGING even though the rest of the bare path
        # is synchronous. Resolving a span can sweep a multi-GB file for 30 s,
        # and that is exactly the work wave 3 built the staged row for — the
        # tree appears at once, the row ticks, and cancel actually aborts.
        cont = [s for s in cont if vs.add_stream(s)]   # not already loaded
        _hydrate_all(vs, cont, workers=workers, progress=progress,
                     should_abort=should_abort)
        return
    try:
        s = index_stream(p)
        if not _apply_range(s, frame_range):   # named path: loud (spec §8)
            raise ValueError(
                f"no frames in range {_range_text(frame_range)} in {p}")
        vs.add_stream(s)
        return
    except ValueError as e:
        first = e
    added = 0
    for child in sorted(p.iterdir()):
        if not child.is_dir() or child.name in _NON_STREAM_DIRS:
            continue
        try:
            s = index_stream(child, strict=True)
        except ValueError:
            continue
        if not _apply_range(s, frame_range):   # discovered problem: degrade
            continue
        s.stream_role = child.name
        vs.add_stream(s)
        added += 1
    if added:
        return
    extra = ("; " + "; ".join(vs.load_warnings) if vs.load_warnings else "")
    if not discovery_available():
        extra += ("; sensor discovery is unavailable (no provider supplies "
                  "it) — point at one with: rsview --provider-path <path to "
                  "the provider's checkout>")
    raise ValueError(f"{first}{extra}") from None
