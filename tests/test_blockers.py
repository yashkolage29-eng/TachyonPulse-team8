from tachyonpulse.analysis.blockers import AsyncAnalyzer
from tachyonpulse.contracts import Frame, StackSample


def sample(t, *, kind="task", task_id="t1", thread_id="thread-1", state="running", leaf="blocked"):
    return StackSample(
        capture_id="cap", sample_index=t, observed_at_ns=t,
        thread_id=thread_id, task_id=task_id if kind == "task" else None,
        stack_kind=kind, task_state=state,
        frames=(Frame("outer", "app.py", 1), Frame(leaf, "app.py", 2)),
    )


def test_repeated_running_task_leaf_emits_suspected_finding():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    for t in (0, 10_000_000, 20_000_000):
        analyzer.observe(sample(t))

    [finding] = analyzer.finish()
    assert finding.confidence == "suspected"
    assert finding.task_id == "t1"
    assert finding.observed_span_ns == 20_000_000
    assert "cannot prove continuous blocking" in finding.evidence


def test_suspended_or_unknown_task_breaks_candidate():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    analyzer.observe(sample(0))
    analyzer.observe(sample(10_000_000, state="suspended"))
    analyzer.observe(sample(20_000_000))
    assert analyzer.finish() == []


def test_gap_over_two_intervals_resets_candidate():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    analyzer.observe(sample(0))
    analyzer.observe(sample(30_000_000))
    assert analyzer.finish() == []


def test_changed_leaf_resets_candidate():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    analyzer.observe(sample(0, leaf="blocked_a"))
    analyzer.observe(sample(10_000_000, leaf="blocked_b"))
    analyzer.observe(sample(20_000_000, leaf="blocked_a"))
    assert analyzer.finish() == []


def test_thread_samples_can_be_tracked_without_task_state():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    for t in (0, 10_000_000, 20_000_000):
        analyzer.observe(sample(t, kind="thread"))
    [finding] = analyzer.finish()
    assert finding.task_id is None


def test_parallel_tasks_keep_separate_candidates():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    for t in (0, 10_000_000, 20_000_000):
        analyzer.observe(sample(t, task_id="task-a"))
        analyzer.observe(sample(t, task_id="task-b", thread_id="thread-2"))

    findings = analyzer.finish()
    assert {(finding.thread_id, finding.task_id) for finding in findings} == {
        ("thread-1", "task-a"),
        ("thread-2", "task-b"),
    }


def test_candidate_is_not_reported_before_threshold():
    analyzer = AsyncAnalyzer(threshold_ms=20, sample_rate_hz=100)
    analyzer.observe(sample(0))
    analyzer.observe(sample(10_000_000))
    assert analyzer.finish() == []
