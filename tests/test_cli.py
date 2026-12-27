import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import json
from collections import Counter

import pytest

from tachyonpulse import cli
from tachyonpulse.cli import (
    EXIT_CONFIG,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_RUNTIME,
    build_parser,
    config_from_args,
    format_summary,
    main,
)
from tachyonpulse.contracts import ErrorDetail, Frame, StackSample
from tachyonpulse.sampler.preflight import AttachError
from tachyonpulse.sampler.tachyon import NS_PER_S, CaptureStats

REPO_ROOT = Path(__file__).resolve().parent.parent


def parse(*argv: str):
    # Small helper: every test needs a fresh parser, so build one here.
    return build_parser().parse_args(list(argv))


# --- step 1: parser (shape only) -------------------------------------------

def test_capture_parses_pid_and_defaults():
    args = parse("capture", "--pid", "123")
    assert args.command == "capture"
    assert args.pid == 123              # text "123" became int 123
    assert args.duration_s is None      # not given: None, CaptureConfig decides
    assert args.sample_rate_hz is None
    assert args.mode is None
    assert args.include_async is None
    assert str(args.out) == "artifacts"


def test_all_flags_parse():
    args = parse("capture", "--pid", "7", "--duration-s", "5",
                 "--sample-rate-hz", "50", "--mode", "cpu")
    assert (args.duration_s, args.sample_rate_hz, args.mode) == (5, 50, "cpu")


def test_unknown_mode_is_config_error():
    with pytest.raises(SystemExit) as info:
        parse("capture", "--pid", "1", "--mode", "banana")
    assert info.value.code == EXIT_CONFIG


def test_no_include_async_gives_false():
    assert parse("capture", "--pid", "1", "--no-include-async").include_async is False


def test_include_async_gives_true():
    assert parse("capture", "--pid", "1", "--include-async").include_async is True


@pytest.mark.parametrize("argv", [
    ["capture"],                       # --pid missing
    ["capture", "--pid", "abc"],       # not an int
    [],                                # no subcommand
])
def test_bad_shape_is_config_error(argv):
    with pytest.raises(SystemExit) as info:
        build_parser().parse_args(argv)
    assert info.value.code == EXIT_CONFIG


# --- fakes for main() ------------------------------------------------------

@pytest.fixture(autouse=True)
def run_in_tmp(tmp_path, monkeypatch):
    # every test gets an empty working dir, so ./artifacts lands in tmp
    monkeypatch.chdir(tmp_path)


def make_sample(capture_id, i, thread="t1"):
    return StackSample(
        capture_id=capture_id, sample_index=i, observed_at_ns=i,
        thread_id=thread, task_id=None, stack_kind="thread",
        task_state="unknown", frames=(Frame("main", "app.py", 1),),
    )


def fake_attach(pid):
    return object()                          # pretend unwinder


def fake_sample(unwinder, config, capture_id, stop_event, stats):
    stats.ticks = 2
    yield make_sample(capture_id, 0)
    yield make_sample(capture_id, 1)         # same thread twice: set dedupes


def denied(pid):
    raise AttachError(ErrorDetail(code="ATTACH_DENIED",
                                  message="Target cannot be read", retryable=False))


def ctrl_c(*args):
    raise KeyboardInterrupt


def run(*argv, attach=fake_attach, sample=fake_sample):
    return main(list(argv), attach=attach, sample=sample)


# --- step 2: error mapping -------------------------------------------------

def test_success_returns_ok(capsys):
    assert run("capture", "--pid", "1") == EXIT_OK
    assert "samples: 2 from 1 thread(s)" in capsys.readouterr().out


def test_out_of_range_duration_is_config_error(capsys):
    assert run("capture", "--pid", "1", "--duration-s", "999") == EXIT_CONFIG
    assert "INVALID_CONFIG" in capsys.readouterr().err


def test_bad_shape_returns_instead_of_exiting():
    assert run("capture", "--pid", "abc") == EXIT_CONFIG    # no pytest.raises needed


