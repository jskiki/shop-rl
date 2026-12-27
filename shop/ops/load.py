"""压测脚本：匀速下单，模拟真实客流。

    uv run python -m shop.ops.load --rate 20 --duration 60 --seed 42

种子相同，下单的顺序和内容就完全相同，所以两次压测可以直接比较。
"""

import argparse
import asyncio
import math
import random
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx

SKUS = [f"sku-{number:03d}" for number in range(1, 21)]
MAX_QUANTITY = 3
# 比网关的超时（10 秒）长，这样超时也能收到网关的回复
TIMEOUT_SECONDS = 15.0


@dataclass
class Result:
    # 状态码 -> 次数；没收到回复的，记异常的名字
    outcomes: Counter[str] = field(default_factory=Counter)
    latencies: list[float] = field(default_factory=list)
    max_send_delay: float = 0.0

    @property
    def total(self) -> int:
        return self.outcomes.total()

    @property
    def error_rate(self) -> float:
        # 4xx（例如库存不足）是正常的业务拒绝，不算错误
        rejected_or_ok = sum(n for outcome, n in self.outcomes.items() if outcome[0] in "234")
        return 1 - rejected_or_ok / self.total

    def percentile(self, percent: int) -> float:
        ordered = sorted(self.latencies)
        return ordered[math.ceil(len(ordered) * percent / 100) - 1]


def make_orders(seed: int, count: int) -> Iterator[dict[str, str | int]]:
    rng = random.Random(seed)
    for _ in range(count):
        yield {"sku": rng.choice(SKUS), "quantity": rng.randint(1, MAX_QUANTITY)}


async def run(client: httpx.AsyncClient, *, rate: float, duration: float, seed: int) -> Result:
    result = Result()
    loop = asyncio.get_running_loop()

    async def send(order: dict[str, str | int], planned: float) -> None:
        result.max_send_delay = max(result.max_send_delay, loop.time() - planned)
        try:
            reply = await client.post("/orders", json=order)
            outcome = str(reply.status_code)
        except httpx.HTTPError as error:
            outcome = type(error).__name__
        result.outcomes[outcome] += 1
        # 从计划发送的时间算起，发送迟到也算在耗时里
        result.latencies.append(loop.time() - planned)

    start = loop.time()
    async with asyncio.TaskGroup() as tasks:
        for index, order in enumerate(make_orders(seed, round(rate * duration))):
            # 每次都按开始时间推算，误差不会越积越多；也不等上一单的回复，
            # 否则商城一变慢，请求就会跟着变少，看不出真实的影响
            planned = start + index / rate
            await asyncio.sleep(planned - loop.time())
            tasks.create_task(send(order, planned))
    return result


async def load(url: str, rate: float, duration: float, seed: int) -> Result:
    # 不限制同时进行的请求数，否则商城变慢时会在这里排队
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(base_url=url, timeout=TIMEOUT_SECONDS, limits=limits) as client:
        return await run(client, rate=rate, duration=duration, seed=seed)


def positive(text: str) -> float:
    value = float(text)
    if not 0 < value < math.inf:
        raise argparse.ArgumentTypeError("必须大于 0")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description="匀速下单")
    parser.add_argument("--rate", type=positive, default=20, help="每秒下多少单（默认 20）")
    parser.add_argument("--duration", type=positive, default=60, help="持续多少秒（默认 60）")
    parser.add_argument("--seed", type=int, default=42, help="随机种子（默认 42）")
    parser.add_argument("--port", type=int, default=8000, help="网关端口（默认 8000）")
    args = parser.parse_args()
    if round(args.rate * args.duration) < 1:
        parser.error("rate × duration 至少要有 1 单")

    print(f"开始：{time.strftime('%F %T %Z')}，每秒 {args.rate:g} 单，种子 {args.seed}", flush=True)
    result = asyncio.run(load(f"http://127.0.0.1:{args.port}", args.rate, args.duration, args.seed))
    print(f"结束：{time.strftime('%F %T %Z')}，共 {result.total} 单")
    print(f"结果：{dict(result.outcomes.most_common())}")
    print(f"错误率：{result.error_rate:.2%}")
    print(f"耗时：P50 {result.percentile(50):.3f} 秒，P95 {result.percentile(95):.3f} 秒")
    print(f"发送最多迟到：{result.max_send_delay * 1000:.0f} 毫秒")


if __name__ == "__main__":
    main()
