from pathlib import Path

from rsviewer.core.streams import Stream
from rsviewer.core.timeline import master_keys, resolve, runs


def _stream(keys):
    return Stream(path=Path("/x"), name="x", ext=".png",
                  index={k: Path(f"/x/{k}.png") for k in keys})


def test_master_keys_is_sorted_union():
    assert master_keys([_stream([1, 2, 4]), _stream([2, 3])]) == [1, 2, 3, 4]


def test_exact_hit_and_gap_blank():
    s = _stream([1, 2, 4])
    assert resolve(s, 2) == Path("/x/2.png")
    assert resolve(s, 3) is None                      # blank by default (Q16)


def test_nearest_toggle_direction_aware():
    s = _stream([1, 2, 4])
    # |3-2| == |3-4|: tie breaks toward travel direction
    assert resolve(s, 3, nearest=True, direction=+1) == Path("/x/4.png")
    assert resolve(s, 3, nearest=True, direction=-1) == Path("/x/2.png")
    # non-tie: absolute distance wins regardless of direction
    assert resolve(s, 5, nearest=True, direction=-1) == Path("/x/4.png")


def test_runs_compresses_contiguous_keys():
    assert runs([1, 2, 4, 5, 9]) == [[1, 2], [4, 5], [9, 9]]
    assert runs([]) == []
    assert runs([7]) == [[7, 7]]
