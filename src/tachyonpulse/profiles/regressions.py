"""Function-level regression detection. Owner: P1.

A function regressed when its self share (samples where it is the leaf)
grew by at least MIN_DELTA_SHARE and by more than Z_SCORE standard errors.
Self share, not inclusive: one slow leaf must not also flag all its callers.

The standard error assumes independent samples. Threads sampled on the same
tick are not, so treat the test as a noise filter, not a probability.
"""

from __future__ import annotations

from collections.abc import Iterable
from math import sqrt

from tachyonpulse.contracts import Frame, FunctionRegression, StackDelta
from tachyonpulse.profiles.aggregate import frame_label

MIN_DELTA_SHARE = 0.005         #0.5 percentage points, same as the dashboard's noise
Z_SCORE = 3.0

def find_regressions(
        stacks: Iterable[StackDelta], baseline_total: int, candidate_total: int
) -> tuple[FunctionRegression, ...]:
    """Both totals must be > 0; compare() already rejects empty captures."""
    counts: dict[Frame, list[int]] = {}     #leaf -> [baseline, candidate]
    for s in stacks:
        pair = counts.setdefault(s.frames[-1], [0, 0])
        pair[0] += s.baseline_count
        pair[1] += s.candidate_count

    found = []
    for frame, (base, cand) in counts.items():
        base_share, cand_share = base / baseline_total, cand / candidate_total
        delta = cand_share - base_share
        pooled = (base + cand) / (baseline_total + candidate_total)
        noise = sqrt(pooled * (1 - pooled) * (1 / baseline_total + 1 / candidate_total))
        if delta >= MIN_DELTA_SHARE and delta >= Z_SCORE*noise:
            found.append(FunctionRegression(frame, base_share, cand_share, delta))
    found.sort(key= lambda r: (-r.delta_share, frame_label(r.frame)))
    return tuple(found)