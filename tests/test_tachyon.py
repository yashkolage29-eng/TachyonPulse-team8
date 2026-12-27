"""Tests for the sampling loop. Owner: P1. No root, no real waiting."""

import os
import threading
from types import SimpleNamespace as NS

import pytest

import tachyonpulse.sampler.tachyon as tachyon
from tachyonpulse.contracts import CaptureConfig
from tachyonpulse.sampler.preflight import AttachError, open_unwinder
from tachyonpulse.sampler.tachyon import NS_PER_S, CaptureStats, rate_warnings, sample_threads


def raw_tick(*thread_ids):
    """One get_stack_trace() result: one interpreter, one frame per thread."""
    frame = NS(funcname="work", filename="app.py", location=NS(lineno=1))
    return [NS(interpreter_id=0, threads=[
        NS(thread_id=tid, status=0, frame_info=[frame]) for tid in thread_ids
    ])]


class FakeUnwinder:
    """Plays a script of results; an exception item is raised instead."""

    def __init__(self, script, stop_event=None, stop_after=None):
        self.script = list(script)
        self.stop_event = stop_event
        self.stop_after = stop_after
        self.calls = 0

    def get_stack_trace(self):
        item = self.script[self.calls % len(self.script)]
        self.calls += 1
        if self.stop_after is not None and self.calls >= self.stop_after:
            self.stop_event.set()
        if isinstance(item, BaseException):
            raise item
        return item

    def get_all_awaited_by(self):
        return []


class FakeClock:
    """Advances a fixed step on every call, so waits are ~0 seconds."""

    def __init__(self, step_ns):
        self.now = 0
        self.step_ns = step_ns

    def __call__(self):
        self.now += self.step_ns
        return self.now


def run(unwinder, stop, config=None, clock=None):
    config = config or CaptureConfig(pid=os.getpid())
    stats = CaptureStats()
    clock = clock or FakeClock(NS_PER_S // config.sample_rate_hz)
    samples = list(sample_threads(unwinder, config, "cap", stop, stats, clock))
    return samples, stats


def test_stop_event_ends_capture_with_contiguous_indices():
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1, 2)], stop, stop_after=3)
    samples, stats = run(unwinder, stop)
    assert stats.ticks == 3
    assert [s.sample_index for s in samples] == list(range(6))
    assert stats.dropped == 0


def test_samples_in_one_tick_share_timestamp_and_time_moves_forward():
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1, 2)], stop, stop_after=2)
    samples, _ = run(unwinder, stop)
    assert samples[0].observed_at_ns == samples[1].observed_at_ns
    assert samples[2].observed_at_ns > samples[1].observed_at_ns


def test_all_attempts_fail_drops_tick_and_capture_continues():
    stop = threading.Event()
    script = [raw_tick(1), OSError("a"), OSError("b"), OSError("c"), raw_tick(1)]
    unwinder = FakeUnwinder(script, stop, stop_after=5)
    samples, stats = run(unwinder, stop)
    assert unwinder.calls == 5           # 1 + 3 attempts + 1
    assert stats.ticks == 3
    assert stats.dropped == 1
    assert stats.retries == 2
    assert stats.recovered == 0
    assert [s.sample_index for s in samples] == [0, 1]


def test_retry_recovers_failed_read_in_same_tick():
    stop = threading.Event()
    script = [raw_tick(1), RuntimeError("read"), raw_tick(1)]
    unwinder = FakeUnwinder(script, stop, stop_after=3)
    samples, stats = run(unwinder, stop)
    assert unwinder.calls == 3
    assert stats.ticks == 2
    assert stats.dropped == 0
    assert stats.retries == 1
    assert stats.recovered == 1
    assert [s.sample_index for s in samples] == [0, 1]


def test_last_attempt_recovers_tick():
    stop = threading.Event()
    script = [raw_tick(1), OSError("a"), RuntimeError("b"), raw_tick(1)]
    unwinder = FakeUnwinder(script, stop, stop_after=4)
    samples, stats = run(unwinder, stop)
    assert stats.ticks == 2
    assert stats.dropped == 0
    assert stats.retries == 2
    assert stats.recovered == 1
    assert len(samples) == 2


def test_target_exit_ends_capture(monkeypatch):
    monkeypatch.setattr(tachyon, "target_exists", lambda pid: False)
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1), ProcessLookupError()])
    samples, stats = run(unwinder, stop)
    assert stats.target_exited
    assert len(samples) == 1
    assert unwinder.calls == 2
    assert stats.recovered == 0
    assert stats.finished_ns is not None


def test_duration_ends_capture():
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1)])
    config = CaptureConfig(pid=os.getpid(), duration_s=1)
    samples, stats = run(unwinder, stop, config, clock=FakeClock(NS_PER_S // 2))
    assert not stop.is_set()
    assert 1 <= stats.ticks <= 2
    assert len(samples) == stats.ticks


def test_cpu_with_async_rejected_before_sampling():
    unwinder = FakeUnwinder([raw_tick(1)])
    config = CaptureConfig(pid=os.getpid(), mode="cpu", include_async=True)
    gen = sample_threads(unwinder, config, "cap", threading.Event(), CaptureStats())
    with pytest.raises(AttachError) as info:
        next(gen)  # generator body only runs on first next()
    assert info.value.detail.code == "UNSUPPORTED_CAPABILITY"
    assert unwinder.calls == 0


def test_cpu_without_async_is_allowed():
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1)], stop, stop_after=1)
    config = CaptureConfig(pid=os.getpid(), mode="cpu", include_async=False)
    samples, _ = run(unwinder, stop, config)
    assert len(samples) == 1


