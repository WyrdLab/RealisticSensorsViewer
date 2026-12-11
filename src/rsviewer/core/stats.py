"""Global-normalization stats: sampled approx first, exact on demand.

Spec Decision 5. All reductions are nan-aware — thermal's floor is 100% NaN.

Frontend phase: mean / no-hit% / percentile reservoir (DH inspector presets),
a coarse lock (threadpool + refinement thread), and crash-safe exact — a
mid-scan decode failure rolls back to the approx values instead of leaving
the badge lying at "refining" (recorded debt).
"""
import threading
import warnings
from typing import Callable, Optional

import numpy as np

PCTS = (1, 5, 95, 99)
_RESERVOIR_PER_FRAME = 4096
_RESERVOIR_MAX = 262_144        # total cap; ~1 MB float32 per stream


class _Acc:
    """One fold pass. Folded into locals, committed atomically (crash-safe)."""

    def __init__(self):
        self.vmin, self.vmax = np.inf, -np.inf
        self.finite_sum = 0.0
        self.finite_n = 0
        self.total_n = 0
        self.samples: list[np.ndarray] = []
        self.folded = 0

    def fold(self, arr: np.ndarray) -> None:
        a = np.asarray(arr, dtype=np.float32)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN slice
            self.vmin = float(np.fmin(self.vmin, np.nanmin(a)))
            self.vmax = float(np.fmax(self.vmax, np.nanmax(a)))
        finite = np.isfinite(a)
        self.finite_sum += float(a[finite].sum(dtype=np.float64))
        self.finite_n += int(finite.sum())
        self.total_n += a.size
        flat = a.ravel()
        step = max(1, flat.size // _RESERVOIR_PER_FRAME)
        self.samples.append(flat[::step].copy())
        self.folded += 1


class StreamStats:
    """A stream's value range, mean, no-hit share and percentiles.

    Folded over a sample of frames (``compute_approx``) or all of them
    (``compute_exact``). A fold that fails keeps the previous values and
    records the error.

    Parameters
    ----------
    keys : list[int]
        The stream's frame keys, sorted.
    load : Callable[[int], np.ndarray]
        Returns the decoded array for a key.
    sample_cap : int
        How many frames the approximate pass folds (default 16).
    """

    def __init__(self, keys: list[int], load: Callable[[int], np.ndarray],
                 *, sample_cap: int = 16):
        self.keys = keys
        self.load = load
        self.sample_cap = sample_cap
        self.vmin = np.inf
        self.vmax = -np.inf
        self.mean: Optional[float] = None
        self.no_hit_pct: Optional[float] = None
        self.p: dict[int, Optional[float]] = {q: None for q in PCTS}
        self.status = "unscanned"     # unscanned | approx | refining | exact
        self.sampled = 0
        self.error: Optional[str] = None
        self._reservoir: Optional[np.ndarray] = None
        self._lock = threading.Lock()

    def _commit(self, acc: _Acc, status: str) -> None:
        vmin, vmax = acc.vmin, acc.vmax
        if not (np.isfinite(vmin) and np.isfinite(vmax)):
            vmin, vmax = 0.0, 1.0
        elif vmin == vmax:
            d = 1e-6 if vmin == 0 else abs(vmin) * 0.01
            vmin, vmax = vmin - d, vmax + d
        reservoir = (np.concatenate(acc.samples) if acc.samples
                     else np.array([], dtype=np.float32))
        if reservoir.size > _RESERVOIR_MAX:            # finding 3
            step = reservoir.size // _RESERVOIR_MAX + 1
            reservoir = reservoir[::step].copy()
        finite = reservoir[np.isfinite(reservoir)]
        with self._lock:
            if status == "approx" and self.status in ("refining", "exact"):
                return          # finding 4: stale approx never wins
            self.vmin, self.vmax = vmin, vmax
            self.mean = (acc.finite_sum / acc.finite_n
                         if acc.finite_n else None)
            self.no_hit_pct = (100.0 * (acc.total_n - acc.finite_n)
                               / acc.total_n if acc.total_n else None)
            for q in PCTS:
                self.p[q] = (float(np.percentile(finite, q))
                             if finite.size else None)
            self._reservoir = reservoir
            self.sampled = acc.folded
            self.status = status
            self.error = None

    def _fold_keys(self, keys, status: str) -> None:
        acc = _Acc()
        try:
            for k in keys:
                acc.fold(self.load(k))
        except Exception as e:
            with self._lock:            # roll back: badge must not lie
                self.status = "approx" if self.sampled else "unscanned"
                self.error = str(e)
            return
        self._commit(acc, status)

    def compute_approx(self) -> None:
        """Fold up to ``sample_cap`` evenly spaced frames into approx stats.

        A result that lands after refinement started is dropped (a stale
        approx never wins).
        """
        step = max(1, len(self.keys) // self.sample_cap)
        self._fold_keys(self.keys[::step][: self.sample_cap], "approx")

    def begin_refining(self) -> bool:
        """Flip the status to refining, under the lock.

        Returns
        -------
        bool
            True if this call flipped it; False if already refining.
        """
        with self._lock:
            if self.status == "refining":
                return False
            self.status = "refining"
            return True

    def finish_exact(self) -> None:
        """Fold every frame into exact stats (after ``begin_refining``).

        A decode failure rolls the status back to approx (or unscanned) and
        records the error.
        """
        self._fold_keys(self.keys, "exact")

    def compute_exact(self) -> None:
        """Refine to exact stats now, unless a refinement is already running."""
        if self.begin_refining():
            self.finish_exact()

    def clipped(self, lo: float, hi: float) -> float:
        """Estimate the share of finite values outside [lo, hi].

        Read from the sampled reservoir, not from every pixel.

        Parameters
        ----------
        lo : float
            The window's lower bound, in the stream's units.
        hi : float
            The window's upper bound, in the stream's units.

        Returns
        -------
        float
            The percentage (0-100) of finite reservoir values below ``lo`` or
            above ``hi``; 0.0 when no finite value has been sampled.
        """
        with self._lock:
            r = self._reservoir
        if r is None or not r.size:
            return 0.0
        finite = r[np.isfinite(r)]
        if not finite.size:
            return 0.0
        out = np.count_nonzero((finite < lo) | (finite > hi))
        return 100.0 * out / finite.size

    def snapshot(self) -> dict:
        """Return the current stats as JSON-ready data.

        Returns
        -------
        dict
            ``status``, ``vmin``, ``vmax``, ``mean``, ``no_hit_pct``,
            ``p1``/``p5``/``p95``/``p99`` (each None when not finite),
            ``sampled`` (frames folded) and ``error``.
        """
        def fin(v):
            return v if v is not None and np.isfinite(v) else None
        with self._lock:
            return {"status": self.status, "vmin": fin(self.vmin),
                    "vmax": fin(self.vmax), "mean": fin(self.mean),
                    "no_hit_pct": fin(self.no_hit_pct),
                    **{f"p{q}": fin(self.p[q]) for q in PCTS},
                    "sampled": self.sampled, "error": self.error}
