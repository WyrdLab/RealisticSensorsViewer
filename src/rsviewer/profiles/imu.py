"""IMU: one buffered CSV, no frame images (contract §3).

Recognized, but nothing is viewable until a time-series processor exists.
"""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="imu",
    streams={"metadata": StreamSemantics(viewable=False,
                                         note="no image streams; v2 processor")},
))
