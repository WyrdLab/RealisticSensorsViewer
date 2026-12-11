"""Budgeted LRU for cached arrays (spec N2).

The disk proxy layer stays deferred: it needs real-capture sizing first (see
plan: Deferred/gated).

ONE budget, NAMED SHARES (P9, 2026-08-20 grill). ``--ram-budget-gb`` stays the
only knob the owner sets; internally the pot is split by KIND of cached item,
because two kinds behave nothing alike:

``frames``
    decoded per-frame arrays — many, small (a 1280x720 polarity frame is
    3.7 MB), milliseconds to rebuild.
``sources``
    continuous-source residency — one per open file, LARGE, and SECONDS to
    rebuild (a multi-GB event file's index).

Mixing them in one undifferentiated LRU fails two ways, both invisible from
outside because the viewer merely gets slow:

  1. an item larger than the whole budget was SILENTLY not stored (the old
     ``put`` returned quietly), so it was rebuilt on every single request;
  2. ordinary frame churn evicts the expensive source, and the next event
     frame pays the seconds again.

So: floors that a kind can always reach, competing for the remainder — a
session with no continuous streams still gives frames the entire budget, and
a session dominated by sources is not capped at half. A third kind later takes
a third share of the same number, never a third flag.

Thread-safe: one coarse lock. FastAPI's threadpool plus the export and
stats-refinement threads mutate this concurrently (frontend-phase plan).
"""
import threading
from collections import OrderedDict
from typing import Callable, Hashable, Optional

import numpy as np

FRAMES = "frames"
SOURCES = "sources"

#: fraction of the budget each kind can always reach. Sums to <= 1 so every
#: floor is simultaneously satisfiable. Sources get less than frames because
#: one resident source plus a working set of frames is the shape that keeps
#: scrubbing responsive; a source that cannot fit its floor is a 422 with a
#: reason (P12), never a silent rebuild loop.
_FLOORS = {FRAMES: 0.60, SOURCES: 0.25}


