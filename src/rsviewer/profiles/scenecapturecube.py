"""Cube: six rgb_<Face> folders (contract §3)."""
from rsviewer.core.registry import KindProfile, StreamSemantics, register

register(KindProfile(kind="scenecapturecube",
                     streams={"rgb_*": StreamSemantics()}))
