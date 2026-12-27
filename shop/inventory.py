"""库存：查询先走 Redis，扣减直接改 PostgreSQL。"""

import json
from typing import Any

from fastapi import HTTPException, Request
from opentelemetry import metrics
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from shop.common import SKU_PATTERN, create_app
from shop.storage import Database

# 缓存最多落后这么久。落后没有关系，扣减时以 PostgreSQL 为准
CACHE_SECONDS = 10

app = create_app("inventory", postgres=True, redis=True)

# 命中率 = result 为 hit 的次数 / 总次数
_cache_lookups = metrics.get_meter("shop").create_counter("stock_cache_lookups")


class Reservation(BaseModel):
    sku: str = Field(pattern=SKU_PATTERN)
    quantity: int = Field(ge=1)


@app.get("/stock/{sku}")
async def get_stock(sku: str, request: Request) -> dict[str, Any]:
    cache: Redis = request.app.state.redis
    cached = await cache.get(f"stock:{sku}")
    _cache_lookups.add(1, {"result": "miss" if cached is None else "hit"})
    if cached is not None:
        return json.loads(cached)

    db: Database = request.app.state.db
    async with db.connection() as conn:
        cursor = await conn.execute(
            "SELECT sku, available, price_cents FROM stock WHERE sku = %s", (sku,)
        )
        stock = await cursor.fetchone()
    if stock is None:
        raise HTTPException(404, "unknown sku")
    await cache.set(f"stock:{sku}", json.dumps(stock), ex=CACHE_SECONDS)
    return stock


@app.post("/reservations", status_code=201)
async def reserve(body: Reservation, request: Request) -> dict[str, Any]:
    db: Database = request.app.state.db
    async with db.connection() as conn:
        # 检查和扣减写在同一条 SQL 里，两个订单同时抢最后一件也不会超卖
        cursor = await conn.execute(
            "UPDATE stock SET available = available - %(quantity)s"
            " WHERE sku = %(sku)s AND available >= %(quantity)s"
            " RETURNING sku, available",
            body.model_dump(),
        )
        stock = await cursor.fetchone()
    if stock is None:
        raise HTTPException(409, "insufficient stock")
    return stock
