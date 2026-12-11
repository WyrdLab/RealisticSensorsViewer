"""What the server's routes share, and the per-stream answers built on it.

Stream lookup, effective semantics, the session descriptor, the decoded
array, stats, timestamp maps and labels.

These were closure variables of ``create_app``. They are now ONE object per
app, ``app.state.ctx``, which a route receives through the ``get_ctx``
dependency (``app.state`` is the seam this server already used for its test
hooks).
"""
import functools
import threading
from pathlib import Path
from typing import Any, Iterable, Optional, cast

import numpy as np
from concurrent.futures import ThreadPoolExecutor
from fastapi import HTTPException, Request

from rsviewer.adapter import extensions_for, load_events, provider_for
from rsviewer.core.cache import RamCache
from rsviewer.core.registry import controls_class, semantics_for
from rsviewer.core.session import ViewerSession
from rsviewer.core.stats import StreamStats
from rsviewer.core.streams import Stream, is_continuous
from rsviewer.core.timestamps import (BAD_END, BAD_START, CONVERTED,
                                      UNCONVERTIBLE, cached_timestamp_map,
                                      walk_notes)
from rsviewer.io.decode import (IMAGE_EXTENSIONS, DecodeError,
                                decode_frame, extract_channels)
from rsviewer.io.events import polarity_frame
from rsviewer.server.continuous import ContinuousSources
from rsviewer.server.labels import load_labels


# W2: the one RECOVERABLE stream error — cleared on the next successful
# event decode (the runtime pointer makes absence fixable mid-session).
_EV_UNAVAILABLE = ("event decoding needs a provider claiming this file — "
                   "set the path in Settings > Providers or --provider-path")


_NOTE_TEXT = {
    CONVERTED: "old-form metadata (timestamp_ns) converted to "
               "capture_start_ns/capture_end_ns",
    UNCONVERTIBLE: "old-form metadata without a finite delta_time — "
                   "those frames have no capture time",
    BAD_START: "non-integer capture_start_ns — those frames have no "
               "capture time",
    BAD_END: "non-integer capture_end_ns — those frames have no sync "
             "key (capture_end_ns)",
}


