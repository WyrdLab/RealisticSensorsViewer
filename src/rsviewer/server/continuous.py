"""The continuous stream class (the providers amendment / P5, P8, P12).

One time-spanning source file per stream, sliced into virtual frames. The
viewer owns the window math and the timeline; a provider owns format and
seek.
"""
from typing import Callable, Optional

import numpy as np

from rsviewer.adapter import provider_for
from rsviewer.core.cache import SOURCES, RamCache
from rsviewer.core.session import ViewerSession
from rsviewer.core.streams import Stream, frame_window, window_count
from rsviewer.io.events import polarity_frame


# --- the continuous class (the providers amendment / P5, P12) ------------------------------
# A provider that cannot seek YET declares load_all(): the viewer materializes
# the whole file once and slices it. That path CANNOT be made safe for large
# files -- load_all is the provider's function and returns a finished array, so
# there is nothing to abort mid-flight; by the time the size is known the
# allocation has already happened. Hence a deliberately conservative PRE-gate
# on file size, then an exact post-check.
#
# TWO bounds, because decoding costs more than it returns (dvs-nav, S69
# 2026-08-21, and confirmed here independently 2026-08-21):
#
#   RETAINED — the decoded array we keep. Raw-to-array expansion measured
#   1.7x (sparse) to 5.6x (dense) across dvs-nav's corpus, so 6 is the
#   ceiling. Bounded by the SOURCES share, since that is what holds it.
#
#   2026-08-24, dvs-nav's open notes: that 1.7x-5.6x range was measured on
#   the files that HAVE .npy sidecars — the sparse ones; the dense files have
#   none. They then measured a dense 1961 MiB file at 12.1x (779,751,457
#   events x 32 B = 23.2 GiB). Mechanism: EVT3 vector words pack up to 12
#   events into one 16-bit word, so bytes-per-event FALLS as density rises
#   and the expansion ratio RISES with it — a ceiling measured on sparse
#   files cannot bound dense ones. 6 STAYS anyway: on the default 2 GiB
#   budget the PEAK bound below (28x -> 73 MiB) is the binding one, and no
#   dense file that small exists. A dense file just under the gate would
#   retain ~2x the prediction (~880 MiB against ~440) and be refused by the
#   post-check AFTER a full decode — bounded, not an OOM, PROVIDED the 28x
#   peak bound below holds for dense files, which is unmeasured (see PEAK).
#
#   PEAK — what the decode touches on the way. A vectorised EVT3 decoder
#   holds several arrays the length of the WORD STREAM, not of the event
#   list, so the high-water mark is far above the array it returns:
#   measured 21.3x file size by dvs-nav on a real 12.9 MB capture, and
#   24.3x here on synthetic dense words (452 MB peak for 15.3 MB in).
#   28 sits above both. (2026-08-24: both of those were sparse-ish — the
#   21.3x file expands 1.7x, and the 24.3x figure is synthetic words. The
#   peak on a real DENSE file is UNMEASURED, and its output array alone is
#   12x there. The number is unchanged because nothing measured contradicts
#   it; it is simply not anchored on the dense case.) Bounded by the WHOLE
#   budget rather than the share:
#   the share says what we may RETAIN, the budget what we may briefly
#   SPEND, and conflating them made the ceiling swing with frame occupancy.
#
# Using the retained factor alone — as this did until 2026-08-21 — was ~4x
# too permissive: on a 2 GB budget it admitted a 341 MB file whose decode
# would peak near 7 GB. A file above either bound is a NAMED limit with the
# fix in the message, never a silent rebuild-every-frame or an OOM.
_RAW_ARRAY_FACTOR = 6
_RAW_PEAK_FACTOR = 28

_CONT_NEEDS_SEEK = ("this file needs a provider that can seek — decoding "
                    "{mb:.0f} MB whole would {what}, over the {limit:.1f} GB "
                    "{of}")


class ContinuousUnavailable(Exception):
    """A continuous source the viewer cannot serve.

    Degrades to the same 422 as a codec error (P12), with a reason that
    names the actual blocker rather than a generic failure.
    """


def _batch_arrays(b):
    """Unpack a provider batch into (x, y, t, p, width, height).

    ``t`` is in SECONDS by contract: the window is a duration, so a unit
    mismatch would silently mis-slice every frame by six orders of magnitude.
    dvs-nav's own load_events already normalizes to seconds (their evt3
    decoder returns microseconds — the trap they flagged in their brief).
    """
    for attr in ("x", "y", "t", "p"):
        if not hasattr(b, attr):
            raise ContinuousUnavailable(
                f"provider batch has no {attr!r} (expected x, y, t, p, "
                f"width, height)")
    return (np.asarray(b.x), np.asarray(b.y), np.asarray(b.t),
            np.asarray(b.p), getattr(b, "width", 0), getattr(b, "height", 0))


