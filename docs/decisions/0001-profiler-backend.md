# ADR 0001: Profiler backend and Python build

Status: Proposed (Day 1, 2026-12-12). Review at Day 2 go/no-go.
Owner: P1. Reviewers: P2 (async), P3 (verification).

## Context

The brief requires attaching to a running Python process by PID, collecting
thread and asyncio task stacks without restarting or modifying the target,
and rendering folded profiles. Design section 1 requires a Day 1-2 capability
spike before pinning a build or writing the sampler adapter. This ADR records
that spike.

Spike target: a local script with a CPU-bound worker thread, an asyncio loop
running `nested_level_1 -> nested_level_2 -> hidden_blocker` (synchronous
`time.sleep(0.05)`), and a nonblocking `polite` coroutine (`asyncio.sleep`).
Sampling: `-d 5 -r 100` unless stated. Machine: macOS arm64 (Apple Silicon).

## Findings

### Backend
- Profiler: `python -m profiling.sampling` (Tachyon), stdlib in 3.15.
  Subcommands: `run`, `attach`, `dump`, `replay`.
- Output formats: pstats, collapsed, flamegraph, gecko, heatmap,
  diff-flamegraph, jsonl, binary.
- `_remote_debugging` (private CPython module) exposes `RemoteUnwinder`,
  `ThreadInfo`, `TaskInfo`, `CoroInfo`, `AwaitedInfo`, `BinaryReader` and
  thread status flags (`THREAD_STATUS_ON_CPU`, `HAS_GIL`, `MAIN_THREAD`).

### Privileges
- macOS requires root. Unprivileged attach fails with
  "Permission Error: Unable to access process memory on macOS".
  Affects Homebrew and uv builds equally; not SIP-related.
- Linux (CI and real target) not yet verified: ptrace scope / CAP_SYS_PTRACE.
- The API server must not run as root (design section 11). Privilege model
  for the sampler is an open decision.

### Python build
- Homebrew CPython 3.15.2: remote asyncio introspection broken.
  `--async-aware` returns 100% error rate, 0 samples. `python -m asyncio ps`
  fails with "AsyncioDebug section not available". `_asyncio` is built in
  (no `__file__`); suspected cause is the framework layout (code lives in
  `Python.framework/Python`, not the launcher binary). Not proven.
- uv-managed CPython (python-build-standalone) 3.15.0rc2: `asyncio ps`
  lists task IDs, names, coroutine stacks and awaiter chains.
  `--async-aware --async-mode all` error rate 0.00%.
- uv-managed CPython 3.15.3: `asyncio ps` lists tid, task id, task name,
  coroutine stack and awaiter chain. Verified Day 2 (2026-12-13).

### Thread sampling
- Attach and `dump` work without restarting the target.
- Profiler "samples" in its summary are ticks: 500 in 5.00 s at 100 Hz.
  Effective rate reported (99.98 Hz).
- Error rate without `--blocking`: 26-28% (Homebrew), 24% (uv rc2).
  Not build-specific. With `--blocking`: 3.8%, but `--blocking` suspends
  target threads, which conflicts with the brief's no-pause requirement.
- Running coroutine chains are visible in thread stacks:
  `Handle._run -> nested_level_1 -> nested_level_2 -> hidden_blocker`,
  150 of 500 ticks. Thread identity present (`tid:` prefix).

### Async sampling (uv build)
- Collapsed output shows task trees:
  `tid -> <task>:Task-1 -> main -> <task>:Task-N -> polite -> sleep`.
  Await chains come from the backend; P2 maps them, does not reconstruct.
- `hidden_blocker` did not appear in the async view in this capture.
  The running culprit task is missing; its victims are visible:
  `polite` tasks sit at their `def` line (created, not started) for
  ~50 ms per iteration while the loop is blocked.
- Task names are unique per task (Task-1747 ... Task-1817); short-lived
  tasks fragment a profile grouped by task name.
