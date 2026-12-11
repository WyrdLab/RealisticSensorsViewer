"""instance_map.json reader (contract §6b, schema 2).

Capture-owned labels: ids and names come from the capture's own file, never
a spec or an earlier fixture (mind.md). SCHEMA 2 ONLY — owner decision
2026-08-14: schema 1 is an older capture format and is not supported
anywhere (the lanes reject it, hazard 13; the viewer degrades to numeric ids
with a warning). This supersedes the short-lived version-agnostic reading
(of the 2026-08-14 frontend phase).
"""
import json
from pathlib import Path
from typing import Optional


class Labels:
    """A capture's id-to-name maps, from its instance_map.json.

    Parameters
    ----------
    class_names : dict[int, str]
        Class id to class name.
    instance_class : dict[int, str]
        Instance id to its class name.
    """

    def __init__(self, class_names: dict[int, str],
                 instance_class: dict[int, str]):
        self.class_names = class_names
        self.instance_class = instance_class


def load_labels(sensor_dir: str | Path
                ) -> tuple[Optional[Labels], Optional[str]]:
    """Read a sensor dir's instance_map.json.

    Parameters
    ----------
    sensor_dir : str | Path
        The sensor directory.

    Returns
    -------
    tuple
        ``(labels, warning)``. Both None = no map present (normal); labels
        None with a warning when the map is unreadable, not schema 2, or has
        no usable instances.
    """
    f = Path(sensor_dir) / "instance_map.json"
    if not f.is_file():
        return None, None
    try:
        m = json.loads(f.read_text())
    except (OSError, json.JSONDecodeError) as e:
        return None, f"{f}: unreadable instance_map ({e}); numeric ids only"
    if m.get("schema_version") != 2:
        return None, (f"{f.parent.name}: instance_map.json is an old format "
                      f"(schema {m.get('schema_version', 1)!r}) — numeric ids "
                      "only; regenerate the capture for class names "
                      "(schema 1 unsupported, hazard 13)")
    class_names: dict[int, str] = {}
    instance_class: dict[int, str] = {}
    for inst in m.get("instances", []):
        cid, name = inst.get("class_id"), inst.get("class_name")
        if isinstance(cid, int) and name:
            class_names.setdefault(cid, name)
        iid = inst.get("instance_id")
        if isinstance(iid, int) and name:
            instance_class[iid] = name
    if not (class_names or instance_class):
        return None, f"{f}: no usable instances[]; numeric ids only"
    return Labels(class_names, instance_class), None
