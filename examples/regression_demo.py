
"""Comparison target: one busy loop, with a known regression behind --slow.

Run:  .venv/bin/python examples/regression_demo.py          (baseline)
      .venv/bin/python examples/regression_demo.py --slow   (candidate)
Only render() does more work with --slow, so only render() should be flagged.
"""

from __future__ import annotations

import argparse
import os


def parse(n: int) -> None:
    for _ in range(n):
        pass


def render(n: int) -> None:
    for _ in range(n):
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slow", action="store_true")
    args = parser.parse_args()
    render_n = 3000 if args.slow else 1000
    print(f"pid {os.getpid()}: slow={args.slow}", flush=True)
    try:
        while True:
            parse(3000)
            render(render_n)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
