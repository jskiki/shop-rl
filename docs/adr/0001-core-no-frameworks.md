# 0001：`core` 不依赖任何框架

- 状态：已采纳
- 日期：2026-12-25

## 背景

`core` 会被训练、评测和应用共同使用。训练框架（verl、trl）和应用框架（langgraph）依赖多、升级快，彼此的依赖版本也可能冲突。

## 决定

`core` 不引用任何训练或应用框架，也不引用本仓库的其他顶层目录。需要用框架时，在 `train` 或 `app` 里写适配代码，由它们调用 `core`。

import-linter 在提交前和 GitHub Actions 中检查这条规则，目前禁止 langgraph、verl 和 trl。引入新框架时，把它加进 `pyproject.toml` 的 `forbidden_modules`。

## 影响

- 好处：更换或升级框架时不用改 `core`；测试 `core` 不需要安装框架；训练和应用使用同一套逻辑。
- 代价：`train` 和 `app` 里要多写一层数据转换。
