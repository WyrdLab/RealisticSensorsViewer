"""Depth (contract §3): raw EXR = PLANAR optical-z in CENTIMETRES, 65504 = sky."""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="depth",
    streams={
        "raw": StreamSemantics(units="cm", cmap="magma",
                               note="planar optical-z; 65504 = no-hit",
                               sentinel=65504.0),
        "rgb": StreamSemantics(),
        "raw_colorized": StreamSemantics(),
    },
    headline_fields=("depth_stats",),
))
