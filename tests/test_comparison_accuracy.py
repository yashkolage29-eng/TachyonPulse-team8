"""Day 15: does detection find a known regression, and stay quiet without one?

Captures are drawn from known probabilities with fixed seeds, then pushed
through the real pipeline: disk -> load_snapshot -> compare.
"""

import random

import pytest

from tachyonpulse.contracts import CaptureConfig, CaptureSummary, Frame, StackSample
from tachyonpulse.profiles.diff import compare
from tachyonpulse.profiles.snapshot import load_snapshot
from tachyonpulse.profiles.store import ProfileStore

BASE = {"idle": 0.60, "parse": 0.25, "render": 0.10, "log": 0.05}
SLOWER = {"idle": 0.50, "parse": 0.25, "render": 0.20, "log": 0.05}   # render +10 points
SEEDS = range(20)


def capture(store, cid, weights, seed, n=1000):
    names = random.Random(seed).choices(list(weights), list(weights.values()), k=n)
    store.write_samples(cid, (
        StackSample(cid, i, i, "1", None, "thread", "unknown",
                    (Frame("main", "app.py", 1), Frame(name, "app.py", 2)))
        for i, name in enumerate(names)
    ))
    store.write_summary(CaptureSummary(cid, CaptureConfig(pid=1), "completed", "2027-01-01T00:00:00Z"))
    return load_snapshot(store, cid, "thread")


def flagged(tmp_path, weights, seed):
    store = ProfileStore(tmp_path)
    result = compare(capture(store, "a" * 32, BASE, seed),
                     capture(store, "b" * 32, weights, seed + 1000))
    return result.regressions


@pytest.mark.parametrize("seed", SEEDS)
def test_injected_regression_is_the_only_one_found(tmp_path, seed):
    [found] = flagged(tmp_path, SLOWER, seed)
    assert found.frame.function_name == "render"
    assert found.delta_share == pytest.approx(0.10, abs=0.05)


@pytest.mark.parametrize("seed", SEEDS)
def test_no_false_positive_without_a_change(tmp_path, seed):
    assert flagged(tmp_path, BASE, seed) == ()
