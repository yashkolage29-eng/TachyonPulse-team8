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
- uv-managed CPython 3.15.3: [PENDING: asyncio ps result].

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
   422 UNSUPPORTED_CAPABILITY without spawning a profiler.

## Open questions (Day 2 go/no-go)

- Raw source for the adapter: gecko output vs direct
  `_remote_debugging.RemoteUnwinder` (per-sample, own monotonic
  timestamps, thread status flags; private API, pinned build required).
  Decide with P2 by Day 3.
- Linux verification on the pinned build, including permissions.
- `--blocking` vs ~25% thread-mode read errors: measure overhead in the
  Day 9 audit. Errors map to `dropped_sample_count`.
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

If your 3.15.3 asyncio ps test lists tasks, replace the [PENDING ...] line with:
- uv-managed CPython 3.15.3: asyncio ps lists tasks and awaiter chains. Verified.
