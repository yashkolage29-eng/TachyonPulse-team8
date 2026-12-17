"""Paired baseline/profiled load harness (Day 6, P3).

Runs the Day 5 trial (simulator/run.py) in pairs: one baseline trial, one
trial with a capture running against the simulator, same workload, same
concurrency, same duration. The order inside a pair alternates, so machine
drift does not favour one side. From the pairs it reports the overhead
formula in docs/design.md section 7:

    throughput_degradation_pct = 100 * (baseline_rps - profiled_rps) / baseline_rps

Failed pairs and negative degradation stay in the report. Day 9 runs this
with the real profiler; today the capture command is a flag.

Start the simulator in its own process first:
    uv run uvicorn simulator.app:app --port 8000
Then:
    uv run python -m simulator.harness --pid <simulator pid> --pairs 5 \\
        --capture-cmd "tachyonpulse capture --pid {pid} --duration-s {duration_s}"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import shlex
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx2

from simulator.run import (
    DEFAULT_OUT_DIR,
    DEFAULT_URL,
    REQUEST_TIMEOUT_S,
    SimulatorUnavailable,
    TrialResult,
    check_health,
    run_trial,
)

MIN_PAIRS = 5
TARGET_DEGRADATION_PCT = 2.0
CAPTURE_MARGIN_S = 5.0     # how long past the trial a capture may keep running

# A profiler is a factory for a context manager: entered before the profiled
# trial starts, exited after it ends. A CPU probe returns the simulator's
# cumulative CPU seconds.
Profiler = Callable[[], AbstractContextManager[None]]
CpuProbe = Callable[[], float]


class ProfilerFailed(RuntimeError):
    """The capture did not start, did not finish in time, or exited non-zero."""


@dataclass(frozen=True, slots=True)
class PairResult:
    pair: int
    order: str                         # "baseline_first" or "profiled_first"
    baseline: TrialResult
    baseline_cpu_pct: float | None     # simulator CPU over the trial, 100 = one core
    profiled: TrialResult | None       # None when the pair failed
    profiled_cpu_pct: float | None
    degradation_pct: float | None
    failure: str | None


def degradation_pct(baseline_rps: float, profiled_rps: float) -> float:
    if baseline_rps <= 0:
        raise ValueError("baseline_rps must be positive")
    return 100 * (baseline_rps - profiled_rps) / baseline_rps


def command_profiler(template: str, pid: int, span_s: float) -> Profiler:
    """Profiler that runs an external capture command around each trial.

    `template` may use {pid} and {duration_s}; the duration covers warmup and
    measurement. The command is not invented here: it comes from the caller.
    """
    argv = shlex.split(template.format(pid=pid, duration_s=math.ceil(span_s)))

    @contextmanager
    def profiler():
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as err:
            raise ProfilerFailed(f"cannot start capture: {err}") from err
        try:
            yield
        except BaseException:
            # The trial itself failed (simulator down, Ctrl-C, cancel): stop the
            # capture and let that error through, not a ProfilerFailed that
            # would be recorded as one failed pair while the run goes on.
            proc.kill()
            proc.wait()
            raise
        try:
            code = proc.wait(timeout=CAPTURE_MARGIN_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise ProfilerFailed(f"capture still running {CAPTURE_MARGIN_S:g}s after the trial") from None
        if code != 0:
            raise ProfilerFailed(f"capture exited with code {code}")

    return profiler


def cpu_probe_for(pid: int) -> CpuProbe | None:
    """CPU probe for a process, or None when psutil is not installed."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        proc = psutil.Process(pid)
    except psutil.Error as err:
        raise SimulatorUnavailable(f"cannot read CPU of pid {pid}: {err}") from err

    def probe() -> float:
        try:
            times = proc.cpu_times()
        except psutil.Error as err:
            raise SimulatorUnavailable(f"cannot read CPU of pid {pid}: {err}") from err
        return times.user + times.system

    return probe


