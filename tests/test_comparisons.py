from datetime import datetime, timezone

from fastapi.testclient import TestClient

from tachyonpulse.api.app import create_app
from tachyonpulse.contracts import CaptureConfig, CaptureSummary, Frame, StackSample
from tachyonpulse.profiles.store import ProfileStore


def sample(capture_id, index, name):
    return StackSample(
        capture_id=capture_id,
        sample_index=index,
        observed_at_ns=index,
        thread_id="thread-1",
        task_id=None,
        stack_kind="thread",
        task_state="unknown",
        frames=(Frame(name, "app.py", 10),),
    )


def save_capture(store, capture_id, samples):
    store.write_samples(capture_id, samples)
    store.write_summary(CaptureSummary(
        capture_id=capture_id,
        config=CaptureConfig(pid=123),
        status="completed",
        created_at=datetime.now(timezone.utc).isoformat(),
        finished_at=datetime.now(timezone.utc).isoformat(),
        sample_count=len(samples),
    ))


def test_comparison_api_returns_normalized_stack_deltas(tmp_path):
    baseline_id, candidate_id = "a" * 32, "b" * 32
    store = ProfileStore(tmp_path)
    save_capture(store, baseline_id, [sample(baseline_id, 1, "hot"), sample(baseline_id, 2, "cold")])
    save_capture(store, candidate_id, [
        sample(candidate_id, 1, "hot"), sample(candidate_id, 2, "cold"), sample(candidate_id, 3, "cold")
    ])

    response = TestClient(create_app(profile_store=store)).post("/api/v1/comparisons", json={
        "baseline_capture_id": baseline_id,
        "candidate_capture_id": candidate_id,
        "view": "thread",
    })

    assert response.status_code == 200
    result = response.json()
    assert (result["baseline_total"], result["candidate_total"]) == (2, 3)
    hot = next(row for row in result["stacks"] if row["stack"][0]["function_name"] == "hot")
    assert hot["baseline_share"] == 0.5
    assert hot["candidate_share"] == 1 / 3
    assert hot["delta_share"] < 0


def test_comparison_api_rejects_missing_capture(tmp_path):
    response = TestClient(create_app(profile_store=ProfileStore(tmp_path))).post(
        "/api/v1/comparisons",
        json={"baseline_capture_id": "a" * 32, "candidate_capture_id": "b" * 32},
    )
    assert response.status_code == 404
