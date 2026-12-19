"""Fixture-based checks for thread parsing and async task normalization."""

import json
from pathlib import Path
from types import SimpleNamespace

from tachyonpulse.sampler.parser import parse_thread_stacks
from tachyonpulse.analysis.async_stacks import normalize_awaited_by


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def as_namespace(value):
    """Adapt JSON objects to the attribute-shaped thread backend records."""
    if isinstance(value, list):
        return [as_namespace(item) for item in value]
    if isinstance(value, dict):
        return SimpleNamespace(**{key: as_namespace(item) for key, item in value.items()})
    return value


def test_thread_fixture_parses_frames_and_skips_idle_thread():
    raw = as_namespace(load_fixture("thread_stacks.json"))

    samples = parse_thread_stacks(
        raw, capture_id="fixture-capture", start_index=4, observed_at_ns=900
    )

    assert len(samples) == 1
    sample = samples[0]
    assert sample.capture_id == "fixture-capture"
    assert sample.sample_index == 4
    assert sample.observed_at_ns == 900
    assert sample.thread_id == "7"
    assert sample.task_id is None
    assert sample.stack_kind == "thread"
    assert sample.task_state == "unknown"
    assert [(frame.function_name, frame.line_number) for frame in sample.frames] == [
        ("worker_parent", 18),
        ("worker_leaf", 32),
    ]


def test_async_fixture_normalizes_tasks_and_does_not_walk_waiter_links():
    raw = load_fixture("async_tasks.json")

    samples = normalize_awaited_by(
        raw, capture_id="fixture-capture", start_index=10, observed_at_ns=1200
    )

    assert [sample.sample_index for sample in samples] == [10, 11]
    assert [sample.stack_kind for sample in samples] == ["task", "task"]
    assert [sample.task_id for sample in samples] == ["42", None]
    assert [sample.task_state for sample in samples] == ["suspended", "unknown"]
    assert [frame.function_name for frame in samples[0].frames] == [
        "outer_wait",
        "middle_wait",
        "deepest_wait",
    ]
    assert [frame.function_name for frame in samples[1].frames] == ["peer_wait"]
    assert all(sample.thread_id == "7" for sample in samples)
    assert all(sample.observed_at_ns == 1200 for sample in samples)


def test_thread_and_task_fixtures_share_one_contiguous_record_index():
    threads = parse_thread_stacks(
        as_namespace(load_fixture("thread_stacks.json")),
        capture_id="fixture-capture",
        start_index=0,
        observed_at_ns=1500,
    )
    tasks = normalize_awaited_by(
        load_fixture("async_tasks.json"),
        capture_id="fixture-capture",
        start_index=len(threads),
        observed_at_ns=1500,
    )
    samples = [*threads, *tasks]

    assert [sample.sample_index for sample in samples] == [0, 1, 2]
    assert [sample.stack_kind for sample in samples] == ["thread", "task", "task"]
    assert {sample.capture_id for sample in samples} == {"fixture-capture"}
    assert {sample.observed_at_ns for sample in samples} == {1500}
