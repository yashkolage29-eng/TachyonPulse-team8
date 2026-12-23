"""Final metrics and acceptance report (Day 10, P3).

Reads the JSON reports the other tools wrote and turns them into one
Markdown report for the Day 10 review:

- simulator/run.py        -> artifacts/benchmarks/baseline-*.json
- simulator/harness.py    -> artifacts/benchmarks/overhead-*.json
- simulator/detection.py  -> artifacts/benchmarks/detection-*.json

By default it takes the newest file of each kind. A missing report is shown
as "not run", never as a pass. Numbers are copied, not recomputed, so the
Markdown always agrees with the JSON it came from.

    uv run python -m simulator.report
    uv run python -m simulator.report --overhead artifacts/benchmarks/overhead-X.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simulator.run import DEFAULT_OUT_DIR

KINDS = ("baseline", "overhead", "detection")

# Acceptance items from docs/design.md section 7 that tests cover, and where.
# "see CI" means a test asserts it; "partial" means only some cases are tested.
TEST_EVIDENCE = [
    ("Attachment without restart or target changes", "see CI",
     "tests/test_integration.py (every test)"),
    ("Nested await chain matches fixture where supported", "see CI",
     "tests/test_integration.py::test_async_task_view_shows_nested_await_chain"),
    ("Multiple thread IDs observed", "see CI",
     "tests/test_integration.py::test_threaded_route_runs_on_several_worker_threads"),
    ("Target exit handled", "see CI",
     "tests/test_integration.py::test_target_exit_ends_capture_early"),
    ("Permission denial handled", "see CI",
     "tests/test_preflight.py::test_permission_error_on_live_target_is_attach_denied, "
     "tests/test_cli.py::test_attach_denied_is_runtime_error"),
    ("Stop handled", "see CI",
     "tests/test_tachyon.py::test_stop_event_ends_capture_with_contiguous_indices, "
     "tests/test_cli.py::test_ctrl_c_mid_capture_writes_cancelled_summary"),
    ("Empty capture handled", "see CI",
     "tests/test_store.py::test_empty_capture_is_valid_empty_file, "
     "tests/test_parser.py::test_empty_raw_gives_no_samples"),
    ("Malformed output handled", "partial",
     "missing locations and empty threads only (tests/test_parser.py)"),
]


def newest(folder: Path, kind: str) -> Path | None:
    files = sorted(folder.glob(f"{kind}-*.json"))   # names end in a UTC timestamp
    return files[-1] if files else None


def load(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _num(value: float | None, spec: str, unit: str = "") -> str:
    return "n/a" if value is None else f"{value:{spec}}{unit}"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def environment_section(reports: dict[str, dict | None]) -> list[str]:
    first = next((r for r in reports.values() if r), None)
    if first is None:
        return ["## Environment", "", "No reports found.", ""]
    env = first["environment"]
    return ["## Environment", "",
            f"- Python: `{env['python'].split()[0]}`",
            f"- OS: `{env['os']}` ({env['machine']})", ""]


def baseline_section(r: dict | None) -> list[str]:
    if r is None:
        return ["## Baseline", "", "Not run.", ""]
    m, s = r["median"], r["settings"]
    return ["## Baseline", "",
            f"Route `{r['target']['path']}`, concurrency {s['concurrency']}, "
            f"{s['trials']} trials of {s['trial_duration_s']:g} s.", "",
            f"- Median throughput: {_num(m['baseline_rps'], '.1f', ' rps')}",
            f"- Median p99: {_num(m['baseline_p99_ms'], '.1f', ' ms')}",
            f"- Median error rate: {_pct(m['error_rate'])}", ""]


def overhead_section(r: dict | None) -> list[str]:
    if r is None:
        return ["## Overhead", "", "Not run.", ""]
    o, m, s = r["overhead"], r["median"], r["settings"]
    lines = ["## Overhead", "",
             f"Route `{r['target']['path']}`, concurrency {s['concurrency']}, "
             f"{s['pairs']} pairs of {s['trial_duration_s']:g} s. "
             f"Capture command: `{s['capture_cmd']}` (profiler {s['profiler_version']}).", "",
             "| Pair | Order | Baseline rps | Profiled rps | Degradation |",
             "|---|---|---|---|---|"]
    for p in r["pairs"]:
        if p["failure"]:
            lines.append(f"| {p['pair']} | {p['order']} | {p['baseline']['rps']:.1f} | failed | {p['failure']} |")
        else:
            lines.append(f"| {p['pair']} | {p['order']} | {p['baseline']['rps']:.1f} | "
                         f"{p['profiled']['rps']:.1f} | {p['degradation_pct']:+.2f}% |")
    lines += ["",
              f"- Median degradation: {_num(o['median_degradation_pct'], '+.2f', '%')} "
              f"(target < {o['target_pct']:g}%: {'met' if o['target_met'] else 'NOT met'})",
              f"- Spread: min {_num(o['min_degradation_pct'], '+.2f', '%')}, "
              f"max {_num(o['max_degradation_pct'], '+.2f', '%')}, "
              f"stdev {_num(o['stdev_degradation_pct'], '.2f', '%')}",
              f"- p99: {_num(m['baseline_p99_ms'], '.1f', ' ms')} baseline, "
              f"{_num(m['profiled_p99_ms'], '.1f', ' ms')} profiled",
              f"- Simulator CPU: {_num(m['baseline_cpu_pct'], '.0f', '%')} baseline, "
              f"{_num(m['profiled_cpu_pct'], '.0f', '%')} profiled",
              f"- Pairs: {o['pairs_ok']} ok, {o['pairs_failed']} failed"
              + ("" if o["meets_min_pairs"] else " (fewer than 5 good pairs: not enough for a claim)"),
              "", "One machine and one workload: this is not a production-wide overhead claim.", ""]
    return lines


def detection_section(r: dict | None) -> list[str]:
    if r is None:
        return ["## Hidden blocker detection", "", "Not run.", ""]
    res, s = r["result"], r["settings"]
    leaves = ", ".join(f"`{k}` ×{v}" for k, v in res["finding_leaves"].items()) or "none"
    return ["## Hidden blocker detection", "",
            f"{s['trials']} trials, {s['duration_s']} s captures at {s['sample_rate_hz']} Hz, "
            f"threshold {s['blocker_threshold_ms']} ms, async {'on' if s['include_async'] else 'off'}. "
            f"Expected leaf: `{s['expected_leaf']}`.", "",
            f"- Detection rate: {_pct(res['detection_rate'])} "
            f"({res['detected']} of {res['blocker_trials_ok']})",
            f"- Control false flags (`{r['target']['control_path']}`): "
            f"{_pct(res['control_false_flag_rate'])} "
            f"({res['control_false_flags']} of {res['control_trials_ok']})",
            f"- Trials that could not run: {res['trials_failed']}",
            f"- All finding leaves: {leaves}", "",
            "Findings are suspected: external sampling cannot prove continuous blocking.", ""]


def acceptance_section(reports: dict[str, dict | None]) -> list[str]:
    overhead, det = reports["overhead"], reports["detection"]
    rows: list[tuple[str, str, str]] = []
    if det is None:
        rows.append(("Hidden 50 ms blocker attributed to correct function", "not run", "-"))
        rows.append(("Nonblocking await not flagged", "not run", "-"))
    else:
        res = det["result"]
        rate = res["detection_rate"]
        rows.append(("Hidden 50 ms blocker attributed to correct function",
                     "pass" if rate else "fail", f"detection rate {_pct(rate)}"))
        flags = res["control_false_flag_rate"]
        rows.append(("Nonblocking await not flagged",
                     "not run" if flags is None else "pass" if flags == 0 else "fail",
                     f"false flag rate {_pct(flags)}"))
    if overhead is None:
        rows.append(("< 2% median throughput degradation (target)", "not run", "-"))
    else:
        o = overhead["overhead"]
        status = "pass" if o["target_met"] and o["meets_min_pairs"] else "fail"
        rows.append(("< 2% median throughput degradation (target)", status,
                     f"median {_num(o['median_degradation_pct'], '+.2f', '%')}, {o['pairs_ok']} good pairs"))
    rows += TEST_EVIDENCE
    rows.append(("Flamegraph totals match sample fixture", "open",
                 "needs the profile API (P1) and a dashboard contract test (P4)"))
    lines = ["## Acceptance (docs/design.md section 7)", "",
             "| Item | Status | Evidence |", "|---|---|---|"]
    lines += [f"| {item} | {status} | {evidence} |" for item, status, evidence in rows]
    return lines + ["", "Exact detection and < 2% are targets, not guarantees.", ""]


def build_markdown(reports: dict[str, dict | None], sources: dict[str, Path | None]) -> str:
    lines = ["# TachyonPulse: final metrics and acceptance report", "",
             f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC from:", ""]
    lines += [f"- {kind}: `{sources[kind]}`" if sources[kind] else f"- {kind}: not run"
              for kind in KINDS]
    lines.append("")
    lines += environment_section(reports)
    lines += baseline_section(reports["baseline"])
    lines += overhead_section(reports["overhead"])
    lines += detection_section(reports["detection"])
    lines += acceptance_section(reports)
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m simulator.report")
    parser.add_argument("--dir", type=Path, default=DEFAULT_OUT_DIR,
                        help=f"folder with the JSON reports (default {DEFAULT_OUT_DIR})")
    for kind in KINDS:
        parser.add_argument(f"--{kind}", type=Path, default=None,
                            help=f"{kind} report (default: newest {kind}-*.json in --dir)")
    parser.add_argument("--out", type=Path, default=None,
                        help="Markdown path (default <dir>/acceptance-<utc time>.md)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    sources = {kind: getattr(args, kind) or newest(args.dir, kind) for kind in KINDS}
    try:
        reports = {kind: load(path) for kind, path in sources.items()}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as err:
        print(f"REPORT_UNREADABLE: {err}", file=sys.stderr)
        return 1
    if not any(reports.values()):
        print(f"NO_REPORTS: no baseline, overhead or detection JSON in {args.dir}", file=sys.stderr)
        return 1
    try:
        markdown = build_markdown(reports, sources)
    except (KeyError, TypeError) as err:
        print(f"REPORT_UNREADABLE: unexpected report shape ({type(err).__name__}: {err})",
              file=sys.stderr)
        return 1
    out = args.out or args.dir / f"acceptance-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown, encoding="utf-8")
    print(markdown)
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
