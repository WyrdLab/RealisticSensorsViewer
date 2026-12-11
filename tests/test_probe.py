"""Pinned probes: one point, many streams, a window of frames — in one request.

/api/value answers one pixel of one frame of one stream, so a comparison built
on it would be a request per cell. The rules this pins are the ones that make
the answer mean anything: normalized coordinates mapped SERVER-side (streams
are not the same size), a gap reported as a gap, and a loud refusal rather than
a quiet melt when the caller's window is too big.
"""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


@pytest.fixture
def client(thermal_sensor):
    return TestClient(create_app([thermal_sensor], ram_budget_bytes=64 << 20))


def sid_of(client, name):
    d = client.get("/api/session").json()
    return next(s["id"] for s in d["streams"] if s["name"] == name)


def test_probe_reads_one_point_across_a_frame_window(client):
    sid = sid_of(client, "raw")
    r = client.post("/api/probe", json={
        "points": [{"u": 0.9, "v": 0.1}],
        "targets": {sid: [1, 2, 3, 4]}})
    assert r.status_code == 200, r.text
    vals = r.json()["values"][sid]
    assert sorted(vals) == ["1", "2", "3", "4"]
    # the fixture's gradient column: 20 + i at row 0 of the last column
    got = [vals[str(k)][0]["value"] for k in (1, 2, 3, 4)]
    assert got == pytest.approx([21.0, 22.0, 23.0, 24.0])


def test_probe_agrees_with_the_single_pixel_endpoint(client):
    """One vocabulary: /api/value and /api/probe answer the same shape from the
    same code, because the frontend renders both through one formatter."""
    sid = sid_of(client, "raw")
    px = client.get(f"/api/value/{sid}/2", params={"x": 7, "y": 0}).json()
    pr = client.post("/api/probe", json={
        "points": [{"u": 0.9, "v": 0.1}], "targets": {sid: [2]}}).json()
    assert pr["values"][sid]["2"][0] == px
    assert pr["pixels"][sid] == [[7, 0]]      # and it says which pixel it read


def test_probe_reports_a_gap_as_a_gap(client):
    """raw_colorized is deliberately missing frame 3. A neighbouring frame's
    value would be a number from a different moment sitting in the table."""
    sid = sid_of(client, "raw_colorized")
    vals = client.post("/api/probe", json={
        "points": [{"u": 0.5, "v": 0.5}],
        "targets": {sid: [2, 3, 4]}}).json()["values"][sid]
    assert vals["3"] is None
    assert vals["2"] is not None and vals["4"] is not None


def test_probe_maps_normalized_coordinates_to_the_edges(client):
    sid = sid_of(client, "raw")
    r = client.post("/api/probe", json={
        "points": [{"u": 0.0, "v": 0.0}, {"u": 0.999, "v": 0.999}],
        "targets": {sid: [1]}}).json()
    assert r["pixels"][sid] == [[0, 0], [7, 5]]      # fixture is 8x6


def test_probe_carries_the_no_hit_vocabulary(client):
    """The fixture's (0,0) is NaN — a probe must say no_hit, not 0.0."""
    sid = sid_of(client, "raw")
    v = client.post("/api/probe", json={
        "points": [{"u": 0.0, "v": 0.0}], "targets": {sid: [1]}},
    ).json()["values"][sid]["1"][0]
    assert v["value"] is None and v["no_hit"] is True


def test_probe_refuses_an_oversized_window_loudly(client):
    sid = sid_of(client, "raw")
    r = client.post("/api/probe", json={
        "points": [{"u": 0.5, "v": 0.5}],
        "targets": {sid: list(range(1000))}})
    assert r.status_code == 400
    assert "limit is" in r.json()["detail"]["reason"]


def test_probe_refuses_junk_rather_than_guessing(client):
    sid = sid_of(client, "raw")
    bad = [
        {"points": [], "targets": {sid: [1]}},
        {"points": [{"u": 0.5, "v": 0.5}], "targets": {}},
        {"points": [{"u": 2.0, "v": 0.5}], "targets": {sid: [1]}},
        {"points": [{"u": -0.1, "v": 0.5}], "targets": {sid: [1]}},
        {"points": [{"u": "x", "v": 0.5}], "targets": {sid: [1]}},
        {"points": [{"v": 0.5}], "targets": {sid: [1]}},
        {"points": [{"u": 0.5, "v": 0.5}], "targets": {sid: 1}},
        {"points": [{"u": 0.5, "v": 0.5}] * 20, "targets": {sid: [1]}},
    ]
    for body in bad:
        r = client.post("/api/probe", json=body)
        assert r.status_code == 400, body
        assert r.json()["detail"]["reason"]


def test_probe_across_two_streams_answers_both(client):
    a, b = sid_of(client, "raw"), sid_of(client, "raw_colorized")
    r = client.post("/api/probe", json={
        "points": [{"u": 0.5, "v": 0.5}],
        "targets": {a: [1, 2], b: [1, 2]}}).json()
    assert set(r["values"]) == {a, b}
    assert isinstance(r["values"][b]["1"][0]["value"], list)   # rgb triple
    assert isinstance(r["values"][a]["1"][0]["value"], float)
