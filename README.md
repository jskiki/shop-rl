# shop-rl

## 开始使用

克隆后执行一次，安装依赖并启用提交前检查：

```bash
uv sync && uv run pre-commit install
```

手动运行全部检查：

```bash
uv run pre-commit run --all-files
```

检查包括 ruff、pyright、import-linter、pytest 和 gitleaks，GitHub Actions 会再跑一遍。

## 商城

用最新一次提交启动一套（没有提交的改动不会包含在内）：

```bash
uv run python -m shop.ops.up
```

同时再启动一套，换一个名字和两个端口：

```bash
uv run python -m shop.ops.up --project shop-2 --gateway-port 8100 --grafana-port 3100
```

关闭（数据会清空）：

```bash
docker compose -p shop-1 -f shop/compose.yml down
```

匀速下单（种子相同，下单的顺序和内容就相同）：

```bash
uv run python -m shop.ops.load --rate 20 --duration 60 --seed 42
```

把订单服务切换到某次提交，并留下发布记录（回滚就是再发布一次旧版本）：

```bash
uv run python -m shop.ops.release order HEAD --note "调整下单流程"
```

查看发布记录：

```bash
docker compose -f shop/compose.yml exec postgres psql -U shop -x -c "SELECT * FROM releases"
```

## 约定

- `core` 不得引用其他顶层目录，也不得引用 langgraph、verl、trl，由 import-linter 强制检查（[原因](docs/adr/0001-core-no-frameworks.md)）。
- 案例数据放 `data/`，模型权重放 `models/` 或 `checkpoints/`，训练输出放 `outputs/` 或 `runs/`，这些目录不提交。
- 新增顶层目录时，同步更新 `pyproject.toml` 里的 pyright 和 import-linter 列表。
- Docker 端口映射一律写成 `127.0.0.1:端口:端口`。
- 架构决策记录放在 `docs/adr`。
