"""Differential comparison of two snapshots. Owner: P1.

Pure function: no disk, no clock. Pure function: no disk, no clock. 
Which changes count as regressions is decided in regressions.py.
"""

from __future__ import annotations

from tachyonpulse.contracts import Comparison, StackDelta
from tachyonpulse.profiles.aggregate import frame_label
from tachyonpulse.profiles.regressions import find_regressions
from tachyonpulse.profiles.snapshot import ComparisonError, ProfileSnapshot

def compare(baseline: ProfileSnapshot, candidate: ProfileSnapshot) -> Comparison:
    if baseline.view != candidate.view:
        raise ComparisonError("INCOMPARABLE_CAPTURES", "captures use different views")
    if baseline.mode != candidate.mode:
        raise ComparisonError("INCOMPARABLE_CAPTURES", "captures use different modes")
    base_total, cand_total = baseline.total, candidate.total
    if not base_total or not cand_total:
        # every stack would look new or removed: no answer beats a wrong one
        raise ComparisonError("INCOMPARABLE_CAPTURES", "a capture has no samples in this view")

    deltas = []
    for stack in baseline.stacks.keys() | candidate.stacks.keys():
        base = baseline.stacks.get(stack, 0)
        cand = candidate.stacks.get(stack, 0)
        base_share, cand_share = base / base_total, cand / cand_total
        deltas.append(StackDelta(
            frames = stack,
            baseline_count=base,
            candidate_count=cand,
            baseline_share=base_share,
            candidate_share=cand_share,
            delta_share=cand_share - base_share,
        ))
    # set order is random per run; the labels break ties so output is stable
    deltas.sort(key=lambda d: (-abs(d.delta_share), [frame_label(f) for f in d.frames]))

    return Comparison(
        baseline_capture_id=baseline.capture_id,
        candidate_capture_id=candidate.capture_id,
        view = baseline.view,
        mode = baseline.mode,
        baseline_samples=base_total,
        candidate_samples=cand_total,
        stacks=tuple(deltas),
        regressions=find_regressions(deltas, base_total, cand_total),
    )