import asyncio

NONBLCKING_WAIT_S = 0.05

async def normal_request() -> dict[str, str]:
    data = await load_data()
    return {"status" : "ok", "data": data}

async def load_data() -> str:
    return await query_backend()

async def query_backend() -> str:
    await asyncio.sleep(NONBLCKING_WAIT_S)
    return "normal"
