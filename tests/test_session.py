from pathlib import Path

from rsviewer.core.session import StreamState, ViewerSession
from rsviewer.core.streams import Stream


def _stream(name, keys):
    return Stream(path=Path(f"/{name}"), name=name, ext=".png",
                  index={k: Path(f"/{name}/{k}.png") for k in keys})


def test_descriptor_round_trips():
    vs = ViewerSession()
    vs.add_stream(_stream("a", [1, 2]))
    sid = vs.streams[0].stream_id
    vs.states[sid].enabled = False
    vs.states[sid].cmap = "inferno"
    d = vs.to_descriptor()
    assert d["states"][sid]["enabled"] is False
    assert d["states"][sid]["cmap"] == "inferno"
    assert d["sync"] == "stem"
    # descriptor is pure data (Decision 8: what recent-sessions will persist)
    import json
    json.dumps(d)


def test_enabled_streams_follow_toggles():
    vs = ViewerSession()
    vs.add_stream(_stream("a", [1]))
    vs.add_stream(_stream("b", [1]))
    vs.states[vs.streams[0].stream_id].enabled = False
    assert [s.name for s in vs.enabled_streams()] == ["b"]


def test_descriptor_carries_keys_runs_and_view_rev(thermal_sensor):
    from rsviewer.loading import load_paths
    vs = load_paths([thermal_sensor])
    d = vs.to_descriptor()
    raw = next(s for s in d["streams"] if s["name"] == "raw")
    assert raw["keys_runs"] == [[1, 4]]
    colorized = next(s for s in d["streams"] if s["name"] == "raw_colorized")
    assert colorized["keys_runs"] == [[1, 2], [4, 4]]      # fixture gap at 3
    assert all(st["view_rev"] == 0 for st in d["states"].values())


def test_stream_state_defaults_kind_override_none():
    """F9: the `treat as` override is a CORE state field (D2) — core holds the
    NAME, never the semantics. Pin the default so it cannot drift."""
    from rsviewer.core.session import StreamState
    assert StreamState().kind_override is None
