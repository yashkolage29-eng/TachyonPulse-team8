"""Controlled workloads behind the simulator routes.

Each workload is a short chain of named functions so the profiler has a
known stack to find. The expected chains live in tests/test_simulator.py.

/cpu burns CPU on the event loop, so it shows in both wall and cpu sampling
modes. /blocked sleeps synchronously: it stalls the whole event loop while
waiting off CPU, so it shows in wall sampling and not in cpu sampling.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

NONBLOCKING_WAIT_S = 0.05
# The brief's hidden blocker: a synchronous 50 ms sleep inside async code.
HIDDEN_BLOCK_S = 0.05
DEFAULT_CPU_ITERATIONS = 100_000
# About 0.3 s of CPU per request on a laptop. Concurrency is not capped:
# N parallel max-size requests stall the event loop, /health included, for
# about N times that.
MAX_CPU_ITERATIONS = 5_000_000
THREAD_POOL_WORKERS = 4

THREAD_POOL = ThreadPoolExecutor(
    max_workers=THREAD_POOL_WORKERS, thread_name_prefix="sim-worker"
)
DEFAULT_LEAK_KB = 64
MAX_LEAK_KB = 1024
MAX_RETAINED_BYTES = 16 * 1024 * 1024

_retained: list[bytes] = []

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

async def threaded_request(iterations: int) -> dict[str, object]:
    loop = asyncio.get_running_loop()
    names = await asyncio.gather(
        *(
            loop.run_in_executor(THREAD_POOL, thread_worker, iterations)
            for _ in range(THREAD_POOL_WORKERS)
        )
    )
    return {"status": "ok", "jobs": len(names), "threads": sorted(set(names))}

def thread_worker(iterations: int) -> str:
    sum_of_squares(iterations)
    return threading.current_thread().name

class RetentionCapExceeded(Exception):
    pass

def retained_bytes() -> int:
    return sum(len(block) for block in _retained)

def leak_request(size_kb: int) -> dict[str, int]:
    size = size_kb * 1024
    if retained_bytes() + size > MAX_RETAINED_BYTES:
        raise RetentionCapExceeded

    _retained.append(b"x" * size)
    return {"retained_kb": retained_bytes() // 1024}

def reset_retained() -> dict[str, int]:
    freed = retained_bytes()
    _retained.clear()
    return {"freed_kb": freed // 1024}
