"""Command-line entry point: tachyonpulse capture --pid N ..."""

from __future__ import annotations

import argparse
import sys
import threading
import uuid
from collections.abc import Callable, Iterator, Iterable
from typing import Any

from tachyonpulse.contracts import CaptureConfig, InvalidConfig, StackSample
from tachyonpulse.sampler.preflight import AttachError, open_unwinder
from tachyonpulse.sampler.tachyon import CaptureStats, check_supported, sample_threads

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
                          help="PID of the running Python process to sample"
                        )
    capture.add_argument("--duration-s", type=int, default=None,
                         help="how long to sample, in seconds (default 10)"
                        )
    capture.add_argument("--sample-rate-hz", type=int, default=None,
                         help="samples per second (default 100)"
                        )
    capture.add_argument("--mode", choices=["wall", "cpu"], default=None,
                         help="wall clock or CPU time sampling (default wall)"
                        )
    capture.add_argument("--include-async", action=argparse.BooleanOptionalAction, default=None,
                         help="also collect asyncio task stacks"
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


def collect(samples: Iterable[StackSample]) -> tuple[int, set[str]]:
    """Drain the sampler; return how many samples and which threads were seen."""
    count = 0
    threads: set[str] = set()
    for s in samples:
        count += 1
        threads.add(s.thread_id)
    return count, threads

def format_summary(capture_id: str, count: int, threads: set[str],
                   stats: CaptureStats) -> str:
    """Pure function: numbers in, text out. No printing, easy to test."""
    drop = stats.dropped / stats.ticks if stats.ticks else 0.0
    rate = stats.effective_rate_hz
    lines = [
        f"capture {capture_id}",
        f"  samples: {count} from {len(threads)} thread(s)",
        f"  ticks:   {stats.ticks} (dropped {stats.dropped}, {drop:.1%})",
        f"  rate:    {rate:.1f} Hz" if rate is not None else "  rate:    n/a",
    ]
    return "\n".join(lines)


def main(
        argv: list[str] | None = None,
        attach: Callable[[int], Any] = open_unwinder,
        sample: Callable[..., Iterator[StackSample]] = sample_threads,
) -> int:
    try:
        # 1. shape: argparse exits on bad input; turn that into a return value
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as err:
            return int(err.code or 0)   #--help with 0, bad input gives 2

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
        stats = CaptureStats()
        capture_id = uuid.uuid4().hex
        try:
            unwinder = attach(config.pid)
            count, threads = collect(
                sample(unwinder, config, capture_id, threading.Event(), stats)
            )
        except AttachError as err:
            print(f"{err.detail.code}: {err.detail.message}", file=sys.stderr)
            return EXIT_RUNTIME

        print(format_summary(capture_id, count, threads, stats))

        # 4. target died mid-capture: we keep what we got, but it's not "completed"
        if stats.target_exited:
            print("TARGET_NOT_FOUND: target exited during capture", file=sys.stderr)
            return EXIT_RUNTIME
        return EXIT_OK

    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
