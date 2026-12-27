"""Command-line entry point: tachyonpulse capture --pid N ...

Exit codes: 0 completed, 1 runtime failure, 2 invalid config, 130 interrupted.
Every capture that gets past config writes artifacts/<capture_id>/summary.json,
including failed ones, so the reason for a failure is kept on disk.
"""

from __future__ import annotations

import argparse
import sys
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from collections import Counter

from tachyonpulse.contracts import (
    CaptureConfig,
    CaptureSummary,
    ErrorDetail,
    InvalidConfig,
    StackSample,
)
from tachyonpulse.profiles.store import DEFAULT_ROOT, ProfileStore
from tachyonpulse.sampler.preflight import AttachError, open_unwinder
from tachyonpulse.sampler.tachyon import CaptureStats, check_supported, rate_warnings, sample_threads

# Exit codes
EXIT_OK = 0
EXIT_RUNTIME = 1
EXIT_CONFIG = 2
EXIT_INTERRUPTED = 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tachyonpulse")
    sub = parser.add_subparsers(dest="command", required=True)

    capture = sub.add_parser("capture", help="sample a running Python process")
    capture.add_argument("--pid", type=int, required=True,
                         help="PID of the running Python process to sample")
    capture.add_argument("--duration-s", type=int, default=None,
                         help="how long to sample, in seconds, 1 - 60 (default 10)"
                        )
    capture.add_argument("--sample-rate-hz", type=int, default=None,
                         help="samples per second, 1 - 1000 (default 100)"
                        )
    capture.add_argument("--mode", choices=["wall", "cpu"], default=None,
                         help="wall: every thread; cpu: only threads on CPU, no async (default wall)"
                        )
    capture.add_argument("--include-async", action=argparse.BooleanOptionalAction, default=None,
                         help="also collect asyncio task stacks (default on; off in cpu mode)"
                        )
    capture.add_argument("--out", type=Path, default=DEFAULT_ROOT,
                         help="folder for capture artifacts (default ./artifacts)"
                         )
    
    return parser


def config_from_args(args: argparse.Namespace) -> CaptureConfig:
    """Pass only the flags the user typed; CaptureConfig owns defaults and ranges."""
    given = {
        name: getattr(args, name)
        for name in ("duration_s", "sample_rate_hz", "mode", "include_async")
        if getattr(args, name) is not None
    }
    # cpu mode cannot do async (ADR 0001 decision 4). Only error if the user
    # explicitly asked for both; otherwise quietly pick the compatible default.
    if given.get("mode") == "cpu" and "include_async" not in given:
        given["include_async"] = False
    return CaptureConfig(pid=args.pid, **given)

MAX_THREAD_LINES = 5        # a capture can have dozens of threads; show the busiest

def format_thread_lines(threads: Counter[str]) -> list[str]:
    """One line per thread, most records first, capped at MAX_THREAD_LINES."""
    lines = [f"    thread {tid}: {n}" for tid, n in threads.most_common(MAX_THREAD_LINES)]
    hidden = len(threads) - MAX_THREAD_LINES
    if hidden > 0:
        lines.append(f"    ... {hidden} more thread(s)")
    return lines


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def track_threads(samples: Iterable[StackSample], threads: Counter[str]) -> Iterator[StackSample]:
    """Pass samples through unchanged, counting records per thread id."""
    for s in samples:
        threads[s.thread_id] += 1
        yield s

def format_summary(capture_id: str, count: int, threads: Counter[str],
                   stats: CaptureStats) -> str:
    """Pure function: numbers in, text out. No printing, easy to test."""
    drop = stats.dropped / stats.ticks if stats.ticks else 0.0
    rate = stats.effective_rate_hz
    lines = [
        f"capture {capture_id}",
        f"  samples: {count} from {len(threads)} thread(s)",
        *format_thread_lines(threads),
        f"  ticks:   {stats.ticks} (dropped {stats.dropped}, {drop:.1%}; late {stats.late_ticks}; "
        f"retried {stats.retries}, recovered {stats.recovered})",
        f"  rate:    {rate:.1f} Hz" if rate is not None else "  rate:    n/a",
    ]
    return "\n".join(lines)


