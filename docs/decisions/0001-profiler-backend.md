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

### Day 5 CLI and store verification (2026-12-16, macOS arm64, uv CPython 3.15.3)

Implemented in `src/tachyonpulse/profiles/store.py` (atomic
`samples.ndjson` and `summary.json` under `artifacts/<capture_id>/`) and
wired into `src/tachyonpulse/cli.py`, tested in `tests/test_store.py`
and `tests/test_cli.py`.

- Target: the P3 simulator (`python -m simulator.app`, uvicorn on
  127.0.0.1:8001) under a `/cpu` and `/blocked` curl loop.
  Run: `sudo .venv/bin/tachyonpulse capture --pid PID --duration-s 3`.

| Run | Ticks | Rate | Threads | Dropped | Records | samples.ndjson |
|---|---|---|---|---|---|---|
| simulator, 3 s | 300 | 99.9 Hz | 1 | 1 (0.3%) | 299 | 613,492 bytes |
| simulator under load, 3 s | 300 | 100.0 Hz | 1 | 15 (5.0%) | 285 | 1,502,124 bytes |
| under load, target killed at 3 s of 10 s | 301 | 99.9 Hz | 1 | 10 (3.3%) | 291 | 1,494,837 bytes |

- The first run's load loop had not warmed up; the second and third ran
  under a steady `/cpu` and `/blocked` curl loop.
- One thread is expected: uvicorn runs the app on a single event-loop
  thread.
- Drops also happen with one thread when it is busy: 3.3-5.0% under load
  against 0.3% nearly idle. This corrects the Day 3 reading that read
  errors need a second thread: they come from reading any thread while it
  runs, and more threads make them more frequent.
- Size: about 2 KB per record when nearly idle and about 5.2 KB under
  load, where stacks are deeper. Every frame repeats its full file path.
  At 100 Hz for 60 s (the `duration_s` maximum) that is about 12-31 MB per
  single-thread capture, multiplied by the number of threads.
- Target exit: with the target killed 3 s into a 10 s capture, the CLI
  exited 1 with `TARGET_NOT_FOUND`, kept 291 records in `samples.ndjson`
  and wrote `status: failed` with the error in `summary.json`.
- `started_at` is `null` in both summaries: the CLI did not set it. Fixed
  in the same change (set after a successful attach).
- Files are `0o600` and capture folders `0o700`. Under `sudo` they are
  owned by root, so reading or deleting them needs `sudo`, and a shell
  glob into a capture folder (`artifacts/*/summary.json`) does not
  expand for the normal user. Use `sudo sh -c '...'`.

### Day 6 sampling rate controls (2026-12-17, macOS arm64, uv CPython 3.15.3)

