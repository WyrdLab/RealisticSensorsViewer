import numpy as np

from rsviewer.core.cache import RamCache


def test_evicts_least_recently_used_under_budget():
    arr = np.zeros((10, 10), np.float32)          # 400 bytes each
    c = RamCache(budget_bytes=1000)               # fits 2
    c.put(("s", 1), arr); c.put(("s", 2), arr)
    c.get(("s", 1))                               # 1 now most recent
    c.put(("s", 3), arr)                          # evicts 2
    assert c.get(("s", 2)) is None
    assert c.get(("s", 1)) is not None and c.get(("s", 3)) is not None


def test_oversized_item_is_not_cached():
    c = RamCache(budget_bytes=100)
    c.put(("s", 1), np.zeros((10, 10), np.float32))
    assert c.get(("s", 1)) is None
