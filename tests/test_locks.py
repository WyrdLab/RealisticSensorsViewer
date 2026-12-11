"""Byte accounting stays consistent under concurrent put/get (recorded debt:
lock-free primitives under FastAPI's threadpool)."""
import threading

import numpy as np

from rsviewer.core.cache import RamCache


def test_ram_cache_accounting_survives_concurrency():
    cache = RamCache(budget_bytes=64)   # 16 B arrays, 4 fit: CONSTANT eviction
    # (execution fix 2026-08-14: the first version used 64*100, which holds
    # all 512 B of arrays — the eviction branch never ran and a live
    # sabotage of its accounting stayed green. A guard must be able to fail
    # on its target.)
    arrs = [np.zeros(16, dtype=np.uint8) + i for i in range(32)]

    def hammer(seed):
        for i in range(500):
            k = (seed * 7 + i) % 32
            cache.put(k, arrs[k])
            cache.get((k + 1) % 32)

    threads = [threading.Thread(target=hammer, args=(t,)) for t in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # P9: _bytes/_d are per-SHARE now; the accounting invariant is per share
    # and the ceiling is the whole pot.
    for kind, d in cache._d.items():
        assert cache._bytes[kind] == sum(a.nbytes for a in d.values())
    assert sum(cache._bytes.values()) <= cache.budget
