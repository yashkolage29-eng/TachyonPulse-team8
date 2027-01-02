# Capture comparison contract (v1)

Compares a candidate capture with a baseline capture, stack by stack.
Types: `StackDelta`, `FunctionRegression` and `Comparison` in
`src/tachyonpulse/contracts.py`.

## Aggregation format

- One view per comparison: `thread` or `task`. The two are never mixed.
- A stack is its frames, root to leaf. Two samples are the same stack when
  every frame has the same function name and the same normalized path.
- Line numbers are dropped (`line_number` is null). Otherwise one edit above a
  function would make its stacks look removed and re-added.
- Paths are cut after `lib/pythonX.Y/` and `site-packages/`, so different
  installs match. Project paths are kept, so compare captures made from the
  same checkout folder.

## Numbers

- `share = count / samples in the view`, which allows captures of different
  length or sample rate to be compared.
- `delta_share = candidate_share - baseline_share`. Multiply by 100 for
  percentage points.
- A count of 0 means the stack was not seen on that side.
- A share is how often a stack was sampled. It is not CPU time.

## Regressions

`Comparison.regressions` lists functions that got a bigger part of the samples,
biggest growth first. It was added without changing `schema_version`.

- Only self share counts: samples where the function is the leaf, added up
  over all its callers. A slow function does not also flag its callers.
- Flagged when `delta_share` is at least 0.005 (0.5 percentage points) and at
  least 3 standard errors of the difference between the two shares.
- The standard error assumes independent samples. Threads sampled on the same
  tick are not independent, so this is a noise filter, not a probability.
- Only growth is listed. Shrinking functions are visible in `stacks`.
- A function is identified by name and normalized path, so a renamed or moved
  function appears as new.

## Validation (Days 14-15)

Accuracy (`tests/test_comparison_accuracy.py`): 1000 samples per side, 20 fixed
seeds. An injected +10 point regression was the only function flagged in all 20
runs. Without a change, nothing was flagged in all 20 runs.

Real capture (macOS, CPython 3.15.3, `examples/regression_demo.py`, 10 s at
100 Hz, one thread): only `render` was flagged, 14.4% to 49.1%. This was one
run of each side.

Speed (`benchmarks/bench_aggregation.py`, best of 3, Apple Silicon MacBook Air,
500 unique stacks of depth 30):

| Records per capture | `load_snapshot` | `compare` |
|---:|---:|---:|
| 6,000 | 147 ms | 6 ms |
| 48,000 | 1.1 s | 6 ms |
| 480,000 | 10.8 s | 6 ms |

Loading grows with the record count and is done once per capture, so one
comparison of two 480,000-record captures takes about 22 s. `compare` depends
on the number of unique stacks. Loading is the part to optimize if large
captures need a fast answer.

## Errors

`ComparisonError.detail` is an `ErrorDetail` with one of these codes:

| Code | HTTP | When |
|---|---|---|
| `CAPTURE_NOT_FOUND` | 404 | bad or unknown capture id |
| `PROFILE_NOT_READY` | 409 | not completed/cancelled, or no readable samples file |
| `INCOMPARABLE_CAPTURES` | 422 | different mode, or a side has 0 samples in the view |
