# TachyonPulse — System Design v1.0

**Status:** Proposed implementation contract | **Team:** 4 developers | **Scope:** Days 1–10, with extension contracts for Weeks 3–4.

## 1. Requirements and decisions

Source: Infotact Solutions, Project 2, TachyonPulse, supplied two-page brief. Design choices below are proposals, not claims about existing software. Philosophy: John Ousterhout, *A Philosophy of Software Design*, 2nd ed. (2021).

Required: attach to a running Python process by PID; collect thread and coroutine stacks; render static folded profiles; demonstrate a hidden 50 ms synchronous sleep in an async route; measure throughput degradation below 2%. Later: differential analysis (Python/Rust), WebSocket updates every two seconds, health-triggered dumps, filtering, alerts and HTML reports.

Decisions: local Linux development target initially; pin exact CPython 3.15 build after capability spike. Python backend, FastAPI control API, React/TypeScript and d3-flame-graph. Single backend worker, local filesystem artifacts, one active capture per PID, no database, Redis, microservices or Rust in first ten days. Target simulator is a separate process. Dashboard API is a proposed convenience layer, not required by the brief. No arbitrary remote PID attachment. No claim of literally zero overhead.

**Critical feasibility gate (Day 2):** verify installed profiler CLI/API, supported Python builds, output format, thread/task identity, async-aware walking, permissions, sampling modes and whether target pauses. The brief names Tachyon, PEP 799, PEP 831 and sys.monitoring; these references and actual interfaces have not been independently verified. Do not invent CLI flags. sys.monitoring is in-process instrumentation, not automatically available to an external observer. If external data cannot establish exact blocker durations, report suspected blockers only; an instrumented simulator may serve as a separate validation oracle, not as the production solution. Escalate any unmet requirement to mentor.

## 2. Architecture and ownership

```text
Target Python process (simulator or authorized service)
         | OS-authorized read / profiler attachment
         v
Sampler [P1] --> canonical StackSample records
         |                 |
         |                 v
         |          AsyncAnalyzer [P2]
         |                 | blocker findings
         v                 v
ProfileService + ProfileStore [P1] <-- findings
         | aggregate / snapshot
         v
FastAPI control API [P1] --> React dashboard [P4]

Simulator + benchmark harness [P3] tests all boundaries
```

Ousterhout application: sampler hides profiler flags, process lifecycle and raw formats; analyzer hides reconstruction and uncertainty rules; profile store hides persistence and aggregation; UI consumes domain results, never raw interpreter structures. Organize by knowledge/responsibility, not by chronological stages. Avoid thin wrapper classes that merely forward calls. Pull complexity into modules rather than requiring callers to coordinate resources. Use one canonical sample representation; keep raw backend formats private. Define empty profiles as valid; stopping an already terminal capture is harmless. Do not hide permission failures or fabricate missing data.

## 3. Repository and file ownership

```text
tachyonpulse/
  pyproject.toml                 # P1: pinned backend dependencies
  README.md                      # P1: runbook; all contribute
  src/tachyonpulse/
    contracts.py                 # P1 steward; all approve changes
    sampler/
      __init__.py                # public Sampler interface
      tachyon.py                 # private adapter, subprocess lifecycle
      parser.py                  # raw format -> canonical records
    analysis/
      __init__.py                # P2 public AsyncAnalyzer
      async_stacks.py            # await-chain normalization
      blockers.py                # evidence and candidate tracking
    profiles/
      service.py                 # P1 capture lifecycle/orchestration
      store.py                   # P1 atomic persistence and reads
      aggregate.py               # P1 folded and tree aggregation
    api/
      app.py                     # P1 FastAPI routes, error mapping
    cli.py                       # P1 local capture entry point
  simulator/
    app.py                       # P3 FastAPI routes
    workloads.py                 # P3 controlled faults
  benchmarks/
    run.py                       # P3 repeatable load test
    report.py                    # P3 metrics and acceptance report
  dashboard/                     # P4
    package.json
    src/
      App.tsx
      api.ts                     # HTTP client and error normalization
      contracts.ts               # wire types (generated or checked)
      CapturePanel.tsx
      Flamegraph.tsx
      FindingsPanel.tsx
      captureState.ts            # polling and cancellation
  tests/
    fixtures/                    # P1/P2 canonical and raw samples
    test_sampler.py              # P1
    test_profiles.py             # P1
    test_api.py                  # P1
    test_async_analysis.py       # P2
    test_integration.py          # P3
  docs/
    design.md                    # shared contract
    decisions/                   # short architecture decision records
  .github/workflows/ci.yml       # P3 with P4 frontend checks
```

