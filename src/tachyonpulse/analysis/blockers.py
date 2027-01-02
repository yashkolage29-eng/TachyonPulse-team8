"""Conservative blocker candidates from repeated stack observations (P2)."""
from __future__ import annotations
from dataclasses import dataclass, replace
from uuid import uuid4
from tachyonpulse.contracts import BlockerFinding, Frame, StackSample

_Identity = tuple[str, str, str | None]
_LeafKey = tuple[str, str | None, int | None]


def _is_idle_wait(frame: Frame) -> bool:
    """True when the event loop is waiting for I/O, which blocks nothing."""
    return (frame.function_name.endswith("Selector.select")
            and (frame.file_path or "").endswith("selectors.py"))

@dataclass(slots=True)
class _Candidate:
    first_seen_ns: int
    last_seen_ns: int
    sample_count: int
    frames: tuple[Frame, ...]
    leaf_key: _LeafKey
    episodes: int = 1

    @property
    def span_ns(self) -> int:
        return self.last_seen_ns - self.first_seen_ns

class AsyncAnalyzer:
    """Track repeated task/thread leaves; findings remain suspected.

    CPython TaskInfo may omit task_state. Keep unknown-state tasks as suspected
    candidates, but reset tracking for explicitly suspended tasks.

    A run that reached the threshold is kept after it ends. Repeats of the same
    leaf on the same task or thread are merged into one finding that reports
    the longest run.
    """
    def __init__(self, threshold_ms: int = 20, sample_rate_hz: int = 100) -> None:
        if threshold_ms <= 0 or sample_rate_hz <= 0:
            raise ValueError("threshold_ms and sample_rate_hz must be positive")
        self._threshold_ns = threshold_ms * 1_000_000
        self._max_gap_ns = 2 * (1_000_000_000 // sample_rate_hz)
        self._candidates: dict[_Identity, _Candidate] = {}
        self._closed: dict[tuple[_Identity, _LeafKey], _Candidate] = {}
        self._thread_stacks: dict[str, StackSample] = {}

    def _is_parked(self, task: StackSample) -> bool:
        """True when the thread was seen running something else.

        A task that blocks is executing, so its leaf function is also on its
        thread's stack. A task parked in an await is not. Without a recent
        thread sample there is no evidence either way.
        """
        thread = self._thread_stacks.get(task.thread_id)
        if thread is None or task.observed_at_ns - thread.observed_at_ns > self._max_gap_ns:
            return False
        leaf = task.frames[-1]
        return not any(
            (f.function_name, f.file_path) == (leaf.function_name, leaf.file_path)
            for f in thread.frames)

    def observe(self, sample: StackSample) -> None:
        """Add a sample; feed each tick's thread samples before its tasks.

        Suspended, parked and unidentified tasks reset, as does an idle loop.

        A duplicate or out-of-order timestamp cannot support a continuous
        span, so that run is discarded.
        """
        identity = (sample.stack_kind, sample.thread_id, sample.task_id)
        if sample.stack_kind == "thread":
            self._thread_stacks[sample.thread_id] = sample
            ignored = _is_idle_wait(sample.frames[-1])
        else:
            ignored = (sample.task_state == "suspended" or sample.task_id is None
                       or self._is_parked(sample))
        if ignored:
            self._close(identity)
            return
        leaf = sample.frames[-1]
        leaf_key = (leaf.function_name, leaf.file_path, leaf.line_number)
        previous = self._candidates.get(identity)
        if previous is not None and sample.observed_at_ns <= previous.last_seen_ns:
            self._candidates.pop(identity, None)
            return
        if (previous is None or previous.leaf_key != leaf_key or
                sample.observed_at_ns - previous.last_seen_ns > self._max_gap_ns):
            self._close(identity)
            self._candidates[identity] = _Candidate(sample.observed_at_ns,
                sample.observed_at_ns, 1, sample.frames, leaf_key)
        else:
            previous.last_seen_ns = sample.observed_at_ns
            previous.sample_count += 1
            previous.frames = sample.frames

    def _close(self, identity: _Identity) -> None:
        candidate = self._candidates.pop(identity, None)
        if candidate is not None:
            self._keep(self._closed, identity, candidate)

    def _keep(self, kept: dict[tuple[_Identity, _LeafKey], _Candidate],
              identity: _Identity, candidate: _Candidate) -> None:
        if candidate.span_ns < self._threshold_ns:
            return
        key = (identity, candidate.leaf_key)
        previous = kept.get(key)
        if previous is None:
            kept[key] = candidate
            return
        longest = candidate if candidate.span_ns > previous.span_ns else previous
        kept[key] = replace(longest, episodes=previous.episodes + candidate.episodes)

    def finish(self) -> list[BlockerFinding]:
        kept = dict(self._closed)
        for identity, candidate in self._candidates.items():
            self._keep(kept, identity, candidate)
        findings = []
        for ((kind, thread_id, task_id), _), candidate in kept.items():
            span = candidate.span_ns
            findings.append(BlockerFinding(finding_id=str(uuid4()),
                thread_id=thread_id, task_id=task_id, frames=candidate.frames,
                first_seen_ns=candidate.first_seen_ns, last_seen_ns=candidate.last_seen_ns,
                observed_span_ns=span, confidence="suspected",
                evidence=(f"Same {kind} stack leaf observed {candidate.sample_count} times "
                    f"over {span / 1_000_000:.1f} ms in the longest of {candidate.episodes} "
                    "run(s); sampling cannot prove continuous blocking.")))
        return findings