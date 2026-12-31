"""Version 1 WebSocket wire contract for live profile snapshots."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal, TypeAlias

from tachyonpulse.contracts import CaptureSummary, ProfileNode

ProfileView: TypeAlias = Literal["thread", "task"]


@dataclass(frozen=True, slots=True)
class ProfileUpdate:
    """A full profile snapshot; sequence increases within one connection."""

    sequence: int
    capture_id: str
    view: ProfileView
    profile: ProfileNode
    type: Literal["profile"] = "profile"

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise ValueError("stream sequence must be positive")

    def to_payload(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CaptureFinished:
    """The terminal capture summary sent after the last profile snapshot."""

    sequence: int
    capture_id: str
    summary: CaptureSummary
    type: Literal["summary"] = "summary"

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise ValueError("stream sequence must be positive")
        if self.summary.capture_id != self.capture_id:
            raise ValueError("summary capture_id must match stream capture_id")
        if not self.summary.is_terminal:
            raise ValueError("summary event requires a terminal capture")

    def to_payload(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class StreamError:
    """Sanitized source failure; retryable clients may reconnect for recovery."""

    sequence: int
    capture_id: str
    code: str = "STREAM_SOURCE_FAILED"
    message: str = "profile snapshot is temporarily unavailable"
    retryable: bool = True
    type: Literal["error"] = "error"

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise ValueError("stream sequence must be positive")

    def to_payload(self) -> dict:
        return asdict(self)


StreamEvent: TypeAlias = ProfileUpdate | CaptureFinished | StreamError
