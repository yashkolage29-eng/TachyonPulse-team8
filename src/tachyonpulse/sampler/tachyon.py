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
- Thread stacks only. Task stacks arrive with P2's await-chain
  normalization; include_async is currently served thread-only.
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

NS_PER_S = 1_000_000_000

@dataclass(slots=True)
class CaptureStats:
    """Mutable counters the caller reads after (or during) a capture."""

    ticks: int = 0                       # sampling attempts, including dropped ones
    dropped: int = 0                     # ticks whose read failed
    late_ticks: int = 0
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

RATE_SHORTFALL = 0.9            #warn below 90% of requested rate
DROP_WARN = 0.10                #warn at 10% or more dropped ticks

def rate_warnings(config: CaptureConfig, stats:CaptureStats) -> tuple[str, ...]:
    """Plain-text warnings about how well the requested rate was met.

    Empty when there is nothing to say, including when no timing exists.
    """
    warnings: list[str] = []
    rate = stats.effective_rate_hz
    if rate is not None and rate < RATE_SHORTFALL * config.sample_rate_hz:
        message = f"effective rate{rate:.1f} Hz is below requested {config.sample_rate_hz} Hz"
        if stats.late_ticks:
            message += f" ({stats.late_ticks} of {stats.ticks} ticks late)"
        warnings.append(message)
    if stats.ticks and stats.dropped / stats.ticks >= DROP_WARN:
        warnings.append(
            f"{stats.dropped} of {stats.ticks} ticks dropped (stack read errors)"
        )
    return tuple(warnings)

def check_supported(config: CaptureConfig) -> None:
    """Raise now, before attach, if the backend cannot serve this config.

    A plain function, not a generator: callers get the error immediately.
    """
    if config.mode == "cpu" and config.include_async:
        # ADR 0001 decision 4: rejected before any sampling (HTTP 422).
        raise AttachError(ErrorDetail(
            code="UNSUPPORTED_CAPABILITY",
            message="cpu mode cannot be combined with async stacks",
            retryable=False,
        ))


def sample_threads(
        unwinder: Any,
        config: CaptureConfig,
        capture_id: str,
        stop_event: threading.Event,
        stats: CaptureStats,
        clock: Callable[[], int] = time.monotonic_ns,
) -> Iterator[StackSample]:
    check_supported(config)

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
                yield from samples

            next_tick += interval_ns
            now = clock()
            if next_tick < now:
                stats.late_ticks += 1
                next_tick = now             #late: no catchup burst
            stop_event.wait((next_tick - now) / NS_PER_S)
    finally:
        # Runs on normal end, early stop, gen.close() and exceptions.
        stats.finished_ns = clock()
