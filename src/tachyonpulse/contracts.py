"""Canonical value objects shared by sampler, analyzer, store and API.

Owner: Yash. Changes need approval from every affected owner.
Wire format: snake_case JSON keys, SCHEMA_VERSION = 1.
Durations carry their unit in the field name. observed_at_ns is a
monotonic clock and is only comparable within one capture.
Never add fields holding local variables, arguments or memory contents.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

SCHEMA_VERSION = 1

Mode = Literal["wall", "cpu"]
StackKind = Literal["thread", "task"]
TaskState = Literal["running", "suspended", "unknown"]
CaptureStatus = Literal[
    "queued", "running", "stopping", "completed", "cancelled", "failed"
]
Confidence = Literal["suspected", "confirmed"]
ProfileView = Literal["thread", "task"]         #never mix both in one profile
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "cancelled", "failed"})

class InvalidConfig(ValueError):
    """Maps to HTTP 400 INVALID_CONFIG and CLI exit code 2."""

@dataclass(frozen=True, slots=True)
class CaptureConfig:
    pid: int
    sample_rate_hz: int = 100 
    duration_s: int = 10
    mode: Mode = "wall"
    include_async: bool = True
    blocker_threshold_ms: int = 20

    def __post_init__(self) -> None:
        if self.pid <= 0:
            raise InvalidConfig("pid must be a positive integer")
        if not 1 <= self.sample_rate_hz <= 1000:
            raise InvalidConfig("sample_rate_hz must be in 1 - 1000")
        if not 1 <= self.duration_s <= 60:
            raise InvalidConfig("duration_s must be in 1 - 60")
        if self.mode not in ("wall", "cpu"):
            raise InvalidConfig("mode must be 'wall' or 'cpu'")
        if not 1 <= self.blocker_threshold_ms <= 10000:
            raise InvalidConfig("blocker_threshold_ms must be in 1..10000")
        # mode/async compatibility is a backend capability (422), not
        # a config error, so the sampler adapter checks it, not this class.

@dataclass(frozen=True, slots=True)
class Frame:
    function_name: str
    file_path: str | None
    line_number: int | None

@dataclass(frozen=True, slots = True)
class StackSample:
    capture_id: str
    sample_index: int       # increasing per capture, per record
    observed_at_ns: int      # monotonic, same capture only
    thread_id: str                 # opaque backend identifier
    task_id: str | None            # only if backend guarantees stability
    stack_kind: StackKind
    task_state: TaskState
    frames: tuple[Frame, ...]      # root -> leaf, nonempty
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.frames:
            raise ValueError("StackSample.frames must be nonempty")

@dataclass(frozen=True, slots=True)
class Capabilities:
    thread_stacks: bool
    async_stacks: bool
    task_identity: bool
    cpu_mode: bool

@dataclass(frozen=True, slots=True)
class ErrorDetail:
    code: str
    message: str            # e.g. ATTACH_DENIED, TARGET_NOT_FOUND
    retryable: bool         # sanitized: no stderr, no stack traces

@dataclass(frozen=True, slots=True)
class BlockerFinding:
    finding_id: str
    thread_id: str
    task_id: str | None
    frames: tuple[Frame, ...]
    first_seen_ns: int
    last_seen_ns: int
    observed_span_ns: int           # NOT exact continuous duration
    confidence: Confidence
    evidence: str

@dataclass(frozen=True, slots=True)
class CaptureSummary:
    capture_id: str
    config: CaptureConfig
    status: CaptureStatus
    created_at: str                     #UTC ISO 8601
    started_at: str | None = None
    finished_at: str | None = None
    sample_count: int = 0               #stack records, not sampling ticks
    dropped_sample_count: int | None = None
    effective_sample_rate_hz: float | None = None    # ticks/ elapsed s
    capabilities: Capabilities | None = None
    warnings: tuple[str, ...] = ()
    error: ErrorDetail | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

@dataclass(slots=True)
class ProfileNode:
    """Inclusive sample count. Empty profile = root with value 0."""
    name: str
    value: int = 0
    children: list[ProfileNode] = field(default_factory=list)

@dataclass(frozen=True, slots=True)
class StackDelta:
    """One call stack, counted in two captures. A share is count / total samples."""
    frames: tuple[Frame, ...]       #root -> leaf, line_number always none
    baseline_count: int
    candidate_count: int
    baseline_share: float         #0.0 - 1.0
    candidate_share: float
    delta_share: float              # candidate - baseline; > 0 means grew


@dataclass(frozen=True, slots=True)
class FunctionRegression:
    """A function whose own (leaf) share grew by more than sampling noise."""
    frame: Frame            #line_number always None
    baseline_share: float   #0.0-1.0
    candidate_share: float
    delta_share: float      #candidate - baseline, always > 0

@dataclass(frozen=True, slots=True)
class Comparison:
    """Candidate vs baseline. Shares are sample frequency, not CPU seconds."""
    baseline_capture_id: str
    candidate_capture_id: str
    view: ProfileView
    mode: Mode
    baseline_samples: int       #records in this view, not in capture
    candidate_samples: int
    stacks: tuple[StackDelta, ...]  # biggest abs(delta_share) first
    schema_version: int = SCHEMA_VERSION
    regressions: tuple[FunctionRegression, ...] = ()   #biggest delta first

def to_json_dict(obj) -> dict:
    """Plain dict ready for json.dumps (tuples become lists)."""
    return asdict(obj)





