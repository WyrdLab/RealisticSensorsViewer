"""Shared scrubber math. Gap default = blank (spec Decision 4 / Q16)."""
from pathlib import Path
from typing import Optional

from .streams import Stream


def master_keys(streams: list[Stream]) -> list[int]:
    """Union the frame keys of several streams.

    Parameters
    ----------
    streams : list[Stream]
        The streams to merge.

    Returns
    -------
    list[int]
        Every key any of them holds, sorted.
    """
    keys: set[int] = set()
    for s in streams:
        keys.update(s.index)
    return sorted(keys)


def runs(keys: list[int]) -> list[list[int]]:
    """Compress sorted keys into inclusive [start, end] runs.

    Coverage-band and gap-hint data: 28k keys x 22 streams ships as a handful
    of ranges, not raw lists.

    Parameters
    ----------
    keys : list[int]
        Frame keys, sorted ascending.

    Returns
    -------
    list[list[int]]
        ``[start, end]`` pairs, one per run of consecutive keys.
    """
    out: list[list[int]] = []
    for k in keys:
        if out and k == out[-1][1] + 1:
            out[-1][1] = k
        else:
            out.append([k, k])
    return out


def resolve(stream: Stream, key: int, *, nearest: bool = False,
            direction: int = +1) -> Optional[Path]:
    """Find the file a stream shows at ``key``.

    Gap default = blank (spec Decision 4 / Q16): without ``nearest`` a key
    the stream lacks resolves to None.

    Parameters
    ----------
    stream : Stream
        The stream to look in.
    key : int
        The frame key asked for.
    nearest : bool
        If True, a missing key snaps to the closest key the stream has
        (default False).
    direction : int
        With ``nearest``: 0 takes the closest key, a tie going to the lower
        one; 1 (the default) or -1 breaks a tie toward the higher or lower
        key.

    Returns
    -------
    Path or None
        The file, or None at a gap when ``nearest`` is off.
    """
    hit = stream.index.get(key)
    if hit is not None or not nearest:
        return hit
    if direction == 0:                    # closest; tie -> LOWER key (prev)
        best = min(stream.index, key=lambda k: (abs(k - key), k))
    else:                                 # nearest; tie toward direction
        best = min(stream.index,
                   key=lambda k: (abs(k - key), -(k - key) * direction))
    return stream.index[best]
