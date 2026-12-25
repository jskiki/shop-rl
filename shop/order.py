"""订单：查库存、扣库存、付款，三步都成功才算下单成功。"""

import os
import uuid
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from shop.common import SKU_PATTERN, call, create_app

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:8000")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://payment:8000")

app = create_app("order")


class OrderRequest(BaseModel):
    sku: str = Field(pattern=SKU_PATTERN)
    quantity: int = Field(ge=1, le=10)


@app.post("/orders", status_code=201)
async def create_order(body: OrderRequest, request: Request) -> dict[str, Any]:
    order_id = str(uuid.uuid4())

    stock = await call(request, "GET", f"{INVENTORY_URL}/stock/{body.sku}")
    if stock["available"] < body.quantity:
        raise HTTPException(409, "insufficient stock")

    await call(request, "POST", f"{INVENTORY_URL}/reservations", json=body.model_dump())

    amount_cents = stock["price_cents"] * body.quantity
    payment = await call(
        request,
        "POST",
        f"{PAYMENT_URL}/payments",
        json={"order_id": order_id, "amount_cents": amount_cents},
    )
    return {
        "order_id": order_id,
        "payment_id": payment["payment_id"],
        "amount_cents": amount_cents,
    }
