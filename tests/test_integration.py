"""Integration tests: real sampler against a real simulator process. Owner: P3.

The simulator runs as a separate process, as it would in production, and
the tests attach to it with the real RemoteUnwinder. Nothing is faked.

- Attaching to another process needs privileges. On macOS that means root
  (ADR 0001), so without sudo these tests skip on ATTACH_DENIED. On Linux a
  parent may read its own child when ptrace_scope is 1, the Ubuntu default,
  so they run in CI. Run locally with:
      sudo .venv/bin/python -m pytest tests/test_integration.py -v
- Sampling is statistical. Thresholds are set well below what a healthy
  run gives, so a pass means "clearly seen", not an exact count.
- The expected call chains are the test oracles in tests/test_simulator.py,
  not a copy, so a renamed workload fails both files together.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

import tachyonpulse.sampler.tachyon as tachyon
from simulator import detection
from tachyonpulse.contracts import CaptureConfig, StackSample
from tachyonpulse.sampler.preflight import AttachError, open_unwinder
from tachyonpulse.sampler.tachyon import CaptureStats, sample_threads
from test_simulator import BLOCKED_CALL_CHAIN, NORMAL_AWAIT_CHAIN, THREADED_CALL_CHAIN

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parent.parent
CAPTURE_S = 2
STARTUP_TIMEOUT_S = 15


def free_port() -> int:
    # Small race: another process could take the port before uvicorn does.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get(url: str, timeout: float = 5.0) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()


@contextmanager
def running_simulator() -> Iterator[tuple[subprocess.Popen, str]]:
    """Start `python -m simulator.app` on a free port; yield (process, base_url)."""
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "simulator.app"],
        cwd=REPO_ROOT,
        env={**os.environ, "SIMULATOR_PORT": str(port)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while True:
            if proc.poll() is not None:
                pytest.fail(f"simulator exited during startup (code {proc.returncode})")
            try:
                get(f"{base_url}/health", timeout=1.0)
                break
            except OSError:
                if time.monotonic() > deadline:
                    pytest.fail("simulator did not answer /health in time")
                time.sleep(0.1)
        yield proc, base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.fixture(scope="module")
def simulator() -> Iterator[tuple[int, str]]:
    with running_simulator() as (proc, base_url):
        yield proc.pid, base_url


@contextmanager
def load(url: str, workers: int = 1) -> Iterator[None]:
    """Request url in a loop from `workers` threads until the block ends."""
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                get(url)
            except OSError:
                time.sleep(0.01)  # keep going; the test asserts on samples

    threads = [threading.Thread(target=loop, daemon=True) for _ in range(workers)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)  # let requests reach steady state before sampling
    try:
        yield
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=10)


def attach(pid: int):
    try:
        return open_unwinder(pid)
    except AttachError as err:
        if err.detail.code == "ATTACH_DENIED":
            pytest.skip("attach denied: run with sudo on macOS (see module docstring)")
        raise


def capture(pid: int, *, include_async: bool = False,
            duration_s: int = CAPTURE_S) -> tuple[list[StackSample], CaptureStats]:
    config = CaptureConfig(pid=pid, duration_s=duration_s, include_async=include_async)
    stats = CaptureStats()
    samples = list(sample_threads(attach(pid), config, "itest", threading.Event(), stats))
    return samples, stats


def names(sample: StackSample) -> list[str]:
    return [frame.function_name for frame in sample.frames]


def has_chain(sample: StackSample, chain: list[str]) -> bool:
    """True if chain appears in order, root to leaf (other frames may sit between)."""
    remaining = iter(names(sample))
    return all(name in remaining for name in chain)


def thread_samples(samples: list[StackSample]) -> list[StackSample]:
    return [s for s in samples if s.stack_kind == "thread"]


def test_health_pid_is_the_process_we_attach_to(simulator):
    pid, base_url = simulator
    assert json.loads(get(f"{base_url}/health"))["pid"] == pid


def test_hidden_blocker_seen_on_event_loop_thread(simulator):
    pid, base_url = simulator
    with load(f"{base_url}/blocked"):
        samples, stats = capture(pid)

    records = thread_samples(samples)
    hits = [s for s in records if has_chain(s, BLOCKED_CALL_CHAIN)]
    assert stats.ticks > 0 and records
    # A serial /blocked loop spends most of its time in the 50 ms sleep.
    assert len(hits) >= 0.2 * stats.ticks, (len(hits), stats.ticks)
    assert all(names(s)[-1] == "hidden_blocker" for s in hits)
    # One event loop runs every request, so every hit is on one thread.
    assert len({s.thread_id for s in hits}) == 1


def test_threaded_route_runs_on_several_worker_threads(simulator):
    pid, base_url = simulator
    with load(f"{base_url}/threaded?iterations=1000000"):
        samples, _ = capture(pid)

    records = thread_samples(samples)
    # In a worker thread the stack starts at the pool, not at the route, so
    # only the part of the chain that runs in the worker is expected.
    worker_chain = THREADED_CALL_CHAIN[2:]
    worker_threads = {s.thread_id for s in records if has_chain(s, worker_chain)}
    loop_threads = {s.thread_id for s in records
                    if has_chain(s, ["threaded", "threaded_request"])}
    assert len(worker_threads) >= 2, worker_threads
    assert not worker_threads & loop_threads
    assert len({s.thread_id for s in records}) >= 3


def test_nonblocking_await_is_not_on_a_thread_stack(simulator):
    pid, base_url = simulator
    with load(f"{base_url}/normal", workers=4):
        samples, stats = capture(pid)

    records = thread_samples(samples)
    # asyncio.sleep suspends the coroutine, so the thread is back in the
    # event loop, not inside query_backend. Compare with the blocker test,
    # which needs at least 20% of ticks.
    in_await = [s for s in records if "query_backend" in names(s)]
    assert stats.ticks > 0
    assert len(in_await) <= 0.05 * stats.ticks, (len(in_await), stats.ticks)


def test_async_task_view_shows_nested_await_chain(simulator):
    pytest.importorskip("tachyonpulse.analysis.async_stacks")
    if not hasattr(tachyon, "normalize_awaited_by"):
        pytest.skip("sampler does not emit task stacks yet (P2 normalization not merged)")
    pid, base_url = simulator
    with load(f"{base_url}/normal", workers=4):
        samples, _ = capture(pid, include_async=True)

    tasks = [s for s in samples if s.stack_kind == "task"]
    hits = [s for s in tasks if has_chain(s, NORMAL_AWAIT_CHAIN)]
    assert tasks, "include_async gave no task records"
    assert hits, sorted({tuple(names(s)) for s in tasks})[:5]


def test_target_exit_ends_capture_early():
    with running_simulator() as (proc, _):
        unwinder = attach(proc.pid)

        def kill_and_reap() -> None:
            # Reap too: an unreaped child is a zombie, and os.kill(pid, 0)
            # still succeeds on a zombie, so the sampler would not see the exit.
            proc.kill()
            proc.wait()

        killer = threading.Timer(1.0, kill_and_reap)
        config = CaptureConfig(pid=proc.pid, duration_s=10, include_async=False)
        stats = CaptureStats()
        started = time.monotonic()
        killer.start()
        try:
            samples = list(sample_threads(unwinder, config, "itest", threading.Event(), stats))
        finally:
            killer.cancel()
        elapsed = time.monotonic() - started

    assert stats.target_exited
    assert elapsed < 5, elapsed
    assert samples, "samples taken before the exit are kept"


# Day 8: detection trials against the separate simulator process.

def test_detection_trials_attribute_hidden_blocker(simulator):
    pid, base_url = simulator
    config = CaptureConfig(pid=pid, duration_s=CAPTURE_S, include_async=False)
    outcomes = detection.run_trials(config, 3, attach_and_capture, detection.http_load(base_url),
                                    control_path=None)
    ran = [o for o in outcomes if o.error is None]
    assert ran, [o.error for o in outcomes]
    # AsyncAnalyzer.finish() keeps only the last candidate per thread, so a
    # capture that ends between blocks can miss; one hit in three is the floor.
    assert sum(o.detected for o in ran) >= 1, [o.findings for o in ran]
    for o in ran:
        for finding in o.findings:
            if finding["leaf"] == "hidden_blocker":
                assert has_chain_names(finding["chain"], BLOCKED_CALL_CHAIN)


@pytest.mark.xfail(reason="P2: AsyncAnalyzer flags tasks parked in asyncio.sleep "
                          "(CPython gives task_state unknown)", strict=False)
def test_detection_control_has_no_false_flags_with_async(simulator):
    pid, base_url = simulator
    config = CaptureConfig(pid=pid, duration_s=CAPTURE_S, include_async=True)
    outcome = detection.run_trial(1, "control", "/normal", 4, config, attach_and_capture,
                                  detection.http_load(base_url), detection.DEFAULT_EXPECTED,
                                  detection.DEFAULT_FORBIDDEN)
    assert outcome.error is None
    assert outcome.false_flag is False, outcome.findings


def attach_and_capture(config: CaptureConfig) -> tuple[list[StackSample], CaptureStats]:
    """detection.real_capture, but skip instead of fail when attach is denied."""
    stats = CaptureStats()
    samples = list(sample_threads(attach(config.pid), config, "itest", threading.Event(), stats))
    return samples, stats


def has_chain_names(chain_names: list[str], chain: list[str]) -> bool:
    remaining = iter(chain_names)
    return all(name in remaining for name in chain)
