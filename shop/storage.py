"""PostgreSQL 和 Redis 的连接。地址从环境变量读取。"""

import os
from collections.abc import Iterable

from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

type Database = AsyncConnectionPool[AsyncConnection[DictRow]]


# 连接池
def postgres_pool() -> Database:
    pool = AsyncConnectionPool(
        os.environ["DATABASE_URL"],
        connection_class=AsyncConnection[DictRow],
        # 每条 SQL 自己就是一个事务，不需要手动提交
        kwargs={"autocommit": True, "row_factory": dict_row},
        min_size=2,
        max_size=10,
        # 等不到空闲连接就报错。要小于上游 2 秒的超时，否则上游只会看到“超时”
        timeout=1.0,
        open=False,
    )

    def connections(_: CallbackOptions) -> Iterable[Observation]:
        stats = pool.get_stats()
        idle = stats["pool_available"]
        yield Observation(stats["pool_size"] - idle, {"state": "used"})
        yield Observation(idle, {"state": "idle"})
        yield Observation(stats["pool_max"], {"state": "max"})

    # 每次上报指标时调用一次，记录连接池用了多少
    metrics.get_meter("shop").create_observable_gauge("db_pool_connections", [connections])
    return pool


# Redis客户端
def redis_client() -> Redis:
    return Redis.from_url(
        os.environ["REDIS_URL"],
        decode_responses=True,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        # 默认会反复重试并等待好几秒；这里只立即重试一次，用来替换已断开的旧连接
        retry=Retry(NoBackoff(), 1),
    )