def test_early_close_still_records_finish():
    stop = threading.Event()
    stats = CaptureStats()
    gen = sample_threads(FakeUnwinder([raw_tick(1)]), CaptureConfig(pid=os.getpid()),
                         "cap", stop, stats, FakeClock(NS_PER_S // 100))
    next(gen)
    assert stats.finished_ns is None
    gen.close()
    assert stats.finished_ns is not None


def test_effective_rate():
    stats = CaptureStats()
    assert stats.effective_rate_hz is None
    stats.ticks, stats.started_ns, stats.finished_ns = 50, 0, NS_PER_S // 2
    assert stats.effective_rate_hz == 100.0
    stats.finished_ns = 0
    assert stats.effective_rate_hz is None

def test_slow_ticks_are_counted_late():
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1)], stop, stop_after=3)
    _, stats = run(unwinder, stop)  # clock step = interval: every tick overruns
    assert stats.ticks == 3
    assert stats.late_ticks == 3


def test_on_time_ticks_are_not_late():
    stop = threading.Event()
    unwinder = FakeUnwinder([raw_tick(1)], stop, stop_after=3)
    config = CaptureConfig(pid=os.getpid(), sample_rate_hz=100)
    # 1 ms per clock call: ~3 ms work in a 10 ms interval
    _, stats = run(unwinder, stop, config, clock=FakeClock(NS_PER_S // 1000))
    assert stats.ticks == 3
    assert stats.late_ticks == 0

def stats_for(ticks, seconds=1, late=0, dropped=0):
    return CaptureStats(ticks=ticks, dropped=dropped, late_ticks=late,
                        started_ns=0, finished_ns=seconds * NS_PER_S)


RATE_100 = CaptureConfig(pid=os.getpid(), sample_rate_hz=100)


def test_no_warnings_when_rate_is_met():
    assert rate_warnings(RATE_100, stats_for(95)) == ()


def test_no_warnings_without_timing():
    assert rate_warnings(RATE_100, CaptureStats()) == ()


def test_rate_below_90_percent_warns():
    (warning,) = rate_warnings(RATE_100, stats_for(80, late=20))
    assert "80.0 Hz" in warning
    assert "100 Hz" in warning
    assert "20 of 80 ticks late" in warning

def test_low_rate_without_late_ticks_omits_late_count():
    (warning,) = rate_warnings(RATE_100, stats_for(80))
    assert "below requested" in warning
    assert "ticks late" not in warning

def test_high_drop_rate_warns():
    (warning,) = rate_warnings(RATE_100, stats_for(100, dropped=15))
    assert "15 of 100 ticks dropped" in warning

# --- real backend, several threads (self-attach, no root) ------------------

def parked_alpha(ready, release):
    ready.wait()
    release.wait()


def parked_beta(ready, release):
    ready.wait()
    release.wait()


def parked_gamma(ready, release):
    ready.wait()
    release.wait()


PARKED = (parked_alpha, parked_beta, parked_gamma)


def test_real_capture_keeps_each_thread_separate():
    """Every worker thread appears under its own id with its own stack."""
    pytest.importorskip("_remote_debugging")
    ready = threading.Barrier(len(PARKED) + 1)     # workers + this thread
    release = threading.Event()
    workers = [threading.Thread(target=fn, args=(ready, release), daemon=True)
               for fn in PARKED]
    for w in workers:
        w.start()
    try:
        ready.wait(timeout=5)
        # backend thread_id == OS native id (verified on macOS, Day 7)
        expected = {str(w.native_id): fn.__name__ for w, fn in zip(workers, PARKED)}

        config = CaptureConfig(pid=os.getpid())
        stats = CaptureStats()
        stop = threading.Event()
        samples = []
        for s in sample_threads(open_unwinder(os.getpid()), config, "cap", stop, stats):
            samples.append(s)
            if stats.ticks >= 5:
                stop.set()

        assert stats.ticks > stats.dropped, "every read failed"
        seen = {s.thread_id for s in samples}
        assert set(expected) <= seen, "a worker thread is missing"
        for s in samples:
            if s.thread_id in expected:
                names = {f.function_name for f in s.frames}
                assert expected[s.thread_id] in names
                assert names.isdisjoint(set(expected.values()) - {expected[s.thread_id]})
    finally:
        release.set()
        for w in workers:
            w.join(timeout=5)


def test_cpu_mode_skips_sleeping_threads():
    release = threading.Event()
    sleeper = threading.Thread(target=release.wait)
    sleeper.start()
    config = CaptureConfig(pid=os.getpid(), mode="cpu", include_async=False)
    try:
        seen = {}
        for mode in ("wall", "cpu"):
            unwinder = open_unwinder(os.getpid(), mode=mode)
            samples = sample_threads(unwinder, config, "cap", threading.Event(), CaptureStats())
            seen[mode] = {s.thread_id for s, _ in zip(samples, range(20))}
    finally:
        release.set()
        sleeper.join()
    assert str(sleeper.native_id) in seen["wall"]
    assert str(sleeper.native_id) not in seen["cpu"]
    assert str(threading.get_native_id()) in seen["cpu"]


def test_rate_warning_text_is_readable():
    config = CaptureConfig(pid=1, sample_rate_hz=100)
    stats = CaptureStats(ticks=50, started_ns=0, finished_ns=NS_PER_S)
    assert rate_warnings(config, stats) == (
        "effective rate 50.0 Hz is below requested 100 Hz",
    )