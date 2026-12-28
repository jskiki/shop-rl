"""告警：盯着网关的错误率和 P95 延迟，任何一个超过阈值就写出 alert.json。

    uv run python -m casegen.alert --project shop-1

alert.json 是排查的起点，只写看到的现象，不写原因。
"""

import argparse
import json
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from shop.ops.release import compose_command, run

ERROR_RATE_THRESHOLD = 0.05
P95_THRESHOLD_SECONDS = 0.5
# 只看最近 30 秒：太短会被个别慢请求干扰，太长则故障发生后很久才告警
WINDOW_SECONDS = 30
CHECK_INTERVAL_SECONDS = 5

_REQUESTS = "http_server_request_duration_seconds"
# 没有 5xx 时查不到数据，用 vector(0) 补成 0
ERROR_RATE_QUERY = (
    f'(sum(rate({_REQUESTS}_count{{job="gateway",http_response_status_code=~"5.."}}'
    f"[{WINDOW_SECONDS}s])) or vector(0))"
    f' / sum(rate({_REQUESTS}_count{{job="gateway"}}[{WINDOW_SECONDS}s]))'
)
P95_QUERY = (
    f"histogram_quantile(0.95, sum by (le)"
    f' (rate({_REQUESTS}_bucket{{job="gateway"}}[{WINDOW_SECONDS}s])))'
)


@dataclass(frozen=True)
class Reading:
    error_rate: float
    p95_seconds: float


def grafana_client(project: str) -> httpx.Client:
    """连接某套商城的 Grafana。端口直接问 Docker，不用手动填。"""
    address = run(*compose_command(project), "port", "lgtm", "3000")
    return httpx.Client(base_url=f"http://{address}", timeout=10)


def read_metrics(grafana: httpx.Client) -> Reading | None:
    """读取当前的错误率和 P95。最近没有请求时返回 None。"""
    values: list[float] = []
    for query in (ERROR_RATE_QUERY, P95_QUERY):
        reply = grafana.get(
            "/api/datasources/proxy/uid/prometheus/api/v1/query", params={"query": query}
        )
        result = reply.raise_for_status().json()["data"]["result"]
        if not result:
            return None
        values.append(float(result[0]["value"][1]))
    if any(math.isnan(value) for value in values):
        return None
    return Reading(*values)


def make_alert(reading: Reading, now: datetime) -> dict[str, Any] | None:
    """没有超过阈值时返回 None。"""
    exceeded = []
    if reading.error_rate > ERROR_RATE_THRESHOLD:
        exceeded.append("error_rate")
    if reading.p95_seconds > P95_THRESHOLD_SECONDS:
        exceeded.append("p95_latency")
    if not exceeded:
        return None
    # 两个数值都写上：只看延迟的话，请求很快失败时会以为系统正常
    return {
        "fired_at": now.isoformat(timespec="seconds"),
        "service": "gateway",
        "exceeded": exceeded,
        "error_rate": round(reading.error_rate, 4),
        "error_rate_threshold": ERROR_RATE_THRESHOLD,
        "p95_seconds": round(reading.p95_seconds, 3),
        "p95_seconds_threshold": P95_THRESHOLD_SECONDS,
        "window_seconds": WINDOW_SECONDS,
    }


def wait_for_alert(grafana: httpx.Client, timeout: float) -> dict[str, Any] | None:
    """每 5 秒检查一次，直到触发告警；超时返回 None。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reading = read_metrics(grafana)
        alert = reading and make_alert(reading, datetime.now(UTC))
        if alert:
            return alert
        time.sleep(CHECK_INTERVAL_SECONDS)
    return None


def wait_until_normal(grafana: httpx.Client, timeout: float) -> bool:
    """每 5 秒检查一次，直到两个指标都回到阈值以下；超时返回 False。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reading = read_metrics(grafana)
        # 查不到数据不等于正常，要继续等
        if reading and make_alert(reading, datetime.now(UTC)) is None:
            return True
        time.sleep(CHECK_INTERVAL_SECONDS)
    return False


def save_alert(alert: dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(alert, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="等待告警，触发后写出 alert.json")
    parser.add_argument("--project", default="shop-1", help="哪一套商城（默认 shop-1）")
    parser.add_argument("--timeout", type=float, default=120, help="最多等多少秒（默认 120）")
    parser.add_argument("--output", type=Path, help="默认 data/<商城>/alert.json")
    args = parser.parse_args()
    output: Path = args.output or Path("data", args.project, "alert.json")

    with grafana_client(args.project) as grafana:
        alert = wait_for_alert(grafana, args.timeout)
    if alert is None:
        raise SystemExit(f"{args.timeout:g} 秒内没有触发告警")
    save_alert(alert, output)
    print(f"已触发告警，写入 {output}")


if __name__ == "__main__":
    main()
