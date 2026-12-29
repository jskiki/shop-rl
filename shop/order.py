"""订单：查库存、扣库存、付款，三步都成功才算下单成功。

付款前先存一条 pending 订单，付款成功后改成 paid。
付款失败时不退回库存，这是有意的简化；留下的 pending 订单能说明少掉的库存去了哪里。
"""

import os
import uuid
from bisect import bisect_right
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from shop.common import SKU_PATTERN, call, create_app
from shop.storage import Database
from shop.telemetry import logger

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:8000")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://payment:8000")

# 按单价分档优惠：单价（分）达到下一档的起点，就用下一档的比例
DISCOUNT_TIER_STARTS = (600, 1100, 1700)
DISCOUNT_PERCENTS = (0, 3, 5)

app = create_app("order", postgres=True)


class OrderRequest(BaseModel):
    sku: str = Field(pattern=SKU_PATTERN)
    quantity: int = Field(ge=1, le=10)


def discounted_amount(price_cents: int, quantity: int) -> int:
    percent = DISCOUNT_PERCENTS[bisect_right(DISCOUNT_TIER_STARTS, price_cents)]
    return price_cents * quantity * (100 - percent) // 100


@app.post("/orders", status_code=201)
async def create_order(body: OrderRequest, request: Request) -> dict[str, Any]:
    # 1.生成订单id
    db: Database = request.app.state.db
    order_id = str(uuid.uuid4())
    # 2.查询库存
    stock = await call(request, "GET", f"{INVENTORY_URL}/stock/{body.sku}")
    if stock["available"] < body.quantity:
        raise HTTPException(409, "insufficient stock")
    # 3.扣减库存
    await call(request, "POST", f"{INVENTORY_URL}/reservations", json=body.model_dump())
    # 4.创建pending订单
    amount_cents = discounted_amount(stock["price_cents"], body.quantity)
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO orders (order_id, sku, quantity, amount_cents, status)"
            " VALUES (%s, %s, %s, %s, 'pending')",
            (order_id, body.sku, body.quantity, amount_cents),
        )

    # 5.调用支付服务（付款要等外部渠道，这段时间不占用数据库连接）
    payment = await call(
        request,
        "POST",
        f"{PAYMENT_URL}/payments",
        json={"order_id": order_id, "amount_cents": amount_cents},
    )
    async with db.connection() as conn:
        await conn.execute("UPDATE orders SET status = 'paid' WHERE order_id = %s", (order_id,))
    logger.info("order placed: sku=%s quantity=%d", body.sku, body.quantity)
    return {
        "order_id": order_id,
        "payment_id": payment["payment_id"],
        "amount_cents": amount_cents,
    }
