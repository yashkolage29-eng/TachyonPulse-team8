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
