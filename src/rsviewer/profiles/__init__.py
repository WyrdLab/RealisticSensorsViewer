"""Importing this package registers every kind profile.

The composition root imports it; core never does (ADR 0005).
"""
from . import (depth, dvs, flow, imu, lidar, scenecapture,   # noqa: F401
               scenecapturecube, segmentation, thermal)