Implemented in `src/tachyonpulse/sampler/tachyon.py` and wired into
`src/tachyonpulse/cli.py`, tested in `tests/test_tachyon.py` and
`tests/test_cli.py` (PR #14).

- `CaptureStats.late_ticks` counts ticks that missed their deadline. The
  loop still resets the grid to now instead of firing a catch-up burst;
  the count makes those lost ticks visible.
- `rate_warnings(config, stats)` returns plain-text warnings when the
  effective rate is below 90% of the requested rate, or when 10% or more
  of ticks were dropped. The CLI writes them to `summary.warnings` (an
  existing contract field, no schema change) and prints them to stderr.
  A warning does not change the status: the capture is still
  `completed`, exit 0.
- The CLI ticks line shows the late count:
  `ticks: 2999 (dropped 0, 0.0%; late 3)`. `late_ticks` is not in
  `summary.json`; adding it would be a contract change.
- Run: `sudo .venv/bin/tachyonpulse capture --pid PID --duration-s 3
  --sample-rate-hz HZ`, simulator as on Day 5, load from a `/cpu` and
  `/blocked` curl loop. The threaded target is a script with 8 threads
  spinning in `sum(range(1000))`.

Effective rate (and dropped ticks), 3 s captures:

| Target | 10 Hz | 100 Hz | 250 Hz | 500 Hz | 1000 Hz |
|---|---|---|---|---|---|
| simulator, nearly idle | 10.0 (0%) | 99.9 (1.7%) | 249.9 (0%) | 499.9 (0.1%) | 999.8 (0.1%) |
| simulator under load | 10.0 (0%) | 99.7 (5.3%) | 249.7 (4.0%) | 492.5 (3.2%) | 984.1 (2.2%) |
| 8 spinning threads (9 total) | - | 99.8 (0%, 1 late) | - | - | 999.5 (0%, 3 late) |

- The requested rate holds up to 1000 Hz (the `CaptureConfig` maximum):
  at least 98.4% in every run, so no real run triggered a warning. Both
  warnings are covered by unit tests only.
- Under load the share of dropped ticks falls as the rate rises (5.3% at
  100 Hz, 2.2% at 1000 Hz) while the count rises (16 to 65).
- 9 threads gave 0 dropped ticks, while one busy simulator thread gave
  2-5%. This contradicts the Day 3 reading that drops grow with thread
  count. Observation, not yet a proven cause: drops seem to follow stack
  churn (a deep stack that changes during the read, as in uvicorn under
  load), not the number of threads. The spinning threads keep a shallow
  stack that does not change.

### Day 7 multiple threads (2026-12-18, macOS arm64, uv CPython 3.15.3)

Implemented in `src/tachyonpulse/cli.py` (records per thread) and
`tests/test_tachyon.py` (real multi-thread capture). Experiment target:
`examples/thread_churn.py`.

- The CLI summary lists records per thread, busiest first, capped at 5
  lines (`... N more thread(s)`). Display only, no contract change; full
  per-thread data stays in `samples.ndjson`.
- The backend `thread_id` equals `threading.get_native_id()` (the OS
  thread id) on macOS, checked with a 3-thread self-attach. Linux not
  verified (expected: kernel TID).
- `test_real_capture_keeps_each_thread_separate`: self-attach with 3
  workers parked in differently named functions. Every worker id appears,
  and each record holds its own worker's function and no other worker's.
  Passed 5 of 5 repeat runs (~0.06 s each).
- Drop experiment: `thread_churn.py` threads descend to a stack depth;
  steady threads stay at the bottom, churning threads unwind and rebuild
  their stack continuously. Three 3 s captures per row at 100 Hz.
  Run: `sudo .venv/bin/tachyonpulse capture --pid PID --duration-s 3`.

| Row | Threads (workers + main) | Depth | Stack | Dropped ticks | Records per good tick |
|---|---|---|---|---|---|
| 1 | 8 + 1 | 3 | steady | 0, 0, 0 (0%) | 9 |
| 2 | 8 + 1 | 40 | steady | 0, 0, 0 (0%) | 9 |
| 3 | 8 + 1 | 40 | churn | 47, 46, 48 (15.3-16.1%) | 9 |
| 4 | 1 + 1 | 40 | churn | 49, 52, 69 (16.4-23.0%) | 2 |

- Depth alone does not cause drops (rows 1, 2). Churn does (row 2 vs 3).
  At equal churn, one thread dropped as much as eight or more (row 4 vs
  3). On this GIL build drops follow stack churn, not thread count: only
  one thread runs Python at a time, so more threads do not mean more
  stack changes per second. This explains Day 3 (21% with a churning
  asyncio main thread) and Day 6 (0% with 9 steady threads). The Day 3
  reading that drops grow with thread count was wrong. Free-threaded
  builds were not tested.
- A drop loses the whole tick: every good tick held a record from every
  thread and no tick was partial. One churning thread therefore costs
  samples for every quiet thread in the same process.
- The effective rate held at 99.2-100.0 Hz; the 10% drop warning fired in
  rows 3 and 4 as designed.

### Day 8 read retry (2026-12-22, macOS arm64, uv CPython 3.15.3)

- A failed stack read is retried in the same tick, up to 3 reads in total.
  Probe: 13.4% of ticks failed with 1 read, 1.7% with 2, 0.1% with 3.
- Re-checked on 2026-12-24 with async sampling on, 8 churning threads at
  depth 40, three 3 s captures at 100 Hz: 1, 1 and 0 of 300 ticks dropped
  (15-16% on Day 7, before the retry).

### Day 9 overhead and capture size (2026-12-24, same machine)

Measured with `simulator/harness.py`: concurrency 10, 5 pairs of 30 s,
100 Hz, wall mode, async on. Warmup was 2 s before gzip, 5 s with gzip.

| Run | Median degradation | Min | Max |
|---|---|---|---|
| `/cpu`, before gzip | +0.73% | -1.19% | +38.47% |
| `/normal`, before gzip | -2.43% | -3.94% | -0.99% |
| `/cpu`, with gzip | +0.33% | +0.04% | +0.70% |

- The last run meets the < 2% target. One machine, one workload, one rate:
  not a production-wide claim.
- The first run is unreliable: its first three trials, one baseline
  included, ran near 217 rps and the rest at 354-379 rps. The difference
  between the `/cpu` runs is therefore not evidence that gzip lowered
  overhead.
- `/normal` mostly sleeps, so its throughput cannot show the cost. Its
  negative result is not a speedup.
- Samples are now gzip level 1 (`samples.ndjson.gz`). `/cpu` captures fell
  from about 38 MB to 1.6 MB. A 156 MB `/normal` file compressed to 5.9 MB
  in about 0.2 s. `ProfileStore` does not read older uncompressed captures.

### Day 10 cpu mode (2026-12-24, same machine)

- `--mode cpu` was accepted but never reached `RemoteUnwinder`, so earlier
  cpu captures held wall samples. The mode is now passed on.
- Idle simulator, 3 s at 100 Hz: 300 samples in wall mode, 1 in cpu mode.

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

- Task stacks in the sampler (`get_async_stack_trace` /
  `get_all_awaited_by`) once P2's normalization exists.
- Linux verification on the pinned build, including permissions
  (macOS verified Day 2).
- Task id stability (memory-address ids) — P2.
- Dropped ticks follow stack churn, not thread count (Day 7, GIL build).
  The Day 8 retry brought them to 0-0.3%, so Tachyon's `--blocking`
  (pauses the target) was not needed. Free-threaded build untested.
- Warning thresholds (rate below 90%, drops at 10% or more) are first
  guesses. The Day 9 runs stayed well inside both, so they are unchanged.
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

