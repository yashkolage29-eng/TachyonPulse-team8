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
        return [NS(threads=[NS(
            thread_id=7,
            frame_info=[NS(funcname="thread_work", filename="app.py", location=NS(lineno=3))],
        )])]

    def get_all_awaited_by(self):
        frames = [
            NS(funcname="inner_wait", filename="app.py", location=NS(lineno=20)),
            NS(funcname="outer_wait", filename="app.py", location=NS(lineno=10)),
        ]
        task = NS(
            task_id=42,
            task_state="suspended",
            coroutine_stack=[NS(call_stack=frames)],
            awaited_by=[],
        )
        return [NS(thread_id=7, awaited_by=[task])]


def test_sampler_emits_thread_and_normalized_task_records_in_one_tick():
    stop = StopAfterOneTick()
    stats = CaptureStats()
    samples = list(sample_threads(
        OneTickUnwinder(),
        CaptureConfig(pid=123, include_async=True),
        "capture",
        stop,
        stats,
        clock=iter([100, 110, 120, 130, 140]).__next__,
    ))

    assert [sample.stack_kind for sample in samples] == ["thread", "task"]
    assert [sample.sample_index for sample in samples] == [0, 1]
    assert samples[0].observed_at_ns == samples[1].observed_at_ns
    assert samples[1].task_id == "42"
    assert samples[1].task_state == "suspended"
    assert [frame.function_name for frame in samples[1].frames] == [
        "outer_wait", "inner_wait"
    ]


def test_async_requested_without_backend_method_is_not_silently_empty():
    class ThreadOnlyUnwinder:
        def get_stack_trace(self):
            return []

    generator = sample_threads(
        ThreadOnlyUnwinder(), CaptureConfig(pid=123), "capture",
        threading.Event(), CaptureStats(),
    )
    with pytest.raises(AttachError) as exc_info:
        next(generator)
    assert exc_info.value.detail.code == "UNSUPPORTED_CAPABILITY"