Runtime output lives outside source in `artifacts/<capture_id>/`; gitignore artifacts, secrets, virtual environments and node_modules. Use `samples.ndjson.gz`, `summary.json`, `profile.json`, `folded.txt`, `findings.json`; publish final files via atomic rename. Do not expose filesystem paths to HTTP clients.

## 4. Canonical contracts (Python and JSON)

Use frozen dataclasses or Pydantic models for value objects; JSON keys snake_case; UUID strings for capture IDs; timestamps UTC ISO 8601 for display and monotonic nanoseconds for duration within a capture. All durations named with units. JSON schema_version = 1. Never serialize local variables, arguments or memory contents.

```python
class CaptureConfig:
    pid: int                     # positive authorized process ID
    sample_rate_hz: int = 100    # requested, not guaranteed
    duration_s: int = 10         # 1..60 initially
    mode: Literal['wall', 'cpu'] = 'wall'
    include_async: bool = True
    blocker_threshold_ms: int = 20

class Frame:
    function_name: str
    file_path: str | None
    line_number: int | None

class StackSample:
    schema_version: int
    capture_id: str
    sample_index: int            # increasing per capture, per record
    observed_at_ns: int          # monotonic clock, same capture only
    thread_id: str               # opaque OS/backend identifier
    task_id: str | None          # stable only if backend guarantees it
    stack_kind: Literal['thread', 'task']
    task_state: Literal['running', 'suspended', 'unknown']
    frames: list[Frame]          # root -> leaf; nonempty

class BlockerFinding:
    finding_id: str
    thread_id: str
    task_id: str | None
    frames: list[Frame]
    first_seen_ns: int
    last_seen_ns: int
    observed_span_ms: float      # not exact continuous duration
    sample_count: int
    confidence: Literal['suspected', 'confirmed']
    evidence: str
```

Task stacks are separate from thread stacks; never count both in the same profile. Unknown identity/state is explicit; do not invent IDs or join unrelated samples. A missing async capability must be reported, not silently treated as an empty task list. Confirmed findings require independent evidence of continuous loop blockage and attribution; external sampling alone generally produces suspected findings. CPU mode must be supported by the adapter or rejected; wall mode includes waiting and is not CPU time.

Capture summary fields: `capture_id`, `config`, `status` (queued/running/stopping/completed/cancelled/failed), `created_at`, `started_at`, `finished_at` (nullable until known), `sample_count`, `dropped_sample_count` (nullable if unknown), `effective_sample_rate_hz` (nullable if unavailable), `capabilities` (thread_stacks, async_stacks, task_identity, cpu_mode booleans), `warnings` (string array), `error` (nullable ErrorDetail). Sample count counts stack records, not sampling ticks. Effective rate is sampling ticks / elapsed seconds, not number of thread records.

Profile tree: `ProfileNode {name: string, value: integer, children: ProfileNode[]}`. Value is inclusive sample count, including self; root value equals number of records in selected view. Children sum <= parent. Frame label uses function + file + line with consistent escaping. Folded format: `root;caller;leaf 42` (42 samples); escape semicolons/newlines in frame labels consistently. Empty profile is root value 0 with no children. Flamegraph width represents sample frequency, not chronology.

## 5. Internal API contracts

