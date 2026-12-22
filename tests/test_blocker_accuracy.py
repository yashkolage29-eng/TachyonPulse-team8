"""Deterministic accuracy checks for the P2 blocker prototype.

These labeled samples validate the heuristic, not the OS sampler's live capture
accuracy; the latter needs the separate-process integration test.
"""

from tachyonpulse.analysis.blockers import AsyncAnalyzer
from tachyonpulse.contracts import Frame, StackSample


def observation(t_ns: int, *, task_id: str, state: str, leaf: str) -> StackSample:
    return StackSample(
        capture_id="accuracy-check",
        sample_index=t_ns,
        observed_at_ns=t_ns,
        thread_id="event-loop",
        task_id=task_id,
        stack_kind="task",
        task_state=state,
        frames=(Frame("request", "simulator.py", 10), Frame(leaf, "simulator.py", 20)),
    )


def test_labeled_blocker_and_normal_await_accuracy():
    true_positive = false_negative = false_positive = true_negative = 0

    # 20 known 50 ms synchronous blockers, sampled at 100 Hz.
    for trial in range(20):
        analyzer = AsyncAnalyzer(threshold_ms=50, sample_rate_hz=100)
        for t_ms in range(0, 51, 10):
            analyzer.observe(observation(
                t_ms * 1_000_000, task_id=f"blocked-{trial}",
                state="running", leaf="hidden_blocker",
            ))
        detected = any(f.task_id == f"blocked-{trial}" for f in analyzer.finish())
        true_positive += detected
        false_negative += not detected

    # Normal async waits are suspended and must never become blocker findings.
    for trial in range(20):
        analyzer = AsyncAnalyzer(threshold_ms=50, sample_rate_hz=100)
        for t_ms in range(0, 101, 10):
            analyzer.observe(observation(
                t_ms * 1_000_000, task_id=f"normal-{trial}",
                state="suspended", leaf="query_backend",
            ))
        detected = any(f.task_id == f"normal-{trial}" for f in analyzer.finish())
        false_positive += detected
        true_negative += not detected

    assert (true_positive, false_negative, false_positive, true_negative) == (20, 0, 0, 20)
