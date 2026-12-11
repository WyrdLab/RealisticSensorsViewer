"""Scene capture: one rgb stream."""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(kind="scenecapture",
                     streams={"rgb": StreamSemantics()}))
