"""Thermal (contract §3): EXR float32 degC, no-hit = NaN."""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(
    kind="thermal",
    streams={
        "raw": StreamSemantics(units="degC", cmap="inferno"),
        "raw_colorized": StreamSemantics(),
    },
    headline_fields=("thermal_stats.air_temp_c", "thermal_stats.sky_temp_c"),
))