async def _measure(
    http: httpx2.AsyncClient,
    path: str,
    concurrency: int,
    warmup_s: float,
    duration_s: float,
    profiler: Profiler,
    cpu_probe: CpuProbe | None,
) -> tuple[TrialResult, float | None]:
    cpu_start = cpu_probe() if cpu_probe else 0.0
    wall_start = time.perf_counter()
    with profiler():
        trial = await run_trial(http, path, concurrency, warmup_s, duration_s)
        wall_s = time.perf_counter() - wall_start
        cpu_pct = 100 * (cpu_probe() - cpu_start) / wall_s if cpu_probe else None
    return trial, cpu_pct


async def run_pairs(
    base_url: str,
    path: str,
    concurrency: int,
    warmup_s: float,
    duration_s: float,
    pairs: int,
    profiler: Profiler,
    cpu_probe: CpuProbe | None = None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> list[PairResult]:
    limits = httpx2.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    results: list[PairResult] = []
    async with httpx2.AsyncClient(
        base_url=base_url,
        timeout=REQUEST_TIMEOUT_S,
        limits=limits,
        transport=transport,
        trust_env=False,
    ) as http:
        await check_health(http)
        for n in range(1, pairs + 1):
            labels = ["baseline", "profiled"] if n % 2 else ["profiled", "baseline"]
            measured: dict[str, tuple[TrialResult, float | None]] = {}
            failure = None
            for label in labels:
                try:
                    measured[label] = await _measure(
                        http, path, concurrency, warmup_s, duration_s,
                        profiler if label == "profiled" else nullcontext, cpu_probe,
                    )
                except ProfilerFailed as err:
                    failure = str(err)
            baseline, baseline_cpu = measured["baseline"]
            profiled, profiled_cpu = measured.get("profiled", (None, None))
            degradation = None
            if profiled is not None:
                try:
                    degradation = degradation_pct(baseline.rps, profiled.rps)
                except ValueError as err:
                    failure = str(err)
            results.append(PairResult(
                pair=n,
                order=f"{labels[0]}_first",
                baseline=baseline,
                baseline_cpu_pct=baseline_cpu,
                profiled=profiled,
                profiled_cpu_pct=profiled_cpu,
                degradation_pct=degradation,
                failure=failure,
            ))
    return results


def _median(values: Sequence[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return statistics.median(present) if present else None


def build_report(args: argparse.Namespace, pairs: list[PairResult]) -> dict[str, Any]:
    # Good pairs, each with its profiled trial (never None here).
    ok = [(p, p.profiled) for p in pairs if p.failure is None and p.profiled is not None]
    degradations = [p.degradation_pct for p, _ in ok if p.degradation_pct is not None]
    median_degradation = _median(degradations)
    return {
        "kind": "paired_overhead",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "command": sys.argv,
        "target": {"url": args.url, "path": args.path},
        "settings": {
            "concurrency": args.concurrency,
            "warmup_s": args.warmup_s,
            "trial_duration_s": args.duration_s,
            "pairs": args.pairs,
            "capture_cmd": args.capture_cmd,
            "profiler_version": args.profiler_version,
        },
        "environment": {
            "python": sys.version,
            "os": platform.platform(),
            "machine": platform.machine(),
        },
        "pairs": [asdict(p) for p in pairs],
        "overhead": {
            "median_degradation_pct": median_degradation,
            "min_degradation_pct": min(degradations, default=None),
            "max_degradation_pct": max(degradations, default=None),
            "stdev_degradation_pct": statistics.stdev(degradations) if len(degradations) > 1 else None,
            "target_pct": TARGET_DEGRADATION_PCT,
            "target_met": median_degradation is not None and median_degradation < TARGET_DEGRADATION_PCT,
            "pairs_ok": len(ok),
            "pairs_failed": len(pairs) - len(ok),
            "meets_min_pairs": len(ok) >= MIN_PAIRS,
        },
        "median": {
            "baseline_rps": _median([p.baseline.rps for p, _ in ok]),
            "profiled_rps": _median([prof.rps for _, prof in ok]),
            "baseline_p99_ms": _median([p.baseline.p99_ms for p, _ in ok]),
            "profiled_p99_ms": _median([prof.p99_ms for _, prof in ok]),
            "baseline_error_rate": _median([p.baseline.error_rate for p, _ in ok]),
            "profiled_error_rate": _median([prof.error_rate for _, prof in ok]),
            "baseline_cpu_pct": _median([p.baseline_cpu_pct for p, _ in ok]),
            "profiled_cpu_pct": _median([p.profiled_cpu_pct for p, _ in ok]),
        },
    }


def _num(value: float | None, spec: str, unit: str = "") -> str:
    return f"{value:{spec}}{unit}" if value is not None else "n/a"


def format_report(report: dict) -> str:
    o, m = report["overhead"], report["median"]
    lines = [f"overhead {report['target']['path']} "
             f"(concurrency {report['settings']['concurrency']})"]
    for p in report["pairs"]:
        if p["failure"]:
            lines.append(f"  pair {p['pair']}: FAILED {p['failure']}")
        else:
            lines.append(f"  pair {p['pair']}: {p['baseline']['rps']:8.1f} -> "
                         f"{p['profiled']['rps']:8.1f} rps  degradation {p['degradation_pct']:+.2f}%")
    lines.append(f"  median degradation: {_num(o['median_degradation_pct'], '+.2f', '%')} "
                 f"(target < {o['target_pct']:g}%, "
                 f"{'met' if o['target_met'] else 'NOT met'})")
    lines.append(f"  spread: min {_num(o['min_degradation_pct'], '+.2f', '%')} "
                 f"max {_num(o['max_degradation_pct'], '+.2f', '%')} "
                 f"stdev {_num(o['stdev_degradation_pct'], '.2f', '%')}")
    lines.append(f"  p99: {_num(m['baseline_p99_ms'], '.1f', ' ms')} -> {_num(m['profiled_p99_ms'], '.1f', ' ms')}"
                 f"  cpu: {_num(m['baseline_cpu_pct'], '.0f', '%')} -> {_num(m['profiled_cpu_pct'], '.0f', '%')}")
    lines.append(f"  pairs ok {o['pairs_ok']}, failed {o['pairs_failed']}"
                 + ("" if o["meets_min_pairs"] else f"  (fewer than {MIN_PAIRS}: not enough for a claim)"))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m simulator.harness")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"simulator base URL (default {DEFAULT_URL})")
    parser.add_argument("--path", default="/normal", help="route to load, query allowed (default /normal)")
    parser.add_argument("--pid", type=int, default=None, help="simulator PID (capture target, CPU readings)")
    parser.add_argument("--capture-cmd", default=None,
                        help="capture command template with {pid} and {duration_s}")
    parser.add_argument("--profiler-version", default="unknown", help="recorded in the report")
    parser.add_argument("--concurrency", type=int, default=10, help="parallel workers (default 10)")
    parser.add_argument("--warmup-s", type=float, default=2.0, help="unmeasured warmup per trial (default 2)")
    parser.add_argument("--duration-s", type=float, default=30.0, help="measured seconds per trial (default 30)")
    parser.add_argument("--pairs", type=int, default=MIN_PAIRS, help=f"baseline/profiled pairs (default {MIN_PAIRS})")
    parser.add_argument("--out", type=Path, default=None,
                        help="report path (default artifacts/benchmarks/overhead-<utc time>.json)")
    return parser


def main(
    argv: list[str] | None = None,
    transport: httpx2.AsyncBaseTransport | None = None,
    profiler: Profiler | None = None,
    cpu_probe: CpuProbe | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.pairs < 1:
        parser.error("--concurrency and --pairs must be at least 1")
    if args.duration_s <= 0 or args.warmup_s < 0:
        parser.error("--duration-s must be positive and --warmup-s not negative")
    if profiler is None:
        if args.pid is None or not args.capture_cmd:
            parser.error("--pid and --capture-cmd are required")
        profiler = command_profiler(args.capture_cmd, args.pid, args.warmup_s + args.duration_s)

    try:
        if cpu_probe is None and args.pid is not None:
            cpu_probe = cpu_probe_for(args.pid)
        pairs = asyncio.run(run_pairs(
            args.url, args.path, args.concurrency, args.warmup_s, args.duration_s,
            args.pairs, profiler, cpu_probe, transport,
        ))
    except SimulatorUnavailable as err:
        print(f"SIMULATOR_UNAVAILABLE: {err}", file=sys.stderr)
        return 1

    report = build_report(args, pairs)
    out = args.out or DEFAULT_OUT_DIR / f"overhead-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(format_report(report))
    print(f"written: {out}")
    return 0 if report["overhead"]["pairs_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
