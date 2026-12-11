"""Streams: a folder of per-frame files, or one file that spans time.

A folder of per-frame files is the viewer's unit (ADR 0005); one file that
spans time is the continuous class (the providers amendment).
"""
import itertools
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

_TRAILING_INT = re.compile(r"(\d+)$")

# one number per Stream OBJECT, process-wide (see Stream.gen)
_GENERATION = itertools.count()


class IndexAborted(Exception):
    """Raised when ``should_abort`` stopped ``index_stream``.

    Y2: a cancel is an ABORT of in-flight work, not a note to clean up later.
    """


def frame_key_from_stem(stem: str, *, strict: bool = False) -> Optional[int]:
    """Read the frame number from a filename stem.

    Parameters
    ----------
    stem : str
        The filename without its extension.
    strict : bool
        If True, only a purely numeric stem has a number (the capture
        contract's rule); if False (the default), the trailing digits.

    Returns
    -------
    int or None
        The frame number, or None when the stem carries none.
    """
    # strict mirrors common.discovery.frame_number_from_stem (purely-numeric
    # stems, contract §1). Duplicated ONE line rather than imported: core may
    # not import rsforge (ADR 0005 guard); invariant scope allows a viewer-
    # local rule (mind.md: it governs capture-input discovery, not a tool's
    # accepted inputs). test_strict_matches_contract_rule pins parity.
    if strict:
        return int(stem) if stem.isdigit() else None
    m = _TRAILING_INT.search(stem)
    return int(m.group(1)) if m else None


# --- how a filename becomes a frame number (2026-08-21) ----------------------
# Three named rules plus a template. The distinction is not cosmetic — it is
# what the NAME MEANS:
#
#   "numeric"  the stem IS the frame number (000123.png). Gaps are real gaps
#              and two streams align by number. The default, and the capture
#              contract's rule.
#   "trailing" the number is at the END of the stem (frame_000123.png). Same
#              meaning, friendlier names.
#   "ordinal"  the name carries no number. Sort, then count from zero. Frees
#              the producer entirely — ISO timestamps, hashes, anything — at
#              the cost that keys are POSITIONS: a file added later shifts
#              every key after it, and alignment with another stream is by
#              timestamp or not at all.
#
# Anything else is a TEMPLATE over the whole filename with `{n}` marking the
# number: "frame_{n}_of_1200.png". That covers the residue where a trailing
# rule would pick the wrong digits, without putting a regex in a contract
# other people have to write by hand.
NUMERIC, TRAILING, ORDINAL = "numeric", "trailing", "ordinal"


def stem_keyer(stems: Optional[str]):
    """Turn a stems spec into a callable from filename to frame key.

    ORDINAL returns None: it needs the file's POSITION, which a per-name
    callable cannot know.

    Parameters
    ----------
    stems : Optional[str]
        "numeric" or None (the stem is the number), "trailing", "ordinal", or
        a template over the whole filename with ``{n}`` marking the number.

    Returns
    -------
    callable or None
        ``f(filename) -> int or None``; None for "ordinal".

    Raises
    ------
    ValueError
        If ``stems`` is none of the names and has no ``{n}``.
    """
    if stems in (None, NUMERIC):
        return lambda name: frame_key_from_stem(_stem(name), strict=True)
    if stems == TRAILING:
        return lambda name: frame_key_from_stem(_stem(name), strict=False)
    if stems == ORDINAL:
        return None
    if "{n}" not in stems:
        raise ValueError(
            f"stems must be {NUMERIC!r}, {TRAILING!r}, {ORDINAL!r}, or a "
            f"template containing '{{n}}' — got {stems!r}")
    rx = re.compile("^" + "(\\d+)".join(
        re.escape(part) for part in stems.split("{n}")) + "$")

    def _key(name):
        m = rx.match(name)
        return int(m.group(1)) if m else None
    return _key


def _stem(name: str) -> str:
    stem, _, _ext = name.rpartition(".")
    return stem or name          # no dot: the whole name is the stem


