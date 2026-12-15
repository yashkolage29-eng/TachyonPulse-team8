"""Tests for sampler preflight. Owner: P1."""

import os
import subprocess
import sys
import time
import threading 

import pytest

import tachyonpulse.sampler.preflight as pf
from tachyonpulse.contracts import Capabilities
from tachyonpulse.sampler.preflight import (
    AttachError,
    open_unwinder,
    probe_capabilities,
    target_exists,
)

MAC_PERMISSION_TEXT = (
    "Cannot get task port for PID 1 (kern_return_t: 5). This typically "
    "requires running as root"
)


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()  # reaped, so the PID no longer exists
    return proc.pid


def _raising(exc: BaseException):
    def factory(pid: int):
        raise exc
    return factory


def _attach_error(pid: int, factory=None):
    with pytest.raises(AttachError) as info:
        if factory is None:
            open_unwinder(pid)
        else:
            open_unwinder(pid, factory=factory)
    return info.value.detail


# --- target_exists ---------------------------------------------------------

def test_target_exists_for_own_process():
    assert target_exists(os.getpid())


def test_target_exists_false_for_dead_pid():
    assert not target_exists(_dead_pid())


# --- open_unwinder error mapping -------------------------------------------

def test_dead_pid_is_target_not_found_and_never_attaches():
    attempts = []
    detail = _attach_error(_dead_pid(), factory=attempts.append)
    assert detail.code == "TARGET_NOT_FOUND"
    assert attempts == []


def test_permission_error_on_live_target_is_attach_denied():
    detail = _attach_error(os.getpid(), _raising(PermissionError(MAC_PERMISSION_TEXT)))
    assert detail.code == "ATTACH_DENIED"
    assert detail.retryable is False


def test_attach_denied_message_does_not_leak_backend_text():
    detail = _attach_error(os.getpid(), _raising(PermissionError(MAC_PERMISSION_TEXT)))
    assert "kern_return_t" not in detail.message
    assert "task port" not in detail.message


def test_permission_error_after_target_exits_is_target_not_found(monkeypatch):
    # Alive at the first check, gone by the re-check after PermissionError.
    answers = iter([True, False])
    monkeypatch.setattr(pf, "target_exists", lambda pid: next(answers))
    detail = _attach_error(12345, _raising(PermissionError(MAC_PERMISSION_TEXT)))
    assert detail.code == "TARGET_NOT_FOUND"


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (ProcessLookupError(), "TARGET_NOT_FOUND"),
        (RuntimeError("not a python process"), "UNSUPPORTED_CAPABILITY"),
    ],
)
def test_backend_errors_map_to_codes(exc, code):
    assert _attach_error(os.getpid(), _raising(exc)).code == code


def test_successful_attach_returns_unwinder():
    sentinel = object()
    assert open_unwinder(os.getpid(), factory=lambda pid: sentinel) is sentinel


def test_unexpected_error_is_not_swallowed():
    with pytest.raises(ValueError):
        open_unwinder(os.getpid(), factory=_raising(ValueError("bug")))


# --- probe_capabilities ----------------------------------------------------

class FakeUnwinder:
    def __init__(self, thread_exc=None, async_exc=None, tasks=()):
        self.thread_exc = thread_exc
        self.async_exc = async_exc
        self.tasks = list(tasks)

    def get_stack_trace(self):
        if self.thread_exc:
            raise self.thread_exc
        return []

    def get_all_awaited_by(self):
        if self.async_exc:
            raise self.async_exc
        return self.tasks


def test_probe_all_supported():
    caps = probe_capabilities(FakeUnwinder(tasks=["t"]))
    assert caps == Capabilities(
        thread_stacks=True, async_stacks=True, task_identity=False, cpu_mode=True
    )


def test_probe_empty_task_list_still_means_async_supported():
    assert probe_capabilities(FakeUnwinder(tasks=())).async_stacks is True


def test_probe_async_failure_reported_not_hidden():
    caps = probe_capabilities(
        FakeUnwinder(async_exc=RuntimeError("AsyncioDebug section not available"))
    )
    assert caps.async_stacks is False
    assert caps.thread_stacks is True


def test_probe_thread_failure_reported():
    caps = probe_capabilities(FakeUnwinder(thread_exc=OSError("read failed")))
    assert caps.thread_stacks is False


def test_probe_does_not_swallow_programming_errors():
    with pytest.raises(TypeError):
        probe_capabilities(FakeUnwinder(async_exc=TypeError("bug")))


# --- real OS checks ---------------------------------------------------------

@pytest.fixture
def async_target():
    child = subprocess.Popen(
        [sys.executable, "-c", "import asyncio; asyncio.run(asyncio.sleep(30))"]
    )
    time.sleep(0.5)  # let the event loop start
    yield child.pid
    child.kill()
    child.wait()


@pytest.mark.skipif(
    sys.platform != "darwin" or os.geteuid() == 0,
    reason="needs unprivileged macOS",
)
def test_real_attach_without_root_is_denied_on_macos(async_target):
    assert _attach_error(async_target).code == "ATTACH_DENIED"


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root")
def test_real_attach_and_probe_as_root(async_target):
    caps = probe_capabilities(open_unwinder(async_target))
    assert caps.thread_stacks is True
    assert caps.async_stacks is True

def test_default_factory_reads_all_threads():
    """Day 3: RemoteUnwinder(pid) without all_threads reads only one thread."""
    pytest.importorskip("_remote_debugging")
    stop = threading.Event()

    def spin():
        while not stop.is_set():
            sum(i for i in range(1000))

    worker = threading.Thread(target=spin, daemon=True)
    worker.start()
    try:
        unwinder = pf._default_factory(os.getpid())
        threads = sum(len(i.threads) for i in unwinder.get_stack_trace())
        assert threads >= 2
    finally:
        stop.set()
        worker.join()
