"""Compare normalized stack frequency between two stored captures."""

from __future__ import annotations

from collections import Counter
from typing import Literal

from tachyonpulse.profiles.store import ProfileStore

View = Literal["thread", "task"]
StackKey = tuple[tuple[str, str | None, int | None], ...]


def _read_counts(store: ProfileStore, capture_id: str, view: View) -> tuple[dict, Counter]:
    summary = store.read_summary(capture_id)
    counts: Counter[StackKey] = Counter()
    for sample in store.read_samples(capture_id):
        if sample.get("stack_kind") != view:
            continue
        frames = tuple(
            (frame.get("function_name", "<unknown>"), frame.get("file_path"), frame.get("line_number"))
            for frame in sample.get("frames", [])
        )
        if frames:
            counts[frames] += 1
    return summary, counts


def compare_captures(store: ProfileStore, baseline_id: str,
                     candidate_id: str, view: View) -> dict:
    baseline_summary, baseline = _read_counts(store, baseline_id, view)
    candidate_summary, candidate = _read_counts(store, candidate_id, view)
    if baseline_summary["config"]["mode"] != candidate_summary["config"]["mode"]:
        raise ValueError("captures must use the same sampling mode")

    baseline_total, candidate_total = sum(baseline.values()), sum(candidate.values())
    rows = []
    for stack in baseline.keys() | candidate.keys():
        base_count, candidate_count = baseline[stack], candidate[stack]
        base_share = base_count / baseline_total if baseline_total else 0.0
        candidate_share = candidate_count / candidate_total if candidate_total else 0.0
        rows.append({
            "_sort": stack,
            "stack": [
                {"function_name": name, "file_path": path, "line_number": line}
                for name, path, line in stack
            ],
            "baseline_count": base_count,
            "candidate_count": candidate_count,
            "baseline_share": base_share,
            "candidate_share": candidate_share,
            "delta_share": candidate_share - base_share,
        })
    rows.sort(key=lambda row: (-abs(row["delta_share"]), row["_sort"]))
    for row in rows:
        del row["_sort"]
    return {
        "baseline_capture_id": baseline_id,
        "candidate_capture_id": candidate_id,
        "view": view,
        "baseline_total": baseline_total,
        "candidate_total": candidate_total,
        "stacks": rows,
    }
