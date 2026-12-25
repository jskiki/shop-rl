"""四个服务共用的部分：创建应用，以及调用下游服务。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request

SKU_PATTERN = r"^sku-\d{3}$"
DOWNSTREAM_TIMEOUT_SECONDS = 2.0


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 整个进程共用一个客户端，这样连接可以复用
    async with httpx.AsyncClient(timeout=DOWNSTREAM_TIMEOUT_SECONDS) as client:
        app.state.http = client
        yield


def create_app(name: str) -> FastAPI:
    app = FastAPI(title=name, lifespan=_lifespan)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"service": name, "status": "ok"}

    return app


async def call(request: Request, method: str, url: str, json: Any = None) -> Any:
    """调用下游服务并返回 JSON。

    下游拒绝请求（4xx，例如库存不足）时原样传给上游；
    下游出错或连不上时返回 502，表示问题不在当前服务。
    """
    client: httpx.AsyncClient = request.app.state.http
    try:
        reply = await client.request(method, url, json=json)
    except httpx.HTTPError as error:
        raise HTTPException(502, f"{method} {url} failed: {type(error).__name__}") from error
    if reply.status_code >= 500:
        raise HTTPException(502, f"{method} {url} returned {reply.status_code}")
    if reply.status_code >= 400:
        raise HTTPException(reply.status_code, reply.json()["detail"])
    return reply.json()
