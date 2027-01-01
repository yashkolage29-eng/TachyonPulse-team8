# Capture comparison API

`POST /api/v1/comparisons` accepts `baseline_capture_id`,
`candidate_capture_id`, and optional `view` (`thread` by default; `task` also
supported). It uses the shared `profiles.snapshot.load_snapshot` and
`profiles.diff.compare` implementation and returns the `Comparison` contract.

The response reports total selected stack records and the union of stack paths.
Each stack has its count and normalized share in each capture; `delta_share` is
`candidate_share - baseline_share` (a ratio, or percentage points when multiplied
by 100). Shares describe sample frequency, not absolute CPU time. Errors follow
`docs/comparison-contract.md`; equal IDs and malformed request bodies return 400.

Streaming uses bounded latest-only subscriber queues. Slow clients skip stale
snapshots instead of making the sampler wait; the regression test publishes
1,000 updates while the subscriber is stalled and confirms it receives the
latest one.
