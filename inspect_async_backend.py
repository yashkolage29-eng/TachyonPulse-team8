import argparse
import inspect
import time

import _remote_debugging


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("pid", type=int)
    args = parser.parse_args()

    unwinder = _remote_debugging.RemoteUnwinder(
        args.pid,
        all_threads=True,
    )

    print("Async-related methods:")
    names = [
        name for name in dir(unwinder)
        if any(word in name.lower() for word in ("async", "await", "task"))
    ]

    for name in names:
        method = getattr(unwinder, name)
        try:
            signature = inspect.signature(method)
        except (TypeError, ValueError):
            signature = "(signature unavailable)"
        print(f"  {name}{signature}")

    method = getattr(unwinder, "get_all_awaited_by", None)
    if method is None:
        print("\nget_all_awaited_by() is unavailable.")
        return

    for number in (1, 2):
        print(f"\nSnapshot {number}:")
        try:
            result = method()
            print(repr(result)[:5000])
        except Exception as exc:
            print(f"{type(exc).__name__}: {exc}")

        if number == 1:
            time.sleep(1)


if __name__ == "__main__":
    main()