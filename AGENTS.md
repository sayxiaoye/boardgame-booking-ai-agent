# AGENTS.md

> 本仓库的入口卡：只说「去哪看」和「会踩的坑」。命令 / 分层 / 目录结构以 `README.md` 为准；任务只在 `docs/todo.md`。

## 开工先读
- 待办（唯一来源）：`docs/todo.md`
- 判断过不做 / 已知取舍：`docs/decisions.md`
- 动「猜用户意思」的判断点前：`docs/judgment-map.md`
- 已完成记录：`docs/done.md`

## 命令
- 测试：`python -m pytest tests/ -q`（venv：`.venv/Scripts/python.exe`）
- 冒烟：`pytest -m smoke`（真模型 + 真库，慢）
- 架构 / 分层守卫：`tests/test_architecture.py` —— 守卫红了改实现，不要放宽守卫

## 这个仓库的坑
- **行尾混杂**：部分文件 CRLF、部分 LF。看真实改动用 `git diff --ignore-cr-at-eol`；改已有文件按原文件行尾写回。
- **本地只跑单 worker**：所有服务共用进程级 engine + SQLite（`db/shared_router`）。
- Windows 上别加 `--reload`（原因与替代见 README「快速开始」）。
