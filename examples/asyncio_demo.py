import asyncio 
import time 

_started_at = 0.0
def log(message: str) -> None:
    elasped_ms = (time.perf_counter() - _started_at) * 1000
    print(f"{elasped_ms:7.1f}ms | {message}")

async def hidden_blocker(*, blocking: bool) -> None:
    log("hidden_blocker: start")
    if blocking:
        time.sleep(0.05)
    else:
        await asyncio.sleep(0.05)

    log("hidden_blocker: end")

async def nested_level_2(*, blocking: bool) -> None:
    await hidden_blocker(blocking=blocking)

async def nested_level_1(*, blocking: bool) -> None:
    await nested_level_2(blocking=blocking)

async def polite() -> None:
    for tick in range(1, 6):
        log(f"polite: tick {tick}")
        await asyncio.sleep(0.01)

async def run_scenario(name: str, *, blocking: bool) -> None:
    global _started_at
    _started_at = time.perf_counter()
    print(f"\n=== {name} ===", flush=True)
    await asyncio.gather(
        nested_level_1(blocking=blocking),
        polite(),
    )

async def main() -> None:
    await run_scenario("blocking", blocking=True)
    await run_scenario("non-blocking", blocking=False)

if __name__ == "__main__":
    asyncio.run(main())