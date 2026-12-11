"""Background path loading — the serve-first half of W1 (feedback wave).

One worker thread, paths loaded strictly in submit order into the SHARED
ViewerSession (GIL-append visibility is the same contract the export thread
already relies on). Content errors are RECORDED (status + load_warnings),
never raised: in defer mode the UI and terminal are the loudness (revises
spec §8 for content errors; existence stays loud in the CLI).
"""
import threading
from pathlib import Path
from typing import Callable, Sequence

from rsviewer.core.session import ViewerSession
from rsviewer.core.streams import Stream
from rsviewer.loading import load_paths


class BackgroundLoader:
    """Load submitted paths one at a time on a worker thread (W1).

    Parameters
    ----------
    vs : ViewerSession
        The shared session the paths load into.
    on_path_done : Callable[[str], None] | None
        Called with each path that loaded without error (the ts-map prewarm,
        W4); a failure there is a load warning.
    on_removed : Callable[[list[Stream]], None] | None
        Called with the streams dropped because a clear landed mid-load, so
        their caches go too.
    workers : int
        Z2: the hydration pool per path (default 1).
    """

    def __init__(self, vs: ViewerSession, *,
                 on_path_done: Callable[[str], None] | None = None,
                 on_removed: Callable[[list[Stream]], None] | None = None,
                 workers: int = 1):
        self.vs = vs
        self.workers = workers                 # Z2: hydration pool per path
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.queue: list[str] = []
        self.current: str | None = None
        self.done: list[dict] = []
        self._on_path_done = on_path_done      # seam: ts-map prewarm (W4)
        self._on_removed = on_removed          # seam: drop removed caches
        self.phase: str | None = None          # X4: walking|indexing|warming
        self.detail: dict = {}
        # Y2: cancel is an ABORT — consulted before and DURING each stream's
        # index scan (loading.should_abort), not a cleanup after the fact
        self._cancel_all = False
        self._cancel_ids: set[str] = set()
        self._cancel_dirs: set[str] = set()
        # Z4: per-path frame range (stem keys), keyed by the submitted path
        # string — the queue itself stays a list of paths (status() shape
        # unchanged). A re-add of the same path overwrites its range.
        self._ranges: dict[str, tuple | None] = {}
        # P7: the accumulation window rides the submission alongside the frame
        # range — both decide what a load TURNS INTO, so both must survive the
        # trip through the queue rather than being re-derived at the far end.
        self._windows: dict[str, float | None] = {}

    def cancel(self, scope: str, target: str | None = None) -> None:
        """Cancel loading work (Y2: an ABORT, polled during the index scan).

        Parameters
        ----------
        scope : str
            "all" (also drops the queue), "stream" or "group"; any other
            value does nothing.
        target : str | None
            The stream id ("stream") or sensor dir ("group"); unused for
            "all".
        """
        with self._lock:
            if scope == "all":
                self._cancel_all = True
                dropped, self.queue = self.queue, []
                for p in dropped:
                    self.done.append({"path": p, "streams": 0,
                                      "error": "cancelled"})
            elif scope == "stream" and target:
                self._cancel_ids.add(str(target))
            elif scope == "group" and target:
                self._cancel_dirs.add(str(target))

    def _progress(self, phase: str, detail: dict) -> None:
        self.phase, self.detail = phase, detail

    def submit(self, paths: Sequence[str | Path],
               frames: tuple[int | None, int | None] | None = None,
               window: float | None = None) -> None:
        """Queue paths for loading, starting the worker if it is not running.

        Parameters
        ----------
        paths : Sequence[str | Path]
            The folders, loaded in order.
        frames : tuple[int | None, int | None] | None
            Z4: the stem range for these paths; None loads all.
        window : float | None
            P7: the accumulation window, in seconds; None uses the default.
        """
        with self._lock:
            for p in paths:
                self._ranges[str(p)] = frames
                self._windows[str(p)] = window
            self.queue.extend(str(p) for p in paths)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self.queue:
                    # self-retire UNDER the lock: a submit() racing the
                    # thread's teardown sees _thread None and starts a fresh
                    # one instead of enqueueing into a dead worker (review
                    # finding 4).
                    self.current = None
                    self._thread = None
                    return
                self.current = self.queue.pop(0)
            p, err = self.current, None
            epoch = self.vs.epoch          # review finding 2: clear() bumps it
            with self._lock:
                self._cancel_all = False   # a prior clear must not kill THIS

            def _abort(stream, _epoch=epoch):
                return (self.vs.epoch != _epoch or self._cancel_all
                        or stream.stream_id in self._cancel_ids
                        or (stream.meta.get("sensor_dir") or "")
                        in self._cancel_dirs)
            before = len(self.vs.streams)
            # Review finding 1: ANY exception must be recorded, never allowed
            # to kill the worker — a dead worker leaves /api/load-status
            # active forever and the queue stranded. ValueError is the
            # content contract; the rest (PermissionError, codec surprises,
            # prewarm failures) degrade the same way.
            try:
                load_paths([p], session=self.vs, progress=self._progress,
                           should_abort=_abort, workers=self.workers,
                           frame_range=self._ranges.get(p),
                           window=self._windows.get(p))
            except Exception as e:
                err = str(e)
                self.vs.load_warnings.append(f"load failed: {e}")
            n = len(self.vs.streams) - before
            print(f"rsviewer: loaded {p} ({n} streams)"
                  + (f" — ERROR: {err}" if err else ""), flush=True)
            if self.vs.epoch != epoch:
                # the session was CLEARED while this path loaded — honour the
                # clear: drop what this load added (finding 2's other half)
                removed = self.vs.remove_folder(p)
                if self._on_removed is not None:
                    # hydration may have opened or materialized a source
                    self._on_removed(removed)
                err = err or "cancelled by clear"
                n = 0
            with self._lock:
                # X4: done lands BEFORE warming — `active` covers loading
                # only; the phase field is what keeps the warming visible
                # (this deliberately reorders wave-1 finding 9's fix: the
                # phase now carries what the ordering used to hide)
                self.done.append({"path": p, "streams": n, "error": err})
            if err is None and self._on_path_done is not None:
                self.phase, self.detail = "warming", {"path": p}
                try:
                    self._on_path_done(p)      # prewarm; failure ≠ dead worker
                except Exception as e:
                    self.vs.load_warnings.append(f"prewarm failed on {p}: {e}")
            self.phase, self.detail = None, {}

    def cancel_pending(self) -> list[str]:
        """Drop everything not yet started, and abort the in-flight scan.

        Clear-all calls this. The ONE in-flight path cannot be interrupted
        mid-load — the epoch check in _run removes its streams after the
        fact instead.

        Returns
        -------
        list[str]
            The dropped paths, each also recorded as "cancelled by clear".
        """
        with self._lock:
            self._cancel_all = True        # Y2: aborts the in-flight scan too
            dropped, self.queue = self.queue, []
            for p in dropped:
                self.done.append({"path": p, "streams": 0,
                                  "error": "cancelled by clear"})
            return dropped

    def status(self) -> dict:
        """Report the loader's state, for /api/load-status.

        Returns
        -------
        dict
            ``active`` (loading, not just warming), ``phase``, ``detail``,
            ``current``, ``queue`` and ``done`` (path, stream count, error).
        """
        with self._lock:
            active = self.current is not None or bool(self.queue)
            # X4: warming is NOT loading — streams are usable; `active`
            # stays false so the UI shows a quiet note, not a spinner
            if self.phase == "warming":
                active = bool(self.queue)
            return {"active": active,
                    "phase": self.phase,
                    "detail": dict(self.detail),
                    "current": self.current,
                    "queue": list(self.queue),
                    "done": list(self.done)}

    def wait(self, timeout: float = 120) -> None:
        """Block until the worker thread finishes, or the timeout passes.

        Parameters
        ----------
        timeout : float
            The longest wait, in seconds (default 120).
        """
        t = self._thread
        if t is not None:
            t.join(timeout)