class ContinuousSources:
    """Per-stream provider Sources and the materialized-file fallback.

    Opened provider Sources are kept per stream — handles, not payload. A
    seeking provider's own index is ITS memory and outside this budget (we
    cannot measure what we never see); what the sources share governs is what
    WE materialize, below.

    Parameters
    ----------
    vs : ViewerSession
        The session, for its provider cache dir and to tell whether a
        stream is still loaded.
    cache : RamCache
        Holds materialized files in its ``SOURCES`` share.
    """

    def __init__(self, vs: ViewerSession, cache: RamCache):
        self._vs = vs
        self._cache = cache
        # sid -> (Stream.gen, handle): a handle opened for an earlier load
        # of the same path is a miss (see Stream.gen)
        self._open_sources: dict = {}

    def materialized(self, s: Stream):
        """Decode the whole file once into an (N,4) float64 [x, y, t, p] array.

        Cached in the SOURCES share so frame churn cannot evict it (P9).
        Events are sorted by time; the stream's width, height and count are
        recorded, and a provisional span becomes the real one. The width and
        height are the provider's declared ones; an undeclared one is the
        largest event coordinate + 1, else 0. A file with no events but a
        declared size thus renders blank frames, as an empty frame-per-file
        event file with a declared size does.

        Parameters
        ----------
        s : Stream
            A continuous stream whose provider declares ``load_all``.

        Returns
        -------
        np.ndarray
            (N,4) float64 rows of x, y, t (seconds) and p.

        Raises
        ------
        ContinuousUnavailable
            If no provider decodes the extension, the file is too large for
            the memory budget or the source share (checked before the
            decode, from its size), or the decoded array does not fit the
            share.
        """
        skey = ("evsrc", s.stream_id, s.gen)
        hit = self._cache.get(skey)
        if hit is not None:
            return hit
        prov = provider_for("continuous", s.ext)
        fn = prov.call("continuous", "load_all") if prov else None
        if fn is None:
            raise ContinuousUnavailable(
                f"no provider decodes {s.ext} — point at one with "
                f"--provider-path")
        usage = self._cache.usage()
        share, budget = usage["shares"][SOURCES], usage["budget"]
        size = s.path.stat().st_size
        gb = 1 << 30
        if size * _RAW_PEAK_FACTOR > budget:
            raise ContinuousUnavailable(_CONT_NEEDS_SEEK.format(
                mb=size / (1 << 20),
                what=f"peak near {size * _RAW_PEAK_FACTOR / gb:.1f} GB",
                limit=budget / gb, of="memory budget"))
        if size * _RAW_ARRAY_FACTOR > share["cap"]:
            raise ContinuousUnavailable(_CONT_NEEDS_SEEK.format(
                mb=size / (1 << 20),
                what=f"retain ~{size * _RAW_ARRAY_FACTOR / gb:.1f} GB",
                limit=share["cap"] / gb, of="source share"))
        x, y, ts, pol, w, h = _batch_arrays(fn(s.path))
        arr: np.ndarray = np.column_stack([x, y, ts, pol]).astype(
            np.float64, copy=False)
        if arr.shape[0] and not bool(np.all(np.diff(arr[:, 2]) >= 0)):
            # searchsorted below is O(log N) ONLY on sorted time; an unsorted
            # file would silently return the wrong events for every window
            arr = arr[np.argsort(arr[:, 2], kind="stable")]
        # the declared size wins, even over no events at all: an empty file
        # with a declared size is a blank frame, not "resolution unknown"
        s.meta["continuous"].update(
            {"width": int(w) or (int(arr[:, 0].max()) + 1 if arr.size else 0),
             "height": int(h) or (int(arr[:, 1].max()) + 1 if arr.size else 0),
             "count": int(arr.shape[0])})
        # the post-check is a BACKSTOP, not a second gate: the pre-gate above
        # refuses at 6x file size while this refuses at actual decoded size.
        # It used to say 6x was the worst expansion in the sample corpus, so
        # this could only fire for an unmeasured provider — dvs-nav measured
        # 12.1x on a dense EVT3 file on 2026-08-24, so this IS the backstop
        # for that case: a dense file admitted by the 6x pre-gate is caught
        # here, after the decode, with a named reason instead of an OOM.
        if not self._cache.put(skey, arr, SOURCES):       # exact post-check
            raise ContinuousUnavailable(
                self._cache.usage()["shares"][SOURCES]["refused"]
                or "decoded events do not fit the source share")
        self._release_if_gone(s)
        c = s.meta["continuous"]
        if c.get("provisional") and arr.size:
            # P8: the span was a placeholder until something read the file.
            # Now the timeline is real — rebuild the virtual index under it.
            t0, t1 = float(arr[:, 2].min()), float(arr[:, 2].max())
            c.update({"t_start": t0, "t_end": t1, "provisional": False})
            s.index = {k: s.path
                       for k in range(window_count(t0, t1, c["window"]))}
        return arr

    def open_source(self, s: Stream,
                    progress: Optional[Callable[[int], None]] = None,
                    should_abort: Optional[Callable[[], bool]] = None):
        """Open a stream's source ONCE through its provider and keep the handle.

        open() can sweep for 30 s; opening again at the first frame request
        would pay it twice. The stream's width, height and count are
        recorded.

        Parameters
        ----------
        s : Stream
            A continuous stream whose provider can seek.
        progress : Optional[Callable[[int], None]]
            Passed to the provider's ``open``.
        should_abort : Optional[Callable[[], bool]]
            Passed to the provider's ``open``.

        Returns
        -------
        object
            The provider's Source handle.

        Raises
        ------
        ContinuousUnavailable
            If no provider can seek the stream's extension.
        """
        hit = self._open_sources.get(s.stream_id)
        if hit is not None and hit[0] == s.gen:
            return hit[1]
        prov = provider_for("continuous", s.ext)
        seek = prov.call("continuous", "open") if prov else None
        if seek is None:
            raise ContinuousUnavailable(
                f"no provider can seek {s.ext} — point at one with "
                f"--provider-path")
        src = seek(s.path, self._vs.source_cache_dir,
                   progress=progress, should_abort=should_abort)
        self._open_sources[s.stream_id] = (s.gen, src)
        self._release_if_gone(s)
        s.meta["continuous"].update(
            {"width": int(getattr(src, "width", 0)),
             "height": int(getattr(src, "height", 0)),
             "count": int(getattr(src, "count", 0) or 0)})
        return src

    def _release_if_gone(self, s) -> None:
        """Drop what was just stored for ``s`` if it has left the session.

        A decode or an open can take seconds, and the stream can leave
        the session meanwhile (an unload, or a clear landing mid-load), after
        ViewerContext.forget already ran. What it stored then belongs to no
        stream and would hold the sources share for good. Checked AFTER the
        store: a removal before the check is seen by it, and a removal after
        it is followed by a forget that finds the entry.
        """
        if any(x is s for x in self._vs.streams):
            return
        self._cache.discard(lambda k: k == ("evsrc", s.stream_id, s.gen))
        hit = self._open_sources.get(s.stream_id)
        if hit is not None and hit[0] == s.gen:
            del self._open_sources[s.stream_id]

    def forget(self, sid: str | None = None) -> None:
        """Drop what this holds for a removed stream, or for every stream.

        That is the materialized file and the open handle, of every
        generation; with no ``sid``, for every stream (the session was
        cleared).

        Parameters
        ----------
        sid : str | None
            The stream id; None drops everything.
        """
        if sid is None:
            self._cache.discard(lambda k: isinstance(k, tuple)
                                and k[:1] == ("evsrc",))
            self._open_sources.clear()
            return
        self._cache.discard(lambda k: isinstance(k, tuple)
                            and k[:2] == ("evsrc", sid))
        self._open_sources.pop(sid, None)

    def grow_provisional(self, s: Stream) -> None:
        """Extend a provisional stream's timeline to its source's sweep so far.

        P8's fallback made real: a provider that could not report t_end
        cheaply gets a timeline that GROWS as its sweep proceeds. Re-read the
        span each time the session is described — cheap, and it means the
        scrubber reaches newly swept territory without a reload. A sweep that
        has finished clears the provisional flag.

        Parameters
        ----------
        s : Stream
            A stream; anything but an open provisional source is left alone.
        """
        c = s.meta.get("continuous")
        if not c or not c.get("provisional"):
            return
        hit = self._open_sources.get(s.stream_id)
        if hit is None or hit[0] != s.gen:
            return
        src = hit[1]
        t1 = getattr(src, "t_end", None)     # read BEFORE `sweeping`: a
        sweeping = bool(getattr(src, "sweeping", False))   # sweep clears the
        if t1 is not None and float(t1) > c["t_end"]:      # flag as it ends
            c["t_end"] = float(t1)
            s.index = {k: s.path for k in
                       range(window_count(c["t_start"], c["t_end"],
                                          c["window"]))}
        if not sweeping:
            # a sweep that FINISHED must clear the flag even when the last
            # step added no span — otherwise a completed timeline is marked
            # provisional forever, which is a lie the UI would keep telling.
            c["provisional"] = False

    def array(self, s: Stream, key: int):
        """Render one virtual frame: slice its time window, rasterize it.

        The viewer owns the window math and the timeline; the provider owns
        format and seek. Errors from ``open_source`` and ``materialized``
        propagate.

        Parameters
        ----------
        s : Stream
            A continuous stream.
        key : int
            The frame key (the window index).

        Returns
        -------
        np.ndarray
            float32 height x width polarity plane (see ``polarity_frame``).

        Raises
        ------
        ContinuousUnavailable
            If the resolution is unknown (zero width or height).
        """
        t0, t1 = frame_window(s, key)
        prov = provider_for("continuous", s.ext)
        seek = prov.call("continuous", "open") if prov else None
        if seek is not None:
            src = self.open_source(s)
            x, y, _ts, pol, w, h = _batch_arrays(src.slice(t0, t1))
        else:
            arr = self.materialized(s)
            lo, hi = np.searchsorted(arr[:, 2], [t0, t1])
            sl = arr[lo:hi]
            x, y, pol = sl[:, 0], sl[:, 1], sl[:, 3]
            c = s.meta["continuous"]
            w, h = c.get("width", 0), c.get("height", 0)
        if not w or not h:
            raise ContinuousUnavailable("no events — resolution unknown")
        return polarity_frame(x, y, pol, width=int(w), height=int(h))
