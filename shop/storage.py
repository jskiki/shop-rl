"""PostgreSQL 和 Redis 的连接。地址从环境变量读取。"""

import os

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

type Database = AsyncConnectionPool[AsyncConnection[DictRow]]


# 连接池
def postgres_pool() -> Database:
    return AsyncConnectionPool(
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
