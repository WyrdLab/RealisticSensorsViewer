"""Optical flow: EXR 2ch signed px (contract §3).

v1 shows the first channel; the HSV wheel is the lane's own colorized stream.
"""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="flow",
    streams={
        "raw": StreamSemantics(units="px", cmap="coolwarm", note="dx channel"),
        "raw_colorized": StreamSemantics(),
    },
))
