import os
import asyncio
import time
from simulator import workloads

from fastapi.testclient import TestClient

from simulator.app import app

client = TestClient(app)


def test_health_reports_ok_and_own_pid():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "pid": os.getpid()}

NORMAL_AWAIT_CHAIN = ["normal", "normal_request", "load_data", "query_backend"]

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
    assert workloads.NONBLCKING_WAIT_S <= elapsed < 3 * workloads.NONBLCKING_WAIT_S