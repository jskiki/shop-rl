"""四个服务共用的部分：创建应用，以及调用下游服务。"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from shop.storage import postgres_pool, redis_client
from shop.telemetry import logger, setup_telemetry

SKU_PATTERN = r"^sku-\d{3}$"
DOWNSTREAM_TIMEOUT_SECONDS = 2.0


# 创建服务，不同的服务有不同的资源
def create_app(name: str, *, postgres: bool = False, redis: bool = False) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # 连接在启动时建好，整个进程共用；退出时由 stack 按相反顺序关闭
        async with AsyncExitStack() as stack:
            client = httpx.AsyncClient(timeout=DOWNSTREAM_TIMEOUT_SECONDS)
            # app.state，FastAPI应用实例上挂载的共享资源
            app.state.http = await stack.enter_async_context(client)
            if postgres:
                app.state.db = await stack.enter_async_context(postgres_pool())
            if redis:
                app.state.redis = await stack.enter_async_context(redis_client())
            yield

    app = FastAPI(title=name, lifespan=lifespan)
    setup_telemetry(app, name)

    @app.exception_handler(Exception)
    async def log_unexpected_error(request: Request, error: Exception) -> JSONResponse:
        # 在请求的调用链里记日志，这样能从日志找到对应的调用链
        logger.error(
            "%s %s raised %s: %s",
            request.method,
            request.url.path,
            type(error).__name__,
            error,
            exc_info=error,
        )
        return JSONResponse({"detail": "internal error"}, status_code=500)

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
        message = f"{method} {url} failed: {type(error).__name__}"
        logger.error(message)
        raise HTTPException(502, message) from error
    if reply.status_code >= 500:
        message = f"{method} {url} returned {reply.status_code}"
        logger.error(message)
        raise HTTPException(502, message)
    if reply.status_code >= 400:
        raise HTTPException(reply.status_code, reply.json()["detail"])
    return reply.json()
