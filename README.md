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

## 约定

- `core` 不得引用其他顶层目录，由 import-linter 强制检查。
- 新增顶层目录时，同步更新 `pyproject.toml` 里的 pyright 和 import-linter 列表。
- Docker 端口映射一律写成 `127.0.0.1:端口:端口`。
- 架构决策记录放在 `docs/adr`。
