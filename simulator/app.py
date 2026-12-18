"""Target simulator: a local-only FastAPI app that TachyonPulse profiles.

It runs as a separate process from the profiler so attachment is tested the
same way it would be against a real service. Workload routes (normal, cpu,
blocked, threaded, leak) are added on Days 2-4; see docs design section 7.
Never deploy this app: some routes exist to misbehave on purpose.
"""

import os
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query

from simulator import workloads

app = FastAPI(title="TachyonPulse target simulator")

@app.get("/threaded")
async def threaded(
    iterations: Annotated[
        int, Query(ge=1, le=workloads.MAX_CPU_ITERATIONS)
    ] = workloads.DEFAULT_CPU_ITERATIONS,
) -> dict[str, object]:
    return await workloads.threaded_request(iterations)

@app.post("/leak")
async def leak(
    size_kb: Annotated[int, Query(ge=1, le=workloads.MAX_LEAK_KB)] = workloads.DEFAULT_LEAK_KB,
) -> dict[str, int]:
    try:
        return workloads.leak_request(size_kb)
    except workloads.RetentionCapExceeded:
        raise HTTPException(
            status_code=409, detail="retention cap reached; POST /reset first"
        ) from None

@app.post("/reset")
async def reset() -> dict[str, int]:
    return workloads.reset_retained()


@app.get("/health")
async def health() -> dict[str, object]:
    # pid lets the operator attach the sampler without hunting with ps.
    return {"status": "ok", "pid": os.getpid()}


@app.get("/normal")
async def normal() -> dict[str, str]:
    return await workloads.normal_request()


@app.get("/cpu")
async def cpu(
    iterations: Annotated[
        int, Query(ge=1, le=workloads.MAX_CPU_ITERATIONS)
    ] = workloads.DEFAULT_CPU_ITERATIONS,
) -> dict[str, object]:
    return await workloads.cpu_request(iterations)


@app.get("/blocked")
async def blocked() -> dict[str, str]:
    return await workloads.blocked_request()


def main() -> None:
    import uvicorn

    # Loopback only: the simulator is a local test target, not a service.
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("SIMULATOR_PORT", "8001")))


if __name__ == "__main__":
    main()
