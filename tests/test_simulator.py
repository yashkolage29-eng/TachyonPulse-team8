import asyncio
import os
import time

import httpx2
import pytest
from fastapi.testclient import TestClient

import simulator.app as app_module
from simulator import workloads
from simulator.app import app

client = TestClient(app)

# Test oracles: where the profiler should find each workload, root -> leaf.
# The root is the route function in simulator.app; the rest live in workloads.
NORMAL_AWAIT_CHAIN = ["normal", "normal_request", "load_data", "query_backend"]
BLOCKED_CALL_CHAIN = ["blocked", "blocked_request", "load_report", "hidden_blocker"]
CPU_CALL_CHAIN = ["cpu", "cpu_request", "sum_of_squares"]
THREADED_CALL_CHAIN = ["threaded", "threaded_request", "thread_worker", "sum_of_squares"]
LEAK_CALL_CHAIN = ["leak", "leak_request"]

@pytest.fixture(autouse=True)
def clear_retained():
    yield
    workloads.reset_retained()


async def time_concurrent_gets(path: str, requests: int) -> float:
    # Goes through the real FastAPI route on one event loop, like uvicorn.
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
        start = time.perf_counter()
        responses = await asyncio.gather(*(http.get(path) for _ in range(requests)))
        elapsed = time.perf_counter() - start
    assert all(response.status_code == 200 for response in responses)
    return elapsed


@pytest.mark.parametrize("chain", [NORMAL_AWAIT_CHAIN, BLOCKED_CALL_CHAIN, CPU_CALL_CHAIN])
def test_call_chain_matches_code(chain):
    route, *workload_names = chain
    functions = [getattr(app_module, route)] + [getattr(workloads, name) for name in workload_names]

    for caller, callee in zip(functions, functions[1:]):
        assert callee.__name__ in caller.__code__.co_names, (caller.__name__, callee.__name__)


def test_health_reports_ok_and_own_pid():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "pid": os.getpid()}


def test_normal_return_ok():
    response = client.get("/normal")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "data": "normal"}


def test_normal_waits_without_blocking_event_loop():
    elapsed = asyncio.run(time_concurrent_gets("/normal", 10))

    assert workloads.NONBLOCKING_WAIT_S <= elapsed < 3 * workloads.NONBLOCKING_WAIT_S


def test_sum_of_squares():
    # 0 + 1 + 4 + 9
    assert workloads.sum_of_squares(4) == 14


def test_cpu_returns_ok():
    response = client.get("/cpu", params={"iterations": 4})

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "iterations": 4}


def test_cpu_defaults_to_design_iterations():
    response = client.get("/cpu")

    assert response.status_code == 200
    assert response.json()["iterations"] == workloads.DEFAULT_CPU_ITERATIONS


@pytest.mark.parametrize("iterations", [0, workloads.MAX_CPU_ITERATIONS + 1])
def test_cpu_rejects_iterations_outside_bounds(iterations):
    response = client.get("/cpu", params={"iterations": iterations})

    assert response.status_code == 422


def test_blocked_returns_ok():
    response = client.get("/blocked")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "data": "blocked"}


def test_blocked_stalls_event_loop_unlike_normal():
    # Concurrent /normal requests overlap; the synchronous sleep in /blocked
    # makes concurrent requests run one after another.
    requests = 5
    normal_elapsed = asyncio.run(time_concurrent_gets("/normal", requests))
    blocked_elapsed = asyncio.run(time_concurrent_gets("/blocked", requests))

    assert blocked_elapsed > 3 * normal_elapsed


def test_threaded_runs_jobs_on_named_pool_threads():
    response = client.get("/threaded", params={"iterations": 4})

    body = response.json()
    assert response.status_code == 200
    assert body["jobs"] == workloads.THREAD_POOL_WORKERS
    assert all(name.startswith("sim-worker") for name in body["threads"])

@pytest.mark.parametrize("iterations", [0, workloads.MAX_CPU_ITERATIONS + 1])
def test_threaded_rejects_iterations_outside_bounds(iterations):
    assert client.get("/threaded", params={"iterations": iterations}).status_code == 422

def test_leak_accumulates_retained_memory():
    client.post("/leak", params={"size_kb": 64})
    response = client.post("/leak", params={"size_kb": 64})

    assert response.status_code == 200
    assert response.json() == {"retained_kb": 128}

def test_leak_rejects_past_cap_without_retaining():
    cap_kb = workloads.MAX_RETAINED_BYTES // 1024
    for _ in range(cap_kb // workloads.MAX_LEAK_KB):
        assert client.post("/leak", params={"size_kb": workloads.MAX_LEAK_KB}).status_code == 200

    response = client.post("/leak", params={"size_kb": 1})

    assert response.status_code == 409
    assert workloads.retained_bytes() == workloads.MAX_RETAINED_BYTES

@pytest.mark.parametrize("size_kb", [0, workloads.MAX_LEAK_KB + 1])
def test_leak_rejects_size_outside_bounds(size_kb):
    assert client.post("/leak", params={"size_kb": size_kb}).status_code == 422

def test_reset_frees_retained_memory():
    client.post("/leak", params={"size_kb": 64})

    response = client.post("/reset")
    assert response.json() == {"freed_kb": 64}
    assert workloads.retained_bytes() == 0
