import json
from pathlib import Path

import pytest

import rsviewer.profiles  # noqa: F401  (registration side effect)
from rsviewer.core.registry import PROFILES, semantics_for
from rsviewer.loading import load_paths


def test_all_nine_kinds_registered():
    assert set(PROFILES) == {"thermal", "depth", "scenecapture",
                             "scenecapturecube", "segmentation", "flow",
                             "dvs", "imu", "lidar"}


def test_thermal_semantics():
    sem = semantics_for("thermal", "raw")
    assert sem.units == "degC" and sem.viewable
    assert semantics_for("thermal", "raw_colorized").viewable


def test_imu_has_no_viewable_streams():
    # recognized, listed, zero viewable streams (spec F12)
    assert PROFILES["imu"].viewable_patterns() == []


def test_autoload_sensor_folder_decorates(thermal_sensor):
    vs = load_paths([thermal_sensor])
    kinds = {s.name: s.kind for s in vs.streams}
    assert kinds == {"raw": "thermal", "raw_colorized": "thermal"}
    raw = next(s for s in vs.streams if s.name == "raw")
    assert sorted(raw.index) == [1, 2, 3, 4]      # strict indexing applied


def test_load_bare_folder_undecorated(bare_folder):
    vs = load_paths([bare_folder])
    (s,) = vs.streams
    assert s.kind is None and sorted(s.index) == [1, 2, 4, 5]


def test_named_missing_path_raises(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="does not exist"):
        load_paths([tmp_path / "nope"])


def test_empty_sensor_streams_fail_loud(tmp_path):
    root = tmp_path / "A" / "ThermalSensor"
    (root / "raw").mkdir(parents=True)
    (root / "sensor_config.json").write_text(
        json.dumps({"sensor_type": "ESensorType::ThermalCamera"}))
    with pytest.raises(ValueError, match="nothing viewable"):
        load_paths([root])


def test_unknown_sensor_type_names_the_cause(tmp_path):
    root = tmp_path / "A" / "Mystery"
    root.mkdir(parents=True)
    (root / "sensor_config.json").write_text(
        json.dumps({"sensor_type": "ESensorType::Quantum"}))
    with pytest.raises(ValueError, match="Quantum"):
        load_paths([root])


def test_imu_listed_not_vanished(tmp_path, thermal_sensor):
    imu = tmp_path / "A" / "IMUSensor"
    (imu / "metadata").mkdir(parents=True)
    (imu / "sensor_config.json").write_text(
        json.dumps({"sensor_type": "ESensorType::IMU"}))
    (imu / "imu_data.csv").write_text("capture_start_ns,capture_end_ns\n")
    vs = load_paths([imu, thermal_sensor])
    entry = next(s for s in vs.sensors if s["kind"] == "imu")
    assert entry["streams"] == 0 and "no viewable" in entry["note"]
    d = vs.to_descriptor()
    assert d["sensors"] and "warnings" in d
    from rsviewer.core.registry import semantics_for
    assert not semantics_for("lidar", "raw_labeled").viewable


def test_sensor_entries_carry_the_provider_that_found_them(thermal_sensor):
    """#11 (feedback wave): provenance. As of 2026-08-21 `source` names WHICH
    PROVIDER answered, not where rsforge resolved from — several providers can
    now answer for one path, so the discriminator has to be the provider. The
    resolved location is still reported, per provider, in /api/config."""
    from rsviewer.loading import load_paths
    vs = load_paths([str(thermal_sensor)])
    assert vs.sensors, "discovery expected in the dev environment"
    assert vs.sensors[0]["source"] == "rsforge"
