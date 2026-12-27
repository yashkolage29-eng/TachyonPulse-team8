"""Pre-attach checks for a target PID. Owner: P1.

Day 2 finding: on macOS RemoteUnwinder raises PermissionError even for a
PID that does not exist, so existence is checked first with os.kill(pid, 0).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from functools import partial
from typing import Any

from tachyonpulse.contracts import Capabilities, ErrorDetail

UNWINDER_MODES = {"wall":0, "cpu":1}

class AttachError(Exception):
    """Carries a sanitized ErrorDetail. Never put raw stderr in it."""

    def __init__(self, detail:ErrorDetail) -> None:
        super().__init__(detail.message)
        self.detail = detail

def _fail(code: str, message: str, retryable: bool = False):
    raise AttachError(ErrorDetail(code=code, message=message, retryable=retryable))

def target_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)     #signal 0 = existence check, sends nothing
    except ProcessLookupError:
        return False
    except PermissionError:
        return True         #exists but owned by another user
    return True

def _default_factory(pid: int, mode: str = "wall") -> Any:
    import _remote_debugging        #private CPython API, pinned to 3.15.3
    # all_threads: by default it only reads one thread.
    # skip_non_matching_threads: in cpu mode, leave out threads that are not on a CPU.
    return _remote_debugging.RemoteUnwinder(
        pid, all_threads=True, mode=UNWINDER_MODES[mode], skip_non_matching_threads=True)

def open_unwinder(pid: int, factory: Callable[[int], Any] | None = None,
                  mode: str = "wall") -> Any:
    if factory is None:
        factory = partial(_default_factory, mode = mode)
    if not target_exists(pid):
        _fail("TARGET_NOT_FOUND", f"No process with PID {pid}")
    try:
        return factory(pid)
    except ProcessLookupError:
        _fail("TARGET_NOT_FOUND", f"Process {pid} exited")
    except PermissionError:
        # Race: the target may have exited between the check and the attach.
        if not target_exists(pid):
            _fail("TARGET_NOT_FOUND", f"Process {pid} exited")
        _fail("ATTACH_DENIED", "Target cannot be read")
    except RuntimeError:
        _fail("UNSUPPORTED_CAPABILITY", "Target is not a supported Python process")

def _works(call: Callable[[], Any]) -> bool:
    try:
        call()
    except (RuntimeError, OSError):
        return False
    return True

def probe_capabilities(unwinder: Any) -> Capabilities:
    # An empty task list still means async is supported. Only an exception
    # means unsupported (design: never treat a missing capability as empty).
    async_ok = _works(unwinder.get_all_awaited_by)
    return Capabilities(
        thread_stacks=_works(unwinder.get_stack_trace),
        async_stacks = async_ok,
        task_identity = False, # P2 confirms task_id stability on Day 2
        cpu_mode = True,         # backend supports cpu, but not combined with async
    )

if __name__ == "__main__":
    import json
    import sys
    from dataclasses import asdict

    pid = int(sys.argv[1])
    try:
        print(json.dumps(asdict(probe_capabilities(open_unwinder(pid)))))
    except AttachError as err:
        print(json.dumps(asdict(err.detail)))
        sys.exit(1)
