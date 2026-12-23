# 待办清单

> **唯一来源**：上下文压缩会丢对话，不会丢文件。开工前先读，做完同步改状态。
>
> 约定：
> 1. **本文件只放未完成**。一条 = `- [ ]` + ID + 一句话标题；说明压成至多 3 行固定字段：
>    `· 现状：` `· 验收：` `· 代价/触发：`（没有就省掉那一行）。验收必须是能检验的句子。
> 2. **编号 = 登记时刻**：`YYYY/MM/DD_HH:MM:SS`（如 `2026/12/16_15:17:40`）——按时间排序、天然唯一；
>    同一秒内连写多条，**秒数依次 +1**。聊天里说"做 2026/12/16_15:17:40"（嫌长可只说 `做 15:17:40`）。
>    历史上已完成条目的 `#NN` 与 `2026/12/16_10:08:18` 两种旧编号**保留不动**（历史不重写）。
> 3. 完成一项 → 改成 `- [x]`、补日期，**整条剪到 `docs/done.md`**（本文件不留已完成）；
> 4. **不写进本文件的东西**：判断过不做 / 已知取舍 → `docs/decisions.md`；
>    语义判断点 → `docs/judgment-map.md`；完成报告 → `docs/done.md` / `docs/postmortem.md`；
> 5. 回复结尾列的待办必须和这里一致，不一致以本文件为准；
> 6. 拿不准某个东西该放哪个目录 → 查 README 分层表与 `tests/test_architecture.py`。

**状态**：未完成 **1 项** · 已完成 **104 项**（见 `docs/done.md`）· 最后刷新 2026-12-22

---

## 待办（按登记时间排序，ID = 登记时刻）

- [ ] **2026/12/21_17:54:07 · 部署上线（单机 VPS + Docker Compose 主线）**
  · 现状：阶段 1 本机 Docker Desktop 容器化与阶段 2 公网最小安全改造已落地并验证（`Dockerfile` / `compose.yaml` / `config/security.py` / `web/rate_limit.py` / `tools/backup_data.py`）；阶段 3 VPS + Caddy 未开始，仓库仍无 `Caddyfile` 与生产 compose override。
  · 验收：`docker compose config` 通过；镜像构建后单 worker 启动，`/health` 返回 `{"ok": true}`（无指纹）；HTTPS 经 Caddy 可用且 SSE 不缓冲；数据卷重启后用户/会话/预约/checkpoint 保留；备份恢复演练通过；公网安全项测试通过。
  · 代价/触发：单实例单 worker，不能横向扩容；需要 VPS、域名与模型额度；重启/升级会短暂中断在途流式请求。

---

## 已完成 / 决策 / 判断点 去哪看

- 已完成记录（104 条）：`docs/done.md`
- 判断过不做 / 已知取舍：`docs/decisions.md`
- 语义判断点：`docs/judgment-map.md`
