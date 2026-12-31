"""POST /api/v1/comparisons: the HTTP layer over profiles.diff.compare."""

import pytest
from fastapi.testclient import TestClient

from tachyonpulse.api.app import create_app
from tachyonpulse.contracts import CaptureConfig, CaptureSummary, Frame, StackSample
from tachyonpulse.profiles.store import ProfileStore

A = "a" * 32
B = "b" * 32
MAIN = Frame("main", "app.py", 1)
FAST = Frame("fast", "app.py", 5)
SLOW = Frame("slow", "app.py", 9)


def save(store, cid, stacks, *, status="completed", mode="wall"):
    """stacks: list of (frames, count) in the thread view."""
    samples, i = [], 0
    for frames, count in stacks:
        for _ in range(count):
            samples.append(StackSample(cid, i, i, "t1", None, "thread", "unknown", frames))
            i += 1
    store.write_samples(cid, samples)
    store.write_summary(CaptureSummary(cid, CaptureConfig(pid=1, mode=mode), status, "2026-12-31T00:00:00Z"))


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


def test_returns_comparison_biggest_change_first(client, store):
    save(store, A, [((MAIN, FAST), 3), ((MAIN, SLOW), 1)])
    save(store, B, [((MAIN, FAST), 1), ((MAIN, SLOW), 3)])

    res = post(client)

    assert res.status_code == 200
    body = res.json()
    assert body["baseline_capture_id"] == A and body["candidate_capture_id"] == B
    assert body["view"] == "thread" and body["mode"] == "wall"
    assert body["baseline_samples"] == 4 and body["candidate_samples"] == 4
    assert body["schema_version"] == 1
    grew = next(s for s in body["stacks"] if s["delta_share"] > 0)
    # Line numbers are dropped so an edit above a function still matches.
    assert grew["frames"] == [
        {"function_name": "main", "file_path": "app.py", "line_number": None},
        {"function_name": "slow", "file_path": "app.py", "line_number": None},
    ]
    assert (grew["baseline_count"], grew["candidate_count"]) == (1, 3)
    assert grew["delta_share"] == pytest.approx(0.5)
    deltas = sorted(round(s["delta_share"], 2) for s in body["stacks"])
    assert deltas == [-0.5, 0.5]


def test_unknown_capture_is_404(client, store):
    save(store, A, [((MAIN,), 1)])
    res = post(client)
    assert res.status_code == 404
    assert res.json() == {"error": {"code": "CAPTURE_NOT_FOUND", "message": "capture not found", "retryable": False}}


def test_running_capture_is_409_and_retryable(client, store):
    save(store, A, [((MAIN,), 1)])
    save(store, B, [((MAIN,), 1)], status="running")
    res = post(client)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "PROFILE_NOT_READY"
    assert res.json()["error"]["retryable"] is True


def test_different_modes_are_422(client, store):
    save(store, A, [((MAIN,), 1)])
    save(store, B, [((MAIN,), 1)], mode="cpu")
    res = post(client)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "INCOMPARABLE_CAPTURES"


def test_empty_view_is_422(client, store):
    save(store, A, [((MAIN,), 1)])
    save(store, B, [((MAIN,), 1)])
    res = post(client, view="task")  # samples are all thread stacks
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "INCOMPARABLE_CAPTURES"


def test_same_capture_twice_is_400(client):
    res = post(client, candidate=A)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_COMPARISON"


@pytest.mark.parametrize("payload", [
    {"baseline_capture_id": A},
    {"baseline_capture_id": A, "candidate_capture_id": B, "view": "process"},
])
def test_bad_body_uses_error_envelope(client, payload):
    res = client.post("/api/v1/comparisons", json=payload)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_REQUEST"
    assert res.json()["error"]["retryable"] is False


def test_path_like_id_is_not_found(client):
    res = post(client, baseline="../../etc")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "CAPTURE_NOT_FOUND"
