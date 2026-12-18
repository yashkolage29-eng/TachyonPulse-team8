"""Baseline load benchmark for the simulator (Day 5, P3).

Drives a running simulator over HTTP with a fixed number of concurrent
workers. Each trial warms up first (requests sent, not measured), then
measures for a fixed duration. Every trial and the median go to a JSON
report. This is the baseline half of the overhead formula in docs/design.md
section 7; Day 9 runs the same trials with the profiler attached.

Start the simulator in its own process first:
    uv run uvicorn simulator.app:app --port 8000
Then:
    uv run python -m simulator.run --path /normal --trials 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx2

DEFAULT_URL = "http://127.0.0.1:8000"
DEFAULT_OUT_DIR = Path("artifacts/benchmarks")
REQUEST_TIMEOUT_S = 5.0

class SimulatorUnavailable(RuntimeError):
    """The simulator did not answer GET /health with 200."""

@dataclass(frozen=True, slots=True)
class TrialResult:
    requests: int
    errors: int
    elapsed_s: float
    rps: float
    p50_ms: float | None
    p99_ms: float | None
    error_rate: float

def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered))
    return ordered[max(rank, 1) - 1]

def summarize(latencies_ms: list[float], errors: int, elapsed_s: float) -> TrialResult:
    if elapsed_s <= 0:
        raise ValueError("elapsed_s must be positive")
    total = len(latencies_ms) + errors
    return TrialResult(
        requests=total,
        errors=errors,
        elapsed_s=elapsed_s,
        rps=len(latencies_ms) / elapsed_s,
        p50_ms=percentile(latencies_ms, 50),
        p99_ms=percentile(latencies_ms, 99),
        error_rate=errors / total if total else 0.0,
    )

async def check_health(http: httpx2.AsyncClient) -> None:
    try:
        response = await http.get("/health")
    except httpx2.HTTPError as err:
        raise SimulatorUnavailable(f"cannot reach simulator: {type(err).__name__}") from err
    if response.status_code != 200:
        raise SimulatorUnavailable(f"GET /health returned {response.status_code}")

async def _worker(http: httpx2.AsyncClient, path: str, measure_from: float, deadline: float) -> tuple[list[float], int]:
    latencies_ms: list[float] = []
    errors = 0
    while(start := time.perf_counter()) < deadline:
        try:
            response = await http.get(path)
            ok = response.status_code < 400
        except httpx2.HTTPError:
            ok = False
        if start < measure_from:
            continue
        if ok:
            latencies_ms.append((time.perf_counter() - start) * 1000)
        else:
            errors += 1
    return latencies_ms, errors

async def run_trial(http: httpx2.AsyncClient, path: str, concurrency: int, warmup_s: float, duration_s: float) -> TrialResult:
    measure_from = time.perf_counter() + warmup_s
    deadline = measure_from + duration_s
    results = await asyncio.gather(
        *(_worker(http, path, measure_from, deadline) for _ in range(concurrency))
    )

    elapsed_s = time.perf_counter() - measure_from
    latencies_ms = [ms for worker_ms, _ in results for ms in worker_ms]
    errors = sum(worker_errors for _, worker_errors in results)
    return summarize(latencies_ms, errors, elapsed_s)

async def run_benchmark(
        base_url: str,
        path: str,
        concurrency: int,
        warmup_s: float,
        duration_s: float,
        trials: int,
        transport: httpx2.AsyncBaseTransport | None = None,
) -> list[TrialResult]:
    limits = httpx2.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx2.AsyncClient(
        base_url=base_url,
        timeout=REQUEST_TIMEOUT_S,
        limits=limits,
        transport=transport,
        trust_env=False,
    ) as http:
        await check_health(http)
        return [
            await run_trial(http, path, concurrency, warmup_s, duration_s)
            for _ in range(trials)
        ]


def _median(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return statistics.median(present) if present else None

def build_report(args: argparse.Namespace, trials: list[TrialResult]) -> dict[str, object]:
    return {
        "kind": "baseline",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "command": sys.argv,
        "target": {"url": args.url, "path": args.path},
        "settings": {
            "concurrency": args.concurrency,
            "warmup_s": args.warmup_s,
            "trial_duration_s": args.duration_s,
            "trials": args.trials,
        },
        "environment": {
            "python": sys.version,
            "os": platform.platform(),
            "machine": platform.machine(),
        },
        "trials": [asdict(t) for t in trials],
        "median": {
            "baseline_rps": _median([t.rps for t in trials]),
            "baseline_p99_ms": _median([t.p99_ms for t in trials]),
            "error_rate": _median([t.error_rate for t in trials]),
        },
    }

def _ms(value: float | None) -> str:
    return f"{value:.1f} ms" if value is not None else "n/a"

def format_report(report: dict) -> str:
    lines = [f"baseline {report['target']['path']} "
             f"(concurrency {report['settings']['concurrency']})"]
    lines.extend(
        f"  trial {i}: {t['rps']:8.1f} rps  p99 {_ms(t['p99_ms'])}"
        f"  errors {t['error_rate']:.1%}"
        for i, t in enumerate(report["trials"], start=1)
    )
    m = report["median"]
    lines.append(f"  median:  {m['baseline_rps']:8.1f} rps  p99 {_ms(m['baseline_p99_ms'])}"
                 f"  errors {m['error_rate']:.1%}")
    return "\n".join(lines)

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m simulator.run")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"simulator base URL (default {DEFAULT_URL})")
    parser.add_argument("--path", default="/normal", help="route to load, query allowed (default /normal)")
    parser.add_argument("--concurrency", type=int, default=10, help="parallel workers (default 10)")
    parser.add_argument("--warmup-s", type=float, default=2.0, help="unmeasured warmup per trial (default 2)")
    parser.add_argument("--duration-s", type=float, default=30.0, help="measured seconds per trial (default 30)")
    parser.add_argument("--trials", type=int, default=5, help="number of trials (default 5)")
    parser.add_argument("--out", type=Path, default=None, help="report path (default artifacts/benchmarks/baseline-<utc time>.json)")
    return parser

def main(argv: list[str] | None = None, transport: httpx2.AsyncBaseTransport | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.trials < 1:
        parser.error("--concurrency and --trials must be at least 1")
    if args.duration_s <= 0 or args.warmup_s < 0:
        parser.error("--duration-s must be positive and --warmup-s not negative")

    try:
        trials = asyncio.run(run_benchmark(
            args.url, args.path, args.concurrency, args.warmup_s, args.duration_s, args.trials, transport,
        ))
    except SimulatorUnavailable as err:
        print(f"SIMULATOR_UNAVAILABLE: {err}", file=sys.stderr)
        return 1

    report = build_report(args, trials)
    out = args.out or DEFAULT_OUT_DIR / f"baseline-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(format_report(report))
    print(f"written: {out}")
    return 0

if __name__ == "__main__":
    sys.exit(main())