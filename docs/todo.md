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

**状态**：未完成 **7 项** · 已完成 **91 项**（见 `docs/done.md`）· 最后刷新 2026-12-16

---

## 待办（按登记时间排序，ID = 登记时刻）

- [ ] `2026/12/16_15:17:40` **`tests/test_personal_activity.py` 会写开发库**
      · 现状：用真实 app + 默认 DSN 跑 `/chat/stream`，落单写进 `data/boardgame_booking.db`；目前靠 `finally` 里的 `_cleanup` 删（已补上 `bookings`）。根因是"测试没指向临时库"。
      · 验收：该测试不碰 `data/boardgame_booking.db`（计划：conftest 在 import app 前把 `DATA_DIR`/`DATABASE_URL` 指到会话临时目录，删掉测试里的 `_cleanup`）。
      · 代价：给 DSN 加环境变量或依赖注入，改动不小。

- [ ] `2026/12/16_15:17:41` **预约成功文案用了机器时间**
      · 现状：`已为您预约《卡卡颂》…2026-12-05 15:00`。事实层已用 `format_display`（"明天 15:00"），`message_builder` 的成功消息还在拼 `YYYY-MM-DD HH:MM`。
      · 验收：成功消息显示「明天 15:00」，且该文案不再有 `YYYY-MM-DD HH:MM` 拼装。
      · 代价：纯遗漏，改文案 + 断言即可。

- [ ] `2026/12/16_21:13:06` **token 级流式（实验）：回复从「节点级」变「逐字」**
      · 现状：`api/chat_handler_graph.py` 用 `astream(stream_mode="values")`，每个节点跑完才发一段；LLM 调用是 `ainvoke`，首字延迟 = 第一段完整耗时。
      · 验收：同一轮里前端能收到逐字增长的回复文本；34 条对话评估与单测全过（或有记录的差异）。
      · 代价/触发：`consult`/`chat` 的 LLM 调用换 `astream`（或 `stream_mode="messages"`），前端分段渲染要兼容；实验性质，保留旧路径。

- [ ] `2026/12/16_21:13:07` **user_preferences 接回对话（记忆闭环）**
      · 现状：落单后 `PreferenceManager` 会写 `user_preferences`（主持/时间/时长/游戏），但 `graph/` 不读它——只在回访提醒与分析页用。
      · 验收：新对话的推荐/默认值能体现历史偏好（先出设计文档列交互点与验证方式）。
      · 代价/触发：产品行为改动；偏好只作排序/默认建议，不能与事实层「唯一真相源」冲突。

- [ ] `2026/12/16_21:31:21` **诊断加耗时与 LLM 调用次数（测评+观测补强 b）**
      · 现状：`graph/diagnostics.py` 只有判断依据列（intent/source_pref/path/top_score/missing/reply_len/weather/stop_reason），没有耗时、没有 LLM 调用次数。
      · 验收：`turn_diagnostics` 新列 `elapsed_ms`、`llm_calls`（走 `_EXTRA_COLUMNS`，老库启动自动加列）；一轮真实对话后两值有数；`tools/turn_stats.py` 能看耗时分位数。
      · 代价/触发：要实现：turn 计时（`time.monotonic()`）+ LangChain callback（`on_chat_model_start`）计数，经 state 传进 `end_turn` 写入。

- [ ] `2026/12/16_21:31:22` **LangSmith 接入（测评+观测补强 c）**
      · 现状：venv 里已有 `langsmith 0.17.0`（langchain-core 传递依赖），但 `.env`/`.env.example` 未配置；单测没有关闭 tracing 的开关；天气 MCP 调用不走 LangChain Runnable，不会出现在 trace 树里。
      · 验收：`.env.example` 增加注释版 `LANGSMITH_*` 段；`tests/conftest.py` 强制关闭 tracing（跑单测零上传）；`WeatherMcpClient.fetch` 加 `@traceable(name="weather_mcp.fetch", run_type="tool")` 并在 `pyproject.toml` 显式声明 `langsmith`；配 key 后一次对话能在 LangSmith 看到节点/LLM 树与 token 数。
      · 代价/触发：trace 会把 prompt/回复原文上传云端（含用户原话、预约信息）→ 生产默认关闭；`load_dotenv()` 在 `create_app()` 里才调，没生效就先 export 再起。

- [ ] `2026/12/16_21:31:23` **LLM 显式 timeout/retries + 失败分类诊断（测评+观测补强 e）**
      · 现状：`config/model_provider.py` 的 `ChatOpenAI` / `AzureChatOpenAI` 没设 timeout / max_retries（用 SDK 默认）；LLM 异常没有分类落表。
      · 验收：用 `LLM_TIMEOUT`（初定 30s）/ `LLM_MAX_RETRIES`（初定 1）透传到两个 provider（初定值、非上线设定）；`turn_diagnostics` 新列 `llm_error` 取值 `timeout / rate_limit / auth / other`；单测 mock 异常分类正确且现有兜底文案不变。
      · 代价/触发：先读 `graph/nlu.py` 与 `domain/consultant/*` 的 except 分支再定捕获点。

---

## 已完成 / 决策 / 判断点 去哪看

- 已完成记录（91 条）：`docs/done.md`
- 判断过不做 / 已知取舍：`docs/decisions.md`
- 语义判断点：`docs/judgment-map.md`