class RamCache:
    """An LRU of numpy arrays under ONE byte budget split into named shares.

    Parameters
    ----------
    budget_bytes : int
        The whole budget, in bytes.
    floors : Optional[dict]
        The fraction of the budget each kind can always reach, keyed by kind
        name; the keys are the kinds this cache accepts. None (the default)
        uses ``FRAMES`` 0.60 and ``SOURCES`` 0.25.
    """

    def __init__(self, budget_bytes: int, floors: Optional[dict] = None):
        self.budget = budget_bytes
        self._floors = dict(floors or _FLOORS)
        self._d: dict[str, OrderedDict] = {k: OrderedDict()
                                           for k in self._floors}
        self._bytes: dict[str, int] = {k: 0 for k in self._floors}
        self._where: dict[Hashable, str] = {}
        self.evictions: dict[str, int] = {k: 0 for k in self._floors}
        #: why the last put was refused, per kind — the caller surfaces it
        #: rather than silently rebuilding forever (P12)
        self.refused: dict[str, Optional[str]] = {k: None for k in self._floors}
        self._lock = threading.Lock()

    # --- shares ---------------------------------------------------------

    def _floor_bytes(self, kind: str) -> int:
        return int(self.budget * self._floors.get(kind, 0.0))

    def _cap(self, kind: str) -> int:
        """Return the bytes ``kind`` may occupy right now.

        That is everything except the floors of the OTHER kinds that are
        actually holding something. Unused kinds reserve nothing, so today's
        single-kind sessions are unchanged.
        """
        reserved = sum(self._floor_bytes(k) for k, b in self._bytes.items()
                       if k != kind and b > 0)
        return max(self._floor_bytes(kind), self.budget - reserved)

    def _evict_to_budget(self) -> None:
        """Trim until the WHOLE pot fits.

        Always takes from the kind furthest OVER its floor, so a kind inside
        its floor is never evicted to make room for one that is over.
        """
        while sum(self._bytes.values()) > self.budget:
            over = [(self._bytes[k] - self._floor_bytes(k), k)
                    for k in self._d if self._d[k]]
            over.sort(reverse=True)
            if not over:
                return
            _, kind = over[0]
            _, old = self._d[kind].popitem(last=False)
            self._bytes[kind] -= old.nbytes
            self.evictions[kind] += 1

    # --- the map --------------------------------------------------------

    def get(self, key: Hashable) -> Optional[np.ndarray]:
        """Return the array cached under ``key`` and mark it recently used.

        Parameters
        ----------
        key : Hashable
            The cache key.

        Returns
        -------
        np.ndarray or None
            The cached array, or None on a miss.
        """
        with self._lock:
            kind = self._where.get(key)
            if kind is None:
                return None
            d = self._d[kind]
            d.move_to_end(key)
            return d[key]

    def put(self, key: Hashable, arr: np.ndarray, kind: str = FRAMES) -> bool:
        """Store ``arr`` under ``key`` in the ``kind`` share, evicting as needed.

        Returns False when the item cannot fit its share. The caller MUST
        surface that (it means every request will rebuild), which the old
        silent return made impossible; the reason is kept in
        ``refused[kind]``.

        Parameters
        ----------
        key : Hashable
            The cache key. An entry already under it, in any share, is
            replaced.
        arr : np.ndarray
            The array to store; its ``nbytes`` is what it costs.
        kind : str
            The share to store it in: ``FRAMES`` (the default) or
            ``SOURCES``.

        Returns
        -------
        bool
            True if the item is cached after the put; False if it is larger
            than the share's current cap, or the trim after storing it
            evicted it again.

        Raises
        ------
        KeyError
            If ``kind`` is not a share this cache was built with.
        """
        with self._lock:
            if kind not in self._d:
                raise KeyError(f"unknown cache kind {kind!r}")
            cap = self._cap(kind)
            if arr.nbytes > cap:
                self.refused[kind] = (
                    f"{arr.nbytes / (1 << 20):.0f} MB does not fit the "
                    f"{kind} share ({cap / (1 << 20):.0f} MB of a "
                    f"{self.budget / (1 << 30):.1f} GB budget)")
                return False
            self.refused[kind] = None
            old_kind = self._where.get(key)
            if old_kind is not None:
                self._bytes[old_kind] -= self._d[old_kind].pop(key).nbytes
            self._d[kind][key] = arr
            self._where[key] = kind
            self._bytes[kind] += arr.nbytes
            self._evict_to_budget()
            # a put can evict ITSELF when a single item fills the share; keep
            # the index honest rather than reporting a hit that is not there
            self._where = {k: kd for kd, d in self._d.items() for k in d}
            return key in self._where

    def discard(self, match: Callable[[Hashable], bool]) -> int:
        """Drop every entry whose key ``match`` accepts.

        For a caller whose entries stop being true (an unloaded stream), not
        budget pressure, so it does not count as an eviction on the meter.

        Parameters
        ----------
        match : Callable[[Hashable], bool]
            Predicate over cache keys; True drops the entry.

        Returns
        -------
        int
            How many entries were dropped.
        """
        with self._lock:
            gone = [k for k in self._where if match(k)]
            for k in gone:
                kind = self._where.pop(k)
                self._bytes[kind] -= self._d[kind].pop(k).nbytes
            return len(gone)

    # --- introspection (the budget meter, P14) ---------------------------

    def usage(self) -> dict:
        """Report the budget and each share's use (what the appbar meter reads).

        Static in the normal case; the UI changes state only when a share is
        full or evicting (the round-5 server test: an element repainting at frame
        rate IS the flicker).

        Returns
        -------
        dict
            ``budget`` and ``used``, in bytes, and ``shares``: per kind, its
            ``used``, ``cap`` and ``floor`` in bytes, its ``items`` and
            ``evictions`` counts, and ``refused``, the reason the last put
            was refused (None when it fit).
        """
        with self._lock:
            return {"budget": self.budget,
                    "shares": {k: {"used": self._bytes[k],
                                   "cap": self._cap(k),
                                   "floor": self._floor_bytes(k),
                                   "items": len(self._d[k]),
                                   "evictions": self.evictions[k],
                                   "refused": self.refused[k]}
                              for k in self._d},
                    "used": sum(self._bytes.values())}
