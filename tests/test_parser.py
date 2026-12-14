"""Tests for the raw -> canonical parser. Owner: P1. No root needed."""

from types import SimpleNamespace as NS

from tachyonpulse.contracts import Frame
from tachyonpulse.sampler.parser import parse_thread_stacks, to_frame
import pytest


def frame(func, file="app.py", line=1):
    loc = None if line is None else NS(lineno=line)
    return NS(funcname=func, filename=file, location=loc)


def thread(tid, frames_leaf_first):
    return NS(thread_id=tid, status=0, frame_info=frames_leaf_first)


def interp(iid, threads):
    return NS(interpreter_id=iid, threads=threads)


def parse(raw, start=0):
    return parse_thread_stacks(raw, capture_id="cap", start_index=start, observed_at_ns=123)


def test_frames_are_root_to_leaf():
    raw = [interp(0, [thread(7, [frame("leaf", line=3), frame("mid", line=2), frame("main", line=1)])])]
    [s] = parse(raw)
    assert [f.function_name for f in s.frames] == ["main", "mid", "leaf"]
    assert s.frames[0] == Frame("main", "app.py", 1)


def test_missing_location_gives_none_line():
    assert to_frame(frame("<GC>", file="~", line=None)).line_number is None


def test_empty_thread_skipped_and_indices_contiguous():
    raw = [interp(0, [thread(1, [frame("a")]), thread(2, []), thread(3, [frame("b")])])]
    samples = parse(raw, start=10)
    assert [s.sample_index for s in samples] == [10, 11]
    assert [s.thread_id for s in samples] == ["1", "3"]


def test_multiple_interpreters_and_threads():
    raw = [
        interp(0, [thread(1, [frame("a")]), thread(2, [frame("b")])]),
        interp(1, [thread(3, [frame("c")]), thread(4, [frame("d")])]),
    ]
    samples = parse(raw, start=5)
    assert [s.sample_index for s in samples] == [5, 6, 7, 8]
    assert all(s.observed_at_ns == 123 and s.capture_id == "cap" for s in samples)


def test_thread_record_fields():
    [s] = parse([interp(0, [thread(42, [frame("a")])])])
    assert s.thread_id == "42" and isinstance(s.thread_id, str)
    assert s.stack_kind == "thread"
    assert s.task_id is None
    assert s.task_state == "unknown"


def test_empty_raw_gives_no_samples():
    assert parse([]) == []

def test_real_backend_types_parse():
    """Guards against private API drift when the pinned Python changes."""
    rd = pytest.importorskip("_remote_debugging")
    loc = rd.LocationInfo((3, 3, 0, 1))
    leaf = rd.FrameInfo(("a.py", loc, "leaf", None))
    gc = rd.FrameInfo(("a.py", None, "<GC>", None))
    raw = [rd.InterpreterInfo((0, [rd.ThreadInfo((9, 0, [leaf, gc]))]))]
    [s] = parse(raw)
    assert [f.function_name for f in s.frames] == ["<GC>", "leaf"]
    assert s.frames[0].line_number is None
    assert s.frames[1].line_number == 3