Signatures are proposed interfaces, not implemented code. Private helpers may change without team-wide approval.

```python
class Sampler:
    def capabilities(self, pid: int) -> Capabilities: ...
    def capture(self, config: CaptureConfig, capture_id: str,
                stop_event: threading.Event) -> Iterator[StackSample]: ...

class AsyncAnalyzer:
    def observe(self, sample: StackSample) -> None: ...
    def finish(self) -> list[BlockerFinding]: ...

class ProfileStore:
    def create(self, summary: CaptureSummary) -> None: ...
    def append(self, sample: StackSample) -> None: ...
    def finalize(self, summary: CaptureSummary,
                 findings: list[BlockerFinding]) -> None: ...
    def get_summary(self, capture_id: str) -> CaptureSummary: ...
    def read_samples(self, capture_id: str) -> Iterator[StackSample]: ...
    def get_findings(self, capture_id: str) -> list[BlockerFinding]: ...

class ProfileService:
    def start(self, config: CaptureConfig) -> CaptureSummary: ...
    def stop(self, capture_id: str) -> CaptureSummary: ...
    def status(self, capture_id: str) -> CaptureSummary: ...
    def profile(self, capture_id: str, view: str) -> ProfileNode: ...
    def folded(self, capture_id: str, view: str) -> str: ...
    def findings(self, capture_id: str) -> list[BlockerFinding]: ...
```

P1 owns lifecycle and bounded worker execution; one analyzer instance per capture, constructed with threshold and capabilities. P2 owns normalization of await chains using backend-provided information; P1/P2 jointly define raw adapter boundary by Day 2. If backend already emits await chains, do not reconstruct them again. P1 adapter calls P2 normalization only if needed. Analyzer receives canonical records in observed order. Use bounded buffers; on overflow record loss and mark results incomplete; never block target process. Stop requests signal worker and terminate/reap profiler subprocess if necessary, never target PID. Validate PID identity/start time where supported to avoid PID reuse. Persist terminal state on failures; restart marks abandoned captures failed. One writer per capture, lock lifecycle transitions. Completed/cancelled captures can expose partial profiles with warning; failed captures expose summary only in MVP.

Blocker heuristic: track consecutive running observations of same thread/task and matching leaf or stack signature; reset on changed identity, suspension, missing observation or gap beyond twice expected interval. Emit candidate when observed span >= threshold. Repeated samples are evidence, not proof of continuous execution. Missing task state prevents exact coroutine attribution. Avoid counting ordinary suspended awaits as blockers. At 100 Hz a 50 ms event may be sampled only a few times or missed; repeat test and report detection rate.

## 6. HTTP API v1 (P1 implements, P4 consumes)

Base `/api/v1`; JSON unless specified. Bind loopback by default. Use same-origin UI proxy in development. All IDs UUID strings. `view=thread|task`, default thread. Profile endpoints available only for completed/cancelled captures. API does not accept arbitrary shell commands or file paths.

| Method and path | Request | Success |
|---|---|---|
| GET /health | none | 200 {status: 'ok'} |
| POST /captures | CaptureConfig JSON | 202 CaptureSummary |
| GET /captures/{capture_id} | none | 200 CaptureSummary |
| POST /captures/{capture_id}/stop | none | 202 CaptureSummary (200 if terminal) |
| GET /captures/{capture_id}/profile | view query | 200 ProfileNode |
| GET /captures/{capture_id}/folded | view query | 200 text/plain |
| GET /captures/{capture_id}/findings | none | 200 {findings: BlockerFinding[]} |

Example request: `POST /api/v1/captures`

```json
{"pid":4521,"sample_rate_hz":100,"duration_s":10,
 "mode":"wall","include_async":true,"blocker_threshold_ms":20}
```

Example error envelope (all routes, including validation):

```json
{"error":{"code":"ATTACH_DENIED","message":"Target cannot be read",
          "retryable":false}}
```

