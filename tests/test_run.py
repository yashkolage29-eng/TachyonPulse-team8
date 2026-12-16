import asyncio
import json

import httpx2
import pytest
from fastapi import FastAPI

from simulator import run, workloads
from simulator.app import app

FAST = ["--concurrency", "2", "--warmup-s", "0", "--duration-s", "0.2", "--trials", "2"]

def simulator_transport() -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=app)

def unhealthy_transport() -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=FastAPI())

def test_percentile_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert run.percentile(values, 50) == 50
    assert run.percentile(values, 99) == 99
    assert run.percentile([7.0], 99) == 7.0
    assert run.percentile([], 99) is None

def test_summarize_counts_only_successes_in_rps():
    result = run.summarize([10.0, 20.0, 30.0], errors=1, elapsed_s=2.0)
    assert result.requests == 4
    assert result.rps == 1.5
    assert result.error_rate == 0.25

def test_summarize_rejects_non_positive_elapsed():
    with pytest.raises(ValueError):
        run.summarize([], errors=0, elapsed_s=0)

def test_baseline_against_normal_route():
    trials = asyncio.run(run.run_benchmark(
        "http://sim", "/normal", concurrency=4, warmup_s=0.05, duration_s=0.3, 
        trials=2, transport=simulator_transport(),
    ))
    assert len(trials) == 2
    for trial in trials:
        assert trial.requests > 0
        assert trial.errors == 0
        assert trial.p99_ms is not None
        assert trial.p99_ms >=workloads.NONBLOCKING_WAIT_S * 1000

def test_failed_requests_count_as_errors():
    [trial] = asyncio.run(run.run_benchmark(
        "http://sim", "/missing", concurrency=2, warmup_s=0, duration_s=0.1, trials=1, transport=simulator_transport(),
    ))

    assert trial.error_rate == 1.0
    assert trial.rps == 0
    assert trial.p99_ms is None

def test_unhealthy_simulated_is_rejected_before_load():
    with pytest.raises(run.SimulatorUnavailable):
        asyncio.run(run.run_benchmark(
            "http://sim", "/normal", concurrency=1, warmup_s=0, duration_s=0.1,
            trials=1, transport=unhealthy_transport(),
        ))

def test_main_writes_report(tmp_path, capsys):
    out = tmp_path / "baseline.json"
    assert run.main([*FAST, "--out", str(out)], transport=simulator_transport()) == 0

    report = json.loads(out.read_text())
    assert report["kind"] == "baseline"
    assert len(report["trials"]) == 2
    assert report["median"]["baseline_rps"] > 0
    assert report["median"]["error_rate"] == 0
    assert f"written: {out}" in capsys.readouterr().out

def test_main_unavailable_simulator_exits_1(tmp_path, capsys):
    out = tmp_path / "baseline.json"
    assert run.main([*FAST, "--out", str(out)], transport=unhealthy_transport()) == 1
    assert "SIMULATOR_UNAVAILABLE" in capsys.readouterr().err
    assert not out.exists()

@pytest.mark.parametrize("flag, value", [("--concurrency", "0"), ("--trials", "0"), ("--duration-s", "0"), ("--warmup-s", "-1"),])
def test_bad_settings_exit_2(flag, value):
    with pytest.raises(SystemExit) as info:
        run.main([flag, value])
    assert info.value.code == 2