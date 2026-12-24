"""Sampling loop over RemoteUnwinder. Owner: P1.

Thread and async stacks are read independently: an async inspection failure
must not discard a valid thread sample. Each record is timestamped when its
backend read completes; the two views are not atomic snapshots.

- Ticks follow a fixed deadline grid (start + n * interval), so work time
  does not accumulate as drift. A late tick resets the grid to now instead
  of firing a catch-up burst; missed ticks show up as a lower effective rate.
- A failed thread read (OSError/RuntimeError) is retried in the same tick,
  up to READ_ATTEMPTS reads in total: failures are races with a changing
  stack (Day 8 probe: 13.4% fail on 1 read, 1.7% on 2, 0.1% on 3). A tick
  whose reads all fail is dropped and the capture continues. If the target
  no longer exists the capture ends with target_exited set, without retrying.
"""
from __future__ import annotations
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from tachyonpulse.contracts import CaptureConfig, StackSample, ErrorDetail
from tachyonpulse.sampler.parser import parse_thread_stacks
from tachyonpulse.sampler.preflight import target_exists, AttachError
from tachyonpulse.analysis.async_stacks import normalize_awaited_by

NS_PER_S = 1_000_000_000

@dataclass(slots=True)
class CaptureStats:
    """Mutable counters the caller reads after (or during) a capture."""

    ticks: int = 0                       # sampling attempts, including dropped ones
    dropped: int = 0                     # ticks whose read failed
    async_dropped: int = 0               # async reads that failed; the thread sample is kept
    late_ticks: int = 0
    started_ns: int | None = None
    finished_ns: int | None = None
    target_exited: bool = False
    retries: int = 0                     # extra reads after a failed read
    recovered: int = 0                   # ticks saved by a retry

    @property
    def effective_rate_hz(self) -> float | None:
        if self.started_ns is None or self.finished_ns is None:
            return None
        elapsed_ns = self.finished_ns - self.started_ns
        if elapsed_ns <= 0:
            return None
        return self.ticks * NS_PER_S / elapsed_ns

RATE_SHORTFALL = 0.9            #warn below 90% of requested rate
DROP_WARN = 0.10                #warn at 10% or more dropped ticks
READ_ATTEMPTS = 3               # reads per tick at most; Day 8 probe: 0.1% dropped


def _retry_read(unwinder: Any, stats: CaptureStats) -> Any | None:
    """Read again after a failed read, up to READ_ATTEMPTS - 1 more times.

    Returns the raw result, or None when every attempt failed. The caller
    timestamps the records after the read that worked.
    """
    for _ in range(READ_ATTEMPTS - 1):
        stats.retries += 1
        try:
            raw = unwinder.get_stack_trace()
        except (OSError, RuntimeError):
            continue
        stats.recovered += 1
        return raw
    return None


def rate_warnings(config: CaptureConfig, stats:CaptureStats) -> tuple[str, ...]:
    """Plain-text warnings about how well the requested rate was met.

    Empty when there is nothing to say, including when no timing exists.
    """
    warnings: list[str] = []
    rate = stats.effective_rate_hz
    if rate is not None and rate < RATE_SHORTFALL * config.sample_rate_hz:
        message = f"effective rate {rate:.1f} Hz is below requested {config.sample_rate_hz} Hz"
        if stats.late_ticks:
            message += f" ({stats.late_ticks} of {stats.ticks} ticks late)"
        warnings.append(message)
    if stats.ticks and stats.dropped / stats.ticks >= DROP_WARN:
        warnings.append(
            f"{stats.dropped} of {stats.ticks} ticks dropped (stack read errors)"
        )
    return tuple(warnings)

def check_supported(config: CaptureConfig) -> None:
    """Raise now, before attach, if the backend cannot serve this config."""
    if config.mode == "cpu" and config.include_async:
        raise AttachError(ErrorDetail(code="UNSUPPORTED_CAPABILITY",
            message="cpu mode cannot be combined with async stacks", retryable=False))

def sample_threads(unwinder: Any, config: CaptureConfig, capture_id: str,
                   stop_event: threading.Event, stats: CaptureStats,
                   clock: Callable[[], int] = time.monotonic_ns) -> Iterator[StackSample]:
    check_supported(config)
    async_getter = getattr(unwinder, "get_all_awaited_by", None)
    if config.include_async and not callable(async_getter):
        raise AttachError(ErrorDetail(code="UNSUPPORTED_CAPABILITY",
            message="Target backend does not expose async task stacks", retryable=False))
    interval_ns = NS_PER_S // config.sample_rate_hz
    start = clock()
    end = start + config.duration_s * NS_PER_S
    next_tick = start
    index = 0
    stats.started_ns = start
    try:
        while not stop_event.is_set() and clock() < end:
            stats.ticks += 1
            try:
                raw = unwinder.get_stack_trace()
            except (OSError, RuntimeError):
                if not target_exists(config.pid):
                    stats.target_exited = True
                    return
                raw = _retry_read(unwinder, stats)
            if raw is None:
                stats.dropped += 1
            else:
                thread_time = clock()
                samples = parse_thread_stacks(raw, capture_id=capture_id,
                    start_index=index, observed_at_ns=thread_time)
                index += len(samples)
                if config.include_async:
                    try:
                        raw_async = async_getter()
                        async_time = clock()
                        async_samples = normalize_awaited_by(raw_async,
                            capture_id=capture_id, start_index=index,
                            observed_at_ns=async_time)
                    except (OSError, RuntimeError, TypeError, ValueError):
                        stats.async_dropped += 1
                    else:
                        index += len(async_samples)
                        samples.extend(async_samples)
                yield from samples
            next_tick += interval_ns
            now = clock()
            if next_tick < now:
                stats.late_ticks += 1
                next_tick = now             # late: no catch-up burst
            stop_event.wait((next_tick - now) / NS_PER_S)
    finally:
        # Runs on normal end, early stop, gen.close() and exceptions.
        stats.finished_ns = clock()