- `--async-aware` is incompatible with `--mode cpu|gil|exception`:
  "Options --mode=cpu are incompatible with --async-aware. Async-aware
  profiling uses task-based stack reconstruction." Rejected at argument
  parsing, before attach.

### Output formats
- JSONL v0: `meta`, `string_table`, `frame_table`, `agg`, `end`.
  Aggregated per-frame self/cumulative only: no per-sample records, no
  timestamps, no stack paths. `samples_total` counts records (738), not
  ticks (500). Unsuitable as sampler input.
- Gecko: per-thread `samples` table with one stack index per sample,
  plus `tid`, `isMainThread`, stack/frame/func tables. Time column not
  yet confirmed.
- Binary: per-sample, RLE/suffix compressed (740 samples), convertible
  via `replay`, readable via `_remote_debugging.BinaryReader`.
- Collapsed output contains absolute paths (`/Users/...`); redact before
  sharing (design section 11).

### Day 2 attach verification (2026-12-13, macOS arm64, uv CPython 3.15.3)

Implemented in `src/tachyonpulse/sampler/preflight.py`, tested in
`tests/test_preflight.py`.

- On macOS `RemoteUnwinder(pid)` raises `PermissionError` for a PID that
  does not exist, the same as for an unreadable one. Existence is checked
  first with `os.kill(pid, 0)` (same approach as Tachyon's
  `_is_process_running`). After a `PermissionError` the check is repeated,
  so a target that exits mid-attach reports `TARGET_NOT_FOUND`.
- `_remote_debugging.is_python_process()` returns `False` for every PID
  when unprivileged, including real Python processes. Not used.
- A non-Python target raises `RuntimeError`, mapped to
  `UNSUPPORTED_CAPABILITY`.
- `get_all_awaited_by()` returning an empty list means async is supported
  with no tasks; only an exception means unsupported.

| Target | Privilege | Result |
|---|---|---|
| uv Python 3.15.3, asyncio loop | user | `ATTACH_DENIED` |
| uv Python 3.15.3, asyncio loop | root | thread_stacks, async_stacks true |
| `/bin/sleep` (Apple platform binary, SIP) | root | `ATTACH_DENIED` |
| copy of `/bin/sleep`, ad-hoc re-signed | root | killed by kernel (arm64e) before attach: `TARGET_NOT_FOUND` |
| own C binary (arm64, ad-hoc, not hardened) | root | `UNSUPPORTED_CAPABILITY` |
| PID 999999 | root | `TARGET_NOT_FOUND` |

- On macOS `ATTACH_DENIED` has three causes: not root, SIP-protected
  target, hardened-runtime target. The user-facing message stays
  "Target cannot be read"; raw backend text is never exposed.
- `asyncio ps` task id is a memory address (e.g. `0x10aa914f0`), which may
  be reused after garbage collection. `task_identity` stays false until P2
  verifies stability.
- Linux not verified. Needs `CAP_SYS_PTRACE` or a suitable
  `/proc/sys/kernel/yama/ptrace_scope`.

Go/no-go: **Go** for macOS development with `sudo`. Linux attach and the
product privilege model (API must not run as root) remain open.

### Day 3 capture verification (2026-12-14, macOS arm64, uv CPython 3.15.3)

Implemented in `src/tachyonpulse/sampler/parser.py` (raw -> `StackSample`)
and `src/tachyonpulse/sampler/tachyon.py` (sampling loop), tested in
`tests/test_parser.py` and `tests/test_tachyon.py`. Thread stacks only;
task stacks wait for P2's await-chain normalization.

- Raw source: `RemoteUnwinder.get_stack_trace()` called directly, not
  gecko. One read per tick, timestamped with our own `time.monotonic_ns()`,
  no subprocess and no file format to parse. Result shape:
  `InterpreterInfo(interpreter_id, threads)` ->
  `ThreadInfo(thread_id, status, frame_info)` ->
  `FrameInfo(filename, location, funcname, opcode)`. Frames are leaf
  first; the parser reverses them. `location` is `None` for synthetic
  frames (GC, native).