Error mapping: 400 INVALID_CONFIG; 403 ATTACH_DENIED; 404 TARGET_NOT_FOUND or CAPTURE_NOT_FOUND; 409 CAPTURE_ACTIVE or PROFILE_NOT_READY; 422 UNSUPPORTED_CAPABILITY; 429 CAPACITY_EXCEEDED; 500 INTERNAL_ERROR. Errors discovered after 202 appear in capture summary with failed status. No stack traces or raw subprocess stderr in API. Sanitize logs. Reject rates outside 1..1000 Hz (actual backend limit may be lower), threshold outside 1..10000 ms, and unsupported modes. Explicit async request on unsupported backend returns 422; users may retry with include_async=false.

CLI (our own interface, not Tachyon's): `tachyonpulse capture --pid 4521 --duration-s 10 --sample-rate-hz 100 --mode wall --include-async`; uses same ProfileService, prints capture ID and artifact location, waits for completion. Exit 0 completed, 1 runtime failure, 2 invalid configuration, 130 interrupted. Do not run CLI and API captures concurrently against same target in MVP; use one operator entry point at a time.

## 7. Simulator and verification (P3)

Separate local-only FastAPI app; no production deployment. Routes: GET `/health` returns 200; GET `/normal` uses nonblocking asyncio.sleep; GET `/cpu?iterations=100000` performs bounded CPU work; GET `/blocked` calls nested async helpers containing synchronous time.sleep(0.05); GET `/threaded` runs bounded work in a thread pool; POST `/leak?size_kb=64` retains bounded memory; POST `/reset` clears retained memory. Cap iterations, retained bytes (e.g. 16 MiB), concurrent workload and sleep durations. No uncontrolled memory leak. Keep expected blocker location in test oracle, not analyzer configuration. Optional instrumented oracle runs separately from external-only acceptance target.

Benchmark variables: `baseline_rps`, `profiled_rps`, `baseline_p99_ms`, `profiled_p99_ms`, `error_rate`, `throughput_degradation_pct`, `detection_rate`, `sample_rate_hz`, `effective_sample_rate_hz`, `concurrency`, `trial_duration_s`, `warmup_s`. Formula: 100 * (baseline_rps - profiled_rps) / baseline_rps; baseline must be positive. Same workload, machine, worker count, concurrency and duration; warm up, alternate baseline/profiled trials, at least five paired runs. Report median paired degradation and individual results, p99, error rate and CPU usage; do not hide negative degradation or noisy runs. Target <2% median degradation; report variability and any failed runs. Capture spans measured load interval (e.g. 30 seconds). Record Python build, OS, profiler version and command. Do not claim production-wide overhead from a single benchmark.

Acceptance: attachment without restart or target changes; nested await chain matches fixture where supported; multiple thread IDs observed; hidden 50 ms blocker attributed to correct function across repeated trials with detection rate reported; nonblocking await not flagged in controlled test; permission denial, target exit, malformed output, stop and empty capture handled; flamegraph totals match sample fixture. Exact detection and <2% are targets, not guarantees.

## 8. Dashboard (P4)

Components: CapturePanel validates PID/rate/duration and starts/stops capture; captureState polls status every 1 s while active, cancels polling on unmount, fetches profile/findings when terminal; Flamegraph adapts ProfileNode to D3, supports zoom, hover and reset; FindingsPanel shows suspected/confirmed status, observed span and evidence; App handles loading/error/empty states and thread/task view selection. Disable unavailable task view and explain capability. Use typed api.ts functions `startCapture`, `getCapture`, `stopCapture`, `getProfile`, `getFindings`. No direct OS access or parser logic in React. P4 starts from shared JSON fixtures on Day 1; contract tests ensure real output matches. Avoid global state library until needed.

## 9. Ten-day implementation schedule

| Day | P1 Sampler/API | P2 Async | P3 Simulator/QA | P4 UI |
|---|---|---|---|---|
| 1 | Pin build; contracts | Learn task/frame model; review schema | Setup simulator, CI | React setup; mock contracts |
| 2 | Verify attach/capabilities | Verify async data/identity | Normal and nested async routes | D3 fixture render |
| 3 | Adapter/parser | Normalize await chains | CPU, blocking routes | Typed API client |
| 4 | CLI, capture service | Thread/task fixture tests | Threaded/leak/reset routes | Capture panel and states |
| 5 | Store, profile API | Validate real async samples | Baseline benchmark | Render actual profile |
| 6 | Rate controls, lifecycle | Implement analyzer | Load harness | Polling and dashboard layout |
| 7 | Multi-thread tests | Candidate tracking | Async/thread integration tests | Zoom, hover, view selection |
| 8 | Bound buffers, optimize | Blocker evidence and gaps | Hidden 50 ms detection trials | Findings panel |
| 9 | Overhead tuning, API tests | False positive tests | Paired overhead audit | End-to-end integration |
| 10 | Runbook, fixes | Limitations, fixes | Final report/demo | UI polish/demo |

Day 1 all approve schema and interfaces; Day 2 go/no-go capability review; Day 5 integration checkpoint; Day 8 detection checkpoint; Day 10 acceptance review. P1/P2 cross-review adapter and analyzer; P3 reviews acceptance evidence; P4 reviews HTTP contract. Use short-lived feature branches, PRs with tests and one reviewer; schema changes require affected owners' approval. No merge if CI fails. P1 has additional integration work: P3 assists API integration tests and P4 owns client contract checks to balance workload.

## 10. Weeks 3–4 extension design (not Day 10 commitments)

P1: `profiles/diff.py`, `profiles/snapshot.py`, optional Rust aggregator behind same aggregation interface after measurement; P2: improve blocker confidence and dump interpretation; P3: health-check watchdog and regression benchmarks; P4: live streaming, search, alerts and export UI. Keep storage and UI contracts stable.

Proposed differential contract: POST `/api/v1/comparisons` with `baseline_capture_id`, `candidate_capture_id`, `view`; returns per-stack `baseline_count`, `candidate_count`, `baseline_share`, `candidate_share`, `delta_share` (percentage points if multiplied by 100). Compare like modes/workloads; normalize by total samples; do not treat sample share as absolute CPU time. Rust only if Python aggregation is measured bottleneck.

Proposed WebSocket `/api/v1/captures/{capture_id}/stream`: server emits `{type:'profile', sequence: integer, capture_id, view, profile: ProfileNode}` every 2 seconds, plus terminal summary event. Full snapshots initially, bounded latest-only queue, reconnect fetches current snapshot. Health watchdog uses configured allowlisted local URL, timeout and consecutive failure threshold; one-shot dump with cooldown; no automatic kill/restart. Proposed POST `/api/v1/snapshots` with authorized `pid`, returns snapshot ID and capability-dependent stacks. HTML export escapes all labels, excludes secrets and uses stored snapshots. These interfaces need review in Week 3.

## 11. Security, quality and unresolved decisions

Run with least privilege; do not recommend blanket root or disabling OS security. Only attach to explicitly authorized processes; enforce local operator access and same-origin controls; before remote deployment add authentication, authorization, TLS and audit logging. Restrict artifacts to owner permissions, redact sensitive path prefixes if shared, set retention policy (proposed 24 hours), bound disk usage and concurrent captures. No local variables, credentials or request payloads collected. Do not profile untrusted processes with elevated privileges.

Open decisions: exact profiler interface and CPython build; OS support (macOS not assumed); whether async task IDs and running state exist; external vs instrumented blocker detection; native stack support; whether Rust is necessary. Record outcomes in ADRs, not scattered comments. No code has been implemented or tested by this design document. All proposed defaults are adjustable after measurement.

Reference reading: Ousterhout, *A Philosophy of Software Design*, 2nd ed.; project brief supplied by team; Python documentation for sys.monitoring and the selected profiler version (verify during Day 1–2). Comments should explain invariants, limitations, ownership and why decisions were made, not restate code.
