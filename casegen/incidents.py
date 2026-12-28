"""制造故障：注入、等告警、恢复、等指标回到正常，可以连续做多次。

    uv run python -m casegen.incidents redis --project shop-1 --times 3

运行期间自动匀速下单。每次的时间打印成表格，可以直接贴进 PR。
"""

import argparse
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx

from casegen.alert import (
    WINDOW_SECONDS,
    grafana_client,
    save_alert,
    wait_for_alert,
    wait_until_normal,
)
from shop.ops.release import ROOT, compose_command, run

ALERT_TIMEOUT_SECONDS = 120
RECOVERY_TIMEOUT_SECONDS = 120


def _set_proxy(project: str, proxy: str, *, enabled: bool) -> None:
    """接通或切断一条连接。已经是想要的状态时什么都不做。"""
    cli = (*compose_command(project), "exec", "-T", "toxiproxy", "/toxiproxy-cli")
    # 命令行只有“切换”，没有“接通”和“切断”，所以要先看现在的状态。
    # 每行的格式：名称、监听地址、上游地址、状态、毒性数量，用制表符隔开
    rows = [line.split("\t") for line in run(*cli, "list").splitlines()]
    states = {row[0]: row[3] == "enabled" for row in rows}
    if states[proxy] != enabled:
        run(*cli, "toggle", proxy)


@contextmanager
def redis_down(project: str) -> Iterator[None]:
    """切断库存服务到 Redis 的连接。"""
    try:
        _set_proxy(project, "redis", enabled=False)
        yield
    finally:
        # 中途报错或按 Ctrl+C 也会恢复
        _set_proxy(project, "redis", enabled=True)


INCIDENTS: dict[str, Callable[[str], AbstractContextManager[None]]] = {
    "redis": redis_down,
}


@contextmanager
def steady_orders(project: str) -> Iterator[None]:
    """在后台一直匀速下单，没有订单就没有指标。"""
    port = run(*compose_command(project), "port", "gateway", "8000").rpartition(":")[2]
    command = [sys.executable, "-m", "shop.ops.load", "--port", port, "--duration", "86400"]
    process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL)
    try:
        yield
    finally:
        process.terminate()
        process.wait()


def run_once(project: str, kind: str, grafana: httpx.Client) -> list[str]:
    """做一次，返回表格里的四个时间。"""
    started = datetime.now(UTC)
    with INCIDENTS[kind](project):
        alert = wait_for_alert(grafana, ALERT_TIMEOUT_SECONDS)
    if alert is None:
        raise SystemExit(f"{ALERT_TIMEOUT_SECONDS} 秒内没有触发告警，已恢复")
    ended = datetime.now(UTC)
    save_alert(alert, Path("data", project, "alert.json"))

    # 指标回到正常之后才算结束，否则下一次的告警可能是这一次留下的
    if not wait_until_normal(grafana, RECOVERY_TIMEOUT_SECONDS):
        raise SystemExit(f"恢复后 {RECOVERY_TIMEOUT_SECONDS} 秒，指标仍然不正常")
    normal = datetime.now(UTC)

    alerted = datetime.fromisoformat(alert["fired_at"])
    return [
        f"{started:%H:%M:%S}",
        f"{alerted:%H:%M:%S}（{(alerted - started).total_seconds():.0f} 秒后）",
        f"{ended:%H:%M:%S}",
        f"{normal:%H:%M:%S}（{(normal - ended).total_seconds():.0f} 秒后）",
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="制造故障并自动恢复")
    parser.add_argument("kind", choices=INCIDENTS)
    parser.add_argument("--project", default="shop-1", help="哪一套商城（默认 shop-1）")
    parser.add_argument("--times", type=int, default=1, help="连续做几次（默认 1）")
    args = parser.parse_args()

    with grafana_client(args.project) as grafana, steady_orders(args.project):
        # 先正常运行一段时间，让最近 30 秒里都是正常数据
        time.sleep(WINDOW_SECONDS)
        if not wait_until_normal(grafana, RECOVERY_TIMEOUT_SECONDS):
            raise SystemExit("注入之前指标就不正常，没有开始")
        print("| 情况 | 次数 | 注入（UTC） | 告警 | 解除 | 指标恢复正常 |")
        print("|---|---|---|---|---|---|", flush=True)
        for number in range(1, args.times + 1):
            times = run_once(args.project, args.kind, grafana)
            print("|", " | ".join([args.kind, str(number), *times]), "|", flush=True)


if __name__ == "__main__":
    main()
