from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from tachyonpulse.api.app import create_app
from tachyonpulse.contracts import CaptureConfig, CaptureSummary, Frame, StackSample
from tachyonpulse.profiles.store import ProfileStore

A, B = "a" * 32, "b" * 32


def save(store, capture_id, names, *, mode="wall", status="completed"):
    samples = [StackSample(capture_id, i, i, "thread", None, "thread", "unknown",
                           (Frame(name, "app.py", i),)) for i, name in enumerate(names)]
    store.write_samples(capture_id, samples)
    store.write_summary(CaptureSummary(
        capture_id, CaptureConfig(pid=123, mode=mode), status,
        datetime.now(timezone.utc).isoformat(), sample_count=len(samples),
    ))


@pytest.fixture
def store(tmp_path):
    return ProfileStore(tmp_path)


@pytest.fixture
def client(store):
    return TestClient(create_app(store=store))


def post(client, baseline=A, candidate=B, view="thread"):
    return client.post("/api/v1/comparisons", json={
        "baseline_capture_id": baseline, "candidate_capture_id": candidate, "view": view,
    })


def test_comparison_uses_shared_snapshot_and_diff_contract(client, store):
    save(store, A, ["fast", "fast", "slow"])
    save(store, B, ["fast", "slow", "slow"])
    response = post(client)
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "wall" and body["baseline_samples"] == 3
    slow = next(row for row in body["stacks"] if row["frames"][-1]["function_name"] == "slow")
    assert slow["delta_share"] == pytest.approx(1 / 3)


def test_unknown_capture_returns_contract_error(client, store):
    save(store, A, ["one"])
    response = post(client)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CAPTURE_NOT_FOUND"


def test_running_capture_is_retryable_409(client, store):
    save(store, A, ["one"])
    save(store, B, ["one"], status="running")
    response = post(client)
    assert response.status_code == 409
    assert response.json()["error"]["retryable"] is True


def test_different_modes_and_empty_views_are_422(client, store):
    save(store, A, ["one"])
    save(store, B, ["one"], mode="cpu")
    assert post(client).status_code == 422
    save(store, B, ["one"])
    assert post(client, view="task").status_code == 422


def test_same_capture_is_400_and_bad_request_uses_envelope(client):
    same = post(client, candidate=A)
    assert same.status_code == 400
    assert same.json()["error"]["code"] == "INVALID_COMPARISON"
    malformed = client.post("/api/v1/comparisons", json={"baseline_capture_id": A})
    assert malformed.status_code == 400
    assert malformed.json()["error"]["code"] == "INVALID_REQUEST"
