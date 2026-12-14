
"""Raw RemoteUnwinder output -> canonical StackSample records. Owner: Yash.

Only this module knows the private _remote_debugging result types
(InterpreterInfo, ThreadInfo, FrameInfo, LocationInfo). Everything
downstream sees StackSample.

- The backend returns frames leaf first (most recent call first). The
  contract wants root first, so frames are reversed here.
- A thread with no Python frames is skipped, not counted as dropped:
  StackSample requires nonempty frames and an idle thread is not lost data.
- Thread records carry no task identity or state; we never invent them.
- Synthetic frames (GC, native) may have no location; line_number is None.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from tachyonpulse.contracts import Frame, StackSample

def to_frame(raw_frame: Any) -> Frame:
    location = raw_frame.location
    return Frame(function_name=raw_frame.funcname,
                 file_path=raw_frame.filename or None,
                 line_number=location.lineno if location is not None else None,
                 )

def parse_thread_stacks(
        raw: Iterable[Any],
        *,
        capture_id: str,
        start_index: int,
        observed_at_ns: int,
) -> list[StackSample]:
    """Convert one get_stack_trace() result (one tick) into records.

    All records from one tick share observed_at_ns. sample_index counts
    records, so it advances once per emitted thread, starting at start_index.
    """

    samples: list[StackSample] = []
    index = start_index
    for interpreter in raw:
        for thread in interpreter.threads:
            if not thread.frame_info:
                continue
            frames = tuple(to_frame(f) for f in reversed(thread.frame_info))
            samples.append(
                StackSample(
                    capture_id=capture_id,
                    sample_index=index,
                    observed_at_ns=observed_at_ns,
                    thread_id=str(thread.thread_id),
                    task_id=None,
                    stack_kind="thread", 
                    task_state="unknown",
                    frames=frames,
                )
            )
            index += 1
    return samples


