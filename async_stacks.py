"""Normalize backend async inspection records to canonical task samples.

This module consumes the duck-typed result of ``get_all_awaited_by`` without
importing CPython's private ``_remote_debugging`` module. The sampler owns
attachment; this module converts each task's coroutine frames to the shared
``StackSample`` contract.

The backend's coroutine frames are leaf-first. The project contract stores
frames root-to-leaf, matching the thread parser. Each thread record already
contains its task records; a task's ``awaited_by`` field describes waiter
coroutines and is not another list of task records. Neither the await links nor
the available metadata prove that a task is running or blocked, so state stays
``unknown`` unless a backend explicitly supplies a valid state.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from tachyonpulse.contracts import Frame, StackSample, TaskState


def _field(value: Any, name: str, default: Any = None) -> Any:
    """Read a field from either a CPython record or a mapping fixture."""
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _items(value: Any) -> tuple[Any, ...]:
    """Return an optional backend sequence as an immutable snapshot."""
    if value is None:
        return ()
    if isinstance(value, (str, bytes)):
        return (value,)
    return tuple(value)


def _identifier(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _to_frame(raw_frame: Any) -> Frame:
    location = _field(raw_frame, "location")
    return Frame(
        function_name=str(_field(raw_frame, "funcname", "<unknown>")),
        file_path=_field(raw_frame, "filename") or None,
        line_number=_field(location, "lineno"),
    )


def _task_frames(task: Any) -> tuple[Frame, ...]:
    """Flatten coroutine frames and convert them to root-to-leaf order."""
    raw_frames: list[Any] = []
    for coroutine in _items(_field(task, "coroutine_stack")):
        raw_frames.extend(_items(_field(coroutine, "call_stack")))

    if not raw_frames:
        return ()

    return tuple(_to_frame(frame) for frame in reversed(raw_frames))


def _task_state(task: Any) -> TaskState:
    state = _field(task, "task_state", "unknown")
    if state in ("running", "suspended", "unknown"):
        return state
    return "unknown"


def normalize_awaited_by(
    raw: Iterable[Any],
    *,
    capture_id: str,
    start_index: int,
    observed_at_ns: int,
) -> list[StackSample]:
    """Convert one ``get_all_awaited_by()`` snapshot to task stack samples.

    Each emitted record represents one task in one thread.  ``task_id`` is
    passed through only when the backend provides it; it is process-local and
    must not be assumed stable across process runs.  Empty coroutine stacks are
    skipped because the canonical contract requires at least one frame.

    Pass an empty iterable for a supported snapshot with no tasks.  ``None``
    is rejected so a missing async capability cannot be mistaken for an empty
    result.
    """
    if raw is None:
        raise ValueError("raw async snapshot must be iterable; use [] for no tasks")

    samples: list[StackSample] = []
    next_index = start_index
    seen_by_thread: dict[str, set[tuple[str, Any]]] = {}

    for thread_info in raw:
        thread_id = _identifier(_field(thread_info, "thread_id"))
        if thread_id is None:
            continue

        seen = seen_by_thread.setdefault(thread_id, set())
        # AwaitedInfo.awaited_by contains TaskInfo records. Do not recursively
        # traverse TaskInfo.awaited_by: that field contains waiter CoroInfo
        # records, while the owning task's coroutine_stack already has its
        # complete await chain.
        for task in _items(_field(thread_info, "awaited_by")):
            task_id = _identifier(_field(task, "task_id"))
            visit_key = ("task_id", task_id) if task_id is not None else ("object", id(task))
            if visit_key in seen:
                continue
            seen.add(visit_key)

            frames = _task_frames(task)
            if frames:
                samples.append(
                    StackSample(
                        capture_id=capture_id,
                        sample_index=next_index,
                        observed_at_ns=observed_at_ns,
                        thread_id=thread_id,
                        task_id=task_id,
                        stack_kind="task",
                        task_state=_task_state(task),
                        frames=frames,
                    )
                )
                next_index += 1

    return samples
