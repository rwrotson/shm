import asyncio
from typing import Any

import httpx2 as httpx
from fastapi import FastAPI


def request(app: FastAPI, method: str, path: str, **options: Any) -> httpx.Response:
    """Run one ASGI request to completion without a network or lifespan.

    Keyword options pass through to httpx (`params`, `headers`, `json`, ...).
    """

    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8000",
        ) as client:
            return await client.request(method, path, **options)

    return asyncio.run(send())
