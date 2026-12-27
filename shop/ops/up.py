"""启动脚本：用某次提交的代码启动一套商城。

    uv run python -m shop.ops.up
    uv run python -m shop.ops.up --project shop-2 --gateway-port 8100 --grafana-port 3100

初始版本就是真实的提交编号，所以第一次发布之后也能回滚。没有提交的改动不会包含在内。
关闭：docker compose -p shop-1 -f shop/compose.yml down
"""

import argparse

from shop.ops.release import build_image, compose_command, resolve_version, run


def up(project: str, ref: str, gateway_port: int, grafana_port: int) -> None:
    compose = compose_command(project)
    if run(*compose, "ps", "-aq"):
        # 重新启动会绕过发布脚本换掉版本，发布记录就和实际不一致了
        raise SystemExit(f"{project} 已经存在。切换版本请用 shop.ops.release，重来请先关闭")

    version = resolve_version(ref)
    build_image(version)
    env = {
        "SHOP_VERSION": version,
        "GATEWAY_PORT": str(gateway_port),
        "GRAFANA_PORT": str(grafana_port),
    }
    run(*compose, "up", "-d", "--wait", env=env)
    print(f"{project} 已启动，版本 {version}")
    print(f"网关 http://127.0.0.1:{gateway_port}，Grafana http://127.0.0.1:{grafana_port}")


def main() -> None:
    parser = argparse.ArgumentParser(description="用某次提交的代码启动一套商城")
    parser.add_argument("version", nargs="?", default="HEAD", help="提交编号（默认最新一次提交）")
    parser.add_argument("--project", default="shop-1", help="这套商城的名字（默认 shop-1）")
    parser.add_argument("--gateway-port", type=int, default=8000, help="网关端口（默认 8000）")
    parser.add_argument("--grafana-port", type=int, default=3000, help="Grafana 端口（默认 3000）")
    args = parser.parse_args()
    up(args.project, args.version, args.gateway_port, args.grafana_port)


if __name__ == "__main__":
    main()
