"""capture_end_ns sync — cross-sensor alignment by capture time.

Every per-frame sensor record carries `capture_start_ns` / `capture_end_ns`
(integer ns, world time; end == start for an instant sensor, a window for
DVS/IMU) — RS ADR-0034, adopted by the thermal host project's
`docs/plans/2026-09-25-capture-time-fields.md` (step 4). Streams sync on
`capture_end_ns`: it is THIS frame's render instant for every sensor, while
a DVS/IMU window STARTS at the previous render — start is not shared across
sensors, end is. One of the viewer's two sync keys (spec Decision 4); the
filename stem is the other.

Absent metadata/ hides the mode (spec §8): loader returns None, never raises.
"""
import json
import math
import os
import threading as _threading
from pathlib import Path
from typing import Callable, NamedTuple, Optional, TypeGuard

from .streams import frame_key_from_stem


def _is_int(v) -> TypeGuard[int]:
    return isinstance(v, int) and not isinstance(v, bool)


# What a record's reading says beyond its value. The server words each one
# as ONE load warning per metadata dir (`walk_notes`).
CONVERTED = "converted"            # old form, converted to the new fields
UNCONVERTIBLE = "unconvertible"    # old sensor form without a finite delta_time
BAD_START = "bad_start"            # capture_start_ns present but not an int
BAD_END = "bad_end"                # capture_end_ns present but not an int


class CaptureTime(NamedTuple):
    """One record's capture time, as ``capture_time`` reads it.

    Attributes
    ----------
    start : Optional[int]
        ``capture_start_ns``; None when the record has no usable time.
    end : Optional[int]
        ``capture_end_ns``, the SYNC key; None when there is no join key.
    note : Optional[str]
        None, or one of CONVERTED, UNCONVERTIBLE, BAD_START, BAD_END.
    """

    start: Optional[int]           # None: this record has no usable time
    end: Optional[int]             # the SYNC key; None: no join key
    note: Optional[str]            # None, or one of the constants above


def capture_time(record: dict) -> CaptureTime:
    """Read a per-frame record's capture time: THE reader.

    Everything downstream reads only this, never a time field by name.

    New form (RS ADR-0034): `capture_start_ns`, with `capture_end_ns`
    defaulting to start (an instant). A present-but-malformed field is never
    silently repaired: a non-int start has NO time (BAD_START — it does not
    fall through to the old path); a non-int end has no JOIN key (BAD_END) —
    substituting start would shift a window stream by one frame.

    Old form — "old data, not old code" (the thermal host project's plan 2026-09-25 §3):
    - TrackedActors (the `actors` SHAPE — old TrackedActors carry
      `delta_time` too, so its absence cannot identify them) were stamped
      at start: start = `timestamp_ns`.
    - Sensor metadata was stamped at start + the NOMINAL step, computed in
      RS as ``start + static_cast<int64>(double(float32 dt) * 1e9)`` — so
      start = ``timestamp_ns − int(delta_time·1e9)``, TRUNCATED to match.
      round() is 1 ns early on real data (M2Demo_1790327525 frame 1:
      ts 20301487026, dt 0.20000000298023224 -> start 20101487024, which
      equals that frame's TrackedActors timestamp_ns).
    - A sensor record without a finite `delta_time` cannot be converted
      (UNCONVERTIBLE); it is never guessed to be a TrackedActors record.
    Old records are instants (end = start): old DVS/IMU windows cannot be
    recovered, best effort.

    Parameters
    ----------
    record : dict
        One parsed per-frame metadata JSON.

    Returns
    -------
    CaptureTime
        Start and end in integer ns of world time, and a note.
    """
    if "capture_start_ns" in record:
        start = record["capture_start_ns"]
        if not _is_int(start):
            return CaptureTime(None, None, BAD_START)
        if "capture_end_ns" not in record:
            return CaptureTime(start, start, None)
        end = record["capture_end_ns"]
        if not _is_int(end):
            return CaptureTime(start, None, BAD_END)
        return CaptureTime(start, end, None)
    ts = record.get("timestamp_ns")
    if not _is_int(ts):
        return CaptureTime(None, None, None)
    if "actors" in record:
        return CaptureTime(ts, ts, CONVERTED)
    dt = record.get("delta_time")
    if (not isinstance(dt, (int, float)) or isinstance(dt, bool)
            or not math.isfinite(dt)):
        return CaptureTime(None, None, UNCONVERTIBLE)
    start = ts - int(dt * 1e9)
    return CaptureTime(start, start, CONVERTED)