@dataclass
class Stream:
    """One stream: frame keys mapped to files, plus its decoration and status.

    Attributes
    ----------
    path : Path
        The stream folder, or the one file of a continuous stream.
    name : str
        The display name.
    index : dict[int, Path]
        Frame key to file; a continuous stream maps many keys to one file.
    ext : str
        The dominant extension, lowercase.
    kind : Optional[str]
        The kind decoration autoload attached, or None.
    stream_role : Optional[str]
        The profile role ("raw", "rgb", ...), or None.
    error : Optional[str]
        A soft-fail reason (spec F11), or None.
    meta : dict
        Loose per-stream data: sensor_dir, stems, frame_range, continuous.
    status : str
        Y4: staged, indexing, loaded, error or cancelled.
    """

    path: Path
    name: str
    index: dict[int, Path]            # frame key -> file
    ext: str                          # dominant extension (lowercase)
    kind: Optional[str] = None        # decoration, attached by autoload
    stream_role: Optional[str] = None # e.g. "raw" — profile stream pattern
    error: Optional[str] = None       # soft-fail reason (spec F11)
    meta: dict = field(default_factory=dict)
    status: str = "loaded"            # Y4: staged | indexing | loaded |
                                      # error | cancelled — the id is the
                                      # path, so it survives hydration

    def __post_init__(self):
        """Resolve the stream id and take a load generation."""
        # resolve ONCE: as a per-access property this cost ~650 ms/request
        # over DrvFs (22 streams x ~10 path components over 9p)
        self._stream_id = self.path.resolve().as_posix()
        self._gen = next(_GENERATION)

    @property
    def stream_id(self) -> str:
        """The resolved path, as a POSIX string: the stream's id."""
        return self._stream_id

    @property
    def gen(self) -> int:
        """Which LOAD of the path this object is.

        The id is the path, so it survives an unload and a reload; the
        generation does not. A cache
        that keys on the id alone serves the files that USED to be at the
        path to the reloaded stream — including an entry a thread still
        holding the OLD object stores after the unload (an exact-stats scan
        mid-frame).

        Carry the generation: the decoded frames and the materialized
        continuous file (in the cache key), the open continuous handle, the
        stats and the PNG truecolor probe (stored with it; another gen is a
        miss). Keyed by sensor dir instead, which sibling streams share, the
        labels use a post-store identity check (ViewerContext.labels); the
        continuous stores add one too (ContinuousSources._release_if_gone)
        so a late store does not hold memory. The timestamp map carries
        neither (see ViewerContext.forget).
        """
        return self._gen


# --- the continuous class (P4/P6/P7, 2026-08-20 grill) -----------------------
# A file that SPANS time rather than holding one frame. Real DVS hardware
# writes this shape natively; per-frame event files are the unusual one.
#
# The whole trick is that it presents as the SAME `dict[int, Path]`, with many
# keys pointing at one file (P6). Timeline, scrubber, coverage bands, gap
# hints, stats and export ranges then need no knowledge of it at all — the
# class distinction lives in how the index is BUILT and how a frame is
# FETCHED, never in what a stream looks like downstream.

#: default accumulation window. Fixed TIME, not a fixed event count: only a
#: uniform time axis makes a shared scrubber mean anything, and constant-
#: density frames are an analysis concern, which happens downstream of this
#: tool (P7).
DEFAULT_WINDOW_S = 0.0333


def window_count(t_start: float, t_end: float, window: float) -> int:
    """Count the windows a span carries, rounding a partial window up.

    A span shorter than one window is still ONE frame -- a stream with zero
    frames would be an error row for a file that decodes fine.

    Parameters
    ----------
    t_start : float
        Span start, in seconds.
    t_end : float
        Span end, in seconds.
    window : float
        Window length, in seconds.

    Returns
    -------
    int
        The window count, at least 1.

    Raises
    ------
    ValueError
        If ``window`` is not positive.
    """
    if window <= 0:
        raise ValueError(f"window must be positive, got {window}")
    span = max(0.0, float(t_end) - float(t_start))
    return max(1, int(math.ceil(span / window - 1e-9)))


def continuous_stream(path: str | Path, *, t_start: float, t_end: float,
                      window: float = DEFAULT_WINDOW_S,
                      name: Optional[str] = None, count: Optional[int] = None,
                      provisional: bool = False) -> Stream:
    """Make a Stream of virtual frames over one time-spanning file.

    Parameters
    ----------
    path : str | Path
        The source file.
    t_start : float
        Span start, in seconds.
    t_end : float
        Span end, in seconds.
    window : float
        The accumulation window, in seconds (default ``DEFAULT_WINDOW_S``).
    name : Optional[str]
        Display name; None uses the file's stem.
    count : Optional[int]
        The event count, if known.
    provisional : bool
        Records that ``t_end`` is not final: a provider that cannot report
        its span cheaply gets a timeline that GROWS as its sweep proceeds,
        marked as such, rather than one that blocks (P8's fallback). Default
        False.

    Returns
    -------
    Stream
        One key per window, every key mapping to ``path``; the span is in
        ``meta["continuous"]``.
    """
    p = Path(path)
    n = window_count(t_start, t_end, window)
    s = Stream(path=p, name=name or p.stem, index={k: p for k in range(n)},
               ext=p.suffix.lower())
    s.meta["continuous"] = {"t_start": float(t_start), "t_end": float(t_end),
                            "window": float(window), "count": count,
                            "provisional": bool(provisional)}
    return s


