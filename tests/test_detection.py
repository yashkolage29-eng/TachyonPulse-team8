"""Unit tests for the Day 8 detection trials. No attach, no network."""

from contextlib import contextmanager

import pytest

from simulator import detection
from tachyonpulse.contracts import CaptureConfig, ErrorDetail, Frame, StackSample
from tachyonpulse.sampler.preflight import AttachError
from tachyonpulse.sampler.tachyon import CaptureStats
from test_simulator import BLOCKED_CALL_CHAIN, NORMAL_AWAIT_CHAIN

CONFIG = CaptureConfig(pid=4242, duration_s=1)
MS = 1_000_000


def frames(chain: list[str]) -> tuple[Frame, ...]:
    return tuple(Frame(name, "simulator/workloads.py", i + 1) for i, name in enumerate(chain))


def thread_run(chain: list[str], count: int, step_ms: int = 10) -> list[StackSample]:
    """`count` thread samples with the same stack, one every step_ms."""
    return [StackSample(capture_id="t", sample_index=i, observed_at_ns=i * step_ms * MS,
                        thread_id="loop", task_id=None, stack_kind="thread",
                        task_state="unknown", frames=frames(chain))
            for i in range(count)]


def task_run(chain: list[str], count: int, step_ms: int = 10) -> list[StackSample]:
    return [StackSample(capture_id="t", sample_index=i, observed_at_ns=i * step_ms * MS,
                        thread_id="loop", task_id="task-1", stack_kind="task",
                        task_state="unknown", frames=frames(chain))
            for i in range(count)]


@contextmanager
def no_load(path, workers):
    yield


def fake_capture(by_path: dict[str, list[StackSample]], calls: list[str]):
    """Capture whose samples depend on the route the load is on."""
    current = {}

    @contextmanager
    def load(path, workers):
        current["path"] = path
        calls.append(path)
        yield

    def capture(config):
        stats = CaptureStats(ticks=100)
        return by_path[current["path"]], stats

    return capture, load


def test_blocker_detected_when_leaf_is_expected():
    capture, load = fake_capture({"/blocked": thread_run(BLOCKED_CALL_CHAIN, 6),
                                  "/normal": []}, [])
    outcomes = detection.run_trials(CONFIG, 1, capture, load)
    blocker, control = outcomes
    assert blocker.detected is True and blocker.false_flag is None
    assert control.detected is None and control.false_flag is False
    assert blocker.findings[0]["leaf"] == "hidden_blocker"
    assert blocker.findings[0]["chain"] == BLOCKED_CALL_CHAIN


def test_short_stall_below_threshold_is_missed():
    # 2 samples 10 ms apart: span 10 ms, under the 20 ms threshold.
    capture, load = fake_capture({"/blocked": thread_run(BLOCKED_CALL_CHAIN, 2),
                                  "/normal": []}, [])
    blocker, _ = detection.run_trials(CONFIG, 1, capture, load)
    assert blocker.detected is False and blocker.findings == []


def test_parked_await_in_control_is_a_false_flag():
    # A task seen parked in the nonblocking await for 50 ms with unknown state.
    chain = NORMAL_AWAIT_CHAIN + ["sleep"]
    capture, load = fake_capture({"/blocked": [], "/normal": task_run(chain, 6)}, [])
    _, control = detection.run_trials(CONFIG, 1, capture, load)
    assert control.false_flag is True


def test_trials_alternate_blocker_and_control():
    calls: list[str] = []
    capture, load = fake_capture({"/blocked": [], "/normal": []}, calls)
    detection.run_trials(CONFIG, 3, capture, load)
    assert calls == ["/blocked", "/normal"] * 3


def test_control_can_be_skipped():
    calls: list[str] = []
    capture, load = fake_capture({"/blocked": []}, calls)
    outcomes = detection.run_trials(CONFIG, 2, capture, load, control_path=None)
    assert calls == ["/blocked", "/blocked"]
    assert all(o.kind == "blocker" for o in outcomes)


def test_attach_error_is_a_failed_trial_not_a_miss():
    def denied(config):
        raise AttachError(ErrorDetail("ATTACH_DENIED", "Target cannot be read", False))

    (outcome,) = detection.run_trials(CONFIG, 1, denied, no_load, control_path=None)
    assert outcome.error == "ATTACH_DENIED: Target cannot be read"
    assert outcome.detected is None


def test_target_exit_is_a_failed_trial():
    def exited(config):
        return [], CaptureStats(ticks=3, target_exited=True)

    (outcome,) = detection.run_trials(CONFIG, 1, exited, no_load, control_path=None)
    assert outcome.error.startswith("TARGET_NOT_FOUND")


def test_report_rates_ignore_failed_trials(tmp_path, capsys):
    results = iter([thread_run(BLOCKED_CALL_CHAIN, 6), None, thread_run(["other"], 1)])

    def capture(config):
        samples = next(results)
        if samples is None:
            raise AttachError(ErrorDetail("ATTACH_DENIED", "denied", False))
        return samples, CaptureStats(ticks=100)

    out = tmp_path / "d.json"
    code = detection.main(["--pid", "4242", "--trials", "3", "--control-path", "",
                           "--duration-s", "1", "--out", str(out)],
                          capture=capture, load=no_load)
    report = __import__("json").loads(out.read_text())
    assert code == 0
    assert report["result"]["detection_rate"] == 0.5          # 1 of 2 that ran
    assert report["result"]["trials_failed"] == 1
    assert report["result"]["control_trials_ok"] == 0
    assert report["result"]["control_false_flag_rate"] is None
    assert "detection rate: 50% (1 of 2)" in capsys.readouterr().out


def test_all_trials_failed_exits_1(tmp_path):
    def denied(config):
        raise AttachError(ErrorDetail("ATTACH_DENIED", "denied", False))

    code = detection.main(["--pid", "4242", "--trials", "1", "--control-path", "",
                           "--out", str(tmp_path / "d.json")], capture=denied, load=no_load)
    assert code == 1


def test_bad_settings_exit_2():
    with pytest.raises(SystemExit) as err:
        detection.main(["--pid", "4242", "--duration-s", "0"], load=no_load)
    assert err.value.code == 2


def test_simulator_down_exits_1(capsys):
    code = detection.main(["--pid", "4242", "--url", "http://127.0.0.1:9"])
    assert code == 1
    assert "SIMULATOR_UNAVAILABLE" in capsys.readouterr().err
