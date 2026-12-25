"""在一个进程里把四个服务连起来，不需要启动 Docker。"""

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from shop import gateway, inventory, order, payment


def _connect(app: FastAPI, **downstreams: FastAPI) -> None:
    """把 http://<服务名> 的请求直接交给对应的应用；没列出的服务一律连不上。"""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    app.state.http = httpx.AsyncClient(
        transport=httpx.MockTransport(refuse),
        mounts={f"http://{name}": httpx.ASGITransport(app=a) for name, a in downstreams.items()},
    )


@pytest.fixture(autouse=True)
def shop(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(inventory, "_available", {"sku-001": 5, "sku-002": 0})
    _connect(gateway.app, order=order.app)
    _connect(order.app, inventory=inventory.app, payment=payment.app)
    yield


def _place_order(body: dict[str, Any]) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=gateway.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
            return await client.post("/orders", json=body)

    return asyncio.run(send())


def test_order_goes_through_all_services_and_reduces_stock() -> None:
    reply = _place_order({"sku": "sku-001", "quantity": 2})

    assert reply.status_code == 201
    assert reply.json()["amount_cents"] == 200
    assert reply.json()["payment_id"]
    assert inventory._available["sku-001"] == 3


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"sku": "sku-002", "quantity": 1}, 409),  # 没有库存
        ({"sku": "sku-999", "quantity": 1}, 404),  # 商品不存在
        ({"sku": "sku-001", "quantity": 0}, 422),  # 数量不合法
        ({"sku": "../payments", "quantity": 1}, 422),  # 商品编号不合法
    ],
)
def test_rejected_orders_keep_their_status_code(body: dict[str, Any], status: int) -> None:
    assert _place_order(body).status_code == status


def test_unreachable_payment_is_reported_as_502() -> None:
    _connect(order.app, inventory=inventory.app)

    assert _place_order({"sku": "sku-001", "quantity": 1}).status_code == 502