def main(
        argv: list[str] | None = None,
        attach: Callable[[int], Any] | None = None,
        sample: Callable[..., Iterator[StackSample]] = sample_threads,
) -> int:
    try:
        # 1. shape: argparse exits on bad input; turn that into a return value
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as err:
            return int(err.code or 0)      # --help gives 0, bad input gives 2

        # 2. meaning: ranges checked by CaptureConfig
        try:
            config = config_from_args(args)
        except InvalidConfig as err:
            print(f"INVALID_CONFIG: {err}", file=sys.stderr)
            return EXIT_CONFIG

        # 2b. backend support: also the user's flags, so fail before attaching
        try:
            check_supported(config)
        except AttachError as err:
            print(f"{err.detail.code}: {err.detail.message}", file=sys.stderr)
            return EXIT_CONFIG

        # 3. attach + sample: any AttachError is a runtime failure
        store = ProfileStore(args.out)
        stats = CaptureStats()
        capture_id = uuid.uuid4().hex
        created_at = utc_now()
        threads: Counter[str] = Counter()
        count = 0
        started_at: str | None = None
        error: ErrorDetail | None = None
        interrupted = False
        try:
            if attach is None:
                unwinder = open_unwinder(config.pid, mode=config.mode)
            else:
                unwinder = attach(config.pid)
            started_at = utc_now()
            samples = sample(unwinder, config, capture_id, threading.Event(), stats)
            try:
                count = store.write_samples(capture_id, track_threads(samples, threads))
            except OSError:
                # only the disk write: the sampler handles its own read errors
                error = ErrorDetail("INTERNAL_ERROR", "could not write capture samples", False)
        except AttachError as err:
            error = err.detail
        except KeyboardInterrupt:
            # samples are discarded (store is all-or-nothing); summary still written
            interrupted = True
        except Exception as err:
            # type name only, never str(err): it may hold paths
            error = ErrorDetail("INTERNAL_ERROR", f"unexpected {type(err).__name__}", False)

        # 4. target died mid-capture: samples are kept, but it's not "completed"
        if error is None and stats.target_exited:
            error = ErrorDetail("TARGET_NOT_FOUND", "target exited during capture", False)

        status = "cancelled" if interrupted else "failed" if error else "completed"
        capture_warnings = rate_warnings(config, stats) if status == "completed" else ()
        # 5. always record the outcome
        summary = CaptureSummary(
            capture_id=capture_id,
            config=config,
            status=status,
            created_at=created_at,
            started_at=started_at,
            finished_at=utc_now(),
            sample_count=count,
            dropped_sample_count=stats.dropped,
            effective_sample_rate_hz=stats.effective_rate_hz,
            warnings= capture_warnings,
            error=error,
        )
        try:
            summary_path = store.write_summary(summary)
        except OSError:
            print("INTERNAL_ERROR: could not write capture summary", file=sys.stderr)
            return EXIT_RUNTIME

        print(format_summary(capture_id, count, threads, stats))
        print(f"  artifacts: {summary_path.parent}")
        for warning in capture_warnings:
            print(f"warning: {warning}", file=sys.stderr)
        if interrupted:
            print("interrupted", file=sys.stderr)
            return EXIT_INTERRUPTED
        if error:
            print(f"{error.code}: {error.message}", file=sys.stderr)
            return EXIT_RUNTIME
        return EXIT_OK

    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception as err:
        # a bug: type name only, no message or traceback (may hold paths)
        print(f"INTERNAL_ERROR: unexpected {type(err).__name__}", file=sys.stderr)
        return EXIT_RUNTIME


if __name__ == "__main__":
    sys.exit(main())
