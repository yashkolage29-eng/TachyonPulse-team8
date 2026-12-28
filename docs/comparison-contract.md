# Capture comparison contract (v1)

Compares a candidate capture with a baseline capture, stack by stack.
Types: `StackDelta` and `Comparison` in `src/tachyonpulse/contracts.py`.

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

## Errors

`ComparisonError.detail` is an `ErrorDetail` with one of these codes:

| Code | HTTP | When |
|---|---|---|
| `CAPTURE_NOT_FOUND` | 404 | bad or unknown capture id |
| `PROFILE_NOT_READY` | 409 | not completed/cancelled, or no readable samples file |
| `INCOMPARABLE_CAPTURES` | 422 | different mode, or a side has 0 samples in the view |
