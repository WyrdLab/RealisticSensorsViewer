import numpy as np
import pytest

from rsviewer.core.stats import StreamStats
from tests.conftest import thermal_frame


def _frames(n):
    # frame i has min=i, max=i+10; NaN sprinkled in — OFF the extrema
    # (a[0,0] would BE the linspace minimum; NaN there makes the asserted
    # (1.0, 110.0) unreachable — caught in execution 2026-08-13)
    def load(key):
        a = np.linspace(key, key + 10, 12, dtype=np.float32).reshape(3, 4)
        a[1, 1] = np.nan
        return a
    return {i: i for i in range(1, n + 1)}, load


def test_approx_from_sample_then_exact():
    keys, load = _frames(100)
    st = StreamStats(sorted(keys), load, sample_cap=8)
    st.compute_approx()
    assert st.status == "approx"
    assert st.sampled == 8
    assert np.isfinite(st.vmin) and np.isfinite(st.vmax)
    st.compute_exact()
    assert st.status == "exact"
    assert (st.vmin, st.vmax) == (1.0, 110.0)     # true global, nan-aware


def test_all_nan_falls_back():
    st = StreamStats([1], lambda k: np.full((2, 2), np.nan, np.float32),
                     sample_cap=4)
    st.compute_approx()
    assert (st.vmin, st.vmax) == (0.0, 1.0)       # old tool's degenerate guard


def _arrays():
    return {k: thermal_frame(k) for k in (1, 2, 3, 4)}


def test_extended_fields_exact():
    arrs = _arrays()
    st = StreamStats(sorted(arrs), lambda k: arrs[k])
    st.compute_exact()
    allv = np.concatenate([a.ravel() for a in arrs.values()])
    assert st.status == "exact"
    assert st.mean == pytest.approx(float(np.nanmean(allv)))
    assert st.no_hit_pct == pytest.approx(
        100.0 * np.isnan(allv).sum() / allv.size)
    assert st.p[99] == pytest.approx(float(np.nanpercentile(allv, 99)), abs=0.5)
    assert st.p[1] == pytest.approx(float(np.nanpercentile(allv, 1)), abs=0.5)


def test_exact_failure_rolls_back_to_approx():
    """Recorded debt: the badge must not lie after a mid-scan failure."""
    arrs = _arrays()
    fail = {"on": False}

    def load(k):
        if fail["on"] and k == 3:
            raise RuntimeError("decode failed")
        return arrs[k]

    st = StreamStats(sorted(arrs), load)
    st.compute_approx()
    fail["on"] = True
    before = (st.vmin, st.vmax)
    st.compute_exact()
    assert st.status == "approx"
    assert st.error and "decode failed" in st.error
    assert (st.vmin, st.vmax) == before


def test_clipped_fraction():
    arrs = _arrays()
    st = StreamStats(sorted(arrs), lambda k: arrs[k])
    st.compute_exact()
    assert st.clipped(-1e9, 1e9) == pytest.approx(0.0)
    assert st.clipped(st.vmax + 1, st.vmax + 2) == pytest.approx(100.0, abs=1.0)


def test_snapshot_never_emits_nonfinite():
    """Review finding 1: unscanned rollback left vmin=inf; FastAPI's JSON
    render (allow_nan=False) turned it into a bare 500 — the degrade path
    must serve, not crash."""
    st = StreamStats([1], lambda k: (_ for _ in ()).throw(RuntimeError("bad")))
    st.compute_approx()
    snap = st.snapshot()
    assert snap["status"] == "unscanned" and snap["error"]
    assert snap["vmin"] is None and snap["vmax"] is None


def test_stale_approx_cannot_overwrite_exact():
    """Review finding 4: a stalled approx scan must not clobber a completed
    exact refine (monotonicity guard in _commit)."""
    arrs = {k: thermal_frame(k) for k in (1, 2)}
    st = StreamStats(sorted(arrs), lambda k: arrs[k])
    st.compute_exact()
    assert st.status == "exact"
    vmax = st.vmax
    st._fold_keys([1], "approx")          # stale approx commit attempt
    assert st.status == "exact" and st.vmax == vmax


def test_reservoir_is_capped(monkeypatch):
    """Review finding 3: per-frame reservoir with no total cap reaches
    ~459 MB/stream at 28k frames — cap the committed reservoir."""
    import rsviewer.core.stats as stats_mod
    monkeypatch.setattr(stats_mod, "_RESERVOIR_MAX", 100)
    arrs = {k: thermal_frame(k) for k in (1, 2, 3, 4)}
    st = StreamStats(sorted(arrs), lambda k: arrs[k])
    st.compute_exact()
    assert st._reservoir.size <= 150       # capped (subsample keeps ~<=cap)
    assert st.p[99] is not None            # percentiles still served
