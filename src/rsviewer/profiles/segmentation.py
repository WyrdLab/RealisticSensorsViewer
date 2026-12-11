"""Segmentation: ID rasters — nearest-neighbour data, not colors (contract §3)."""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="segmentation",
    streams={
        "raw": StreamSemantics(units="class_id", cmap="tab20",
                               note="IDs, not intensities",
                               extract="r_as_ids"),
        "raw_instance": StreamSemantics(units="instance_id", cmap="tab20",
                                        note="starts frame 2 (contract h.15)",
                                        extract="gb_as_instance"),
        "raw_colorized": StreamSemantics(),
    },
))
