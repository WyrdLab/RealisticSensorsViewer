"""Viewer session (CONTEXT.md term) — N streams + sync policy + view state.

Serializable descriptor from day one (spec Decision 8); v1 persists nothing.
"""
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from .streams import Stream
from .timeline import runs


@dataclass
class StreamState:
    """One stream's view state: what the client sets per tile.

    Attributes
    ----------
    enabled : bool
        Whether the stream is shown and joins the timeline.
    norm_mode : str
        "global" (the stream's stats) or "frame" (each frame's own range).
    ops : list
        The levels operation list; see io/render.py.
    cmap : Optional[str]
        The colormap; None means the kind's default.
    kind_override : Optional[str]
        A `treat as` kind (D2), or None.
    polarity : Optional[dict]
        X2 overrides of the polarity colors and toggles; None = defaults.
    view_rev : int
        Bumped on every PATCH that changes rendering; the tile cache-buster.
    """

    enabled: bool = True
    norm_mode: str = "global"            # global | frame
    # The levels operation list. A LIST from the first operation, because
    # that is the shape a second one needs and retrofitting a list over a
    # stored object is the migration this avoids. `manual_clim` was the only
    # thing here before, and a levels op IS a manual clim plus gamma — so the
    # third norm_mode ("manual") went with it rather than saying the same
    # thing twice. See io/render.py for the op vocabulary.
    ops: list = field(default_factory=list)
    cmap: Optional[str] = None           # None = the stream's kind default
    kind_override: Optional[str] = None  # D2: BARE streams only ("treat as");
                                         # core holds the name, never the
                                         # semantics — those live in profiles
    polarity: Optional[dict] = None      # X2: {pos,neg,zero,show_pos,
                                         # show_neg} overrides; None=defaults
    view_rev: int = 0                    # bumped on PATCH; tile cache-buster


@dataclass
class ViewerSession:
    """N streams, the sync policy and the per-stream view state.

    Attributes
    ----------
    streams : list[Stream]
        The loaded streams, in load order.
    states : dict[str, StreamState]
        View state by stream id.
    sync : str
        The timeline key: "stem" (frame numbers) or "timestamp"
        (``capture_end_ns``).
    nearest : bool
        The session's snap setting.
    sensors : list[dict]
        The discovered sensor groups, with their stream counts and notes.
    load_warnings : list[str]
        Warnings raised while loading, for the UI log.
    load_roots : list[str]
        Resolved paths the user loaded.
    epoch : int
        Bumped by ``clear``.
    source_cache_dir : object
        P10: the one directory a continuous provider may write into.
    materialize_source : object
        P8: how hydration resolves a load_all-only source's span.
    open_source : object
        P8: how hydration opens a seeking source.
    """

    streams: list[Stream] = field(default_factory=list)
    states: dict[str, StreamState] = field(default_factory=dict)
    sync: str = "stem"                   # stem | timestamp
    nearest: bool = False
    sensors: list[dict] = field(default_factory=list)   # discovered instances
    load_warnings: list[str] = field(default_factory=list)
    load_roots: list[str] = field(default_factory=list)
    epoch: int = 0        # bumped by clear(); the background loader honours a
                          # clear that lands while it is mid-path (W1 review)
    # P10: the ONE directory a continuous provider may write its index into.
    # None on a bare create_app (tests), set by a SERVED instance — the same
    # rule every other persistence here follows (D7/W4). Carried on the
    # session because hydration needs it and core must not know about config.
    source_cache_dir: object = None
    # P8: how hydration resolves the span of a load_all-only source. Set by
    # the composition root because materializing spends the SOURCES budget,
    # which core does not own; None in a bare session (the span then arrives
    # with the first frame request instead).
    materialize_source: object = None
    # P8: how hydration OPENS a seeking source. Also the composition root's,
    # for the same reason and one more: open() may sweep for 30 s, so the
    # handle must be reused rather than opened once here and again at the
    # first frame request.
    open_source: object = None

    def add_stream(self, stream: Stream) -> bool:
        """Add ``stream`` unless its id is already in the session.

        A stream that was not added must not be hydrated: hydrating it
        re-opened the file and its cleanup dropped the LIVE stream's
        continuous handle.

        Parameters
        ----------
        stream : Stream
            The stream to add, with a fresh ``StreamState``.

        Returns
        -------
        bool
            Whether it was added.
        """
        if stream.stream_id in self.states:
            return False
        # state FIRST: a concurrent descriptor walking `streams` must find
        # `states[sid]` already present (the loader appends into a live
        # served session now — W1 review finding 3)
        self.states[stream.stream_id] = StreamState()
        self.streams.append(stream)
        return True

    def enabled_streams(self) -> list[Stream]:
        """List the streams whose state is enabled.

        Returns
        -------
        list[Stream]
            The enabled streams, in load order.
        """
        return [s for s in self.streams if self.states[s.stream_id].enabled]

    def clear(self) -> None:
        """Empty the whole session (feedback wave #8).

        Its caches are the caller's to drop.

        REBINDS instead of clearing in place: a request thread mid-iteration
        keeps the old containers (consistent snapshot) while new requests see
        the empty ones. The epoch bump tells the background loader that a
        path finishing after this moment was cancelled.
        """
        self.streams = []
        self.states = {}
        self.sensors = []
        self.load_roots = []
        self.load_warnings = []
        self.epoch += 1

    def remove_folder(self, path: str | Path) -> list[Stream]:
        """Remove every stream, and every sensor group, at or under ``path``.

        Parameters
        ----------
        path : str | Path
            The folder to unload; compared after resolving.

        Returns
        -------
        list[Stream]
            The removed streams; empty when nothing matched (the caller
            decides how loud that is).
        """
        from pathlib import Path as _P
        p = _P(path).resolve()
        gone = [s for s in self.streams
                if s.path.resolve() == p or p in s.path.resolve().parents]
        ids = [s.stream_id for s in gone]
        self.streams = [s for s in self.streams if s.stream_id not in ids]
        for sid in ids:
            self.states.pop(sid, None)
        self.sensors = [x for x in self.sensors
                        if not (_P(x["path"]).resolve() == p
                                or p in _P(x["path"]).resolve().parents)]
        return gone

    def to_descriptor(self) -> dict:
        """Describe the session as JSON-ready data.

        Returns
        -------
        dict
            ``streams`` (id, name, path, ext, kind, role, frame count, key
            runs, status, continuous span or None, error), ``states``, ``sync``,
            ``nearest``, ``sensors`` and ``warnings``.
        """
        return {
            "streams": [{"id": s.stream_id, "name": s.name, "path": str(s.path),
                         "ext": s.ext, "kind": s.kind, "role": s.stream_role,
                         "frames": len(s.index),
                         "keys_runs": runs(sorted(s.index)),
                         "status": s.status,        # Y4: staged..loaded
                         # P8: a continuous stream's timeline may still be
                         # GROWING — the UI marks that rather than presenting
                         # a partial span as final.
                         "continuous": (dict(s.meta["continuous"])
                                        if "continuous" in s.meta else None),
                         "error": s.error}
                        for s in self.streams],
            "states": {k: asdict(v) for k, v in self.states.items()},
            "sync": self.sync,
            "nearest": self.nearest,
            "sensors": list(self.sensors),
            "warnings": list(self.load_warnings),
        }
