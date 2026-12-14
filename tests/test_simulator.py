import os

from fastapi.testclient import TestClient

from simulator.app import app

client = TestClient(app)


def test_health_reports_ok_and_own_pid():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "pid": os.getpid()}
