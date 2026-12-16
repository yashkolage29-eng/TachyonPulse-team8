import json
import subprocess
import sys

import pytest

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
from tachyonpulse.sampler.tachyon import CaptureStats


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
    text = format_summary("abc", 0, set(), CaptureStats())
    assert "dropped 0, 0.0%" in text
    assert "rate:    n/a" in text


def test_summary_counts_drops():
    stats = CaptureStats(ticks=10, dropped=2)
    assert "dropped 2, 20.0%" in format_summary("abc", 8, {"t1", "t2"}, stats)


def test_target_exit_mid_capture_is_runtime_error(capsys):
    def dying_sample(unwinder, config, capture_id, stop_event, stats):
        yield make_sample(capture_id, 0)
        stats.target_exited = True

    assert run("capture", "--pid", "1", sample=dying_sample) == EXIT_RUNTIME
    out = capsys.readouterr()
    assert "samples: 1" in out.out             # partial result still shown
    assert "TARGET_NOT_FOUND" in out.err


@pytest.mark.parametrize("argv, expected", [
    (["capture", "--help"], EXIT_OK),
    (["capture", "--pid", "-5"], EXIT_CONFIG),
])
def test_module_runs_as_real_process(argv, expected):
    result = subprocess.run(
        [sys.executable, "-m", "tachyonpulse.cli", *argv],
        capture_output=True, text=True,
    )
    assert result.returncode == expected


# --- step 4: artifacts and error handling (Day 5) ---------------------------

def only_capture_dir(root):
    dirs = list(root.iterdir())
    assert len(dirs) == 1                    # exactly one capture written
    return dirs[0]


def read_summary(capture_dir):
    return json.loads((capture_dir / "summary.json").read_text())


def test_success_writes_samples_and_summary(tmp_path, capsys):
    assert run("capture", "--pid", "1") == EXIT_OK
    d = only_capture_dir(tmp_path / "artifacts")
    lines = (d / "samples.ndjson").read_text().splitlines()
    assert [json.loads(line)["sample_index"] for line in lines] == [0, 1]
    summary = read_summary(d)
    assert summary["status"] == "completed"
    assert summary["sample_count"] == 2
    assert summary["error"] is None
    assert summary["capture_id"] == d.name
    assert f"artifacts: {d.relative_to(tmp_path)}" in capsys.readouterr().out


def test_out_flag_picks_folder(tmp_path):
    assert run("capture", "--pid", "1", "--out", str(tmp_path / "elsewhere")) == EXIT_OK
    only_capture_dir(tmp_path / "elsewhere")
    assert not (tmp_path / "artifacts").exists()


def test_attach_failure_still_writes_failed_summary(tmp_path):
    assert run("capture", "--pid", "1", attach=denied) == EXIT_RUNTIME
    d = only_capture_dir(tmp_path / "artifacts")
    summary = read_summary(d)
    assert summary["status"] == "failed"
    assert summary["error"]["code"] == "ATTACH_DENIED"
    assert summary["sample_count"] == 0
    assert not (d / "samples.ndjson").exists()   # never sampled, no fake data


def test_target_exit_keeps_partial_samples(tmp_path):
    def dying_sample(unwinder, config, capture_id, stop_event, stats):
        yield make_sample(capture_id, 0)
        stats.target_exited = True

    assert run("capture", "--pid", "1", sample=dying_sample) == EXIT_RUNTIME
    d = only_capture_dir(tmp_path / "artifacts")
    assert len((d / "samples.ndjson").read_text().splitlines()) == 1
    summary = read_summary(d)
    assert summary["status"] == "failed"
    assert summary["error"]["code"] == "TARGET_NOT_FOUND"


def test_config_error_writes_nothing(tmp_path):
    assert run("capture", "--pid", "-5") == EXIT_CONFIG
    assert not (tmp_path / "artifacts").exists()


def test_unwritable_out_is_runtime_error(tmp_path, capsys):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")                      # a file where a folder must go
    assert run("capture", "--pid", "1", "--out", str(blocker)) == EXIT_RUNTIME
    assert "INTERNAL_ERROR" in capsys.readouterr().err


def test_unexpected_bug_is_sanitized(capsys):
    def buggy(unwinder, config, capture_id, stop_event, stats):
        raise ValueError("secret /Users/someone/path")
        yield                                    # makes this a generator

    assert run("capture", "--pid", "1", sample=buggy) == EXIT_RUNTIME
    err = capsys.readouterr().err
    assert "INTERNAL_ERROR: unexpected ValueError" in err
    assert "secret" not in err                   # no message leaked


def test_started_at_set_after_attach(tmp_path):
    assert run("capture", "--pid", "1") == EXIT_OK
    summary = read_summary(only_capture_dir(tmp_path / "artifacts"))
    assert summary["created_at"] <= summary["started_at"] <= summary["finished_at"]


def test_started_at_null_when_attach_fails(tmp_path):
    run("capture", "--pid", "1", attach=denied)
    summary = read_summary(only_capture_dir(tmp_path / "artifacts"))
    assert summary["started_at"] is None         # never started: don't fake it