"""Day 15: time load_snapshot and compare on capture-sized inputs.

Run:  .venv/bin/python benchmarks/bench_aggregation.py
Sizes are stack records: 60 s * 100 Hz * 8 threads = 48k; at 1000 Hz, 480k.
"""

import random
import tempfile
import time

from tachyonpulse.contracts import CaptureConfig, CaptureSummary, Frame, StackSample
from tachyonpulse.profiles.diff import compare
from tachyonpulse.profiles.snapshot import load_snapshot
from tachyonpulse.profiles.store import ProfileStore

SIZES = (6_000, 48_000, 480_000)
UNIQUE_STACKS, DEPTH, REPEATS = 500, 30, 3

def write(store, cid, n, seed):
    rng = random.Random(seed)
    stacks = [
        tuple(Frame(f"f{d}_{i % (d + 1)}", "/srv/app/module.py", d + 1) for d in range(DEPTH))
        for i in range(UNIQUE_STACKS)
    ]
    store.write_samples(cid, (
        StackSample(cid, i, i, "1", None, "thread", "unknown", rng.choice(stacks))
        for i in range(n)
    ))
    store.write_summary(CaptureSummary(cid, CaptureConfig(pid=1), "completed", "2027-01-01T00:00:00Z"))


def best_ms(fn):
    times = []
    for _ in range(REPEATS):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return min(times) * 1000


def main():
    print(f"{'records':>8}  {'load_snapshot ms':>16}  {'compare ms':>10}")
    for n in SIZES:
        with tempfile.TemporaryDirectory() as tmp:
            store = ProfileStore(tmp)
            write(store, "a" * 32, n, 1)
            write(store, "b" * 32, n, 2)
            load = best_ms(lambda: load_snapshot(store, "a" * 32, "thread"))
            a = load_snapshot(store, "a" * 32, "thread")
            b = load_snapshot(store, "b" * 32, "thread")
            print(f"{n:>8}  {load:>16.1f}  {best_ms(lambda: compare(a, b)):>10.1f}")


if __name__ == "__main__":
    main()