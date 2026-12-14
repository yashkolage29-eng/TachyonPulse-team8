

import asyncio
import os


async def deepest_wait(gate: asyncio.Event) -> None:
    """Wait at the bottom of the nested task's call stack."""
    await gate.wait()


async def middle_wait(gate: asyncio.Event) -> None:
    await deepest_wait(gate)


async def outer_wait(gate: asyncio.Event) -> None:
    await middle_wait(gate)


async def peer_wait(gate: asyncio.Event) -> None:
    """Wait directly, giving the peer task a shorter call stack."""
    await gate.wait()


async def main() -> None:
    # This target intentionally never sets the event: both tasks stay pending
    # until the process is interrupted, ready for external inspection.
    gate = asyncio.Event()
    target_tasks = [
        asyncio.create_task(outer_wait(gate), name="day2-nested-task"),
        asyncio.create_task(peer_wait(gate), name="day2-peer-task"),
    ]

    print(f"Target ready. PID={os.getpid()}", flush=True)
    print("Leave this running while you inspect its asyncio tasks.", flush=True)

    await asyncio.gather(*target_tasks)


if __name__ == "__main__":
    asyncio.run(main())
