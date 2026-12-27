"""四个服务在一个进程里连起来，PostgreSQL 和 Redis 用 Docker 启动真实的。"""

import asyncio
import os
import subprocess
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from redis import Redis

from shop import gateway, inventory, order, payment

COMPOSE_FILE = Path(__file__).parent.parent / "shop" / "compose.yml"
SERVICES = {
    "gateway": gateway.app,
    "order": order.app,
    "inventory": inventory.app,
    "payment": payment.app,
}


def _run(*command: str) -> str:
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture(scope="module")
def storage() -> Iterator[tuple[psycopg.Connection, Redis]]:
    # 项目名带进程号，不会碰到正在运行的商城
    compose = ("docker", "compose", "-p", f"shop-test-{os.getpid()}", "-f", str(COMPOSE_FILE))

    def address(service: str) -> str:
        # 不开放端口，直接用容器在 Docker 网络里的 IP（只在 Linux 上可行）
        container = _run(*compose, "ps", "-q", service)
        template = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
        return _run("docker", "inspect", "-f", template, container)

    try:
        _run(*compose, "up", "-d", "--wait", "postgres", "redis")
        os.environ["DATABASE_URL"] = f"postgresql://shop:shop@{address('postgres')}:5432/shop"
        os.environ["REDIS_URL"] = f"redis://{address('redis')}:6379/0"
        with (
            psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db,
            Redis.from_url(os.environ["REDIS_URL"]) as cache,
        ):
            yield db, cache
    finally:
        _run(*compose, "down", "-t", "1")


@pytest.fixture(autouse=True)
def db(storage: tuple[psycopg.Connection, Redis]) -> psycopg.Connection:
    """每个测试开始前恢复数据：sku-001 剩 5 件，sku-002 没有库存。"""
    db, cache = storage
    db.execute("TRUNCATE orders")
    db.execute("UPDATE stock SET available = CASE sku WHEN 'sku-001' THEN 5 ELSE 0 END")
    cache.flushall()
    return db


def _available(db: psycopg.Connection, sku: str) -> int:
    row = db.execute("SELECT available FROM stock WHERE sku = %s", (sku,)).fetchone()
    assert row is not None
    return row[0]


def _order_statuses(db: psycopg.Connection) -> list[str]:
    return [row[0] for row in db.execute("SELECT status FROM orders")]


@asynccontextmanager
async def _running_shop(down: str = "") -> AsyncIterator[httpx.AsyncClient]:
    """启动四个服务，返回访问网关的客户端。down 指定的服务连不上。"""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def transport(app: FastAPI) -> httpx.ASGITransport:
        # 服务内部出错时返回 500，和真实部署一样，而不是把异常抛给测试
        return httpx.ASGITransport(app=app, raise_app_exceptions=False)

    async with AsyncExitStack() as stack:
        for app in SERVICES.values():
            await stack.enter_async_context(app.router.lifespan_context(app))
        network = httpx.AsyncClient(
            transport=httpx.MockTransport(refuse),
            mounts={f"http://{n}": transport(a) for n, a in SERVICES.items() if n != down},
        )
        for app in SERVICES.values():
            app.state.http = network
        client = httpx.AsyncClient(transport=transport(gateway.app), base_url="http://gateway")
        yield await stack.enter_async_context(client)


def _place_orders(*bodies: dict[str, Any], down: str = "") -> list[httpx.Response]:
    """同时下多个订单。"""

    async def send() -> list[httpx.Response]:
        async with _running_shop(down) as client:
            return await asyncio.gather(*(client.post("/orders", json=body) for body in bodies))

    return asyncio.run(send())


def test_order_reduces_stock_and_is_saved_as_paid(db: psycopg.Connection) -> None:
    [reply] = _place_orders({"sku": "sku-001", "quantity": 2})

    assert reply.status_code == 201
    assert reply.json()["amount_cents"] == 200
    assert _available(db, "sku-001") == 3
    assert _order_statuses(db) == ["paid"]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"sku": "sku-002", "quantity": 1}, 409),  # 没有库存
        ({"sku": "sku-999", "quantity": 1}, 404),  # 商品不存在
        ({"sku": "sku-001", "quantity": 0}, 422),  # 数量不合法
        ({"sku": "../payments", "quantity": 1}, 422),  # 商品编号不合法
    ],
)
def test_rejected_orders_change_nothing(
    db: psycopg.Connection, body: dict[str, Any], status: int
) -> None:
    [reply] = _place_orders(body)

    assert reply.status_code == status
    assert _available(db, "sku-001") == 5
    assert _order_statuses(db) == []


def test_concurrent_orders_never_oversell(db: psycopg.Connection) -> None:
    replies = _place_orders(*[{"sku": "sku-001", "quantity": 1}] * 20)

    codes = [reply.status_code for reply in replies]
    assert (codes.count(201), codes.count(409)) == (5, 15)
    assert _available(db, "sku-001") == 0


def test_second_stock_query_is_served_from_cache(
    db: psycopg.Connection, storage: tuple[psycopg.Connection, Redis]
) -> None:
    async def query_twice() -> tuple[Any, Any]:
        async with _running_shop():
            http: httpx.AsyncClient = inventory.app.state.http
            first = await http.get("http://inventory/stock/sku-001")
            db.execute("UPDATE stock SET available = 4 WHERE sku = 'sku-001'")
            second = await http.get("http://inventory/stock/sku-001")
            return first.json(), second.json()

    first, second = asyncio.run(query_twice())

    assert first == second == {"sku": "sku-001", "available": 5, "price_cents": 100}
    assert 0 < storage[1].pttl("stock:sku-001") <= inventory.CACHE_SECONDS * 1000  # type: ignore[operator]


def test_payment_failure_leaves_a_pending_order(db: psycopg.Connection) -> None:
    [reply] = _place_orders({"sku": "sku-001", "quantity": 1}, down="payment")

    assert reply.status_code == 502
    assert _order_statuses(db) == ["pending"]


def test_gateway_waits_longer_than_all_order_calls_together() -> None:
    async def read_timeout(app: FastAPI) -> float:
        async with app.router.lifespan_context(app):
            return app.state.http.timeout.read

    # 订单依次调用：查库存、扣库存、付款
    assert asyncio.run(read_timeout(gateway.app)) > 3 * asyncio.run(read_timeout(order.app))


def test_order_fails_and_logs_errors_when_redis_is_unreachable(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")

    [reply] = _place_orders({"sku": "sku-001", "quantity": 1})

    assert reply.status_code == 502
    assert _available(db, "sku-001") == 5
    # 从出错的地方开始，每一层都留下一条错误日志
    messages = [r.getMessage() for r in caplog.records if r.name == "shop"]
    assert messages[0].startswith("GET /stock/sku-001 raised ConnectionError")
    assert messages[1:] == [
        "GET http://inventory:8000/stock/sku-001 returned 500",
        "POST http://order:8000/orders returned 502",
    ]
