"""制造故障和误报：注入、等告警、恢复、等指标回到正常，可以连续做多次。

    uv run python -m casegen.incidents redis --times 3
    uv run python -m casegen.incidents redis --hold 130    # 告警后再持续 130 秒
    uv run python -m casegen.incidents spike --times 3     # 误报：短暂变慢，自己恢复

运行期间自动匀速下单。每次的时间打印成表格，可以直接贴进 PR。
"""

import argparse
import signal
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

# 误报的尖峰持续多久。不管有没有告警，到时间就自己结束
SPIKE_SECONDS = 25
# 支付变慢 0.7 到 1.3 秒：超过告警阈值，又低于订单的 2 秒超时，所以只变慢、不报错
SPIKE_LATENCY_MS = 1000
SPIKE_JITTER_MS = 300


def _toxiproxy(project: str, *arguments: str) -> str:
    cli = (*compose_command(project), "exec", "-T", "toxiproxy", "/toxiproxy-cli")
    return run(*cli, *arguments)


def _connections(project: str) -> dict[str, bool]:
    """每条连接是否接通。"""
    # 每行的格式：名称、监听地址、上游地址、状态、干扰数量，用制表符隔开
    rows = [line.split("\t") for line in _toxiproxy(project, "list").splitlines()]
    return {row[0]: row[3] == "enabled" for row in rows}


def _set_connection(project: str, name: str, *, enabled: bool) -> None:
    """接通或切断一条连接。命令行只有“切换”，所以要先看现在的状态。"""
    if _connections(project)[name] != enabled:
        _toxiproxy(project, "toggle", name)


def restore_connections(project: str) -> None:
    """接通所有连接，去掉所有延迟。上一次被强制结束时，可能没来得及恢复。"""
    for name in _connections(project):
        _set_connection(project, name, enabled=True)
        for line in _toxiproxy(project, "inspect", name).splitlines():
            toxic, separator, _ = line.partition("\ttype=")
            if separator:
                _toxiproxy(project, "toxic", "remove", "-n", toxic, name)


@contextmanager
def redis_down(project: str) -> Iterator[None]:
    """切断库存服务到 Redis 的连接。"""
    try:
        _set_connection(project, "redis", enabled=False)
        yield
    finally:
        # 中途报错或按 Ctrl+C 也会恢复
        restore_connections(project)


@contextmanager
def slow_payment(project: str) -> Iterator[None]:
    """让支付的回复变慢，但不报错。"""
    latency = ("-t", "latency", "-a", f"latency={SPIKE_LATENCY_MS}")
    jitter = ("-a", f"jitter={SPIKE_JITTER_MS}")
    try:
        _toxiproxy(project, "toxic", "add", *latency, *jitter, "payment")
        yield
    finally:
        restore_connections(project)


INCIDENTS: dict[str, Callable[[str], AbstractContextManager[None]]] = {
    "redis": redis_down,
    "spike": slow_payment,
}


@contextmanager
def steady_orders(project: str, max_seconds: float) -> Iterator[None]:
    """在后台一直匀速下单，没有订单就没有指标。"""
    port = run(*compose_command(project), "port", "gateway", "8000").rpartition(":")[2]
    # 正常情况下由下面的 terminate 结束；最长时间是为了在本脚本被强制结束后，它也会自己停下
    options = ["--port", port, "--duration", str(max_seconds)]
    command = [sys.executable, "-m", "shop.ops.load", *options]
    process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL)
    try:
        yield
    finally:
        process.terminate()
        process.wait()


def run_once(project: str, kind: str, hold: float, grafana: httpx.Client) -> list[str]:
    """做一次，返回表格里的四个时间。"""
    restore_connections(project)
    # 先正常运行一段时间，让告警看的最近 30 秒里都是正常数据
    time.sleep(WINDOW_SECONDS)
    if not wait_until_normal(grafana, RECOVERY_TIMEOUT_SECONDS):
        raise SystemExit("注入之前指标就不正常，没有开始")

    started = datetime.now(UTC)
    with INCIDENTS[kind](project):
        if kind == "spike":
            # 误报按自己的时间结束，和告警无关
            alert = wait_for_alert(grafana, SPIKE_SECONDS)
            time.sleep(max(0, SPIKE_SECONDS - (datetime.now(UTC) - started).total_seconds()))
        else:
            alert = wait_for_alert(grafana, ALERT_TIMEOUT_SECONDS)
            if alert:
                time.sleep(hold)
    if alert is None:
        raise SystemExit("没有触发告警，已恢复")
    ended = datetime.now(UTC)
    save_alert(alert, Path("data", project, "alert.json"))

    if not wait_until_normal(grafana, RECOVERY_TIMEOUT_SECONDS):
        raise SystemExit(f"恢复后 {RECOVERY_TIMEOUT_SECONDS} 秒，指标仍然不正常")
    normal = datetime.now(UTC)

    alerted = datetime.fromisoformat(alert["fired_at"])
    return [
        f"{started:%H:%M:%S}",
        f"{alerted:%H:%M:%S}（{(alerted - started).total_seconds():.0f} 秒后）",
        f"{ended:%H:%M:%S}（共持续 {(ended - started).total_seconds():.0f} 秒）",
        f"{normal:%H:%M:%S}（告警后 {(normal - alerted).total_seconds():.0f} 秒）",
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="制造故障或误报，并自动恢复")
    parser.add_argument("kind", choices=INCIDENTS)
    parser.add_argument("--project", default="shop-1", help="哪一套商城（默认 shop-1）")
    parser.add_argument("--times", type=int, default=1, help="连续做几次（默认 1）")
    parser.add_argument("--hold", type=float, default=0, help="告警后再持续多少秒（默认 0）")
    args = parser.parse_args()
    if args.kind == "spike" and args.hold:
        parser.error(f"误报固定持续 {SPIKE_SECONDS} 秒，不能用 --hold")

    # SSH 断线或被 kill 时按正常退出处理，这样会执行恢复（kill -9 除外）
    for name in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(name, lambda *_: sys.exit("被中断"))

    longest = WINDOW_SECONDS + ALERT_TIMEOUT_SECONDS + args.hold + 2 * RECOVERY_TIMEOUT_SECONDS
    with grafana_client(args.project) as grafana, steady_orders(args.project, args.times * longest):
        print("| 情况 | 次数 | 注入（UTC） | 告警 | 解除 | 指标恢复正常 |")
        print("|---|---|---|---|---|---|", flush=True)
        for number in range(1, args.times + 1):
            times = run_once(args.project, args.kind, args.hold, grafana)
            print("|", " | ".join([args.kind, str(number), *times]), "|", flush=True)


if __name__ == "__main__":
    main()
