"""Kind-profile registry.

Profiles register INTO here; core never imports a profile (ADR 0005 guard —
registration direction).
"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class StreamSemantics:
    """How the viewer reads and draws one stream role of a kind.

    Attributes
    ----------
    viewable : bool
        False for a role the viewer cannot show yet (point clouds, IMU).
    units : Optional[str]
        The value's units ("degC", "cm", "px", "class_id", "instance_id",
        "polarity"), or None; several pick the controls class.
    cmap : str
        The default matplotlib colormap name.
    note : Optional[str]
        Shown on the tile, for a non-viewable role or a quirk.
    extract : Optional[str]
        A channel extraction for RGB-encoded data: None, "r_as_ids" or
        "gb_as_instance".
    sentinel : Optional[float]
        A no-hit value masked to NaN (depth's 65504), or None.
    decoder : Optional[str]
        None, or "dvs_events": a TAG the composition root maps to a decode
        path (W2: core never imports rsforge).
    """

    viewable: bool = True
    units: Optional[str] = None       # "degC", "cm", "px" ...
    cmap: str = "viridis"
    note: Optional[str] = None        # shown on tile for non-viewable/quirks
    extract: Optional[str] = None     # None | "r_as_ids" | "gb_as_instance"
    sentinel: Optional[float] = None  # no-hit sentinel, masked to NaN (depth)
    decoder: Optional[str] = None     # None | "dvs_events" — a TAG only; the
                                      # composition root maps it to a decode
                                      # path (W2: core never imports rsforge)


@dataclass(frozen=True)
class KindProfile:
    """One sensor kind: its stream roles and their semantics.

    Attributes
    ----------
    kind : str
        The kind name a discovery group or a `treat as` override names.
    streams : dict[str, StreamSemantics]
        Role name, or a pattern ending in ``*``, to its semantics.
    headline_fields : tuple[str, ...]
        Metadata fields the metadata panel leads with.
    """

    kind: str
    streams: dict[str, StreamSemantics] = field(default_factory=dict)
    headline_fields: tuple[str, ...] = ()   # metadata panel headliners

    def viewable_patterns(self) -> list[str]:
        """List the role names and patterns whose semantics are viewable.

        Returns
        -------
        list[str]
            The keys of ``streams`` whose semantics have ``viewable`` set.
        """
        return [p for p, s in self.streams.items() if s.viewable]


PROFILES: dict[str, KindProfile] = {}


def register(profile: KindProfile) -> None:
    """Add a profile to ``PROFILES``, replacing one of the same kind.

    Parameters
    ----------
    profile : KindProfile
        The profile to register.
    """
    PROFILES[profile.kind] = profile


def semantics_for(kind: Optional[str], stream_name: str) -> StreamSemantics:
    """Look up the semantics of a role within a kind.

    An exact role name wins; then the first pattern ending in ``*`` whose
    prefix the name starts with. An unknown kind or role gets the default
    semantics (viewable, rgb).

    Parameters
    ----------
    kind : Optional[str]
        The kind name, or None for a bare stream.
    stream_name : str
        The stream's role.

    Returns
    -------
    StreamSemantics
        The matching semantics, or ``StreamSemantics()``.
    """
    prof = PROFILES.get(kind or "")
    if prof is None:
        return StreamSemantics()
    if stream_name in prof.streams:               # exact match always wins
        return prof.streams[stream_name]
    for pattern, sem in prof.streams.items():     # then explicit globs only
        if pattern.endswith("*") and stream_name.startswith(pattern[:-1]):
            return sem
    return StreamSemantics()


def controls_class(sem: StreamSemantics, ext: str) -> str:
    """Classify a stream for the inspector's controls.

    D2: the inspector adapts to this — an RGB stream has no meaningful pins,
    normalization or colormap, so those controls are hidden rather than shown
    doing nothing.

    Parameters
    ----------
    sem : StreamSemantics
        The stream's effective semantics.
    ext : str
        The stream's dominant file extension, lowercase.

    Returns
    -------
    str
        "polarity" (its own colors and toggles), "float" (pins, normalization
        and colormap apply) or "rgb" (passthrough).
    """
    # X2 (wave 2): polarity is its OWN class — three named colors and two
    # toggles, no pins/norm/cmap. Basing it on the float pipeline rendered
    # 0 as bwr's white and offered percentile pins over ternary data.
    if sem.units == "polarity":
        return "polarity"
    if sem.extract or sem.sentinel is not None:
        return "float"
    if ext in (".exr",):
        return "float"
    if sem.units in ("class_id", "instance_id", "degC", "cm", "px"):
        return "float"
    return "rgb"