def _read_one(f: Path):
    """Read one metadata file into ``(key, end_or_None, note)``.

    The map is keyed on `capture_end_ns`, the cross-sensor join. None for a
    non-frame or unreadable file.
    """
    key = frame_key_from_stem(f.stem, strict=True)
    if key is None:
        return None
    try:
        rec = json.loads(f.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(rec, dict):
        return None
    ct = capture_time(rec)
    return key, ct.end, ct.note


# Per metadata dir (lexical abspath): the notes its LAST walk raised.
# Replaced, never accumulated — a dir rewritten in the new form walks clean
# and loses its old notes. The server words each as one load warning.
_NOTES: dict[str, frozenset[str]] = {}


def walk_notes(metadata_dir: str | Path) -> frozenset[str]:
    """Return the notes a metadata dir's last walk (or persisted map) raised.

    Parameters
    ----------
    metadata_dir : str | Path
        The metadata directory; keyed by its lexical absolute path.

    Returns
    -------
    frozenset[str]
        Note constants (CONVERTED, UNCONVERTIBLE, BAD_START, BAD_END); empty
        when none.
    """
    return _NOTES.get(os.path.abspath(str(metadata_dir)), frozenset())


def _set_notes(key: str, notes) -> None:
    if notes:
        _NOTES[key] = frozenset(notes)
    else:
        _NOTES.pop(key, None)


def load_timestamp_map(
        metadata_dir: str | Path, *,
        progress: Optional[Callable[[int, int], None]] = None,
        frame_range: Optional[tuple[Optional[int], Optional[int]]] = None,
) -> Optional[dict[int, int]]:
    """Walk a metadata dir into a frame-key to ``capture_end_ns`` map.

    Reads every ``*.json`` with a numeric stem. Records the walk's notes
    (see ``walk_notes``).

    Parameters
    ----------
    metadata_dir : str | Path
        The metadata directory.
    progress : Optional[Callable[[int, int], None]]
        Called with (read, total) every 5000 files and once at the end.
    frame_range : Optional[tuple[Optional[int], Optional[int]]]
        Z4: read only stems in [lo, hi] (either bound None = open).

    Returns
    -------
    dict[int, int] or None
        Frame key to ``capture_end_ns`` (integer ns); None when the dir is
        absent or no record has a join key.
    """
    # feedback wave #3: a ThreadPoolExecutor over the reads was MEASURED
    # 11x SLOWER than this loop on local storage (35.3 s vs 3.0 s per 100k,
    # tmpfs, 2026-08-18) — the per-file cost is GIL-bound json parsing, not
    # IO latency, so the pool only adds dispatch. The walk stays serial; the
    # persistent layer below (30 ms warm) and the loader's background
    # prewarm are what make 100k-frame sensors livable.
    d = Path(metadata_dir)
    if not d.is_dir():
        return None
    files = sorted(d.glob("*.json"))
    if frame_range is not None:
        # Z4: filter by stem BEFORE the reads — skipping the json parse is
        # the entire point of a ranged walk (the glob still lists names).
        lo, hi = frame_range
        files = [f for f in files
                 if (k := frame_key_from_stem(f.stem, strict=True)) is not None
                 and (lo is None or k >= lo) and (hi is None or k <= hi)]
    out: dict[int, int] = {}
    notes: set[str] = set()
    # Y3 (wave 3): unlike the index scan, the walk KNOWS its total — report
    # (read, total) every 5000 files and once at the end.
    for i, f in enumerate(files, 1):
        r = _read_one(f)
        if r is not None:
            if r[1] is not None:
                out[r[0]] = r[1]
            if r[2] is not None:
                notes.add(r[2])
        if progress is not None and i % 5000 == 0:
            progress(i, len(files))
    if progress is not None:
        progress(len(files), len(files))
    _set_notes(os.path.abspath(str(d)), notes)
    return out or None


# --- persistent layer (W4, feedback wave) ------------------------------------
# One JSON per metadata dir under <config>/tscache/, validated by the dir's
# mtime — the SAME staleness caveat the in-memory cache above records (P1).
# Writes go to the CONFIG dir only, never into a capture; inactive without one
# (D7's rule: bare create_app never touches the developer's real config).
_PERSIST: Optional[Path] = None

# DEBT (review finding 16, accepted 2026-08-18): persistence amplifies the
# P1 staleness caveat above — an in-place-regenerated capture whose dir
# mtime does not move now serves a stale map ACROSS RESTARTS; tscache/ files
# are never pruned; and _PERSIST is process-global (a second create_app in
# one process last-writer-wins). All three ride the same assumption the
# in-memory cache already recorded: captures are immutable.
# Review finding 7: the prewarm thread and a request thread can miss the
# in-memory cache for the SAME dir at once. Per-key locks make the second
# comer wait for the first walk instead of repeating it.
_KEY_LOCKS: dict[str, _threading.Lock] = {}
_KEY_LOCKS_GUARD = _threading.Lock()


def _key_lock(key: str) -> _threading.Lock:
    with _KEY_LOCKS_GUARD:
        lk = _KEY_LOCKS.get(key)
        if lk is None:
            lk = _KEY_LOCKS[key] = _threading.Lock()
        return lk


def set_persist_dir(d: str | Path | None) -> None:
    """Set where timestamp maps persist: ``<d>/tscache``, or nowhere.

    Process-global. Only a SERVED instance passes a config dir (W4).

    Parameters
    ----------
    d : str | Path | None
        The config dir; None or empty turns persistence off.
    """
    global _PERSIST
    _PERSIST = (Path(d) / "tscache") if d else None


def _persist_file(key: str) -> Optional[Path]:
    if _PERSIST is None:
        return None
    import hashlib
    return _PERSIST / (hashlib.sha1(key.encode()).hexdigest() + ".json")


# The persisted map's VALUES changed meaning with RS ADR-0034 (timestamp_ns
# -> capture_end_ns) while a capture's dir mtime did not: a file without
# this marker would serve the old stamps for an old capture. Bump on any
# future change to what the map holds.
_PERSIST_FORM = "capture_end_ns"


def _persist_load(key: str, mtime: float) -> Optional[dict[int, int]]:
    f = _persist_file(key)
    if f is None or not f.is_file():
        return None
    try:
        d = json.loads(f.read_text())
        if d.get("mtime") != mtime or d.get("form") != _PERSIST_FORM:
            return None
        _set_notes(key, d.get("notes"))
        return {int(k): v for k, v in d["map"].items()}
    except (OSError, json.JSONDecodeError, KeyError, ValueError):
        return None


def _persist_save(key: str, mtime: float, m: Optional[dict[int, int]]) -> None:
    f = _persist_file(key)
    if f is None or m is None:
        return
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        # atomic: write a sibling temp then os.replace — a kill mid-write or
        # a concurrent writer can never leave a torn file (review finding 7)
        tmp = f.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps({"dir": key, "mtime": mtime,
                                   "form": _PERSIST_FORM,
                                   "notes": sorted(_NOTES.get(key, ())),
                                   "map": {str(k): v for k, v in m.items()}}))
        os.replace(tmp, f)
    except OSError:
        pass                       # cache is an accelerator, never a failure


