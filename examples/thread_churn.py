
"""Drop-rate experiment target: N threads with a chosen stack depth and churn.

Day 7 question (ADR 0001): do dropped ticks follow thread count or stack
churn? Change one knob at a time and compare drop rates.

  steady: each thread descends to --depth once, then spins at the bottom.
          The stack never changes.
  churn:  each thread descends to a random depth, does a little work,
          unwinds, and repeats. The stack changes all the time.

Run:  .venv/bin/python examples/thread_churn.py --threads 8 --depth 40 --churn
Then: sudo .venv/bin/tachyonpulse capture --pid PID --duration-s 3
"""

from __future__ import annotations

import argparse
import os
import random
import threading
import time

def descend(n: int, botttom) -> None:
    """Recurse n frames deep, then call bottom(). Each level is one frame."""
    if n <= 0:
        botttom()
    else:
        descend(n - 1, botttom)

def small_work() -> None:
    sum(range(50))

def steady_worker(depth: int) -> None:
    def spin_forever() -> None:
        while True:
            small_work()
    descend(depth, spin_forever)

def churn_worker(depth: int) -> None:
    rng = random.Random()       # own generator per thread: no shared state
    while True:
        descend(rng.randint(depth // 2, depth), small_work)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--depth", type=int, default=40)
    parser.add_argument("--churn", action=argparse.BooleanOptionalAction, default=False)
    args = parser.parse_args()

    target = churn_worker if args.churn else steady_worker
    for i in range(args.threads):
        threading.Thread(target=target, args=(args.depth,),
                         name=f"churn-{i}", daemon=True).start()

    kind = "churn" if args.churn else "steady"
    print(f"pid {os.getpid()}: {args.threads} thread(s), depth {args.depth}, {kind}",
          flush=True)
    try:
        while True:
            time.sleep(1)          # main thread idles; Ctrl-C to quit
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()