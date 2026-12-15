"""Controlled workloads behind the simulator routes.

Each workload is a short chain of named functions so the profiler has a
known stack to find. The expected chains live in tests/test_simulator.py.

/cpu burns CPU on the event loop, so it shows in both wall and cpu sampling
modes. /blocked sleeps synchronously: it stalls the whole event loop while
waiting off CPU, so it shows in wall sampling and not in cpu sampling.
"""

import asyncio
import time

NONBLOCKING_WAIT_S = 0.05
# The brief's hidden blocker: a synchronous 50 ms sleep inside async code.
HIDDEN_BLOCK_S = 0.05
DEFAULT_CPU_ITERATIONS = 100_000
# About 0.3 s of CPU per request on a laptop. Concurrency is not capped:
# N parallel max-size requests stall the event loop, /health included, for
# about N times that.
MAX_CPU_ITERATIONS = 5_000_000


async def normal_request() -> dict[str, str]:
    data = await load_data()
    return {"status": "ok", "data": data}


async def load_data() -> str:
    return await query_backend()


async def query_backend() -> str:
    await asyncio.sleep(NONBLOCKING_WAIT_S)
    return "normal"


async def cpu_request(iterations: int) -> dict[str, object]:
    # Only the CPU burn matters. The sum is not returned: at the maximum it
    # exceeds 2**53, which JSON clients in JavaScript round silently.
    sum_of_squares(iterations)
    return {"status": "ok", "iterations": iterations}


def sum_of_squares(iterations: int) -> int:
    total = 0
    for i in range(iterations):
        total += i * i
    return total


async def blocked_request() -> dict[str, str]:
    data = await load_report()
    return {"status": "ok", "data": data}


async def load_report() -> str:
    return hidden_blocker()


def hidden_blocker() -> str:
    time.sleep(HIDDEN_BLOCK_S)
    return "blocked"
