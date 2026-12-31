"""Bounded, reconnectable fan-out for periodic profile snapshots."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Awaitable

from tachyonpulse.api.stream import (
    CaptureFinished, ProfileUpdate, ProfileView, StreamError, StreamEvent,
)
from tachyonpulse.contracts import CaptureSummary, ProfileNode

SnapshotReader = Callable[[str, ProfileView], ProfileNode | Awaitable[ProfileNode]]


@dataclass
class _Capture:
    latest: dict[ProfileView, ProfileNode] = field(default_factory=dict)
    subscribers: dict[ProfileView, set[asyncio.Queue[StreamEvent]]] = field(
        default_factory=lambda: {"thread": set(), "task": set()}
    )
    finished: CaptureSummary | None = None
    error: StreamError | None = None
    pollers: set[asyncio.Task[None]] = field(default_factory=set)


class ProfileStreamHub:
    """Fan out latest-only snapshots; reconnects immediately receive the latest one."""

    def __init__(self, interval_s: float = 2.0) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.interval_s = interval_s
        self._captures: dict[str, _Capture] = {}
        self._lock = asyncio.Lock()

    async def publish(self, capture_id: str, view: ProfileView, profile: ProfileNode) -> None:
        async with self._lock:
            state = self._captures.setdefault(capture_id, _Capture())
            if state.finished is not None:
                raise RuntimeError("cannot publish after capture completion")
            state.latest[view] = profile
            state.error = None
            event = ProfileUpdate(1, capture_id, view, profile)
            for queue in state.subscribers[view]:
                self._replace_pending(queue, event)

    async def finish(self, summary: CaptureSummary) -> None:
        """Stop polling and deliver the last snapshot followed by the terminal summary."""
        async with self._lock:
            state = self._captures.setdefault(summary.capture_id, _Capture())
            if state.finished is not None:
                return
            state.finished = summary
            pollers = tuple(state.pollers)
            state.pollers.clear()
            for view, subscribers in state.subscribers.items():
                for queue in subscribers:
                    had_pending_profile = False
                    while not queue.empty():
                        had_pending_profile |= isinstance(queue.get_nowait(), ProfileUpdate)
                    latest = state.latest.get(view)
                    if had_pending_profile and latest is not None:
                        queue.put_nowait(ProfileUpdate(1, summary.capture_id, view, latest))
                    queue.put_nowait(CaptureFinished(2 if had_pending_profile and latest is not None else 1,
                                                     summary.capture_id, summary))
        for task in pollers:
            task.cancel()
        if pollers:
            await asyncio.gather(*pollers, return_exceptions=True)

    async def subscribe(self, capture_id: str, view: ProfileView) -> AsyncIterator[StreamEvent]:
        queue: asyncio.Queue[StreamEvent] = asyncio.Queue(maxsize=2)
        async with self._lock:
            state = self._captures.setdefault(capture_id, _Capture())
            latest = state.latest.get(view)
            if latest is not None:
                queue.put_nowait(ProfileUpdate(1, capture_id, view, latest))
            if state.finished is not None:
                queue.put_nowait(CaptureFinished(2 if latest is not None else 1,
                                                 capture_id, state.finished))
            elif state.error is not None:
                queue.put_nowait(StreamError(2 if latest is not None else 1, capture_id))
            else:
                state.subscribers[view].add(queue)
        sequence = 0
        try:
            while True:
                event = await queue.get()
                sequence += 1
                if isinstance(event, ProfileUpdate):
                    yield ProfileUpdate(sequence, capture_id, view, event.profile)
                elif isinstance(event, CaptureFinished):
                    yield CaptureFinished(sequence, capture_id, event.summary)
                    return
                else:
                    yield StreamError(sequence, capture_id, event.code, event.message, event.retryable)
                    return
        finally:
            async with self._lock:
                self._captures[capture_id].subscribers[view].discard(queue)

    async def start_polling(self, capture_id: str, view: ProfileView,
                            reader: SnapshotReader) -> asyncio.Task[None]:
        """Publish complete snapshots at the configured cadence until finish/cancel."""
        async with self._lock:
            state = self._captures.setdefault(capture_id, _Capture())
            if state.finished is not None:
                raise RuntimeError("capture is already finished")
            if any(not task.done() and getattr(task, "_tachyon_view", None) == view
                   for task in state.pollers):
                raise RuntimeError(f"poller already running for {view} view")

            async def poll() -> None:
                while True:
                    try:
                        result = reader(capture_id, view)
                        profile = await result if inspect.isawaitable(result) else result
                        await self.publish(capture_id, view, profile)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        await self.fail(capture_id)
                    await asyncio.sleep(self.interval_s)

            task = asyncio.create_task(poll(), name=f"profile-stream:{capture_id}:{view}")
            task._tachyon_view = view  # type: ignore[attr-defined]
            state.pollers.add(task)
            task.add_done_callback(state.pollers.discard)
            return task

    async def fail(self, capture_id: str) -> None:
        """Publish a sanitized, retryable source error without exposing internals."""
        async with self._lock:
            state = self._captures.setdefault(capture_id, _Capture())
            if state.finished is not None:
                return
            state.error = StreamError(1, capture_id)
            for subscribers in state.subscribers.values():
                for queue in subscribers:
                    self._replace_pending(queue, state.error)

    @staticmethod
    def _replace_pending(queue: asyncio.Queue[StreamEvent], event: StreamEvent) -> None:
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(event)
