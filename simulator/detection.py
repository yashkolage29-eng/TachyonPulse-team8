"""Hidden 50 ms blocker detection trials (Day 8, P3).

Runs repeated captures against a running simulator and scores P2's analyzer
(AsyncAnalyzer) against the test oracle in docs/design.md section 7:

- Blocker trials load /blocked. A trial detects the blocker when a finding's
  leaf frame is the expected function (default hidden_blocker).
- Control trials load /normal, whose 50 ms wait is a nonblocking await. A
  trial is a false flag when any finding has a forbidden function (default
  query_backend) anywhere in its frames.

detection_rate = detected / blocker trials that ran. Trials that could not
run (attach denied, target gone) are counted apart, never as misses. Every
finding is kept in the report, including ones the oracle does not name, so
noise such as an idle event loop is visible.

The expected function is the scoring oracle, passed on the command line. It
is never given to the analyzer.

Attaching needs privileges (macOS: root, see ADR 0001). Start the simulator,
then:
    uv run uvicorn simulator.app:app --port 8000
    sudo .venv/bin/python -m simulator.detection --pid <simulator pid> --trials 10
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import threading
import time
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simulator.run import DEFAULT_OUT_DIR, DEFAULT_URL, REQUEST_TIMEOUT_S
from tachyonpulse.analysis import AsyncAnalyzer
from tachyonpulse.contracts import BlockerFinding, CaptureConfig, InvalidConfig, StackSample
from tachyonpulse.sampler.preflight import AttachError, open_unwinder
from tachyonpulse.sampler.tachyon import CaptureStats, sample_threads

DEFAULT_EXPECTED = "hidden_blocker"
DEFAULT_FORBIDDEN = ("query_backend",)
SETTLE_S = 0.3     # let requests reach steady state before sampling

# A capture takes a config and returns the samples and the sampler's counters.
# A load is a factory for a context manager that keeps one route busy.
Capture = Callable[[CaptureConfig], tuple[list[StackSample], CaptureStats]]
Load = Callable[[str, int], AbstractContextManager[None]]


@dataclass(frozen=True, slots=True)
class TrialOutcome:
    trial: int
    kind: str                       # "blocker" or "control"
    path: str
    ticks: int
    samples: int
    findings: list[dict[str, Any]]  # leaf, task_id, observed_span_ms, chain
    detected: bool | None           # blocker trials only
    false_flag: bool | None         # control trials only
    error: str | None               # set when the trial could not run


def leaf_name(finding: BlockerFinding) -> str:
    return finding.frames[-1].function_name


def describe(finding: BlockerFinding) -> dict[str, Any]:
    return {
        "leaf": leaf_name(finding),
        "thread_id": finding.thread_id,
        "task_id": finding.task_id,
        "observed_span_ms": round(finding.observed_span_ns / 1_000_000, 1),
        "chain": [frame.function_name for frame in finding.frames],
    }


def is_detected(findings: Sequence[BlockerFinding], expected: str) -> bool:
    return any(leaf_name(f) == expected for f in findings)


def is_false_flag(findings: Sequence[BlockerFinding], forbidden: Sequence[str]) -> bool:
    return any(frame.function_name in forbidden for f in findings for frame in f.frames)


def analyze(samples: Sequence[StackSample], config: CaptureConfig) -> list[BlockerFinding]:
    analyzer = AsyncAnalyzer(config.blocker_threshold_ms, config.sample_rate_hz)
    for sample in samples:
        analyzer.observe(sample)
    return analyzer.finish()


def real_capture(config: CaptureConfig) -> tuple[list[StackSample], CaptureStats]:
    """Attach to config.pid and sample it. Raises AttachError on failure."""
    stats = CaptureStats()
    unwinder = open_unwinder(config.pid)
    samples = list(sample_threads(unwinder, config, "detection", threading.Event(), stats))
    return samples, stats


def http_load(base_url: str) -> Load:
    """Load factory: `workers` threads request base_url + path in a loop."""

    @contextmanager
    def load(path: str, workers: int) -> Iterator[None]:
        stop = threading.Event()

        def loop() -> None:
            while not stop.is_set():
                try:
                    with urllib.request.urlopen(base_url + path, timeout=REQUEST_TIMEOUT_S) as r:
                        r.read()
                except OSError:
                    time.sleep(0.01)

        threads = [threading.Thread(target=loop, daemon=True) for _ in range(workers)]
        for thread in threads:
            thread.start()
        time.sleep(SETTLE_S)
        try:
            yield
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=REQUEST_TIMEOUT_S * 2)

    return load


def run_trial(
    n: int,
    kind: str,
    path: str,
    workers: int,
    config: CaptureConfig,
    capture: Capture,
    load: Load,
    expected: str,
    forbidden: Sequence[str],
) -> TrialOutcome:
    try:
        with load(path, workers):
            samples, stats = capture(config)
    except AttachError as err:
        return TrialOutcome(n, kind, path, 0, 0, [], None, None,
                            f"{err.detail.code}: {err.detail.message}")
    if stats.target_exited:
        return TrialOutcome(n, kind, path, stats.ticks, len(samples), [], None, None,
                            "TARGET_NOT_FOUND: target exited during capture")
    findings = analyze(samples, config)
    return TrialOutcome(
        trial=n,
        kind=kind,
        path=path,
        ticks=stats.ticks,
        samples=len(samples),
        findings=[describe(f) for f in findings],
        detected=is_detected(findings, expected) if kind == "blocker" else None,
        false_flag=is_false_flag(findings, forbidden) if kind == "control" else None,
        error=None,
    )


def run_trials(
    config: CaptureConfig,
    trials: int,
    capture: Capture,
    load: Load,
    blocker_path: str = "/blocked",
    control_path: str | None = "/normal",
    expected: str = DEFAULT_EXPECTED,
    forbidden: Sequence[str] = DEFAULT_FORBIDDEN,
) -> list[TrialOutcome]:
    """Alternate blocker and control trials so drift affects both alike."""
    outcomes: list[TrialOutcome] = []
    for n in range(1, trials + 1):
        # One serial worker on /blocked: the event loop is blocked most of the time.
        outcomes.append(run_trial(n, "blocker", blocker_path, 1, config, capture, load,
                                  expected, forbidden))
        if control_path:
            # Several workers on /normal: many tasks parked in the await at once.
            outcomes.append(run_trial(n, "control", control_path, 4, config, capture, load,
                                      expected, forbidden))
    return outcomes


def _rate(hits: int, total: int) -> float | None:
    return hits / total if total else None


def build_report(args: argparse.Namespace, config: CaptureConfig,
                 outcomes: list[TrialOutcome]) -> dict[str, Any]:
    blocker = [o for o in outcomes if o.kind == "blocker" and o.error is None]
    control = [o for o in outcomes if o.kind == "control" and o.error is None]
    detected = sum(1 for o in blocker if o.detected)
    flagged = sum(1 for o in control if o.false_flag)
    leaves = Counter(f["leaf"] for o in outcomes for f in o.findings)
    return {
        "kind": "detection",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "command": sys.argv,
        "target": {"url": args.url, "pid": config.pid,
                   "blocker_path": args.blocker_path, "control_path": args.control_path},
        "settings": {
            "trials": args.trials,
            "duration_s": config.duration_s,
            "sample_rate_hz": config.sample_rate_hz,
            "blocker_threshold_ms": config.blocker_threshold_ms,
            "include_async": config.include_async,
            "expected_leaf": args.expect,
            "forbidden": list(args.forbid),
        },
        "environment": {
            "python": sys.version,
            "os": platform.platform(),
            "machine": platform.machine(),
        },
        "trials": [asdict(o) for o in outcomes],
        "result": {
            "detection_rate": _rate(detected, len(blocker)),
            "detected": detected,
            "blocker_trials_ok": len(blocker),
            "control_false_flag_rate": _rate(flagged, len(control)),
            "control_false_flags": flagged,
            "control_trials_ok": len(control),
            "trials_failed": sum(1 for o in outcomes if o.error is not None),
            "finding_leaves": dict(leaves.most_common()),
        },
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def format_report(report: dict) -> str:
    r, s = report["result"], report["settings"]
    lines = [f"detection: expect leaf {s['expected_leaf']} "
             f"(threshold {s['blocker_threshold_ms']} ms, {s['sample_rate_hz']} Hz, "
             f"async {'on' if s['include_async'] else 'off'})"]
    for t in report["trials"]:
        if t["error"]:
            lines.append(f"  trial {t['trial']} {t['kind']:7}: FAILED {t['error']}")
            continue
        verdict = ("detected" if t["detected"] else "missed") if t["kind"] == "blocker" \
            else ("FALSE FLAG" if t["false_flag"] else "clean")
        leaves = ", ".join(sorted({f["leaf"] for f in t["findings"]})) or "none"
        lines.append(f"  trial {t['trial']} {t['kind']:7}: {verdict:10} findings: {leaves}")
    lines.append(f"  detection rate: {_pct(r['detection_rate'])} "
                 f"({r['detected']} of {r['blocker_trials_ok']})")
    lines.append(f"  control false flags: {_pct(r['control_false_flag_rate'])} "
                 f"({r['control_false_flags']} of {r['control_trials_ok']})")
    if r["trials_failed"]:
        lines.append(f"  trials failed: {r['trials_failed']} (not counted as misses)")
    return "\n".join(lines)


def check_health(base_url: str) -> None:
    with urllib.request.urlopen(base_url + "/health", timeout=REQUEST_TIMEOUT_S) as r:
        if r.status != 200:
            raise OSError(f"/health returned {r.status}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m simulator.detection")
    parser.add_argument("--pid", type=int, required=True, help="simulator PID to attach to")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"simulator base URL (default {DEFAULT_URL})")
    parser.add_argument("--trials", type=int, default=10, help="blocker trials (default 10)")
    parser.add_argument("--duration-s", type=int, default=3, help="capture seconds per trial (default 3)")
    parser.add_argument("--sample-rate-hz", type=int, default=100, help="sampling rate (default 100)")
    parser.add_argument("--threshold-ms", type=int, default=20, help="blocker threshold (default 20)")
    parser.add_argument("--include-async", action=argparse.BooleanOptionalAction, default=True,
                        help="also sample asyncio task stacks (default on)")
    parser.add_argument("--blocker-path", default="/blocked", help="route with the hidden blocker")
    parser.add_argument("--control-path", default="/normal",
                        help="route with a nonblocking await; empty string skips control trials")
    parser.add_argument("--expect", default=DEFAULT_EXPECTED,
                        help=f"expected leaf function of the blocker (default {DEFAULT_EXPECTED})")
    parser.add_argument("--forbid", nargs="+", default=list(DEFAULT_FORBIDDEN),
                        help="functions that must not appear in control findings")
    parser.add_argument("--out", type=Path, default=None,
                        help="report path (default artifacts/benchmarks/detection-<utc time>.json)")
    return parser


def main(argv: list[str] | None = None, capture: Capture | None = None,
         load: Load | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.trials < 1:
        parser.error("--trials must be at least 1")
    try:
        config = CaptureConfig(pid=args.pid, sample_rate_hz=args.sample_rate_hz,
                               duration_s=args.duration_s, include_async=args.include_async,
                               blocker_threshold_ms=args.threshold_ms)
    except InvalidConfig as err:
        parser.error(str(err))

    if load is None:
        try:
            check_health(args.url)
        except OSError as err:
            print(f"SIMULATOR_UNAVAILABLE: {err}", file=sys.stderr)
            return 1
        load = http_load(args.url)

    outcomes = run_trials(config, args.trials, capture or real_capture, load,
                          args.blocker_path, args.control_path or None,
                          args.expect, args.forbid)
    report = build_report(args, config, outcomes)
    out = args.out or DEFAULT_OUT_DIR / f"detection-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(format_report(report))
    print(f"written: {out}")
    return 0 if report["result"]["blocker_trials_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