# P1 (2026-08-17): `load_timestamp_map` reads EVERY metadata JSON — 427 of
# them over DrvFs 9p, measured at 2.50-2.56 s — and every /api/metadata,
# /api/resolve and /api/timeline call paid it uncached. One stat per hit
# replaces the walk. Recorded debt: a capture regenerated IN PLACE whose
# metadata dir mtime does not move serves a stale map (captures are otherwise
# treated immutable).
_MAP_CACHE: dict[str, tuple[float, Optional[dict[int, int]]]] = {}


def cached_timestamp_map(
        metadata_dir: str | Path, *,
        progress: Optional[Callable[[int, int], None]] = None,
        frame_range: Optional[tuple[Optional[int], Optional[int]]] = None,
) -> Optional[dict[int, int]]:
    """Return `load_timestamp_map`'s answer through an mtime-checked cache.

    The cache is in-process, invalidated by the dir's mtime, with a persisted
    layer under the config dir. ``progress`` reaches the walk only — cache
    hits report nothing (Y3).

    Z4 (wave 4): ``frame_range`` walks only in-range stems and NEVER writes
    the shared caches — a partial map under the full key would poison later
    full loads, in-process and persisted. It lives under its own ranged
    in-memory key instead. A FULL map already in hand (memory or persisted)
    is served as-is: a superset is harmless, every resolve filters by the
    stream's own keys (F2).

    Parameters
    ----------
    metadata_dir : str | Path
        The metadata directory.
    progress : Optional[Callable[[int, int], None]]
        Passed to the walk on a miss: (read, total).
    frame_range : Optional[tuple[Optional[int], Optional[int]]]
        Z4: walk only stems in [lo, hi]; either bound None = open.

    Returns
    -------
    dict[int, int] or None
        Frame key to ``capture_end_ns``; None when the dir is absent or
        unreadable or no record has a join key.
    """
    d = Path(metadata_dir)
    try:
        mtime = d.stat().st_mtime          # ONE stat per hit (4.2 ms on DrvFs)
    except OSError:                        # absent/unreadable: loader's None
        return None
    # The plan said "keyed by resolved dir path". MEASURED on the real capture:
    # Path.resolve() costs 21.1 ms on DrvFs vs 0.001 ms for a lexical abspath
    # (stat, for scale: 4.2 ms) — resolving reintroduced the flat tax this
    # cache exists to kill (22 streams x 21 ms = 460 ms on /api/timeline).
    # Lexical key instead: two aliases of one dir simply get two entries,
    # which costs a little memory and nothing in correctness.
    key = os.path.abspath(str(d))
    hit = _MAP_CACHE.get(key)
    if hit is not None and hit[0] == mtime:
        return hit[1]                      # full map beats any ranged ask
    if frame_range is not None:
        rkey = f"{key}#{frame_range[0]}:{frame_range[1]}"
        rhit = _MAP_CACHE.get(rkey)
        if rhit is not None and rhit[0] == mtime:
            return rhit[1]
        m = _persist_load(key, mtime)      # persisted FULL map beats a walk
        if m is not None:
            _MAP_CACHE[key] = (mtime, m)
            return m
        with _key_lock(rkey):              # finding 7: one walk per (dir, range)
            rhit = _MAP_CACHE.get(rkey)
            if rhit is not None and rhit[0] == mtime:
                return rhit[1]
            m = load_timestamp_map(d, progress=progress,
                                   frame_range=frame_range)
            _MAP_CACHE[rkey] = (mtime, m)  # ranged key only; never persisted
            return m
    with _key_lock(key):                   # finding 7: one walk per dir
        hit = _MAP_CACHE.get(key)          # the walker before us filled it
        if hit is not None and hit[0] == mtime:
            return hit[1]
        m = _persist_load(key, mtime)      # W4: file beats the full walk
        if m is None:
            m = load_timestamp_map(d, progress=progress)
            _persist_save(key, mtime, m)
        _MAP_CACHE[key] = (mtime, m)
        return m


def clear_timestamp_cache() -> None:
    """Test seam: a fresh process is the only other way to drop the cache."""
    _MAP_CACHE.clear()
    _NOTES.clear()


def nearest_key(ts_map: dict[int, int], target_ns: int) -> int:
    """Find the key whose timestamp is closest to ``target_ns``.

    Parameters
    ----------
    ts_map : dict[int, int]
        Frame key to timestamp, in ns; must not be empty.
    target_ns : int
        The time to match, in ns.

    Returns
    -------
    int
        The closest key; on a tie, the first in the map's order.
    """
    return min(ts_map, key=lambda k: abs(ts_map[k] - target_ns))
