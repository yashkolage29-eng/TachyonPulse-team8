"""Sampling loop over RemoteUnwinder. Owner: P1.

- Ticks follow a fixed deadline grid (start + n * interval), so work time
  does not accumulate as drift. A late tick resets the grid to now instead
  of firing a catch-up burst; missed ticks show up as a lower effective rate.
- The loop is a lazy generator: while the consumer handles a sample the
  loop is paused, so a slow consumer lowers the effective rate. A bounded
  buffer between sampler and consumer is planned for Day 8.
- A failed read (OSError/RuntimeError) is a dropped tick and the capture
  continues; the ADR measured ~25% read errors in thread mode. If the
  target no longer exists the capture ends with target_exited set.
- Thread stacks are parsed here; async snapshots are normalized by P2's
  adapter and emitted as separate task samples when include_async is enabled.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from tachyonpulse.contracts import CaptureConfig, StackSample, ErrorDetail
from tachyonpulse.sampler.parser import parse_thread_stacks
from tachyonpulse.sampler.preflight import _fail, target_exists, AttachError
from tachyonpulse.analysis.async_stacks import normalize_awaited_by

NS_PER_S = 1_000_000_000

@dataclass(slots=True)
class CaptureStats:
    """Mutable counters the caller reads after (or during) a capture."""

    ticks: int = 0                       # sampling attempts, including dropped ones
    dropped: int = 0                     # ticks whose read failed
    started_ns: int | None = None
    finished_ns: int | None = None
    target_exited: bool = False

    @property
    def effective_rate_hz(self) -> float | None:
        if self.started_ns is None or self.finished_ns is None:
            return None
        elapsed_ns = self.finished_ns - self.started_ns
        if elapsed_ns <= 0:
            return None
        return self.ticks * NS_PER_S / elapsed_ns

def sample_threads(
        unwinder: Any,
        config: CaptureConfig,
        capture_id: str,
        stop_event: threading.Event,
        stats: CaptureStats,
        clock: Callable[[], int] = time.monotonic_ns,
) -> Iterator[StackSample]:
    """Yield thread samples and, when requested, separate task samples."""
    if config.mode == "cpu" and config.include_async:
        # ADR 0001 decision 4: rejected before any sampling (HTTP 422).
        raise AttachError(ErrorDetail(
            code="UNSUPPORTED_CAPABILITY",
            message="cpu mode cannot be combined with async stacks",
            retryable= False,
        ))

    async_getter = getattr(unwinder, "get_all_awaited_by", None)
    if config.include_async and not callable(async_getter):
        raise AttachError(ErrorDetail(
            code="UNSUPPORTED_CAPABILITY",
            message="Target backend does not expose async task stacks",
            retryable=False,
        ))

    interval_ns = NS_PER_S // config.sample_rate_hz
    start = clock()
    end = start + config.duration_s * NS_PER_S
    next_tick = start
    index = 0
    stats.started_ns = start
    try:
        while not stop_event.is_set() and clock() < end:
            observed_at_ns = clock()
            try:
                raw = unwinder.get_stack_trace()
                raw_async = (
                    async_getter()
                    if config.include_async
                    else None
                )
            except (OSError, RuntimeError):
                if not target_exists(config.pid):
                    stats.target_exited = True
                    return 
                stats.ticks += 1
                stats.dropped += 1
            else:
                stats.ticks += 1
                samples = parse_thread_stacks(
                    raw,
                    capture_id = capture_id,
                    start_index=index,
                    observed_at_ns = observed_at_ns
                )
                index += len(samples)
                if config.include_async:
                    async_samples = normalize_awaited_by(
                        raw_async,
                        capture_id=capture_id,
                        start_index=index,
                        observed_at_ns=observed_at_ns,
                    )
                    index += len(async_samples)
                    samples.extend(async_samples)
                yield from samples

            next_tick += interval_ns
            now = clock()
            if next_tick < now:
                next_tick = now #late: no catchup burst
            stop_event.wait((next_tick - now) / NS_PER_S)
    finally:
        # Runs on normal end, early stop, gen.close() and exceptions.
        stats.finished_ns = clock()

if __name__ == "__main__":
    # Manual smoke run (needs sudo on macOS). Replaced by the Day 4 CLI.
    import sys
    from collections import Counter

    from tachyonpulse.sampler.preflight import open_unwinder

    pid = int(sys.argv[1])
    duration_s = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    config = CaptureConfig(pid=pid, duration_s=duration_s, include_async=False)
    stats = CaptureStats()
    per_thread: Counter[str] = Counter()
    leaves: Counter[str] = Counter()
    expected_index = 0
    try:
        unwinder = open_unwinder(pid)
        for s in sample_threads(unwinder, config, "smoke", threading.Event(), stats):
            assert s.sample_index == expected_index, "index gap"
            expected_index += 1
            per_thread[s.thread_id] += 1
            leaf = s.frames[-1]
            leaves[f"{leaf.function_name}:{leaf.line_number}"] += 1
    except AttachError as err:
        print(f"{err.detail.code}: {err.detail.message}")
        sys.exit(1)

    print(f"ticks={stats.ticks} dropped={stats.dropped} "
          f"drop_rate={stats.dropped / max(stats.ticks, 1):.1%} "
          f"effective_rate_hz={stats.effective_rate_hz or 0:.2f} "
          f"records={expected_index} target_exited={stats.target_exited}")
    print("records per thread:", dict(per_thread))
    print("top leaf frames:")
    for name, count in leaves.most_common(8):
        print(f"  {count:5d}  {name}")

