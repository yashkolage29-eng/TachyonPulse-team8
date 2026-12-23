"""Tests for the Day 10 report. Inputs come from the real report builders,
so a change to any report's shape breaks these tests too."""

import argparse
import json

from simulator import detection, harness, report, run
from simulator.run import TrialResult
from tachyonpulse.contracts import CaptureConfig


def trial(rps: float) -> TrialResult:
    return TrialResult(requests=100, errors=0, elapsed_s=1.0, rps=rps,
                       p50_ms=5.0, p99_ms=12.0, error_rate=0.0)


def baseline_report() -> dict:
    args = argparse.Namespace(url="http://sim", path="/normal", concurrency=10,
                              warmup_s=2.0, duration_s=30.0, trials=2)
    return run.build_report(args, [trial(100.0), trial(102.0)])


def overhead_report(pairs: int = 5, profiled_rps: float = 99.0) -> dict:
    args = argparse.Namespace(url="http://sim", path="/normal", concurrency=10, warmup_s=2.0,
                              duration_s=30.0, pairs=pairs, capture_cmd="tachyonpulse capture",
                              profiler_version="3.15.3")
    results = [harness.PairResult(pair=n, order="baseline_first", baseline=trial(100.0),
                                  baseline_cpu_pct=50.0, profiled=trial(profiled_rps),
                                  profiled_cpu_pct=55.0,
                                  degradation_pct=harness.degradation_pct(100.0, profiled_rps),
                                  failure=None)
               for n in range(1, pairs + 1)]
    return harness.build_report(args, results)


def detection_report(detected: bool = True, false_flag: bool = False) -> dict:
    args = argparse.Namespace(url="http://sim", blocker_path="/blocked", control_path="/normal",
                              trials=1, expect="hidden_blocker", forbid=["query_backend"])
    finding = {"leaf": "hidden_blocker", "thread_id": "1", "task_id": None,
               "observed_span_ms": 50.0, "chain": ["blocked", "hidden_blocker"]}
    outcomes = [
        detection.TrialOutcome(1, "blocker", "/blocked", 200, 200,
                               [finding] if detected else [], detected, None, None),
        detection.TrialOutcome(1, "control", "/normal", 200, 200, [], None, false_flag, None),
    ]
    return detection.build_report(args, CaptureConfig(pid=1, duration_s=3), outcomes)


def write(folder, name, data):
    path = folder / name
    path.write_text(json.dumps(data))
    return path


def acceptance_rows(markdown: str) -> dict[str, str]:
    rows = {}
    for line in markdown.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 3 and cells[1] in {"pass", "fail", "not run", "see CI", "partial", "open"}:
            rows[cells[0]] = cells[1]
    return rows


def test_full_report_passes_when_targets_met(tmp_path, capsys):
    write(tmp_path, "baseline-20261222T100000Z.json", baseline_report())
    write(tmp_path, "overhead-20261222T100000Z.json", overhead_report())
    write(tmp_path, "detection-20261222T100000Z.json", detection_report())
    out = tmp_path / "acceptance.md"
    assert report.main(["--dir", str(tmp_path), "--out", str(out)]) == 0
    md = out.read_text()
    rows = acceptance_rows(md)
    assert rows["Hidden 50 ms blocker attributed to correct function"] == "pass"
    assert rows["Nonblocking await not flagged"] == "pass"
    assert rows["< 2% median throughput degradation (target)"] == "pass"
    assert rows["Flamegraph totals match sample fixture"] == "open"
    assert rows["Malformed output handled"] == "partial"
    assert "Median degradation: +1.00%" in md
    assert "Detection rate: 100% (1 of 1)" in md
    assert "written:" in capsys.readouterr().out


def test_failures_are_reported_not_hidden(tmp_path):
    write(tmp_path, "overhead-1.json", overhead_report(pairs=3, profiled_rps=90.0))
    write(tmp_path, "detection-1.json", detection_report(detected=False, false_flag=True))
    out = tmp_path / "a.md"
    report.main(["--dir", str(tmp_path), "--out", str(out)])
    md = out.read_text()
    rows = acceptance_rows(md)
    assert rows["Hidden 50 ms blocker attributed to correct function"] == "fail"
    assert rows["Nonblocking await not flagged"] == "fail"
    assert rows["< 2% median throughput degradation (target)"] == "fail"
    assert "fewer than 5 good pairs" in md


def test_missing_reports_say_not_run(tmp_path):
    write(tmp_path, "baseline-1.json", baseline_report())
    out = tmp_path / "a.md"
    assert report.main(["--dir", str(tmp_path), "--out", str(out)]) == 0
    md = out.read_text()
    assert "- overhead: not run" in md
    rows = acceptance_rows(md)
    assert rows["Hidden 50 ms blocker attributed to correct function"] == "not run"
    assert rows["< 2% median throughput degradation (target)"] == "not run"


def test_newest_file_of_each_kind_wins(tmp_path):
    write(tmp_path, "detection-20261201T000000Z.json", detection_report(detected=False))
    newer = write(tmp_path, "detection-20261222T000000Z.json", detection_report(detected=True))
    assert report.newest(tmp_path, "detection") == newer


def test_explicit_path_overrides_newest(tmp_path):
    old = write(tmp_path, "detection-20261201T000000Z.json", detection_report(detected=False))
    write(tmp_path, "detection-20261222T000000Z.json", detection_report(detected=True))
    out = tmp_path / "a.md"
    report.main(["--dir", str(tmp_path), "--detection", str(old), "--out", str(out)])
    assert "Detection rate: 0% (0 of 1)" in out.read_text()


def test_no_reports_exits_1(tmp_path, capsys):
    assert report.main(["--dir", str(tmp_path)]) == 1
    assert "NO_REPORTS" in capsys.readouterr().err


def test_unreadable_report_exits_1(tmp_path, capsys):
    (tmp_path / "overhead-1.json").write_text("{not json")
    assert report.main(["--dir", str(tmp_path)]) == 1
    assert "REPORT_UNREADABLE" in capsys.readouterr().err


def test_wrong_shape_exits_1(tmp_path, capsys):
    write(tmp_path, "overhead-1.json", {"kind": "paired_overhead"})
    assert report.main(["--dir", str(tmp_path)]) == 1
    assert "unexpected report shape" in capsys.readouterr().err
