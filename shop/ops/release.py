"""发布脚本：把一个服务切换到指定的提交，并留下发布记录。

    uv run python -m shop.ops.release order HEAD --note "调整下单流程"

回滚就是再发布一次旧版本。没有提交的改动不会被发布。
"""

import argparse
import difflib
import json
import os
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# 网关占用宿主机端口，新旧两个容器不能同时运行，所以不支持
SERVICES = ("order", "inventory", "payment")

RECORD_SQL = """
SET client_min_messages = warning;  -- 表已存在时不提示
CREATE TABLE IF NOT EXISTS releases (
    released_at timestamptz NOT NULL,
    service     text NOT NULL,
    old_version text NOT NULL,
    new_version text NOT NULL,
    note        text NOT NULL,
    diff        text NOT NULL
);
INSERT INTO releases
SELECT released_at, service, old_version, new_version, note, diff
FROM json_populate_record(NULL::releases, $record${record}$record$);
"""


def run(*command: str, stdin: str | None = None, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(
        command,
        cwd=ROOT,
        input=stdin or "",
        env=os.environ | (env or {}),
        stdout=subprocess.PIPE,
        text=True,
    )
    if done.returncode != 0:
        raise SystemExit(f"命令失败：{' '.join(command[:6])} …")
    return done.stdout.strip()


def build_image(version: str) -> None:
    """用某次提交里的代码制作镜像。已经有了就直接用，所以回滚很快。"""
    image = f"shop-rl/shop:{version}"
    if run("docker", "images", "-q", image):
        return
    with tempfile.TemporaryDirectory() as folder:
        archive = f"{folder}/source.tar"
        run("git", "archive", "-o", archive, version, "pyproject.toml", "uv.lock", "shop")
        run("tar", "-xf", archive, "-C", folder)
        run("docker", "build", "-q", "-t", image, "-f", f"{folder}/shop/Dockerfile", folder)


def code_diff(service: str, old: str, new: str) -> str:
    """比较两个容器里实际运行的代码，不包括其他服务的文件。"""
    others = {f"{name}.py" for name in ("gateway", *SERVICES) if name != service}
    versions: list[dict[str, list[str]]] = []
    with tempfile.TemporaryDirectory() as folder:
        for container in (old, new):
            target = Path(folder, container)
            run("docker", "cp", "-q", f"{container}:/srv/shop", str(target))
            versions.append(
                {
                    file.name: file.read_text().splitlines(keepends=True)
                    for file in target.glob("*.py")
                    if file.name not in others
                }
            )
    before, after = versions
    return "".join(
        line
        for name in sorted(before | after)
        for line in difflib.unified_diff(
            before.get(name, []), after.get(name, []), f"a/shop/{name}", f"b/shop/{name}"
        )
    )


def release(project: str, service: str, ref: str, note: str) -> None:
    compose = ("docker", "compose", "-p", project, "-f", "shop/compose.yml")
    version = run("git", "rev-parse", "--short=7", "--verify", f"{ref}^{{commit}}")

    running = run(*compose, "ps", "-q", service).split()
    if len(running) != 1:
        raise SystemExit(f"{project} 的 {service} 应该有 1 个容器在运行，实际有 {len(running)} 个")
    old = running[0]
    old_image = run("docker", "inspect", "-f", "{{.Config.Image}}", old)
    old_version = old_image.rpartition(":")[2]
    if old_version == version:
        raise SystemExit(f"{service} 已经是 {version}")

    build_image(version)

    # 新容器一启动就可能收到请求，所以时间要在启动之前记
    released_at = datetime.now(UTC).isoformat(timespec="seconds")

    # 滚动发布：先多启动一个新版本，健康之后再停掉旧的，期间一直有容器能处理请求
    start_new = ("up", "-d", "--no-deps", "--no-build", "--no-recreate", "--wait")
    try:
        run(
            *compose,
            *start_new,
            "--scale",
            f"{service}=2",
            service,
            env={f"{service.upper()}_VERSION": version},
        )
        (new,) = set(run(*compose, "ps", "-q", service).split()) - {old}

        record = {
            "released_at": released_at,
            "service": service,
            "old_version": old_version,
            "new_version": version,
            "note": note,
            "diff": code_diff(service, old, new),
        }
        # 记录存在这套商城自己的数据库里：多套之间不会混，商城关闭后也不会留下旧记录
        psql = ("exec", "-T", "postgres", "psql", "-q", "-U", "shop", "-v", "ON_ERROR_STOP=1")
        # json.dumps 会把 $ 以外的特殊字符都转义好，$ 也换成转义写法，内容就不会被当成 SQL
        text = json.dumps(record).replace("$", "\\u0024")
        run(*compose, *psql, stdin=RECORD_SQL.replace("{record}", text))
    except SystemExit:
        for container in run(*compose, "ps", "-aq", service).split():
            if container != old:
                run("docker", "rm", "-f", container)
        raise SystemExit(f"{version} 发布失败，{service} 仍然是 {old_version}") from None

    run("docker", "stop", old)
    run("docker", "rm", old)
    print(f"{service}: {old_version} -> {version}")


def main() -> None:
    parser = argparse.ArgumentParser(description="把一个服务切换到指定的提交")
    parser.add_argument("service", choices=SERVICES)
    parser.add_argument("version", help="提交编号、分支名或标签")
    parser.add_argument("--note", required=True, help="发布说明")
    parser.add_argument("--project", default="shop-1", help="哪一套商城（默认 shop-1）")
    args = parser.parse_args()
    release(args.project, args.service, args.version, args.note)


if __name__ == "__main__":
    main()
