"""压测脚本：不启动商城，用假的网关检查。"""

import asyncio
import json
import time
from collections.abc import Callable, Coroutine

import httpx

from shop.ops.load import Result, make_orders, run

Handler = Callable[[httpx.Request], Coroutine[None, None, httpx.Response]]


def _run(handler: Handler, *, rate: float, duration: float, seed: int = 1) -> Result:
    async def main() -> Result:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
            return await run(client, rate=rate, duration=duration, seed=seed)

    return asyncio.run(main())


def test_same_seed_sends_the_same_orders() -> None:
    sent: list[dict[str, object]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(201)

    _run(handler, rate=500, duration=0.1, seed=7)

    assert sent == list(make_orders(7, 50))
    assert sent != list(make_orders(8, 50))
    # 压测时间更长时，前面的部分不变
    assert sent == list(make_orders(7, 80))[:50]


def test_slow_replies_do_not_slow_down_sending() -> None:
    arrivals: list[float] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        arrivals.append(time.monotonic())
        await asyncio.sleep(0.5)
        return httpx.Response(201)

    result = _run(handler, rate=50, duration=0.4)

    # 20 单在 0.38 秒内发完；如果要等回复，需要 10 秒
    assert len(arrivals) == 20
    assert 0.3 < arrivals[-1] - arrivals[0] < 2
    assert result.percentile(50) >= 0.5


def test_error_rate_counts_failures_but_not_rejections() -> None:
    replies = iter([201, 409, 502, None])

    async def handler(request: httpx.Request) -> httpx.Response:
        status = next(replies)
        if status is None:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(status)

    result = _run(handler, rate=100, duration=0.04)

    assert result.outcomes == {"201": 1, "409": 1, "502": 1, "ConnectError": 1}
    assert result.error_rate == 0.5
