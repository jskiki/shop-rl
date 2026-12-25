"""库存：查询和扣减。数据暂时放在内存里，第 2 步换成 PostgreSQL 和 Redis。"""

from fastapi import HTTPException
from pydantic import BaseModel, Field

from shop.common import SKU_PATTERN, create_app

INITIAL_STOCK = 1_000_000

app = create_app("inventory")

_available = {f"sku-{n:03d}": INITIAL_STOCK for n in range(1, 21)}
_price_cents = {f"sku-{n:03d}": n * 100 for n in range(1, 21)}


class Reservation(BaseModel):
    sku: str = Field(pattern=SKU_PATTERN)
    quantity: int = Field(ge=1)


@app.get("/stock/{sku}")
async def get_stock(sku: str) -> dict[str, str | int]:
    if sku not in _available:
        raise HTTPException(404, "unknown sku")
    return {"sku": sku, "available": _available[sku], "price_cents": _price_cents[sku]}


@app.post("/reservations", status_code=201)
async def reserve(body: Reservation) -> dict[str, str | int]:
    if body.sku not in _available:
        raise HTTPException(404, "unknown sku")
    # 查询和扣减之间可能有别的订单，所以扣减时必须再检查一次
    if _available[body.sku] < body.quantity:
        raise HTTPException(409, "insufficient stock")
    _available[body.sku] -= body.quantity
    return {"sku": body.sku, "available": _available[body.sku]}
