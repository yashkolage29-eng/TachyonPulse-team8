"""Day 5 integration check against a live CPython asyncio target.

Run with the pinned uv Python and sufficient permission to inspect the child:
`sudo uv run pytest -q tests/test_async_real_samples.py` on macOS.
"""

import os
import subprocess
import sys
import time

import pytest

from tachyonpulse.contracts import CaptureConfig
from tachyonpulse.sampler.preflight import open_unwinder
from tachyonpulse.sampler.tachyon import CaptureStats, sample_threads
import threading


pytestmark = [
    pytest.mark.skipif(os.geteuid() != 0, reason="live target inspection needs elevated permission"),
    pytest.mark.skipif(sys.version_info < (3, 15), reason="requires the pinned CPython async inspection API"),
]


TARGET = """
import asyncio

async def deepest_wait(gate):
    await gate.wait()

async def middle_wait(gate):
    await deepest_wait(gate)

async def outer_wait(gate):
    await middle_wait(gate)

async def main():
    gate = asyncio.Event()
    task = asyncio.create_task(outer_wait(gate), name="day5-real-async-task")
    await asyncio.sleep(30)

asyncio.run(main())
"""


@pytest.fixture
def live_async_target():
    pytest.importorskip("_remote_debugging")
    child = subprocess.Popen([sys.executable, "-c", TARGET])
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if child.poll() is not None:
                pytest.fail("async target exited before it could be inspected")
            time.sleep(0.05)
        yield child.pid
    finally:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=3)


def test_live_async_target_produces_canonical_task_samples(live_async_target):
    unwinder = open_unwinder(live_async_target)
    stats = CaptureStats()
    samples = list(
        sample_threads(
            unwinder,
            CaptureConfig(
                pid=live_async_target,
                sample_rate_hz=10,
                duration_s=2,
                include_async=True,
            ),
            "day5-live-check",
            threading.Event(),
            stats,
        )
    )

    task_samples = [sample for sample in samples if sample.stack_kind == "task"]
    target_task = next(
        (
            sample
            for sample in task_samples
            if "deepest_wait" in {frame.function_name for frame in sample.frames}
        ),
        None,
    )

    assert target_task is not None, "live task stack did not include deepest_wait"
    assert target_task.capture_id == "day5-live-check"
    assert target_task.thread_id
    assert target_task.sample_index >= 0
    assert target_task.task_state in {"running", "suspended", "unknown"}
    names = [frame.function_name for frame in target_task.frames]
    assert names.index("outer_wait") < names.index("middle_wait") < names.index("deepest_wait")
    assert stats.ticks > 0
