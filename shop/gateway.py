"""网关：商城唯一对外的入口，把下单请求转给订单服务。"""

import os
from typing import Any

from fastapi import Request
from pydantic import BaseModel, Field

from shop.common import SKU_PATTERN, call, create_app

ORDER_URL = os.getenv("ORDER_URL", "http://order:8000")

# 订单要依次调用下游 3 次，每次最多等 2 秒。网关必须等得更久，
# 否则网关先放弃，客户看到失败，订单却可能随后付款成功
app = create_app("gateway", downstream_timeout=10.0)


class OrderRequest(BaseModel):
    sku: str = Field(pattern=SKU_PATTERN)
    quantity: int = Field(ge=1, le=10)


@app.post("/orders", status_code=201)
async def create_order(body: OrderRequest, request: Request) -> Any:
    return await call(request, "POST", f"{ORDER_URL}/orders", json=body.model_dump())
