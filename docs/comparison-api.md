# Capture comparison API

`POST /api/v1/comparisons` accepts `baseline_capture_id`,
`candidate_capture_id`, and optional `view` (`thread` by default; `task` also
supported). Both IDs must refer to stored captures with the same sampling mode.

The response reports total selected stack records and the union of stack paths.
Each stack has its count and normalized share in each capture; `delta_share` is
`candidate_share - baseline_share` (a ratio, or percentage points when multiplied
by 100). Shares describe sample frequency, not absolute CPU time. Missing
artifacts return 404; malformed IDs or incompatible modes return 422.

Streaming uses bounded latest-only subscriber queues. Slow clients skip stale
snapshots instead of making the sampler wait; the regression test publishes
1,000 updates while the subscriber is stalled and confirms it receives the
latest one.