def test_config_error_never_attaches():
    attempts = []
    run("capture", "--pid", "-5", attach=attempts.append)
    assert attempts == []                    # fail fast: never touch the target


def test_attach_denied_is_runtime_error(capsys):
    assert run("capture", "--pid", "1", attach=denied) == EXIT_RUNTIME
    assert "ATTACH_DENIED" in capsys.readouterr().err


@pytest.mark.parametrize("where", ["attach", "sample"])
def test_ctrl_c_anywhere_is_130(where):
    kwargs = {where: ctrl_c}
    assert run("capture", "--pid", "1", **kwargs) == EXIT_INTERRUPTED


# --- step 3: config defaults and summary -----------------------------------

def test_cpu_mode_defaults_async_off():
    config = config_from_args(parse("capture", "--pid", "1", "--mode", "cpu"))
    assert config.include_async is False


def test_cpu_mode_keeps_explicit_async_request():
    args = parse("capture", "--pid", "1", "--mode", "cpu", "--include-async")
    assert config_from_args(args).include_async is True   # sampler will reject: user asked


def test_summary_with_zero_ticks_does_not_divide_by_zero():
    text = format_summary("abc", 0, Counter(), CaptureStats())
    assert "dropped 0, 0.0%" in text
    assert "rate:    n/a" in text


def test_summary_counts_drops():
    stats = CaptureStats(ticks=10, dropped=2)
    assert "dropped 2, 20.0%" in format_summary("abc", 8, Counter({"t1": 4, "t2": 4}), stats)


def test_target_exit_mid_capture_is_runtime_error(capsys):
    def dying_sample(unwinder, config, capture_id, stop_event, stats):
        yield make_sample(capture_id, 0)
        stats.target_exited = True

    assert run("capture", "--pid", "1", sample=dying_sample) == EXIT_RUNTIME
    out = capsys.readouterr()
    assert "samples: 1" in out.out             # partial result still shown
    assert "TARGET_NOT_FOUND" in out.err

def interrupt_mid_stream(unwinder, config, capture_id, stop_event, stats):
    yield make_sample(capture_id, 0)
    raise KeyboardInterrupt                  # generator: fires inside write_samples


def crash_mid_stream(unwinder, config, capture_id, stop_event, stats):
    yield make_sample(capture_id, 0)
    raise ValueError("parser bug")


def only_summary(tmp_path):
    (capture_dir,) = tmp_path.iterdir()      # exactly one capture folder
    return json.loads((capture_dir / "summary.json").read_text())


def test_ctrl_c_mid_capture_writes_cancelled_summary(tmp_path):
    code = run("capture", "--pid", "1", "--out", str(tmp_path),
               sample=interrupt_mid_stream)
    assert code == EXIT_INTERRUPTED
    summary = only_summary(tmp_path)
    assert summary["status"] == "cancelled"
    assert summary["sample_count"] == 0


def test_unexpected_error_mid_capture_writes_failed_summary(tmp_path, capsys):
    code = run("capture", "--pid", "1", "--out", str(tmp_path),
               sample=crash_mid_stream)
    assert code == EXIT_RUNTIME
    summary = only_summary(tmp_path)
    assert summary["status"] == "failed"
    assert summary["error"]["code"] == "INTERNAL_ERROR"
    assert "parser bug" not in capsys.readouterr().err   # type name only, no message


@pytest.mark.parametrize("argv, expected", [
    (["capture", "--help"], EXIT_OK),
    (["capture", "--pid", "-5"], EXIT_CONFIG),
])
def test_module_runs_as_real_process(argv, expected):
    result = subprocess.run(
        [sys.executable, "-m", "tachyonpulse.cli", *argv],
        capture_output=True, text=True,
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
        timeout=30,                          # a hung child cannot freeze the suite
    )
    assert result.returncode == expected


def test_cpu_with_async_fails_before_attach(capsys):
    attempts = []
    code = run("capture", "--pid", "1", "--mode", "cpu", "--include-async",
               attach=attempts.append)
    assert code == EXIT_CONFIG
    assert attempts == []                    # never touched the target
    assert "UNSUPPORTED_CAPABILITY" in capsys.readouterr().err


