"""DVS.

raw event files render live via adapter capability #2 (W2, feedback wave /
the adapter-capabilities amendment): rsforge DECODES, the viewer rasterizes
(io/events.py).
"""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="dvs",
    streams={
        "rgb": StreamSemantics(),
        "raw_colorized": StreamSemantics(),
        "raw": StreamSemantics(units="polarity", cmap="bwr",
                               decoder="dvs_events",
                               note="live polarity view (rsforge decodes)"),
    },
))
