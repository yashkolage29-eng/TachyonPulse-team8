"""Load one stored capture as a normalized snapshot. Owner: P1.

ProfileSnapshot is internal. Its dict keys are tuples, which JSON cannot
hold; the wire types are Comparison and ProfileNode in contracts.py.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from tachyonpulse.contracts import ErrorDetail, Mode, ProfileView
from tachyonpulse.profiles.aggregate import Stack, count_stacks
from tachyonpulse.profiles.store import ProfileStore

class ComparisonError(Exception):
    """Carries a sanitized ErrorDetail, like AttachError in the sampler."""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.detail = ErrorDetail(code, message, retryable)

@dataclass(frozen=True, slots=True)
class ProfileSnapshot:
    capture_id: str
    view: ProfileView
    mode: Mode
    stacks: Mapping[Stack, int]

    @property
    def total(self) -> int:
        return sum(self.stacks.values())

def load_snapshot(store: ProfileStore, capture_id: str, view: ProfileView) -> ProfileSnapshot:
    try:
        summary = store.read_summary(capture_id)
    except(ValueError, FileNotFoundError):  #bad id, or no such capture
        raise ComparisonError("CAPTURE_NOT_FOUND", "capture not found") from None

    status = summary["status"]
    if status not in ("completed", "cancelled"):
        raise ComparisonError(
            "PROFILE_NOT_READY", f"capture is {status}",
            retryable=status in ("queued", "running", "stopping"),
        )
    try:
        stacks = count_stacks(store.read_samples(capture_id), view)
    except FileNotFoundError:       # interrupted, or captured before gzip (Day 9)
        raise ComparisonError("PROFILE_NOT_READY", "capture has no sample file") from None
    return ProfileSnapshot(capture_id, view, summary["config"]["mode"], stacks)