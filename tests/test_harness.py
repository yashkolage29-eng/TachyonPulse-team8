import argparse
import asyncio
import json
import shlex
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx2
import pytest
from fastapi import FastAPI

from simulator import harness
from simulator.app import app
from simulator.run import SimulatorUnavailable, TrialResult

FAST = ["--concurrency", "2", "--warmup-s", "0", "--duration-s", "0.1", "--pairs", "2"]


def simulator_transport() -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=app)


def make_profiler(entered: list[int], fail: bool = False):
    @contextmanager
    def profiler():
        if fail:
            raise harness.ProfilerFailed("capture exited with code 3")
        entered.append(1)
        yield

    return profiler


def run_pairs(pairs, profiler, **kw):
    return asyncio.run(harness.run_pairs(
        "http://sim", "/normal", concurrency=2, warmup_s=0, duration_s=0.1,
        pairs=pairs, profiler=profiler, transport=simulator_transport(), **kw,
    ))


def trial(rps):
    return TrialResult(requests=10, errors=0, elapsed_s=1.0, rps=rps,
                       p50_ms=1.0, p99_ms=2.0, error_rate=0.0)


def pair(n, baseline_rps, profiled_rps):
    return harness.PairResult(
        pair=n, order="baseline_first", baseline=trial(baseline_rps), baseline_cpu_pct=None,
        profiled=trial(profiled_rps), profiled_cpu_pct=None,
        degradation_pct=harness.degradation_pct(baseline_rps, profiled_rps), failure=None,
    )


def args():
    return argparse.Namespace(url="http://sim", path="/normal", concurrency=2, warmup_s=0,
                           duration_s=0.1, pairs=3, capture_cmd="x", profiler_version="t")


def test_degradation_formula():
    assert harness.degradation_pct(100, 98) == pytest.approx(2.0)
    assert harness.degradation_pct(100, 102) == pytest.approx(-2.0)


def test_degradation_rejects_non_positive_baseline():
    with pytest.raises(ValueError):
        harness.degradation_pct(0, 10)


def test_order_alternates_and_profiler_wraps_only_profiled_trials():
    entered: list[int] = []
    results = run_pairs(4, make_profiler(entered))
    assert [r.order for r in results] == [
        "baseline_first", "profiled_first", "baseline_first", "profiled_first"]
    assert len(entered) == 4
    assert all(r.failure is None and r.profiled is not None for r in results)


def test_profiler_failure_is_recorded_not_hidden():
    results = run_pairs(2, make_profiler([], fail=True))
    assert [r.failure for r in results] == ["capture exited with code 3"] * 2
    assert all(r.profiled is None and r.degradation_pct is None for r in results)
    report = harness.build_report(args(), results)
    assert report["overhead"]["pairs_failed"] == 2
    assert report["overhead"]["median_degradation_pct"] is None
    assert report["overhead"]["target_met"] is False


def test_cpu_pct_uses_probe_delta():
    ticks = iter([0.0, 0.05, 0.0, 0.05])
    results = run_pairs(1, make_profiler([]), cpu_probe=lambda: next(ticks))
    baseline_cpu, profiled_cpu = results[0].baseline_cpu_pct, results[0].profiled_cpu_pct
    assert baseline_cpu is not None and baseline_cpu > 0
    assert profiled_cpu is not None and profiled_cpu > 0


def test_cpu_probe_of_exited_process_is_simulator_unavailable():
    pytest.importorskip("psutil")
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    probe = harness.cpu_probe_for(proc.pid)
    assert probe is not None
    assert probe() >= 0
    proc.kill()
    proc.wait()
    with pytest.raises(SimulatorUnavailable):
        probe()


@pytest.mark.parametrize("rps, expected", [
    ([98, 99, 97], 2.0),                  # odd count: middle value
    ([98, 99, 97, 96], 2.5),              # even count: mean of the middle two
])
def test_report_median_degradation(rps, expected):
    pairs = [pair(i, 100, r) for i, r in enumerate(rps, start=1)]
    overhead = harness.build_report(args(), pairs)["overhead"]
    assert overhead["median_degradation_pct"] == pytest.approx(expected)
    assert overhead["max_degradation_pct"] == pytest.approx(100 - min(rps))


def test_report_keeps_negative_degradation_and_flags_few_pairs():
    overhead = harness.build_report(args(), [pair(1, 100, 103)])["overhead"]
    assert overhead["median_degradation_pct"] == pytest.approx(-3.0)
    assert overhead["target_met"] is True
    assert overhead["meets_min_pairs"] is False


def test_command_profiler_ok_and_failing_exit_code():
    ok = f"{shlex.quote(sys.executable)} -c 'import sys; sys.exit(0)' {{pid}}"
    bad = f"{shlex.quote(sys.executable)} -c 'import sys; sys.exit(3)' {{pid}}"
    with harness.command_profiler(ok, 1, 1)():
        pass
    with pytest.raises(harness.ProfilerFailed, match="code 3"):
        with harness.command_profiler(bad, 1, 1)():
            pass


def test_command_profiler_lets_trial_error_through_and_stops_capture():
    slow = f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(30)' {{pid}}"
    start = time.perf_counter()
    with pytest.raises(SimulatorUnavailable, match="down"):
        with harness.command_profiler(slow, 1, 1)():
            raise SimulatorUnavailable("down")
    # Killed at once, not after the CAPTURE_MARGIN_S wait.
    assert time.perf_counter() - start < harness.CAPTURE_MARGIN_S


def test_command_profiler_missing_binary():
    with pytest.raises(harness.ProfilerFailed, match="cannot start"):
        with harness.command_profiler("no-such-capture-binary {pid}", 1, 1)():
            pass


def test_main_writes_report(tmp_path, capsys):
    out = tmp_path / "overhead.json"
    code = harness.main([*FAST, "--out", str(out)], transport=simulator_transport(),
                        profiler=make_profiler([]))
    assert code == 0
    report = json.loads(out.read_text())
    assert report["kind"] == "paired_overhead"
    assert len(report["pairs"]) == 2
    assert report["overhead"]["pairs_ok"] == 2
    assert f"written: {out}" in capsys.readouterr().out


def test_main_unavailable_simulator_exits_1(tmp_path, capsys):
    out = tmp_path / "overhead.json"
    transport = httpx2.ASGITransport(app=FastAPI())
    assert harness.main([*FAST, "--out", str(out)], transport=transport,
                        profiler=make_profiler([])) == 1
    assert "SIMULATOR_UNAVAILABLE" in capsys.readouterr().err
    assert not out.exists()


def test_main_needs_capture_settings():
    with pytest.raises(SystemExit) as info:
        harness.main(FAST)
    assert info.value.code == 2


@pytest.mark.parametrize("flag, value", [("--concurrency", "0"), ("--pairs", "0"),
                                         ("--duration-s", "0"), ("--warmup-s", "-1")])
def test_bad_settings_exit_2(flag, value):
    with pytest.raises(SystemExit) as info:
        harness.main([flag, value], profiler=make_profiler([]))
    assert info.value.code == 2