def test_cpu_with_async_end_to_end_real_sampler(capsys):
    # default sample= is the real sample_threads; attach must still not run
    attempts = []
    code = main(["capture", "--pid", "1", "--mode", "cpu", "--include-async"],
                attach=attempts.append)
    assert code == EXIT_CONFIG
    assert attempts == []
    assert "UNSUPPORTED_CAPABILITY" in capsys.readouterr().err

def test_slow_capture_warns_in_summary_and_stderr(tmp_path, capsys):
    def slow_sample(unwinder, config, capture_id, stop_event, stats):
        stats.ticks, stats.late_ticks = 50, 50
        stats.started_ns, stats.finished_ns = 0, NS_PER_S   # 50 Hz of 100
        yield make_sample(capture_id, 0)

    code = run("capture", "--pid", "1", "--out", str(tmp_path), sample=slow_sample)
    assert code == EXIT_OK                       # warning, not failure
    summary = only_summary(tmp_path)
    assert summary["status"] == "completed"
    (warning,) = summary["warnings"]
    assert "below requested" in warning
    assert "warning: effective rate" in capsys.readouterr().err

def test_cancelled_capture_gets_no_rate_warning(tmp_path, capsys):
    def slow_then_ctrl_c(unwinder, config, capture_id, stop_event, stats):
        stats.ticks, stats.late_ticks = 10, 10
        stats.started_ns, stats.finished_ns = 0, NS_PER_S // 5   # 50 Hz of 100, 0.2 s
        yield make_sample(capture_id, 0)
        raise KeyboardInterrupt

    code = run("capture", "--pid", "1", "--out", str(tmp_path), sample=slow_then_ctrl_c)
    assert code == EXIT_INTERRUPTED
    summary = only_summary(tmp_path)
    assert summary["status"] == "cancelled"
    assert summary["warnings"] == []
    assert "warning:" not in capsys.readouterr().err

def test_summary_shows_late_ticks():
    stats = CaptureStats(ticks=10, dropped=2, late_ticks=3)
    assert "dropped 2, 20.0%; late 3" in format_summary("abc", 8, Counter({"t1": 8}), stats)

def test_summary_lists_threads_busiest_first():
    threads = Counter({"a": 1, "b": 5, "c": 3})
    text = format_summary("abc", 9, threads, CaptureStats())
    assert "from 3 thread(s)" in text
    assert text.index("thread b: 5") < text.index("thread c: 3") < text.index("thread a: 1")


def test_summary_caps_thread_lines():
    threads = Counter({f"t{i}": i + 1 for i in range(8)})
    text = format_summary("abc", 36, threads, CaptureStats())
    assert text.count("    thread ") == 5
    assert "... 3 more thread(s)" in text


def test_capture_counts_records_per_thread(tmp_path, capsys):
    def two_thread_sample(unwinder, config, capture_id, stop_event, stats):
        for i, tid in enumerate(["1", "2", "1"]):
            yield StackSample(capture_id, i, i, tid, None, "thread", "unknown",
                              (Frame("work", "app.py", 1),))
    code = main(["capture", "--pid", str(os.getpid()), "--out", str(tmp_path)],
                attach=lambda pid: None, sample=two_thread_sample)
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "samples: 3 from 2 thread(s)" in out
    assert "thread 1: 2" in out and "thread 2: 1" in out

def test_summary_shows_retries():
    stats = CaptureStats(ticks=10, dropped=1, retries=4, recovered=3)
    text = format_summary("abc", 9, Counter({"t1": 9}), stats)
    assert "retried 4, recovered 3" in text

@pytest.mark.parametrize("mode", ["wall", "cpu"])
def test_mode_reaches_the_unwinder(monkeypatch, mode):
    seen = []
    monkeypatch.setattr(cli, "open_unwinder", lambda pid, mode: seen.append((pid, mode)))
    assert main(["capture", "--pid", "1", "--mode", mode], sample=fake_sample) == EXIT_OK
    assert seen == [(1, mode)]