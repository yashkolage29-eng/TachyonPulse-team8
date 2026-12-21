"""Conservative blocker candidates from repeated stack observations (P2)."""
from __future__ import annotations
from dataclasses import dataclass
from uuid import uuid4
from tachyonpulse.contracts import BlockerFinding, Frame, StackSample

@dataclass(slots=True)
class _Candidate:
    first_seen_ns: int
    last_seen_ns: int
    sample_count: int
    frames: tuple[Frame, ...]
    leaf_key: tuple[str, str | None, int | None]

class AsyncAnalyzer:
    """Track repeated task/thread leaves; findings remain suspected.

    CPython TaskInfo may omit task_state. Keep unknown-state tasks as suspected
    candidates, but reset tracking for explicitly suspended tasks.
    """
    def __init__(self, threshold_ms: int = 20, sample_rate_hz: int = 100) -> None:
        if threshold_ms <= 0 or sample_rate_hz <= 0:
            raise ValueError("threshold_ms and sample_rate_hz must be positive")
        self._threshold_ns = threshold_ms * 1_000_000
        self._max_gap_ns = 2 * (1_000_000_000 // sample_rate_hz)
        self._candidates: dict[tuple[str, str, str | None], _Candidate] = {}

    def observe(self, sample: StackSample) -> None:
        """Add a sample; only suspended or unidentified tasks reset."""
        if sample.stack_kind == "task" and (
            sample.task_state == "suspended" or sample.task_id is None
        ):
            self._discard_identity(sample)
            return
        leaf = sample.frames[-1]
        leaf_key = (leaf.function_name, leaf.file_path, leaf.line_number)
        identity = (sample.stack_kind, sample.thread_id, sample.task_id)
        previous = self._candidates.get(identity)
        if previous is not None and sample.observed_at_ns <= previous.last_seen_ns:
            # A duplicate or out-of-order timestamp cannot support a continuous
            # observation span. Discard it instead of moving the clock backward.
            self._candidates.pop(identity, None)
            return
        if (previous is None or previous.leaf_key != leaf_key or
                sample.observed_at_ns - previous.last_seen_ns > self._max_gap_ns):
            self._candidates[identity] = _Candidate(sample.observed_at_ns,
                sample.observed_at_ns, 1, sample.frames, leaf_key)
        else:
            previous.last_seen_ns = sample.observed_at_ns
            previous.sample_count += 1
            previous.frames = sample.frames

    def _discard_identity(self, sample: StackSample) -> None:
        self._candidates.pop((sample.stack_kind, sample.thread_id, sample.task_id), None)

    def finish(self) -> list[BlockerFinding]:
        findings = []
        for (kind, thread_id, task_id), candidate in self._candidates.items():
            span = candidate.last_seen_ns - candidate.first_seen_ns
            if span < self._threshold_ns:
                continue
            findings.append(BlockerFinding(finding_id=str(uuid4()),
                thread_id=thread_id, task_id=task_id, frames=candidate.frames,
                first_seen_ns=candidate.first_seen_ns, last_seen_ns=candidate.last_seen_ns,
                observed_span_ns=span, confidence="suspected",
                evidence=(f"Same {kind} stack leaf observed {candidate.sample_count} times "
                    f"over {span / 1_000_000:.1f} ms; sampling cannot prove continuous blocking.")))
        return findings
