import asyncio
import os
import time

from fastapi.testclient import TestClient

from simulator import workloads
from simulator.app import app

client = TestClient(app)

# Test oracles: where the profiler should find each workload, root -> leaf.
# Kept here, not in analyzer configuration (design section 7).
NORMAL_AWAIT_CHAIN = ["normal", "normal_request", "load_data", "query_backend"]
BLOCKED_CALL_CHAIN = ["blocked", "blocked_request", "load_report", "hidden_blocker"]
CPU_CALL_CHAIN = ["cpu", "cpu_request", "sum_of_squares"]


def test_health_reports_ok_and_own_pid():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "pid": os.getpid()}


def test_normal_return_ok():
    response = client.get("/normal")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "data": "normal"}


def test_normal_waits_without_blocking_event_loop():
    async def run_concurrently() -> float:
        start = time.perf_counter()
        await asyncio.gather(*(workloads.normal_request() for _ in range(10)))
        return time.perf_counter() - start

    elapsed = asyncio.run(run_concurrently())
    assert workloads.NONBLOCKING_WAIT_S <= elapsed < 3 * workloads.NONBLOCKING_WAIT_S


def test_cpu_returns_sum_of_squares():
    response = client.get("/cpu", params={"iterations": 4})

    assert response.status_code == 200
    # 0 + 1 + 4 + 9
    assert response.json() == {"status": "ok", "iterations": 4, "result": 14}


def test_cpu_defaults_to_design_iterations():
    response = client.get("/cpu")

    assert response.status_code == 200
    assert response.json()["iterations"] == workloads.DEFAULT_CPU_ITERATIONS


def test_cpu_rejects_iterations_outside_bounds():
    for iterations in (0, workloads.MAX_CPU_ITERATIONS + 1):
        response = client.get("/cpu", params={"iterations": iterations})
        assert response.status_code == 422, iterations


def test_blocked_returns_ok():
    response = client.get("/blocked")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "data": "blocked"}


def test_blocked_stalls_event_loop():
    # The hidden sleep is synchronous, so concurrent requests run one after
    # another. Compare with test_normal_waits_without_blocking_event_loop.
    requests = 5

    async def run_concurrently() -> float:
        start = time.perf_counter()
        await asyncio.gather(*(workloads.blocked_request() for _ in range(requests)))
        return time.perf_counter() - start

    elapsed = asyncio.run(run_concurrently())
    assert elapsed >= requests * workloads.HIDDEN_BLOCK_S
