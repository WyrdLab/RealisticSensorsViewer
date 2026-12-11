import pytest

from rsviewer.core.streams import frame_key_from_stem, index_stream


def test_strict_matches_contract_rule():
    # parity with common.discovery.frame_number_from_stem (Lane Doctrine §8.0):
    # purely-numeric stems only. Deliberate 1-line duplication — core may not
    # import rsforge (ADR 0005 guard); this test is the drift alarm.
    assert frame_key_from_stem("000042", strict=True) == 42
    assert frame_key_from_stem("shot_042", strict=True) is None


def test_permissive_takes_trailing_integer():
    assert frame_key_from_stem("shot_042") == 42
    assert frame_key_from_stem("000042") == 42
    assert frame_key_from_stem("notes") is None


def test_index_bare_folder_skips_non_frames(bare_folder):
    s = index_stream(bare_folder)
    assert sorted(s.index) == [1, 2, 4, 5]
    assert s.name == "renders"
    assert s.index[4].name == "shot_4.png"


def test_index_capture_stream_strict(thermal_sensor):
    s = index_stream(thermal_sensor / "raw", strict=True)
    assert sorted(s.index) == [1, 2, 3, 4]
    assert s.ext == ".exr"


def test_index_empty_folder_raises(tmp_path):
    with pytest.raises(ValueError, match="no frame files"):
        index_stream(tmp_path)


def test_key_collision_recorded_and_ext_from_survivors(tmp_path):
    from PIL import Image
    d = tmp_path / "messy"
    d.mkdir()
    for stem in ("a_1", "a_2"):                 # earlier alphabetically: lose
        (d / f"{stem}.exr").write_bytes(b"x")   # never decoded — index only
    for stem in ("b_1", "b_2"):
        Image.new("RGB", (2, 2)).save(d / f"{stem}.png")
    s = index_stream(d)
    assert sorted(s.index) == [1, 2]
    assert {p.suffix for p in s.index.values()} == {".png"}
    assert s.ext == ".png"                      # survivors, not raw counts
    assert "2 key collision" in s.error         # surfaced, not silent (F11)


def test_stream_id_never_resolves_per_access(tmp_path, monkeypatch):
    """650 ms/request on DrvFs: stream_id must resolve at construction,
    never per access (measured 22 resolves = 482 ms over 9p)."""
    from pathlib import Path
    d = tmp_path / "s"
    d.mkdir()
    (d / "000001.png").write_bytes(b"x")
    s = index_stream(d)
    sid = s.stream_id
    calls = {"n": 0}
    orig = Path.resolve

    def counting(self, *a, **k):
        calls["n"] += 1
        return orig(self, *a, **k)
    monkeypatch.setattr(Path, "resolve", counting)
    for _ in range(50):
        assert s.stream_id == sid
    assert calls["n"] == 0
