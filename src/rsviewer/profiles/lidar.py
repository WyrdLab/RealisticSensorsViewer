"""LiDAR: point-cloud CSV/bin (contract §3) — needs a 3D processor (v2)."""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="lidar",
    streams={"raw": StreamSemantics(viewable=False,
                                    note="point cloud — needs a processor (v2)"),
             "raw_labeled": StreamSemantics(viewable=False,
                                            note="per-point labels — needs a processor (v2)"),
             },
))
