"""支付：模拟外部支付渠道，总是成功。"""

import uuid

from pydantic import BaseModel, Field

from shop.common import create_app

app = create_app("payment")


class PaymentRequest(BaseModel):
    order_id: str
    amount_cents: int = Field(ge=1)


@app.post("/payments", status_code=201)
async def pay(body: PaymentRequest) -> dict[str, str]:
    return {"payment_id": str(uuid.uuid4()), "order_id": body.order_id}