class ViewerContext:
    """One app's shared state.

    ``create_app`` builds it, sets ``loader`` (whose path-done hook is
    ``prewarm``, so it cannot exist first) and ``open_with``, and stores it
    as ``app.state.ctx``.

    Parameters
    ----------
    vs : ViewerSession
        The session every route reads and edits.
    cache : RamCache
        The decoded-array cache, shared with ``continuous``.
    continuous : ContinuousSources
        Open continuous sources and materialized files.
    workers : int
        The effective (clamped) worker count, for hydration and prewarm.
    config_dir : Optional[str]
        Where UI config persists; None persists nothing.
    export_dir : Optional[str]
        The suggested export destination.
    """

    def __init__(self, *, vs: ViewerSession, cache: RamCache,
                 continuous: ContinuousSources, workers: int,
                 config_dir: Optional[str], export_dir: Optional[str]):
        self.vs = vs
        self.cache = cache
        self.continuous = continuous
        self.workers = workers               # Z2: effective (clamped) once
        self.config_dir = config_dir
        self.export_dir = export_dir
        # NOTE: a BackgroundLoader once create_app sets it, which it does
        # straight after construction; Any, so the routes need no None check.
        self.loader: Any = None
        # D7: the open-with mapping is EDITABLE at runtime, so it must be one
        # live dict — open_external reads it, and a PUT mutates it in place.
        self.open_with: dict = {}
        self.note_lock = threading.Lock()
        # per-stream answers are stored with the Stream.gen they were made
        # for; a different gen is a miss (see Stream.gen)
        self.stats_cache: dict[str, tuple[int, StreamStats]] = {}
        self.stats_lock = threading.Lock()
        self.labels_cache: dict[str, object] = {}
        # v1.2.1 F2: the PNG colour-type answer, probed once per stream on
        # its first served frame. ASSUMPTION, stated: a stream's frames share
        # one shape and encoding (capture-input contract — one sensor role
        # writes one format), so the first frame speaks for the rest. Missing
        # key = unprobed; the value is a bool, so `is None` is the only safe
        # miss test. Stored as (Stream.gen, answer).
        self.png_truecolor: dict[str, tuple[int, bool]] = {}
        # ONE export job at a time (owner decision); the check-and-set on it
        # must be atomic.
        self.export_state: dict = {"job": None}
        self.export_lock = threading.Lock()

    def forget(self, streams: Optional[Iterable[Stream]] = None) -> None:
        """Drop every cache entry belonging to ``streams``.

        They have just left the session; ``None`` means the whole session is
        gone (DELETE /api/session) and every cache is wiped. DELETE
        /api/folders, DELETE /api/session and the loader's clear-cancel
        removal all call this.

        NOTE: every per-stream cache here is keyed by stream id or sensor
        dir, and both are the folder's PATH, so they outlive the stream: a
        reload of the same folder reuses them. The RS runner clears nothing,
        so a capture re-recorded at the same path is a real case; without
        this a reload served the frames, stats, labels and PNG probe of the
        files that USED to be there (measured: a frame rewritten from 21.0
        to 121.0 still read 21.0 after an unload and reload). This releases
        the memory; Stream.gen is what keeps a late write by a thread still
        holding the old stream from being served after the reload — the
        frame-key predicate below sweeps those orphans on the next unload.

        NOTE: NOT dropped here — the timestamp map. It is module-level and
        keyed by the metadata DIR's mtime (cached_timestamp_map), which a
        metadata JSON rewritten in place under the same name does not move,
        so /api/timestamps stays stale for that case after an unload and
        reload. Known, not fixed.

        Captures are otherwise treated as immutable while loaded: a file
        rewritten under a LOADED stream still reads stale. Keying on file
        identity instead would cost a stat per frame read (4.2 ms on DrvFs,
        see cached_timestamp_map).

        Parameters
        ----------
        streams : Optional[Iterable[Stream]]
            The removed streams; None wipes every cache.
        """
        if streams is None:
            self.cache.discard(lambda k: True)
            self.continuous.forget()
            self.png_truecolor.clear()
            with self.stats_lock:
                self.stats_cache.clear()
                self.labels_cache.clear()
            return
        ids = {s.stream_id for s in streams}
        dirs = cast(set[str],
                    {s.meta.get("sensor_dir") for s in streams} - {None})
        # decoded frames: (stream_id, gen, key, okey, wkey) — see array()
        self.cache.discard(lambda k: isinstance(k, tuple) and k[0] in ids)
        for sid in ids:
            self.continuous.forget(sid)
            self.png_truecolor.pop(sid, None)
        with self.stats_lock:
            for sid in ids:
                self.stats_cache.pop(sid, None)
            for sd in dirs:
                self.labels_cache.pop(sd, None)

    def say_walk_notes(self, md: Path):
        """Add a metadata dir's walk notes to the load warnings, once each.

        Parameters
        ----------
        md : Path
            The metadata dir; the warning names its capture/actor/sensor.

        Returns
        -------
        None
            Nothing; the warnings land in ``vs.load_warnings``.
        """
        # plan 2026-09-25 §3: what the ONE reader noticed about a metadata
        # dir (an old-form capture converted, a malformed field) is said
        # ONCE per dir, naming capture/actor/sensor (<capture>/<Actor>/
        # <Sensor>/metadata). The message is its own dedupe key, so a
        # cleared session says it again.
        notes = walk_notes(md)
        if not notes:
            return
        where = "/".join(p.name for p in reversed(md.parents[:3]))
        with self.note_lock:
            for n in sorted(notes):
                msg = f"{where}: {_NOTE_TEXT[n]}"
                if msg not in self.vs.load_warnings:
                    self.vs.load_warnings.append(msg)

    def prewarm(self, _path):
        """Walk every loaded stream's metadata dir into the timestamp cache.

        The loader calls it after each path; the path argument is unused,
        since every stream's dir is warmed (a warm dir is a cache hit).
        Progress is reported as the loader's "warming" phase.
        """
        # W4: the metadata walk happens ONCE, in the background, right after
        # a path indexes. Y3: it REPORTS — sensor k/n and files j/total ride
        # the warming phase detail (the owner watched minutes of bare
        # "warming" and reasonably suspected a hang). Z2 (wave 4): sensors
        # warm through the same-size pool as hydration; files/total SUM
        # across the dirs that have reported so far and climb — no up-front
        # grand total exists (feedback wave 3: the honest signal is a climbing
        # count).
        dirs, seen = [], set()
        for s in list(self.vs.streams):
            md = Path(s.path).parent / "metadata"
            if str(md) not in seen:
                seen.add(str(md))
                # Z4: warm only the loaded range — the stream carries it
                dirs.append((md, s.meta.get("frame_range")))
        n = len(dirs)
        lk = threading.Lock()
        agg = {"done": 0, "read": {}, "total": {}}

        def one(item):
            md, rng = item
            def prog(read, total, _md=md):
                with lk:
                    agg["read"][str(_md)] = read
                    agg["total"][str(_md)] = total
                    detail = {"sensor": _md.parent.name,
                              "i": min(agg["done"] + 1, n), "n": n,
                              "files": sum(agg["read"].values()),
                              "total": sum(agg["total"].values())}
                self.loader._progress("warming", detail)
            cached_timestamp_map(md, progress=prog, frame_range=rng)
            self.say_walk_notes(md)
            with lk:
                agg["done"] += 1

        if self.workers <= 1:
            for md in dirs:
                one(md)
        else:
            with ThreadPoolExecutor(max_workers=self.workers) as ex:
                list(ex.map(one, dirs))

    def stream(self, sid: str):
        """Find a loaded stream by id.

        Parameters
        ----------
        sid : str
            The stream id (its resolved path).

        Returns
        -------
        Stream
            The stream.

        Raises
        ------
        HTTPException
            404 when no loaded stream has that id.
        """
        for s in self.vs.streams:
            if s.stream_id == sid:
                return s
        raise HTTPException(404, {"reason": "unknown stream"})

    def role(self, s: Stream) -> str:
        """Return the ROLE a profile keys on.

        For a discovered stream folder role and name are the same string, but
        a continuous source is named after its FILE ("events") while filling
        the "raw" role — without this it fell through to default semantics
        and rendered as rgb. A `treat as` override maps the WHOLE stream to
        the kind's `raw` role (see semantics).

        Its own function since 2026-08-24 so the role-mismatch 422 in array
        names EXACTLY the role that was resolved, not a second guess at it.

        Parameters
        ----------
        s : Stream
            A loaded stream.

        Returns
        -------
        str
            "raw" under an override, else the stream's role, else its name.
        """
        return ("raw" if self.vs.states[s.stream_id].kind_override
                else (s.stream_role or s.name))

    def semantics(self, s: Stream):
        """Return the effective semantics of a stream (D2, as revised by R8).

        Honours a `treat as` override — on ANY stream now, not bare ones
        only. An
        override maps the WHOLE stream to the kind's `raw` semantics — the
        common case and the simple one (per-role choice is deferred), and it is
        what makes `null` a clean reset to whatever discovery said. Profile
        knowledge lives HERE, never in core (ADR 0005).

        Parameters
        ----------
        s : Stream
            A loaded stream.

        Returns
        -------
        StreamSemantics
            The semantics of its role in the override kind, else its kind.
        """
        state = self.vs.states[s.stream_id]
        kind = state.kind_override or s.kind
        return semantics_for(kind, self.role(s))

    def descriptor(self) -> dict:
        """Describe the session for the client, growing provisional timelines.

        Returns
        -------
        dict
            The session descriptor, plus ``ram`` (the cache meter) and each
            stream's ``semantics``: its controls class, units and cmap.
        """
        for s in self.vs.streams:       # P8: a growing timeline, before we
            self.continuous.grow_provisional(s)   # report frame counts from it
        d = self.vs.to_descriptor()
        by_id = {s.stream_id: s for s in self.vs.streams}
        # P14: the meter rides the SESSION poll, not /api/config — config is
        # fetched on change, so a meter reading it would be stale exactly when
        # memory pressure matters.
        d["ram"] = self.cache.usage()
        for entry in d["streams"]:
            s = by_id[entry["id"]]
            sem = self.semantics(s)
            entry["semantics"] = {"controls": controls_class(sem, s.ext),
                                  "units": sem.units, "cmap": sem.cmap}
        return d

    def array(self, s: Stream, key: int):
        """Decode one frame of a stream, through the cache.

        A continuous stream rasterizes a time window; a ``dvs_events`` role
        decodes an event file through its provider and rasterizes it; any
        other role decodes the file, extracts its channels and masks its
        sentinel to NaN. A failure sets the stream's ``error``.

        Parameters
        ----------
        s : Stream
            A loaded stream.
        key : int
            The frame key.

        Returns
        -------
        np.ndarray
            The decoded frame: float HxW, or uint8 HxWx3 for RGB.

        Raises
        ------
        HTTPException
            404 when the stream has no frame at ``key``; 422 when the frame
            cannot be decoded, no provider claims an event file, or an image
            sits where the role expects event files.
        """  # noqa: DOC503 -- the DecodeError raised in its try becomes the 422
        # the override joins the CACHE KEY: extraction/sentinel masking differ
        # per semantics, so a stale array would survive a `treat as` change.
        # P7: so does the WINDOW — a frame accumulated over 33 ms must never
        # be served under a key that now means 100 ms (feedback wave 4 c3: a cache
        # key must carry every input that changes the value).
        okey = self.vs.states[s.stream_id].kind_override
        wkey = s.meta.get("continuous", {}).get("window")
        # Stream.gen joins it too: a reload at the same path is a new load
        ckey = (s.stream_id, s.gen, key, okey, wkey)
        hit = self.cache.get(ckey)
        if hit is not None:
            return hit
        path = s.index.get(key)
        if path is None:
            raise HTTPException(404, {"reason": "no frame at key"})
        if is_continuous(s):
            try:
                arr = self.continuous.array(s, key)
            except Exception as e:              # degrade like F11 / P12
                s.error = f"{path.name}: {e}"
                raise HTTPException(422, {"reason": s.error})
            s.error = None
            self.cache.put(ckey, arr)
            return arr
        sem = self.semantics(s)
        if sem.decoder == "dvs_events":
            # dvs-nav open notes -1, 2026-08-24: a directory of already-
            # rendered PNGs declared under role `raw` failed EVERY frame with
            # _EV_UNAVAILABLE — a message blaming the provider when the ROLE
            # is what was wrong. The role is checked before the file is, so
            # check the file here. The predicate is deliberately NOT "is a
            # directory": rsforge's own `raw` stream IS a directory, of
            # .csv/.dvs/.evt2 event files. It is "an image the viewer renders
            # itself that no provider has claimed as an event file" — an
            # explicit claim on the extension wins, because recognition is by
            # claim and never by guessing (provider contract §3,
            # docs/contracts/provider-declaration.md).
            ext = path.suffix.lower()
            if ext in IMAGE_EXTENSIONS and ext not in extensions_for(
                    "frame_per_file"):
                role = self.role(s)
                ov = self.vs.states[s.stream_id].kind_override
                if ov:
                    # a treat-as override is not a declaration: the user
                    # cannot re-declare the role, only drop the override.
                    s.error = (f"treat as {ov} maps this stream to role "
                               f"{role!r}, which expects event files to "
                               f"decode, but {path.name} is an image the "
                               f"viewer draws as-is — clear the override")
                else:
                    s.error = (f"role {role!r} expects event files to decode, "
                               f"but {path.name} is an image the viewer draws "
                               f"as-is — for already-rendered frames declare "
                               f"role 'raw_colorized'; for an event stream, "
                               f"remove the stray image")
                # the treat-as message says "clear the override", but the
                # next frame after that PATCH is a CACHE HIT and returns
                # before touching s.error — so the row would keep this error
                # forever. Flag it; the PATCH handler clears it (2026-08-24).
                s.meta["role_mismatch"] = True
                raise HTTPException(422, {"reason": s.error})
            # W2 (the adapter-capabilities amendment): a provider decodes (capability #2, optional),
            # the viewer rasterizes. Absence degrades THIS stream only.
            # 2026-08-24: this gated on `events_available()`, i.e. on rsforge
            # importing, so a third-party frame_per_file provider only worked
            # when rsforge was ALSO next door (found by the claim-wins test;
            # the providers amendment says rsviewer names no provider). The gate is now the
            # same routing load_events uses — per EXTENSION, per provider.
            if provider_for("frame_per_file", ext) is None:
                s.error = _EV_UNAVAILABLE
                raise HTTPException(422, {"reason": s.error})
            try:
                b = load_events(path)
                if not b.width or not b.height:
                    raise DecodeError("no events — resolution unknown")
                # rasterize INSIDE the try: malformed coords degrade to the
                # same 422 as a codec error, never a 500 (review finding 6)
                arr = polarity_frame(b.x, b.y, b.p, width=b.width,
                                     height=b.height)
            except Exception as e:          # codec errors degrade like F11
                s.error = f"{path.name}: {e}"
                raise HTTPException(422, {"reason": s.error})
            # the capability latch is RECOVERABLE now (#9 runtime pointer):
            # a successful decode clears it, and only it — index-time notes
            # like key collisions are not ours to erase (review finding 5)
            if s.error == _EV_UNAVAILABLE:
                s.error = None
            self.cache.put(ckey, arr)
            return arr
        try:
            arr = decode_frame(path)
        except DecodeError as e:                    # discovered: degrade (F11)
            s.error = str(e)
            raise HTTPException(422, {"reason": s.error})
        arr = extract_channels(arr, sem.extract)
        if sem.sentinel is not None and arr.ndim == 2:
            arr = np.where(arr == sem.sentinel, np.nan, arr)   # delta 10
        self.cache.put(ckey, arr)
        return arr

    def stats(self, s: Stream) -> StreamStats:
        """Return a stream's stats, computing the approximate pass if unscanned.

        Cached per stream id and load generation.

        Parameters
        ----------
        s : Stream
            A loaded stream.

        Returns
        -------
        StreamStats
            The stream's stats object.
        """
        with self.stats_lock:
            hit = self.stats_cache.get(s.stream_id)
            if hit is not None and hit[0] == s.gen:
                st = hit[1]
            else:
                st = StreamStats(sorted(s.index),
                                 functools.partial(self.array, s))
                self.stats_cache[s.stream_id] = (s.gen, st)
        if st.status == "unscanned":
            st.compute_approx()
        return st

    def ts(self, s: Stream):
        """Return the timestamp map of a stream's sensor, and say its notes.

        Read from the ``metadata`` dir beside the stream folder.

        Parameters
        ----------
        s : Stream
            A loaded stream.

        Returns
        -------
        dict[int, int] or None
            Frame key to ``capture_end_ns``, or None without usable metadata.
        """
        # P1: ONE cache for every call site (the per-sid dict this replaced
        # never invalidated, and every miss cost the full 427-JSON walk).
        # Z4: a range-loaded stream asks for its range only (partial walks
        # stay off the shared caches — see cached_timestamp_map).
        md = Path(s.path).parent / "metadata"
        m = cached_timestamp_map(md, frame_range=s.meta.get("frame_range"))
        self.say_walk_notes(md)
        return m

    def labels(self, s: Stream):
        """Return the class and instance names of a stream's sensor.

        Read once per sensor dir from its ``instance_map.json``; a warning is
        added to the load warnings once.

        Parameters
        ----------
        s : Stream
            A loaded stream.

        Returns
        -------
        Labels or None
            The labels, or None without a sensor dir or a usable map.
        """
        sd = s.meta.get("sensor_dir")
        if not sd:
            return None
        with self.stats_lock:           # finding 7: same threadpool race
            if sd in self.labels_cache:
                return self.labels_cache[sd]
            lab, warn = load_labels(sd)
            self.labels_cache[sd] = lab
            if warn:
                self.vs.load_warnings.append(warn)
            # keyed by sensor dir, which sibling streams share, so not by
            # Stream.gen: a request still holding a stream that has left the
            # session (it resolved it before an unload) drops what it just
            # stored. forget pops under this same lock, so a removal after
            # this check is followed by a forget that finds the entry.
            if not any(x is s for x in self.vs.streams):
                del self.labels_cache[sd]
            return lab


def get_ctx(request: Request) -> ViewerContext:
    """Return the app's ViewerContext: the dependency every route takes.

    Parameters
    ----------
    request : Request
        The current request.

    Returns
    -------
    ViewerContext
        ``app.state.ctx``.
    """
    return request.app.state.ctx


def get_app_state(request: Request):
    """Return ``app.state`` itself.

    For the routes that call its test seams (``export_runner``,
    ``launcher``) at request time.

    Parameters
    ----------
    request : Request
        The current request.

    Returns
    -------
    State
        The app's ``state``.
    """
    return request.app.state
