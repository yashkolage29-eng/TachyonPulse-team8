"""Async task snapshots flowing through the sampler's canonical records."""
import threading
from types import SimpleNamespace as NS
import pytest
from tachyonpulse.contracts import CaptureConfig
from tachyonpulse.sampler.preflight import AttachError
from tachyonpulse.sampler.tachyon import CaptureStats, sample_threads

class StopAfterOneTick(threading.Event):
    def wait(self, timeout):
        self.set()
        return None

class OneTickUnwinder:
    def get_stack_trace(self):
        return [NS(threads=[NS(thread_id=7, frame_info=[
            NS(funcname="thread_work", filename="app.py", location=NS(lineno=3))])])]
    def get_all_awaited_by(self):
        frames = [NS(funcname="inner_wait", filename="app.py", location=NS(lineno=20)),
                  NS(funcname="outer_wait", filename="app.py", location=NS(lineno=10))]
        task = NS(task_id=42, task_state="suspended",
                  coroutine_stack=[NS(call_stack=frames)], awaited_by=[])
        return [NS(thread_id=7, awaited_by=[task])]

def test_sampler_emits_independently_timestamped_thread_and_task_records():
    samples = list(sample_threads(OneTickUnwinder(),
        CaptureConfig(pid=123, include_async=True), "capture", StopAfterOneTick(),
        CaptureStats(), clock=iter([100,110,120,130,140,150]).__next__))
    assert [s.stack_kind for s in samples] == ["thread", "task"]
    assert [s.sample_index for s in samples] == [0,1]
    assert [s.observed_at_ns for s in samples] == [120,130]
    assert samples[1].task_id == "42"
    assert samples[1].task_state == "suspended"
    assert [f.function_name for f in samples[1].frames] == ["outer_wait","inner_wait"]

@pytest.mark.parametrize("result", [None, "raises"])
def test_async_failure_keeps_thread_sample_and_counts_async_drop(result):
    class Broken(OneTickUnwinder):
        def get_all_awaited_by(self):
            if result == "raises":
                raise RuntimeError("async inspection failed")
            return None
    stats = CaptureStats()
    samples = list(sample_threads(Broken(), CaptureConfig(pid=123, include_async=True),
        "capture", StopAfterOneTick(), stats,
        clock=iter([100,110,120,130,140,150]).__next__))
    assert [s.stack_kind for s in samples] == ["thread"]
    assert (stats.ticks, stats.dropped, stats.async_dropped) == (1,0,1)

def test_async_requested_without_backend_method_is_not_silently_empty():
    class ThreadOnly:
        def get_stack_trace(self):
            return []
    gen = sample_threads(ThreadOnly(), CaptureConfig(pid=123), "capture",
                         threading.Event(), CaptureStats())
    with pytest.raises(AttachError) as exc:
        next(gen)
    assert exc.value.detail.code == "UNSUPPORTED_CAPABILITY"
