"""One budget, named shares (P9, 2026-08-20 grill).

The two failures these pin were both INVISIBLE before — the viewer merely got
slow, with nothing to point at.
"""
import numpy as np

from rsviewer.core.cache import FRAMES, SOURCES, RamCache


def _a(n):
    return np.zeros(n, dtype=np.uint8)


def test_one_kind_alone_gets_the_whole_budget():
    """A session with no continuous streams must behave exactly as before —
    floors reserve nothing for a kind that is holding nothing."""
    c = RamCache(1000)
    assert c.put("a", _a(900), FRAMES) is True
    assert c.get("a") is not None
    assert c.usage()["shares"][FRAMES]["cap"] == 1000


def test_frame_churn_cannot_evict_a_source():
    """The expensive kind survives the cheap one. A source is SECONDS to
    rebuild; frames are milliseconds, and there are hundreds of them."""
    c = RamCache(1000)
    assert c.put("src", _a(300), SOURCES) is True
    for i in range(40):                       # flood: 4000 B through a 1000 B pot
        c.put(f"f{i}", _a(100), FRAMES)
    assert c.get("src") is not None, "frame churn evicted the source"
    assert c.usage()["shares"][SOURCES]["used"] == 300
    assert sum(c._bytes.values()) <= c.budget


def test_a_source_cannot_starve_frames_either():
    """Symmetric: frames keep their 600 B floor once they are in use, so a
    source may occupy at most 400 B — exactly, and not a byte more."""
    c = RamCache(1000)
    c.put("f", _a(500), FRAMES)
    assert c.put("src", _a(500), SOURCES) is False   # cap = 1000 - 600 floor
    assert c.put("src", _a(400), SOURCES) is True    # the boundary fits
    assert c.get("f") is not None
    assert sum(c._bytes.values()) <= c.budget


def test_an_item_too_big_for_its_share_is_REPORTED_not_silently_dropped():
    """The old put() returned quietly when an item exceeded the budget, so it
    was rebuilt on EVERY request with no signal anywhere. That is the bug this
    exists to prevent."""
    c = RamCache(1000)
    c.put("src", _a(300), SOURCES)
    assert c.put("big", _a(900), FRAMES) is False
    assert c.get("big") is None
    why = c.usage()["shares"][FRAMES]["refused"]
    assert why and "does not fit the frames share" in why


def test_a_successful_put_clears_the_refusal_note():
    c = RamCache(1000)
    c.put("src", _a(300), SOURCES)
    assert c.put("big", _a(900), FRAMES) is False
    assert c.put("ok", _a(100), FRAMES) is True
    assert c.usage()["shares"][FRAMES]["refused"] is None


def test_evictions_are_counted_for_the_meter():
    """P14: the meter changes state when a share evicts — silence otherwise."""
    c = RamCache(400)
    for i in range(20):
        c.put(f"f{i}", _a(100), FRAMES)
    assert c.usage()["shares"][FRAMES]["evictions"] > 0
    assert c.usage()["used"] <= 400


def test_rekeying_the_same_key_across_kinds_keeps_accounting_honest():
    c = RamCache(1000)
    c.put("k", _a(100), FRAMES)
    c.put("k", _a(200), SOURCES)
    assert c.usage()["shares"][FRAMES]["used"] == 0
    assert c.usage()["shares"][SOURCES]["used"] == 200
    assert c.get("k").nbytes == 200