def frame_window(s: Stream, key: int) -> tuple[float, float]:
    """Return the [t0, t1) time window a virtual frame accumulates.

    Parameters
    ----------
    s : Stream
        A continuous stream.
    key : int
        The frame key.

    Returns
    -------
    tuple[float, float]
        ``(t0, t1)``, in seconds.

    Raises
    ------
    ValueError
        If ``s`` is not continuous -- callers must not guess.
    """
    c = s.meta.get("continuous")
    if c is None:
        raise ValueError(f"{s.name} is not a continuous stream")
    t0 = c["t_start"] + key * c["window"]
    return t0, t0 + c["window"]


def is_continuous(s: Stream) -> bool:
    """Tell whether a stream is a continuous (time-spanning) one.

    Parameters
    ----------
    s : Stream
        The stream.

    Returns
    -------
    bool
        True if it carries ``meta["continuous"]``.
    """
    return "continuous" in s.meta


def index_stream(path: str | Path, *, strict: bool = False,
                 name: Optional[str] = None, stems: Optional[str] = None,
                 progress: Optional[Callable[[int], None]] = None,
                 should_abort: Optional[Callable[[], bool]] = None) -> Stream:
    """Index a folder of per-frame files into a Stream.

    Y4/Y2: ``progress(count)`` fires every 5000 dirents (a cold 100k dir
    measured ~30 s on server storage — the count is the only honest signal,
    a total is unknowable mid-scan); ``should_abort()`` is checked at the
    same cadence.

    Parameters
    ----------
    path : str | Path
        The folder.
    strict : bool
        Key on purely numeric stems only (default False: trailing digits).
        Ignored when ``stems`` is given.
    name : Optional[str]
        Display name; None uses the folder's name.
    stems : Optional[str]
        A stems rule (see ``stem_keyer``) that supersedes ``strict``.
    progress : Optional[Callable[[int], None]]
        Called with the dirent count so far, and once with the total.
    should_abort : Optional[Callable[[], bool]]
        Checked every 5000 dirents; True stops the scan.

    Returns
    -------
    Stream
        The indexed stream. Two files with one key keep the last
        alphabetically, and ``error`` notes the collision count.

    Raises
    ------
    IndexAborted
        If ``should_abort`` returned True.
    ValueError
        If no file in the folder yields a frame key.
    """
    p = Path(path)
    idx: dict[int, Path] = {}
    collisions = 0
    # os.scandir: dirent-cached is_file() — Path.iterdir()+is_file() stats
    # every file, measured 2.97 s vs 0.010 s on a 426-file dir over DrvFs.
    entries = []
    with os.scandir(p) as it:
        for n_seen, e in enumerate(it, 1):
            entries.append(e)
            if n_seen % 5000 == 0:
                if progress is not None:
                    progress(n_seen)
                if should_abort is not None and should_abort():
                    raise IndexAborted(str(p))
    entries.sort(key=lambda e: e.name)
    if progress is not None:
        progress(len(entries))
    # `stems` (2026-08-21) supersedes `strict` when given: a producer that
    # names its own streams may also say how its filenames carry the number.
    keyer = stem_keyer(stems) if stems is not None else (
        lambda name: frame_key_from_stem(_stem(name), strict=strict))
    files = [e for e in entries if e.is_file()]
    if keyer is None:                     # ORDINAL: position IS the key
        for n, e in enumerate(files):
            idx[n] = Path(e.path)
    else:
        for e in files:
            key = keyer(e.name)
            if key is None:
                continue
            if key in idx:
                collisions += 1
            idx[key] = Path(e.path)
    if not idx:
        raise ValueError(f"no frame files in {p}")
    exts = Counter(f.suffix.lower() for f in idx.values())
    error = (f"{collisions} key collisions (last alphabetical wins)"
             if collisions else None)
    return Stream(path=p, name=name or p.name, index=idx,
                  ext=exts.most_common(1)[0][0], error=error)
