"""Static mount serves the UI; /api is not shadowed (ADR 0006, spec N3)."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from rsviewer.server.app import create_app


def test_root_serves_html_and_api_still_answers(thermal_sensor):
    client = TestClient(create_app([thermal_sensor],
                                   ram_budget_bytes=64 << 20))
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "rsviewer" in r.text
    assert client.get("/api/timeline").status_code == 200