- `RemoteUnwinder(pid)` without options reads only one thread.
  `all_threads=True` is required (1 vs 2 threads on a self-attach and on
  the smoke target). Guarded by `test_default_factory_reads_all_threads`.
- Self-attach (`os.getpid()`) works without root on macOS, so that test
  runs in normal pytest.
- Smoke target: main thread running an asyncio loop with a synchronous
  50 ms `hidden_blocker` every 150 ms, plus a CPU-bound worker thread.
  Run: `sudo .venv/bin/python -m tachyonpulse.sampler.tachyon PID 5`.

| Run | Ticks | Rate | Threads | Dropped | Notes |
|---|---|---|---|---|---|
| default unwinder, 5 s | 500 | 99.82 Hz | 1 | 0 (0%) | worker thread missing |
| `all_threads=True`, 5 s | 500 | 99.97 Hz | 2 | 107 (21.4%) | 786 records |
| `all_threads=True`, target killed at 2 s | 198 | 99.95 Hz | 2 | 45 (22.7%) | `target_exited=True` |

- `hidden_blocker` was the leaf in 137 of 393 main-thread records (35%;
  expected about 33%). The worker thread was in `cpu_worker` in every
  successful tick.
- Read errors appear only with more than one thread (0% vs 21.4%): they
  come from reading a thread that is running, not from the build. A tick
  is all or nothing: one failed thread loses that tick's records for every
  thread. Errors map to `dropped_sample_count`; more busy threads mean more
  drops.
- `os.kill(pid, 0)` succeeds on a zombie, so about 2 ticks are counted as
  dropped after the target dies and before its parent reaps it. To be
  closed by the planned PID and start-time identity check.
- The loop uses fixed deadlines without catch-up bursts; a late tick
  lowers the effective rate instead. It is a lazy generator, so a slow
  consumer also lowers the rate until the Day 8 bounded buffer.

## Decision

1. Pin uv-managed python-build-standalone CPython 3.15.3 for all
   developers. Homebrew builds are rejected.
   - Install: `uv python install 3.15.3`
   - Venv: `uv venv --python-preference only-managed --python 3.15.3 .venv`
   - `.python-version`: `3.15.3`
2. JSONL is not used as the raw sampler source.
3. Await chains are taken from the backend; no reconstruction in P2's module.
4. `CaptureConfig` validation stays backend-agnostic; mode/async
   incompatibility is rejected by the sampler adapter as
   422 UNSUPPORTED_CAPABILITY before any sampling.
5. The sampler reads `_remote_debugging.RemoteUnwinder` directly, opened
   with `all_threads=True` (Day 3). Gecko and Tachyon subprocesses are not
   used.

## Open questions

- cpu mode: pass `mode=` to `RemoteUnwinder` and verify it; currently
  only the cpu+async combination is rejected.
- Task stacks in the sampler (`get_async_stack_trace` /
  `get_all_awaited_by`) once P2's normalization exists.
- Linux verification on the pinned build, including permissions
  (macOS verified Day 2).
- Task id stability (memory-address ids) — P2.
- ~21-25% read errors with multiple threads: measure drop rate against
  thread count and overhead in the Day 9 audit (Tachyon's `--blocking`
  lowers errors but pauses the target). Errors map to
  `dropped_sample_count`.
- Why the running task is absent from the async view; whether the
  analyzer combines thread view (culprit) and task view (victims) as
  evidence. Profiles must still never mix both views.
- Task label normalization in `aggregate.py` (group by coroutine, keep
  real `task_id` in `StackSample`).

## Consequences

- Every developer and CI must use the uv-managed build; Homebrew Python
  will silently break async features.
- macOS development requires `sudo` for captures. The privilege model for
  the product is unresolved.
- The sampler adapter depends on CPython internals tied to the pinned
  build; upgrading Python requires repeating this spike.
  `test_real_backend_types_parse` fails if the result types change.
- design.md section 3 describes `sampler/tachyon.py` as managing a
  subprocess lifecycle; with decision 5 there is no subprocess, and the
  design doc needs the same correction.

