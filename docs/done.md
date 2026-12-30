# 已完成记录（从 `docs/todo.md` 迁出）

> **来源**：2026-12-16 从 `docs/todo.md` 整段迁出，原文未改一字。历史条目**只增不改**：旧 `#NN` 与 `2026/12/16_10:08:18` 两种旧编号原样保留。
>
> **怎么用**：
> 1. 完成一项 → 在 `docs/todo.md` 里把 `- [ ]` 改成 `- [x]`、补日期，再**整条剪到这里**（不复制，`todo.md` 不留已完成）；
> 2. 每条写「做了什么 + 验证数据」，长文复盘写 `docs/postmortem.md`，教训不用重复抄进来；**影响数据安全的强制操作禁令在文件顶部显式标注**；
> 3. 本文件只是历史，不登记待办（待办只认 `docs/todo.md`）。
>
> **Docker 命名卷清理禁令（2026-12-22 事故）**：`docker compose down -v` 会删除命名卷且无法恢复。
> 阶段 2 冒烟清理由此误删过 `boardgame-booking-local_boardgame_data` 中已有 Docker 数据（账号、预约、会话、checkpoints）。
> 清理前必须先用容器内 `SELECT count(*)` 查询 `users` / `bookings` / `conversations` / `conversation_messages`，
> 并用 `docker volume inspect <卷名>` 核对 `CreatedAt`；无法证明该卷是本次测试新建的，只能使用
> `docker compose down`（不加 `-v`）并保留卷；未经用户明确确认禁止执行 `down -v`。

---

## 已完成（最近在前）

- [x] **2026/12/30_15:57:08 · query.py 接管 Deps 适配**（2026-12-30）——
  `query.py` 新增私有 `_host_names(deps)` / `_clean_host` / `_clean_game`，`prepare_consult_query`
  改为直接接收 `deps` 并通过 `deps.factual.list_hosts()`、`deps.catalog.resolve_game/find_games`
  完成查询清洗；`consult.py` 删除 `_host_names` 与对 `catalog` 的本地解包，只调用
  `prepare_consult_query(deps, original, draft, item)`；`test_query_preparation.py` 改为 fake deps，
  `test_host_cache.py` 通过查询准备入口验证同源；同步 `graph/README.md`。
  **验证**：`pytest -q` **661 passed, 19 deselected**。

- [x] **2026/12/30_15:37:14 · 查询准备独立为 graph/query.py**（2026-12-30）——
  新增 `graph/query.py`：`build_query` 从 `nlu.py` 迁入，并新增纯函数 `prepare_consult_query`
  （host 对照真实名单、game 走 `resolve_game`、保留原话、原话点名游戏时排除草稿旧 game）；
  `consult.py` 改为通过 `Deps.factual.list_hosts()` / `catalog.resolve_game` 调用查询准备，
  删除直接 import `HostService` 的旧 `_host_names()` 实现；同步 `graph/README.md` 文件职责表，
  新增 `tests/test_query_preparation.py` 8 条单测；`tests/test_host_cache.py` 改走 factual 端口；
  更新 README / observability 测试基线。**验证**：`pytest -q` **661 passed, 19 deselected**。

- [x] **2026/12/30_14:00:13 · kb_diag 收回 ReAct 子图边界**（2026-12-30）——
  `consult_reason_act.state.ReasonActConsultResult` 新增 `kb_diag`；`graph.py` 内部 `reason_act_kb_diag`
  从本轮 trace 汇总完成检索的最高分，`run_reason_act_consult` 统一返回 `kb_diag`；`consult.py` 删除
  `reason_act_kb_diag` / `_numeric_score`，只读取 `reason_act_out["kb_diag"]` 并合并进 diag；
  测试导入改为子图门面并断言结果含 `kb_diag`；`docs/observability.md` 同步说明。
  **验证**：`pytest -q` **653 passed, 19 deselected**。

- [x] **2026/12/30_12:56:43 · 咨询统一走 ReAct：新增 list_games、移除开关与清单快路径**（2026-12-30）——
  `graph/tools/readonly.py` 新增只读 `list_games()`（读 `deps.catalog.list_games()`，返回完整 `games/count`，空目录带 `text`），
  工具集变为 8 个只读 + 1 个澄清；`prompts.py` 明确游戏清单必须走 `list_games()`，不得用
  `search_knowledge` 拼清单；删除 `consult.py` 的 `asks_for_game_list` / `format_game_list` 及游戏清单快路径；
  移除 `CONSULT_REASON_ACT` 开关与 `enabled()`，consult 在模型支持 `bind_tools` 时直接走 ReAct，
  `main.create_app` 始终校验四项预算环境变量；`.env` / `.env.example` / `.env.production.example`、
  README、graph/judgment 文档同步；测试新增 `list_games` payload/ReAct 测试并移除旧快路径测试；
  现有 ReAct 异常回退确定性路径暂保留，fallback helper 另行讨论。**验证**：`pytest -q` **653 passed, 19 deselected**。

- [x] **2026/12/30_11:16:24 · ReAct 诊断分数改记本轮最高完成检索**（2026-12-30）——
  `consult.py` 新增 `reason_act_kb_diag`：从本轮 trace 汇总完成的 `search_knowledge` 分数，
  `top_score` / `best_score` 取最高值；失败步骤（`meta` 为空）跳过；回答成功与追问短路两条出口共用。
  先命中后搜空、先命中后失败、先检索再追问时，不再被最后一次空结果或失败盖掉。旧确定性路径仍读
  `consultant.last_meta`。测试覆盖汇总函数与上述三条回归，并断言只追问、未检索时分数为 `None`；
  同步 `docs/observability.md`。**验证**：`pytest -q` **654 passed, 19 deselected**。

- [x] **2026/12/29_16:10:00 · ReAct 检索分数改读工具返回 meta**（2026-12-29）——
  `readonly.search_knowledge` 根据命中文档计算 `meta.top_score`，失败路径返回 `meta: {}`；
  `ToolExecutionMiddleware` 把工具结果里的 `meta` 透传到 trace 步骤；`consult.py` ReAct 分支读取最后一个
  带 `meta` 的 `search_knowledge` trace，不再读 `consultant.last_meta`（旧确定性路径保持不动）；测试删除
  `FakeRetriever` 写 `last_meta` 的伪行为，改为预置旧值 `0.99` 验证不会误用，并补充未调用知识工具时
  `diag` 为 `None`、中间件透传 `meta` 的测试；同步 README 与 `docs/observability.md`。
  **验证**：`pytest -q` **650 passed, 19 deselected**。

- [x] **2026/12/29_15:55:00 · search_knowledge 状态契约收敛到工具层**（2026-12-29）——
  `search_knowledge` 空结果补自带 `text`（「暂时没有检索到相关资料。」）；`prompts.py` 删除
  `status=...` 枚举，只保留「按返回 text 说明回答；没命中不编造；故障不说成没资料、不反复重试」的
  行为原则，避免与工具层状态名形成第二份需人工同步的契约；测试改为断言 prompt 不含状态枚举且
  保留原则，并验证空结果/故障结果均自带 `text`；同步 README。**验证**：`pytest -q` **648 passed, 19 deselected**。

- [x] **2026/12/29_15:40:00 · search_knowledge 区分空结果与知识库故障**（2026-12-29）——
  `graph/tools/readonly.py` 捕获 `KnowledgeUnavailable`，返回 `status=ok/empty/unavailable/error`
  （`empty` 为 `ok=true, docs=[]`；故障为 `ok=false` 且带错误码）；所有失败路径与空路径均补记
  `consultation` 行为，和旧咨询路径一致；`prompts.py` 明确要求模型把 `empty` 与
  `unavailable/error` 分开表述，故障时不要重试；新增空结果/不可用/其他异常及 prompt 测试；
  同步 README 与 `docs/judgment-map.md`。**验证**：`pytest -q` **648 passed, 19 deselected**。

- [x] **2026/12/29_15:20:00 · 澄清追问上限注入 prompt**（2026-12-29）——
  `prompts.py` 的 `system_prompt(max_clarify_rounds: int)` 不再硬编码「最多连续追问 2 轮」，
  改为接收 `ReasonActBudgets.max_clarify_rounds` 动态生成；`run_reason_act_consult` 用同一 `budgets`
  构造 `SystemMessage`，使模型提示与 `ToolExecutionMiddleware` 的行为上限一致；补充环境变量 `1` / `3`
  的 prompt 与行为一致性测试；同步 README、`docs/judgment-map.md`、`docs/ask_clarification.md`。
  **验证**：`pytest -q` **646 passed, 19 deselected**；环境变量 1 / 3 的 prompt 与行为一致性测试通过。

- [x] **2026/12/29_14:55:00 · reason_act 预算改为环境变量唯一源**（2026-12-29）——
  `config/reason_act_consult.py` 删除 `DEFAULT_*` 与 `max_*()` 默认回退，新增 `ReasonActBudgets` +
  `load_budgets()`：四项预算仅从环境变量读取，缺失/非法抛 `ValueError`；`main.create_app` 在
  `CONSULT_REASON_ACT=1` 时启动期校验；`graph.py` / `run_reason_act_consult` 改为显式接收 `budgets`，
  `ToolExecutionMiddleware` 不再提供澄清/单轮工具默认参数，`MAX_CLARIFY_ROUNDS` 常量移除；
  `.env.example`/生产模板标注为示例值，README 不再声明代码默认值；测试 fixture 显式设置预算环境变量。
  **验证**：`pytest -q` **645 passed, 19 deselected**；新增/改写配置缺项与非法值报错测试；三图 `--check` 一致。

- [x] **2026/12/29_14:45:00 · reason_act 补充模型/工具/澄清三重预算**（2026-12-29）——
  新增配置函数与环境变量（不保留旧名）：`CONSULT_REASON_ACT_MAX_MODEL_CALLS`（默认 4，硬上限）、
  `CONSULT_REASON_ACT_MAX_TOOL_CALLS_PER_ROUND`（默认 4，超出不执行并回填 skipped 错误观察）、
  `CONSULT_REASON_ACT_MAX_CLARIFY_ROUNDS`（默认 2）；`ReasonActConsultState` 新增 `model_calls`；
  `call_model`/`summarize` 都计模型调用且超过硬上限直接兜底；`ToolExecutionMiddleware` 支持单轮工具调用上限；
  `consult` 节点统一传入四项预算；同步 README、`.env*`、tests。
  **验证**：`pytest -q` **645 passed, 19 deselected**；新增模型硬上限、单轮工具上限、可配置澄清轮次测试；
  三图 `--check` 一致。

- [x] **2026/12/29_14:28:00 · reason_act 改为工具轮次上限 + 强制总结**（2026-12-29）——
  移除旧 `max_steps` / `CONSULT_REASON_ACT_MAX_STEPS`（不保留兼容别名），改为
  `CONSULT_REASON_ACT_MAX_TOOL_ROUNDS`（默认 `3`，函数 `max_tool_rounds()`）；
  子图 State 的 `steps` 改为 `tool_rounds`，新增 `summarize` 节点：达到工具轮次上限后不再绑定工具，
  用未绑定工具的模型基于已有 ToolMessage 观察强制总结；总结为空/异常才回退 `FALLBACK_TEXT`。
  同步 `nodes/consult.py`、`tools/graph_mermaid.py`、`docs/graph_consult_reason_act.mmd`（5 节点 7 边）、
  tests 与 `.env*`。
  **验证**：`pytest -q` **641 passed, 19 deselected**；真实 `deepseek-flash` 探针（`max_tool_rounds=1`）
  在工具预算耗尽后正常生成总结「场地费 50 元/小时，主持费另算」；三图 `--check` 一致。

- [x] **2026/12/28_21:10:00 · 公共只读工具层 + 通用工具执行/澄清中间件**（2026-12-28）——
  新增 `graph/tools/`：`readonly.py`（7 个只读查询工具）、`clarify.py`（`ask_user_question` 与校验）、
  `middleware.py`（`ToolExecutionMiddleware`：工具名白名单、执行/ToolMessage、trace、`ask`→`pending_ask`、
  最多 2 轮澄清与 fallback）、`payload.py`（JSON 编码/截断）。`consult_reason_act` 删除私有 `tools.py`，
  graph 只组合公共工具子集并调用中间件，子图状态/提示词保持私有；新增
  `tests/test_graph_tools.py` 4 条与公共工具层分层守卫。
  **验证**：`pytest -q` **640 passed, 19 deselected**；`python tools/graph_mermaid.py --check` 三图一致。

- [x] **2026/12/28_20:30:00 · 咨询 ReAct 统一改名为 reason_act**（2026-12-28）——
  为避免大小写不敏感文件系统下 `react` 与 React 混淆，并更准确表达 Reason+Act 循环：
  子图包改为 `graph/subgraphs/consult_reason_act/`，配置改为 `config/reason_act_consult.py`，
  测试改为 `tests/test_reason_act_consult.py`；环境变量改为 `CONSULT_REASON_ACT`、
  `CONSULT_REASON_ACT_MAX_TOOL_ROUNDS`；符号改为 `ReasonActConsultState` / `ReasonActConsultResult`、
  `build_reason_act_consult_graph` / `build_reason_act_consult_tools` / `run_reason_act_consult`；
  同步 `nodes/consult.py`、`conftest.py`、架构守卫、README/部署示例/`.env` 与
  `docs/graph_consult_reason_act.mmd` / `tools/graph_mermaid.py`。
  **验证**：`pytest -q` **635 passed, 19 deselected**；`python tools/graph_mermaid.py --check` 三张图一致。

- [x] **2026/12/28_20:22:29 · consult ReAct 子图按变更理由拆包**（2026-12-28）——
  `graph/subgraphs/consult_reason_act.py`（613 行）拆成 `graph/subgraphs/consult_reason_act/` 包：
  `state.py`（`ReasonActConsultState` + 新增边界返回契约 `ReasonActConsultResult`）、
  `tools.py`（7 个只读工具 + `ask_user_question`；`json_text` / `truncate_observation` 由私有转公开）、
  `prompts.py`（`system_prompt` / `user_prompt`，零同包依赖）、
  `graph.py`（`call_model` / `run_tools` 节点、路由、`build_reason_act_consult_graph`、`run_reason_act_consult`）；
  `__init__.py` 门面 re-export；`nodes/consult.py` 与 `tests/test_reason_act_consult.py` 零改动，
  prompt / 工具描述 / 文案 / 常量逐字未改。新增 `docs/graph_consult_reason_act.mmd`（`tools/graph_mermaid.py`
  第三个目标：call_model ↔ tools，4 节点 5 边）与架构守卫
  `tests/test_architecture.py::test_consult_reason_act_subgraph_layers_are_one_way`
  （叶子层不 import 同包、整包不 import 主图 `graph.state`）。
  **验证**：`pytest -q` **635 passed, 19 deselected**（`tests/test_reason_act_consult.py` 21 条；
  `tests/test_architecture.py` 12 条）；`python tools/graph_mermaid.py --check` 三张图与代码一致。
- [x] **2026/12/28_16:40:00 · ReAct 澄清工具 ask_user_question 与追问上限**（2026-12-28）——
  在 consult 只读 ReAct 中新增 `ask_user_question(question, missing, options)`：强制单核心问题、`missing` 限定
  `game/host_name/start_time`、options 2–5 个；prompt 明确允许/禁止触发条件与“最多连续 2 轮”规则；
  `PendingQuestion` 增加 `clarify_round`，`entry` 重放 consult pending 时透传；达到 2 轮或用户回答
  “不知道/随便/都行”时由 `pending.looks_like_vague_answer` + `CLARIFY_FALLBACK_TEXT` 终止，不再循环追问。
  **验证**：`pytest -q` **634 passed, 19 deselected**（`tests/test_reason_act_consult.py` 21 条，含 end-to-end
  pending replay 与上限 fallback）；真实 `deepseek-flash` 探针在无主语“怎么玩”时调用 `ask_user_question(missing='game')`，
  返回结构化 pending（clarify_round=1）。

- [x] **2026/12/28_16:20:00 · ReAct 工具拆分与知识原始证据**（2026-12-28）——
  事实工具拆为 `get_game_info(game_name)`、`get_host_profile(host_name)`、`list_hosts()`、
  `who_is_free(when)`、`get_host_schedule(host_name, when)` 5 个只读工具；
  `search_knowledge(query)` 改为直接返回 `KnowledgeRetriever.search_knowledge_with_meta` 的命中文档原文/分类/分数/meta，
  不再在工具内部二次生成回答；保留咨询行为记录接口。`FactualResponder` 暴露只读
  `list_hosts/get_host/parse_when/schedules_for`，工具不直接写库。
  **验证**：`pytest -q` **629 passed, 19 deselected**（`tests/test_reason_act_consult.py` 16 条）；
  真实 `deepseek-flash` 探针确认「血染钟楼几个人玩」调用 `get_game_info` 答出 5–12 人/90 分钟/专业主持，
  「怎么玩」沿用本轮主语调用 `search_knowledge` + `get_game_info`，不再出现晴日岛。

- [x] **2026/12/28_13:30:00 · 修复 ReAct consult 同轮主语继承与历史隔离**（2026-12-28）——
  `consult` 把本轮前面片段传给 ReAct；`consult_reason_act` 新增 `resolve_subject_game`（当前片段优先，其次本轮前文，绝不从旧历史猜），
  prompt 区分 `current_subject_game` / `current_turn_previous_fragments` 与 `earlier_history_reference_only`；
  工具查询自动补本轮主语；新增 2 条回归测试（共 11 条）。
  **验证**：`pytest -q` **624 passed, 19 deselected**；真实 `deepseek-flash` 探针确认第二片段「怎么玩」传入
  `prior_fragments=["血染钟楼几个人玩"]` + 旧历史「介绍晴日岛」时，工具查询为「血染钟楼 玩法规则 怎么玩」，
  不再检索晴日岛。

- [x] **2026/12/28_12:53:09 · consult 只读 ReAct 子图**（2026-12-28）——
  新增 `config/reason_act_consult.py` 与 `graph/subgraphs/consult_reason_act.py`；只读工具 3 个：
  `search_knowledge`、`lookup_store_facts`、`get_weather`；`consult` 节点按 `CONSULT_REASON_ACT=1`
  接入（默认关闭），`CONSULT_REASON_ACT_MAX_TOOL_ROUNDS` 默认 3；工具缺参 `ask` 转现有 pending，
  异常自动回退确定性 consult；未暴露任何写库/取消/改草稿工具。
  **验证**：新增 `tests/test_reason_act_consult.py` 9 条；真实 `deepseek-flash` 探针确认
  `bind_tools` + `ToolMessage` 两轮可用并返回「场地费 50 元/小时」；`pytest -q` **622 passed, 19 deselected**。

- [x] **2026/12/22_22:01:19 · 阶段 2 公网最小安全改造**（2026-12-22）——
  新增 `config/security.py`（cookie Secure / CORS / docs / 管理员白名单 / 注册开关 / 限流阈值环境变量）、
  `web/rate_limit.py`（单 worker 固定窗口中间件，429 + Retry-After）、`tools/backup_data.py`
  （SQLite online backup + WAL 一致性 + 保留份数清理）；`main.py` 接入 docs/cookie/CORS/限流；
  `api/auth.py` 增加 `require_admin`、注册开关与 `/api/auth/me` 的 `is_admin`；
  `/api/knowledge*`、`/api/hosts*` 全部管理员保护，`/knowledge`、`/user_behavior`、`/user_behavior_analysis`、
  `/host`、`/host_schedule` 页面管理员保护，首页对非管理员隐藏管理导航。
  **验证**：`pytest -q` **610 passed, 19 deselected**（新增 `tests/test_security.py` 11 条、
  `tests/test_backup_data.py` 5 条）；`node --check` 首页脚本通过；`docker compose config --quiet` 通过；
  Docker 镜像重建成功（681 MB），容器内匿名管理面 401、普通用户 403，容器内备份工具成功生成快照；
  验证后清理测试容器与卷。
  **事故教训**：阶段 2 冒烟清理执行 `docker compose down -v` 误删命名卷中用户已有数据，随后重新 `up -d`
  创建了空卷；此后清理前必须核对容器数据行数和 `docker volume inspect <卷名>` 的 `CreatedAt`，
  无法证明该卷属于本次测试时只用 `docker compose down`（不加 `-v`），未经用户明确确认禁止 `down -v`。

- [x] **2026/12/22_15:17:47 · 阶段 1 本机 Docker Desktop 容器化落地**（2026-12-22）——
  新增 `Dockerfile`（`python:3.12-slim`、非 root `app` UID/GID 10001、单 worker、可选 `PIP_INDEX_URL` 构建参数）、
  `.dockerignore`、`compose.yaml`（`127.0.0.1:${APP_PORT:-8001}`、命名卷 `boardgame_data:/app/data`、
  `DATA_DIR=/app/data`、healthcheck、日志轮转）、`.env.example` 部署占位；`docs/deployment.md` 改写为
  「本机 Docker Desktop → 公网安全改造 → VPS + Caddy」三阶段设计。
  **验证**：`docker compose config --quiet` 通过；镜像 `boardgame-booking-ai-agent:local` 约 681 MB；
  非 root `uid=10001(app)`；空卷启动完成种子 27 条 + 知识 13 篇 + 天气 MCP 连接，`/health` 返回 `{"ok": true}`
  且容器 `healthy`；注册/登录/聊天/预约确认与天气建议正常；`--force-recreate` 后
  `users=1`、`bookings=1`、`conversation_messages=6`、`conversations=1` 保留；验证后 `docker compose down -v` 清理测试卷。

- [x] **2026/12/22_11:08:47 · 修复自助槽位被丢 + 未落单天气误出**（2026-12-22）——
  ① **片段循环缺口**：`graph/graph.py` 的 `book` 原来无条件直连 `commit`，一句话拆成多个片段时，
  预约片段之后的「这场是自助」被直接跳过；改为 `book --> dispatch` 回到 `dispatch`，由 `route_next` 继续路由
  （片段走完才进 commit/end_turn），`docs/graph.mmd` 同步重新生成（14 节点 / 20 边，无自环）。
  ② **NLU 提示词**：`graph/nlu.py` + `graph/intent_rules.py` 明确「自助 / 这场是自助 / 不用主持 / 自己玩」→
  `self_play`，并强调只陈述主持方式也算带槽的 slot；`normalize_host_type` 仍保持精确匹配。
  ③ **天气误出**：`graph/state.py` 新增 turn 级 `saved_now`（`entry.RESET` 清零），
  `commit_write` 仅在成功落单后置 True，`graph/nodes/weather.py` 必须 `saved_now` 才查天气，
  不再拿会话级过期的 `last_saved` 给缺槽追问轮补天气。
  **验证**：`pytest -q` **594 passed, 19 deselected**（+2 条回归：预约片段后继续处理后续片段、
  成功落单后的缺槽追问轮不查天气）；`--runs 1` 真实模型对话评估 **36 条 pass / 0 flaky / 0 fail**
  （新增「末尾补充自助要当槽位」；报告 `data/eval_reports/20261222_110841.json`）；
  `tools/eval_conversations.py -k 自助 --runs 2` 2/2 pass；`tools/graph_mermaid.py --check` 双图一致；
  `tools/eval_coverage.py` 断言 8 键全有、语料 36 条。

- [x] **2026/12/21_15:29:10 · 天气建议阈值调整 + 兜底提示**（2026-12-21）——
  `mcp_servers/weather/server.py`：`_COLD_FEELS` 从 -10°C 改为 **0°C**（体感 < 0°C →「很冷，注意防寒~」）；
  新增 `_FALLBACK_ADVICE = "天气不错，适合出门~"`，所有阈值未命中时返回兜底，不再输出空串；
  阈值仍为初定值、非上线设定。`tests/test_weather_server.py` 同步边界：体感 -4/-0.1 触发防寒、
  正好 0 走兜底；49% 降水 / 普通晴天 / 29.9°C / 5 级风 / 雾等断言更新。
  **验证**：`pytest tests/test_weather_server.py tests/test_weather_mcp_client.py` 46 passed；
  `pytest -q` **592 passed, 19 deselected**。

- [x] **2026/12/21_15:18:38 · 修复回复气泡默认样式与分类**（2026-12-21）——
  `web/templates/index.html`：`.bot-reply` 补内层气泡样式（浅色背景、padding、圆角、左边框）；
  `updateLastBotMessage` 去掉“请问/需要”宽泛子串分类，普通回复（咨询列表、预约追问、确认摘要）
  统一走带样式的 `bot-reply`；保留天气独立气泡与 success / error / 无资料特殊样式。
  **验证**：浏览器冒烟（临时数据副本，非开发库）历史恢复四类消息：`.bot-reply` 3（咨询列表/追问/确认摘要，
  计算样式含背景、padding 10px 15px、圆角 10px、左框 4px）、`.bot-success` 1、`.bot-weather` 1、
  `.bot-info` 0、`.bot-error` 0；JS `node --check` 通过；`pytest -q` **592 passed, 19 deselected**。

- [x] **2026/12/21_13:57:41 · 会话历史恢复验收加固**（2026-12-21）——
  ① 真图 + `memory_checkpointer` 用例：追问 → `GET latest` → 同 id 回答，断言旧 `pending` 被消费；
  ② 路由层并发用例：同 `conversation_id` 两个请求事件成对串行，两轮消息完整保存；
  ③ thread 锁上提到路由层：`/chat/stream`、`/chat` 锁内「校验 → touch → 流式 → 落库」，
  `/chat/reset` 同锁在锁内重校验 → 业务删除 → checkpoint 删除；等待锁的请求拿到锁后重校验目录，
  已清空直接 404，避免清空与进行中回复交叉或旧 id 写回 checkpoint；
  ④ 设计稿 §4.2 与实现对齐：流式 404 保留提示气泡写「会话已失效，请刷新页面」并清本地 id；
  ⑤ 补手工冒烟：未登录首页无历史请求、换账号旧 id 404 回退、并发创建同 id、天气气泡历史恢复；
  旧历史时间边界补单测（`latest` 不按 24h 裁剪）；
  ⑥ 卫生项：设计稿 §1 改为落地后现状，`graph/state.py` 注释改为服务端活跃会话 id，
  `tests/conftest.py` 开发库守卫加入 `conversations` / `conversation_messages` 且缺失表按 0 记录。
  **验证**：`pytest -q` **592 passed, 19 deselected**（`tests/test_conversation_history.py` 19 条）；
  `tests/test_doc_conventions.py` 3 passed；`tools/eval_conversations.py --runs 1` 35 条 pass；
  浏览器冒烟（临时数据副本）：未登录首页/换账号/并发创建/天气气泡恢复均通过。

- [x] **2026/12/21_10:05:51 · 会话历史恢复：新窗口/新设备自动接上最近会话并恢复历史气泡**（2026-12-21）——
  设计先行：`docs/conversation-history.md`（每用户强制单活跃会话；历史气泡 + 会话状态一起恢复；清空重删不保留、旧会话消失；
  目录校验/落库在路由层、`ProcessUserInput_stream` 只管图流式；跨业务库与 checkpoints.db 先删业务再删 thread）。
  新增 `Conversation` / `ConversationMessage` 模型（`conversations.user_id` 唯一 + `conversation_id` 唯一）、
  `db/repositories/conversation_repository.py`、`services/conversation_service.py`、`provider.conversation()`；
  路由新增 `POST /api/chat/conversations`（服务端生成 32 位 hex，get-or-create）、`GET /api/chat/conversations/latest`、
  `GET /api/chat/conversations/{id}/messages`；`/chat/stream` 与 `/chat` 共用 helper（缺参 400，格式非法/未知/已删/他人 404，
  成功后 touch，流结束仅在 `complete`/`fallback` 写 user+assistant 两条消息；`ProcessUserInput_stream` 通过可选 `on_outcome`
  回报 `complete/fallback/partial_error/cancelled`，不直接碰目录表）；`/chat/reset` 先删业务库消息+目录并提交，再删 checkpointer
  thread（失败只 warning），缺参 400 / 未知或跨用户 404；`ChatRuntime` 按 `thread_id` 加进程级 `asyncio.Lock`。
  前端：启动先查 `/api/auth/me`，未登录只显示欢迎语；已登录按 `sessionStorage` id 查 messages（404 丢弃回退 latest）或查 latest
  自动恢复并渲染历史气泡（复用 `addMessage` + `updateLastBotMessage`，不新增渲染函数）；发送前无 id 先 POST 创建；
  404 提示刷新并清本地 id；清空成功后清 id 回欢迎语；退出登录清 `sessionStorage`。
  **验证**：`pytest -q` **587 passed, 19 deselected**（新增 `tests/test_conversation_history.py` 14 条，含单活跃/竞态重读、
  鉴权与双入口统一校验、完整/兜底轮次落库、partial_error/cancelled 不写、落库失败只 warning、reset 顺序与失败边界、直调传输函数
  回调状态与超时、thread 锁；更新 `tests/conftest.py`、`tests/test_conversation_id.py`、`tests/test_personal_activity.py`）；
  `tools/eval_conversations.py --runs 1` **35 条 pass / flaky 0 / fail 0**；浏览器冒烟（临时数据副本，不写开发库）：
  登录→发「你好」→新标签页自动恢复同 id + 历史气泡→清空后旧消息 404、`/latest` 空、页面回欢迎语。

- [x] **2026/12/16_21:13:07 · user_preferences 接回对话（记忆闭环）**（2026-12-16）——
  设计先行：`docs/preference-memory.md`（规则：全部偏好只进追问、不静默改槽；`duration` 偏好与目录建议不同时两选追问；`host` 偏好先确认再约）。
  新增 `domain/booking/preference_hints.py`（纯规则/文案：host_type/game/time 提示、duration 两选问句、
  `apply_duration_preference_rule`、`resolve_duration_choice`、`preferred_host_from_candidates`、
  `build_question_overrides`）。`Deps.preferences` 每轮读偏好快照（`build_live_deps` 经
  `provider.user_behavior()`，`confidence≥1` 初定，失败返回 `{}`）→ `turn_entry` 写 turn 层 `state["prefs"]`（进 `RESET`）。
  `commit_ask` + `MessageBuilder.create_missing_info_questions(overrides=...)` 输出可见建议（不预填 draft）；
  `book` 节点显式归一后跑 duration 规则：偏好与目录建议不同时不静默补默认、留缺槽追问；`turn_entry`
  对 `按建议/默认`、`按上次/老样子` 做确定性词表（pending 是 free_text）；`BookingProcessor._resolve_game`
  在 `duration_pref_pending` 时跳过目录默认。
  `host` 偏好：`HostFinder.find_preferred_host` 检查候选池（类型+专长）且有空 → `commit_lookup` 先问
  「上次你约的是X，这个时段也有空，这次还约X吗？」（`recommendation_kind="preference"`）；`agree_host`
  写槽进摘要；`reject_host` 记 `rejected_preference_host_id`、新拒绝文案、同轮排除该 host 找下一位；
  `changed_slots` 清拒绝记忆；旧「点名没空→推荐相似」流程仍用 `named_unavailable` 与原文案。
  **验证**：`pytest -q` **573 passed, 19 deselected**（+23 功能测试 +3 文档约定守卫：`tests/test_preference_hints.py` 9 条、
  `tests/test_preference_memory.py` 14 条图级（快照读取/建库读取、host_type 提示不预填/无偏好与不允许时不变、
  duration 两选追问的按建议/按上次/同目录/显式覆盖、host 先问再约的同意/拒绝同轮换人/忙回落/点名跳过/换条件清拒绝、
  game+time 只提示）、`tests/test_doc_conventions.py` 3 条（`.cursor` skill 不引用 docs、无「方案 A/B」字样、skill 引用的仓库路径必须存在））；`tools/eval_conversations.py --runs 1` **35 条 pass**（评估用户无偏好，行为不变）。
  文档/话术同步：`docs/preference-memory.md`（状态改已实现 + §9 落地验证）、`docs/observability.md` 计数与测试行、
  `README.md` 计数/树、`.cursor` 的 knowledge_map D6.2、project_knowledge、project_highlights（话术改为已实现）。

- [x] **2026/12/16_21:31:23 · LLM 显式 timeout/retries + 失败分类诊断（测评+观测补强 e）**（2026-12-16）——
  `config/model_provider.py`：`LLM_TIMEOUT`（初定 30s，非上线设定）/ `LLM_MAX_RETRIES`（初定 1）
  经 `get_llm_timeout()` / `get_llm_max_retries()` 透传到 `ChatOpenAI` 与 `AzureChatOpenAI`
  （非法/非正/负数回落初定值）；`.env.example` 补两行注释。
  新增 `domain/common/llm_errors.py`：`classify_llm_error(exc)` 按 `status_code` / 异常类名归
  `timeout / rate_limit / auth / other`（不直接 import openai）；`track_llm_errors()` contextvar 收集盒
  （chat 入口每轮开启），`record_llm_error(exc)` 在既有 `except` 兜底前记一条：NLU（记完 re-raise，
  兜底文案不变）、知识判官、咨询生成/分类、时间解析、推荐/拒绝文案。
  `graph/diagnostics.py` 加列 `llm_error text`（`_SCHEMA` + `_EXTRA_COLUMNS` 老库自动补列），
  `summary()` 给分类计数；`finish.end_turn` 透传；整轮被异常打断时 chat 入口补一条
  `stop_reason=error` 诊断（含分类）。`tools/turn_stats.py` docstring、`docs/observability.md`、README 同步。
  **验证**：`pytest -q` 547 passed, 19 deselected（+9 `tests/test_llm_reliability.py`：默认/覆盖/非法 env、
  两个 provider 透传、分类词表、收集盒首条与退出清零、两处兜底文案不变 + 分类记录、NLU 401 端到端
  （文案不变 + 表里 stop_reason=error / llm_error=auth）、summary 计数、老库补列）；
  真实模型冒烟 `有血染吗` pass（新构造参数可用）。

- [x] **2026/12/16_15:17:41 · 预约成功文案用了机器时间**（2026-12-16）——
  `domain/booking/message_builder.py` 的 `_booking_summary` 改用 `time_config.format_display(...)`
  （与确认摘要同一口径），成功文案从 `2026-12-17 15:00` 变成 `明天 15:00`；
  `create_booking_success_message` / `create_self_play_success_message` 共用它。
  `tests/test_graph.py` 加 1 条（冻结 `TimeConfig.now`）：两条成功文案都含「明天 15:00」、
  且不含 `YYYY-MM-DD HH:MM`。
  **验证**：`pytest -q` 538 passed, 19 deselected；真实评估单条 `确认之后落单成功` pass，
  第 2 轮回复：`已为您预约《卡卡颂》，4人，明天 15:00，时长45分钟（已按建议时长安排）…预约成功！`。

- [x] **2026/12/16_15:17:40 · `tests/test_personal_activity.py` 会写开发库**（2026-12-16）——
  `tests/conftest.py` 顶部（任何 boardgame_booking import 之前、与 LANGSMITH 硬关同一处）建会话级临时目录，
  设置 `DATA_DIR` / `DATABASE_URL`（`sqlite:///<tmp>/boardgame_booking.db`），`atexit` 清理；
  `config/paths.py` import 时就把 `DEFAULT_DSN` 绑进各处默认参数 → SessionManager / AuthService /
  BookingDatabase / 诊断库 / checkpoints 全部落在临时目录。`pytest_configure` 里用
  `bootstrap.seed.seed_hosts/seed_games` 给临时库播种（主持人 + 游戏，知识库要 embedding 不播）——
  之前 `test_game_catalog` / `test_host_schedule` 等 24 条用例其实一直在读开发库里的种子数据。
  `test_personal_activity.py` 删掉 `_cleanup` 及两处收尾清理；开发库行数守卫保留当兜底。
  `tests/test_paths.py` 加 1 条：钉住测试用的 `DATA_DIR` 是会话临时目录、不是 `<repo>/data`。
  **验证**：`pytest -q` 537 passed, 19 deselected；单跑 `test_personal_activity.py`（7 passed）前后
  `data/boardgame_booking.db` 的 mtime/size 不变（`1797434972 540672`），全量跑完也不变。

- [x] **2026/12/16_21:31:22 · LangSmith 接入（测评+观测补强 c）**（2026-12-16）——
  `.env.example` 末尾加注释版 `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` +
  老拼写 `LANGCHAIN_TRACING_V2`（本机 langsmith 0.17.0 读 `LANGSMITH_TRACING`，langchain-core 0.3.86 的
  `get_env_var` 两种前缀都认）。`tests/conftest.py` 在 `from __future__` 之后、任何 app import 之前
  直接赋值硬关两个开关（赋值而非 `setdefault`，能覆盖 `.env` 里的 true）。
  `WeatherMcpClient.fetch` 加 `@traceable(name="weather_mcp.fetch", run_type="tool")` ——
  MCP 不是 Runnable，手动 span；tracing 关着时是空操作。`pyproject.toml` 显式声明
  `langsmith>=0.3,<1.0`（代码直接 import 了 `traceable`）。`docs/observability.md` 加 §10
  （本地诊断表 vs trace 平台分工、自动上树范围、手动 span、隐私/成本），§7 测试计数改 8。
  **验证**：`pytest -q` 536 passed, 19 deselected（+5 `tests/test_langsmith_wiring.py`：conftest 硬关
  + `tracing_is_enabled()` 为 False、`.env.example` 注释块、pyproject 依赖、`@traceable` 元数据、
  关 tracing 时 fetch 照常返回）。本机假 endpoint 探针（`LANGSMITH_ENDPOINT` 指本地 HTTP 抓包）：
  一次对话上传 `/runs/multipart` 约 95KB，run 树含根 `LangGraph` + 节点（turn_entry / understand /
  dispatch / consult / route_guard / draft_guard / route_next / end_turn / ...）+ `ChatPromptTemplate`
  / `RunnableSequence` / `ScriptedChatModel`；天气 span 单独上传 `weather_mcp.fetch`。
  未用真 key（本机无 LangSmith key）；配 key 后 UI 同链路。

- [x] **2026/12/16_21:31:21 · 诊断加耗时与 LLM 调用次数（测评+观测补强 b）**（2026-12-16）——
  新增 `graph/turn_metrics.py`：`track_turn()` 用 contextvar 记 `time.monotonic()` 起点与计数；
  `LlmCallCounter(BaseCallbackHandler)` 挂在 `astream` config 的 `callbacks` 上，每次
  `on_chat_model_start` +1（不数 embedding）；`finish.end_turn` 调 `current()` 写入诊断。
  不进 state、不持久化；直接跑图（单测 / 评估脚本）两列为 NULL。
  `graph/diagnostics.py`：`_SCHEMA` 与 `_EXTRA_COLUMNS` 加 `elapsed_ms integer`、`llm_calls integer`
  （老库连接时自动 ALTER 补列）；`record()` 新参数，非数字当 None；`summary()` 加两列的
  n/min/p50/p95/max（top_score 的 p50/p90 数值不变）；`tools/turn_stats.py` docstring 同步。
  文档同步：`docs/observability.md` 的 DDL 补齐（顺带补 stop_reason / best_score / weather）+
  说明两种计数怎么来；README 观测一句提到耗时/调用次数。
  **验证**：`pytest -q` 531 passed, 19 deselected（+8 单测，含 LangGraph 节点内 callbacks
  传播、`ProcessUserInput_stream` 端到端落两列、老库补列、非数字忽略、分位数）；真实模型探针
  （"你好"）：`elapsed_ms=844, llm_calls=1`，summary 的 p50/p95 有值。

- [x] **2026/12/16_21:31:20 · 评估报告留档 + 语料覆盖统计（测评+观测补强 a）**（2026-12-16）——
  `tools/eval_conversations.py` 加 `--report [DIR]`：默认写 `data/eval_reports/<YYYYMMDD_HHMMSS>.json`
  （同一秒重复写追加 `-2` 不覆盖）；字段含 timestamp / corpus / runs / keyword / git（短 hash + dirty，
  git 不可用就是 `{}`）/ 模型环境指纹（只记 5 个非密钥环境变量）/ summary / 每条 name + status
  （pass|flaky|fail|known）+ wins + bad；终端输出与判定不变（汇总计数抽成 `summarize(rows)`，
  终端与报告共用）。
  新增 `tools/eval_coverage.py`：`given`/`draft` 键分布、8 个 `expect` 键覆盖、场景正则关键字命中、
  known_fail 数、零覆盖清单。首份全量基线：`--runs 1` 34 条 pass 34 / flaky 0 / fail 0 / known 0
  （`data/eval_reports/20261216_214747.json`）；覆盖统计：断言 8 键全有，场景「确认落单 / 推荐 / 天气」0 覆盖。
  新增 `tests/test_eval_tools.py` 5 条单测。**验证**：`pytest -q` 523 passed, 19 deselected。

- [x] **2026/12/16_10:08:18 · 阶段 2：src 布局 + 单包 `boardgame_booking` + 依赖迁进 pyproject**（2026-12-16）——
  `git mv` 9 个顶层包（adapters/api/bootstrap/config/db/domain/graph/services/web）到
  `src/boardgame_booking/`；`app.py` → `src/boardgame_booking/main.py`；新增
  `boardgame_booking/__init__.py`、`__main__.py`（`python -m boardgame_booking`）、
  `graph/examples/__init__.py`。`mcp_servers/`、`tools/`、`tests/` 留在包外。
  **import 改写**：118 个文件，`from X` → `from boardgame_booking.X`（254 条顶层 import），
  含 `import app as app_module` → `from boardgame_booking import main as app_module`；
  tools 的 `sys.path` 指向 `src/`；`graph/demo.py` 等 docstring 的 `-m` 命令跟改。
  **路径**：`config/paths.py` 拆出 `PACKAGE_DIR`（web/ 随包）与 `REPO_ROOT`（向上找
  `pyproject.toml`，找不到退回 cwd）；`config/mcp_servers.py`、`fingerprint.PROJECT_ROOT` 改用
  `paths.REPO_ROOT`；tests 里按路径扫源码的 12 个文件改用 `PACKAGE_DIR`；
  `test_adapters_mcp` 的 `_imported_roots` 去掉 `boardgame_booking.` 前缀后再比对。
  **打包**：`pyproject.toml` 补 `[build-system]`、`[project].dependencies`（原 requirements.txt
  23 条逐条搬入，注释保留）、`[project.optional-dependencies].dev`（pytest / pytest-asyncio，
  原来 requirements.txt 里没有）、`[tool.setuptools] package-dir/package-data`
  （web/templates/*、web/static/*）、`[tool.pytest.ini_options].pythonpath = ["src"]`；
  **删除 `requirements.txt`**；README 结构树与命令（`pip install -e ".[dev]"`、
  `uvicorn boardgame_booking.main:app`、`python -m boardgame_booking`）全改。
  **验证**：主 venv `pip install -e . --no-deps`；`pytest -q` **518 passed, 19 deselected**
  （PATH 里有可用 git 时；Hermes 自带 git 在 Python 子进程里 `PermissionError` → `git_revision` 返回
  `nogit` → 1 skipped，属环境问题）；`pytest -m smoke --collect-only` 19/537；
  `tools/graph_mermaid.py --check` 两张图一致；wheel 含 templates/static；
  从 `C:/Users/Administrator` 起 `uvicorn boardgame_booking.main:app`：`GET /` 200、
  `GET /static/styles.css` 200；`python -m boardgame_booking.graph.demo` 离线演示通过。
  **全新 venv 验证**（`scratch/venv-stage2`，pip 建的干净 3.12 venv，`pip install -e ".[dev]"` 成功，
  解析较慢因为范围宽）暴露 3 个"新版不兼容"，已在上界钉住并写明原因：
  ① `sqlalchemy 2.1` 的 `str(engine.url)` 把 `C:` 编码成 `%3A` → `HostRepository.cache_key()` 对不上
  （`test_host_cache` 红）→ `sqlalchemy>=1.4,<2.1`；② `mcp 2.3.0` 的 `stdio_client` 关闭时跨任务退
  cancel scope 会挂住（`WeatherMcpClient.stop` 超时）→ `mcp>=1.0,<2.3`；③ `anyio 4.16.0` 跑完
  lifespan 后再 `asyncio.run(...)` 的测试挂住（全量卡在 ~370 条）→ `anyio>=4.0,<4.16`。
  钉完后该全新 venv 全量 `pytest -q` **518 passed, 19 deselected**（22s）；主 venv 同样 518 passed。

- [x] **2026/12/16_00:03:12 · 阶段 1：运行期路径唯一来源 `config/paths.py`（消灭 cwd 依赖）**（2026-12-15）——
  新增 `config/paths.py`：`REPO_ROOT` / `TEMPLATES_DIR` / `STATIC_DIR`（从 `__file__` 推）；
  `DATA_DIR`（默认 `<repo>/data`，`DATA_DIR` 环境变量可覆盖，相对值按仓库根解析）、
  `DB_FILE` / `CHECKPOINT_FILE` / `HOST_EMBEDDINGS_FILE`、`DEFAULT_DSN` / `database_dsn()`
  （`DATABASE_URL` 优先，默认 `sqlite:///<绝对路径>`）、`ensure_data_dir()`。
  替换 15 个文件里的 cwd 相对字面量：`web/routes.py`（模板）、`app.py`（静态目录 + 启动时
  `ensure_data_dir()`）、`graph/graph.py`（checkpoint）、`graph/diagnostics.py`（`DB_PATH`）、
  `config/fingerprint.py::knowledge_docs` 默认值、`config/database.py`、`db/db_router.py`、
  `db/base/session_manager.py`、6 个 `services/*` 的 `db_path` 默认值、
  `services/text_embedding.py`（host embeddings）。
  **测试**：`tests/test_paths.py`（5 条：cwd 无关、`DATA_DIR` 解析、`DATABASE_URL` 优先级、
  `ensure_data_dir` 幂等、**换 cwd 后 `/` 仍 200**）；`test_architecture.py` 新守卫
  `test_cwd_relative_runtime_paths_come_from_config_paths`（AST 扫字符串字面量，只许 `config/paths.py` 有）。
  **验证**：`pytest -q` **518 passed, 19 deselected**（原 512 + 6）；从 `C:/Users/Administrator`
  用 `--app-dir` 起 uvicorn：`GET /` 200、`GET /static/styles.css` 200。
  README：树补 `config/paths.py`，数据库那段改为 `DATA_DIR` / `DATABASE_URL` 说明（原来写的
  `DATABASE_URL` 实际没接线，现在真的生效）。

- [x] **2026/12/15_23:32:04 · pyproject.toml 最小版**（2026-12-15）——
  `pyproject.toml` 只做两件事：`[project]`（name / version / description / `requires-python = ">=3.10"`）
  与 `[tool.pytest.ini_options]`（markers / addopts / testpaths 从 `pytest.ini` 原样搬入）。
  **`pytest.ini` 删除**（一件事只有一处配置）；`pytest --collect-only` 显示 `configfile: pyproject.toml`。
  依赖清单**仍只在 `requirements.txt`**，不在 `[project].dependencies` 重复（避免两个真相源）；
  打包配置（`[build-system]` / `[tool.setuptools].packages`）留到 src 包化那一步。
  README 结构树 `pytest.ini` → `pyproject.toml`；`tests/test_smoke.py` 的 `addopts` 注释跟改。
  **验证**：`pytest -q` **512 passed, 19 deselected**；`pytest -m smoke --collect-only -q`
  19/531 collected（与改前一致）。

- [x] **2026/12/14_22:15:26 · `user_behaviors` 瘦身 + 列名对齐**（2026-12-14）——
  **列名对齐**：`user_behaviors.session_id` → **`conversation_id`**（值本来存的就是会话 id）。
  改齐了：模型列名、`record_behavior` 的形参（仓储/服务/`BehaviorRecorder`/`Facade`/`BookingDatabase.save_booking`/
  `ConsultationProcessor.process_consultation`）、`_behavior_to_dict` 输出键；开发库已执行
  `ALTER TABLE user_behaviors RENAME COLUMN session_id TO conversation_id`（17 行数据保留）。
  **瘦身**：`bookings` 是预约事实的唯一来源，行为流水**只存指针** `{"booking_id": <id>}` ——
  不再抄 game/player_count/host_id/host_name/start_time/end_time/duration/preference；
  行上的 `host_id` 列也不写了（NULL）。连带删掉只为旧 `action_data` 存在的 `_booked_host_name()`。
  跟着改的两个消费方：
  ① `PreferenceManager.update_preferences_from_booking(user_id, draft, *, start_time, duration, host_id)`
     —— 直接吃这一单的 draft/时间，不读 `action_data`（`update_time_preference` 现收 datetime 或 ISO 串）。
  ② `PatternAnalyzer(behavior_service, booking_service)` —— `analyze_user_preferences` 改读
     `BookingService.list_user_bookings(user_id)`（新增，走 `bookings.get_by_user`，**已取消的不算**），
     `last_booking_date` 取最大 `start_time`；`Facade` 里注入 `provider.booking()`。
  **死参数顺手删**：`BookingService.save_booking(..., session_id, ...)` 从来没进库，删掉；
  改为**返回预约 id**（失败 `None`）—— 行为行要拿它当指针。
  **顺带修的真 bug**：`HostRepository.get_host_schedules` 的"当天"边界用 `end_time < 次日零点`，
  22:00–24:00 的档期（`end_time` 正好是次日 00:00）会被漏掉，晚上跑测试必红；改成
  「与当天有交集」`start_time < 次日零点 且 end_time > 当天零点`。
  回归用例：`tests/test_host_schedule_boundary.py`（4 条，时间全写死、与跑测试的钟点无关：
  22:00–24:00 属当天 / 23:00–01:00 两天都出现 / 00:00–02:00 只属次日 / 24:00 结束不漏进次日；
  反证：把条件换回旧版 → 3 条立刻红）。
  **验证**：`pytest` **512 passed**（新增 `tests/test_user_behavior_slim.py` 5 条：列名是
  conversation_id / 生产代码不许再出现 `session_id`（注释不算）/ 行为行只有指针且 host_id 为 None /
  偏好仍从 draft 回填 / 取消的单不计入分析；`test_user_behavior.py` 的历史改由 `BookingDatabase`
  落真实预约来造；`test_booking_write` 断言 `action_data == {"booking_id": id}` 且 `conversation_id == "s2"`）。
  **真机**：注册 z1 → 「预约卡卡颂，4个人，12月20号下午2点，自助」→「确认」→
  `bookings` 一行(6, 卡卡颂, 4人, booked, 45) / `user_behaviors` 一行 `{"booking_id": 6}`, host_id NULL,
  conversation_id `live-conv-1` / `user_preferences` 仍是 time 下午 · duration 45 · game 卡卡颂 · host_type self_play；
  天气提醒照常（12/20 14:00 体感 -4°C，无建议句）；`GET /api/user-behavior/analysis` 200。
  **另**：删了 `docs/bookings-table.md`、`docs/draft-lifecycle.md`，并清掉代码/README 里对它们的 4 处悬空引用；
  根目录 `uvicorn.err.log` / `uvicorn.log` 已删。
  **遗留**：`user_behaviors.host_id` 这一列现在已经没人写也没人读（只留在表结构里），
  要删列得再走一次迁移（SQLite `DROP COLUMN`），这次没动。

- [x] **2026/12/14_21:43:04 · 天气提醒加一句出门建议**（2026-12-14）——
  **拍板的四条**：放服务端（和 WMO 码表/风级表同层）；**只给一句**（优先级取最高）；
  低温阈值 **体感 < -10°C**（大连冬天体感常在 -6，用 0 会天天说）；**放弃"好天气兜底"**。
  **实现**：`mcp_servers/weather/server.py::advice_for(code, feels, precip, level)`，优先级
  雪 > 雨（雨码或降水概率 ≥ 50）> 很冷（< -10）> 天热（≥ 30）> 风大（风级 ≥ 6）> 有雾；
  都不命中就**返回空串**（平常天气不加话）。`format_forecast` / `format_weather` 末尾拼接：
  有建议时 `。建议`，没有就还是原句。阈值全写成模块常量并标了 `# 初定值，非上线设定`。
  **验证**：`pytest 503 passed`（新增 7 条：雪优先于一切 / 雨码与降水概率两种触发 / 49% 不触发 /
  -10 边界（< 才说）/ 热·风·雾阈值 / 平常天气空串 / forecast 与 current 两句都带得上）。
  **真机**：`12/15 22:00` 那单 → `…西北风3级。很冷，注意防寒。`；`12/20 14:00`（体感 -6）→ 无建议 ✓；
  `12/14 20:00`（体感 -16）→ `很冷，注意防寒。`。
  **未做**：跨小时取最差（只取开始那一小时，已定）；`out_of_range` 静默（已定）；2 小时内的单走 current（已否，统一 hourly）。

- [x] **2026/12/14_20:20:15 · 天气节点改名 `weather_reminder` + 按预约时段查预报**（2026-12-14）——
  **改名**：`weather_after_commit` → `weather_reminder`（节点名、函数名、`docs/graph.mmd` 同步；
  它已经不是"落单之后顺手查一下当前天气"，而是"提醒用户预约那一刻会是什么天"）。
  **按预约时间查**：
  ① 服务端 `get_weather(city, when)` —— 给了 `when`（"2026-12-20 15:00"）就走
     Open-Meteo 的 `hourly`（`start_date=end_date=当天`、`timezone=Asia/Shanghai`、含 `precipitation_probability`），
     按 `YYYY-MM-DDTHH:00` 精确取那一小时；没给 `when` 才查 `current`（保留旧行为）。
  ② 新增状态 **`out_of_range`**：Open-Meteo 只给约 15 天预报，超窗口返回 400 —— 实测
     2027-01-20 那单就是 `out_of_range`，此时只发"预约成功"、不发天气气泡。
  ③ `format_forecast()` 文案：`大连市12/20 14:00 预计：晴天，气温-1°C（体感-6°C），降水概率0%，西北风3级`
     （缺字段同样少说一句）；`parse_slot()` 认不出时间就当没有 `when`。
  ④ 客户端 `fetch(city, when)`，工具名 `get_current_weather` → **`get_weather`**。
  ⑤ 节点读 `last_saved["start_time"]` 传下去，不再是"当前天气"。
  **验证**：`pytest 496 passed`（新增 5 条：parse_slot / 按小时取数并校验时区与参数 /
  不给时间仍查 current / 超窗口 out_of_range / 小时不在列表算 upstream）；
  图时序测试断言 `whens == ["2026-11-28 15:00"]`（问的是这一单的预约时刻）。
  **真机**：12-20 那单 → `大连市12/20 14:00 预计：晴天，气温-1°C（体感-6°C），降水概率0%，西北风3级`；
  2027-01-20 那单 → 只有预约成功，`turn_diagnostics.weather = out_of_range`。

- [x] **2026/12/14_17:46:43 · 天气拆成独立节点 + 按节点流式输出**（2026-12-14）——
  **目标**：用户先看到"预约成功"，几秒后天气作为第二条追上来（之前两条同一刻到达）。
  **改法**：
  ①新节点 `graph/nodes/weather.py::weather_after_commit` —— 读 `last_saved`（commit 后草稿已清空），
    取天气、写 `diag["weather"]`、`push` 一条 `[REPLY][天气助手]`；失败只记状态，绝不影响落单。
  ②主图 `commit → weather_after_commit → end_turn`（14 节点 / 20 边，`docs/graph.mmd` 已重生成）。
  ③`commit` 不再碰天气与 `CITY`（写库与读外部数据彻底分开）。
  ④`api/chat_handler_graph.py`：`ainvoke` + 切片 → **`astream(stream_mode="values")` + 增量发**。
    `_new_segments()` 只发"比上次多的"思考行/回复段/追问；
    `end_turn` 会给整段并写 `reply_text`，**带这个字段的快照就是收尾快照**，流式那层跳过它（否则重复发一遍）。
  **踩到的坑（记下来）**：`reply_text` 会随 checkpoint 跨轮残留，导致"每份快照都像收尾快照"、
  一条都不发；修法是 `turn_entry` 的 RESET 里把它清空。
  **验证**：`pytest 491 passed`（新增 1 条时序测试：慢天气 0.3s → 成功文案先到、天气晚到 ≥0.2s；
  另把 3 个假 app 从 `ainvoke` 改成 `astream` 替身）。
  **真机计时（`/chat/stream` 客户端打点）**：`预约成功` 在 **0.13s** 到达，`当前天气` 在 **2.21s** 到达 —— 差 2.1s；
  浏览器里仍是两只气泡（`预约助手` + `天气助手`），顺序不变。

- [x] **2026/12/14_17:32:47 · 预约成功与天气分成两只气泡**（2026-12-14）——
  **为什么**：天气原先拼在"预约成功！"后面（`f"{text}
{weather}"`），
  用户看到的是一大段；而且 `end_turn` 会把一轮拼成**一段文本**（它的 docstring 就写着"一个气泡"），
  前端 `updateLastBotMessage` 把这整段塞进同一只气泡。
  **改法**：①`config/speakers.py` 新增 `SPEAKER_WEATHER = "天气助手"`（含 REPLY/THOUGHT 前缀）；
  ②`commit` 改成推两条回复：`[REPLY][预约助手]预约成功…` + `[REPLY][天气助手]…天气…`，天气为空就只推一条；
  ③前端 `updateLastBotMessage` 把 `天气助手` 那段单独收集，**另起一只气泡**（本次回复只建一次，
  后续增量都更新它），并给它单独的 `.bot-weather` 样式与 `bot-speaker` 标签；
  ④`finish` 的 docstring 改成"拼成一段文本 ≠ 一个气泡"，免得下次有人按老注释理解。
  **验证**：`pytest 490 passed`（新增 2 条：两段且顺序正确 / 没天气就只一条；
  反证把天气塞回成功文案 → `assert 1 == 2` 立刻红）；**浏览器真机**（注册 z2 → 预约 → 确认）：
  DOM 里 4 只气泡，最后两只是 `预约助手 ✅ 已为您预约…` 和 `天气助手 大连市当前天气：晴天，气温-8°C…`，
  顺序正确、样式区分（浅蓝底 + 左边框）。

- [x] **2026/12/14_13:49:15 · 门店城市收到 `config/store.py`**（2026-12-14）——
  **改前**：`"大连市"` 出现在 6 处 —— `graph/nodes/commit.py` 调天气时写死一次，
  `mcp_servers/weather/server.py` 的 4 个函数默认值各写一遍，评估桩里还有一份。
  换城市要翻三个文件，而且天气服务本来不该知道"这家店在哪"。
  **改后**：`config/store.py: CITY = "大连市"` 是唯一来源；`commit` 显式 `fetch(CITY)` 传下去；
  天气服务**没有自己的城市默认值**（`city=""`），不给城市就返回 `no_city` 且不发请求 ——
  "服务不认识门店、调用方决定问哪里"，职责分开。
  **守卫**（`tests/test_store_city.py` 3 条）：城市字面量只许出现在 `config/store.py`、
  `commit` 必须 `await fetch(CITY)`、天气服务的三个函数签名默认值必须是空串。
  **验证**：`pytest 487 passed`；真机约成回复仍是"大连市当前天气：…"，`turn_diagnostics.weather = ok`。

- [x] **2026/12/14_13:34:37 · 天气 MCP：超时口径 + 失败语义 + teardown**（2026-12-14，原 #33）——
  **① 数据源与超时（已由重写解决）**：server 改走 Open-Meteo，不再需要 `OPENWEATHER_API_KEY`；
  服务端预算 2.5s < 客户端 5.0s，方向正确，失败返回空串、不再吐假天气。
  **② 拿到天气的概率（本轮补）**：坐标缓存（城市 → lat/lon/name）+ 分档预算（缓存命中 2.5s / 冷启动 4.0s）+
  **进程级连接池**。实测改前 **空 2/10、平均 2.31s**，改后 **空 0/12、平均 0.50s、稳态 0.24s**；
  只放宽预算仍有 1/10 空 —— 主因是每次调用新建 `httpx.AsyncClient`、每次重做 TLS 握手。
  **③ 失败语义（本轮补）**：服务端返回 `{"status","text"}`，status 分 `ok / no_city / upstream / timeout`；
  客户端解析后写 `last_status`，`commit` 把它记进 `turn_diagnostics.weather`
  （以前只有 `ok`/`fail`，分不出"城市不存在"和"网络超时"）。
  **④ 降级拼接（本轮补）**：`format_weather` 只要求城市和气温，缺湿度/风/当日高低温就少说那一句，
  不再"任一字段缺失整句消失"。
  **⑤ teardown（本轮补，彻底版）**：客户端改成 **owner task 独占 session** ——
  `_serve()` 一个 task 里 enter / call / exit，`stop()` 只是 cancel 这个 task，
  退出照样发生在它自己身上。守卫 `test_exit_runs_in_the_same_task_that_entered` 直接断言
  enter/exit 的 task 名相同且为 `weather-mcp-owner`；`test_stop_from_another_task_...` 复现旧 bug 的场景。
  **验证**：`pytest 484 passed`（天气服务端 22 条 + 客户端 12 条）；真机连续两单都带上
  "大连市当前天气：晴天，气温-6°C（体感-14°C），湿度52%，北风4级，今日-10~-6°C"，
  日志里**不再出现** `Attempted to exit cancel scope in a different task`。

- [x] **2026/12/13_22:25:50 · 仓储接口的 5 个零调用方法清掉 + 立"有声明必须有调用方"的守卫**（2026-12-13）——
  **扫描结论**：`interfaces.py` 26 个方法里，生产代码零调用的除了已知 4 个
  （`update_host` / `delete_host` / `get_game_by_name` / `delete_schedule`），还有 **`update_schedule_status`**
  （只在测试里出现过；而改档期状态实际是在 `booking_repository.cancel()` 里直接
  `session.query(HostSchedule).update(...)` 做的 —— 这个方法被绕过去了）。
  **处置**：5 个全部删除（抽象声明 + 实现），`db/repositories/game_repository.py` 顺带去掉未用的 `Optional`。
  **理由写进 `db/base/interfaces.py` 的模块说明**：接口面越小越好；新增 update/delete 必须同时有调用点和测试；
  管理后台真要做时按需加（加一个方法 + 一条测试，成本远低于留一个没人验证的方法）。
  **守卫**：`tests/test_repository_api_surface.py` —— AST 解析 interfaces 的每个方法，
  在全仓库生产目录里找 `name(` 调用（排除 `def` 行、注释、`tests/`），**有声明没调用方就红**；
  另加一条"那 4 个不该被顺手加回来"。反证：塞一个 `a_method_nobody_calls` → 立刻报出来。
  **验证**：`pytest 456 passed`；真机（新账号 n1）预约卡卡颂 → 确认 → 取消 → 「我的预约」全通，
  库 `bookings.status=cancelled`、自助单不占档期；测试账号与 thread 已清。

- [x] **2026/12/13_21:59:48 · 按 thread 前缀清 `checkpoints.db`**（2026-12-13）——
  **做出来的工具**：`tools/prune_checkpoints.py` ——
  `--orphans`（默认模式，按"thread 的主人还在不在"判定）/ `--prefix conv-116-`（精确到一条会话）；
  **不带 `--apply` 就是 dry-run**；落盘前自动备份 `data/checkpoints-backup-<时间>.db`；`--vacuum` 回收文件空间。
  `thread_id` 形如 `conv-<user_key>-<conversation_id>`，而 conversation_id 是 UUID 自带连字符，
  所以解析用 `^conv-(\d+)-` 只取第一段数字 —— 这条有单测钉着，不然会误伤别人的会话。
  **实测**：清理前 `80 thread / 21.6 MB`；`--orphans` 命中 **78 个（2550 条检查点、15724 行 writes）**；
  执行后 **剩 2 个 thread（`conv-1-default` 175 条、`conv-2-default` 177 条）**，
  `VACUUM` 后 **21.6 MB → 2.96 MB**。
  **没删坏**：用 `SqliteSaver.get_tuple()` 读保留的两条 thread，都能正常反序列化
  （`conv-1-default` turn_no=18、`conv-2-default` turn_no=19，draft/pending 均为空）。
  **守卫**（`tests/test_prune_checkpoints.py` 6 条）：UUID 前缀解析、dry-run 不删、只删给定前缀、
  孤儿模式保留现有用户、落盘前必有备份、没目标时直接报错退出。`pytest 454 passed`。

- [x] **2026/12/13_21:15:56 · 改名 `session_id → user_key`，打通 `conversation_id`**（2026-12-13）——
  **改前事实**：`state["session_id"]` 的值是 `user-<id>`（用户键），而真正区分对话的
  `conversation_id` 只在 `ProcessUserInput_stream(..., conversation_id="default")` 签名里 ——
  路由没传、前端没发，于是**每个用户只有一条 thread** `conv-<id>-default`，多开窗口必然串味。
  **改动**：①`graph/state.py` 的 `session_id` 拆成 `user_key`（用户键）+ `conversation_id`（会话 id）；
  ②`commit.py` / `consult.py` 改读 `conversation_id`（`user_behaviors.session_id` 那一列名不动，
  但存的值现在是**会话 id**，语义终于对得上）；③`build_live_deps(session_id=...)` 是**死参数**
  （声明了从未使用）→ 删除，6 处调用点同步收口；④`web/routes.py` 的 `ChatRequest` 加
  `conversation_id`，`/chat/stream`、`/chat` 透传，`/chat/reset` 收 `?conversation_id=`；
  ⑤前端 `index.html` 用 `crypto.randomUUID()` 存 `sessionStorage`，"清空对话"后**换新 id**
  （即使删 thread 失败也不会写回旧对话）。
  **验证**：`pytest 448 passed`（新增 `tests/test_conversation_id.py` 6 条：路由透传、缺省 default、
  reset 只清当前、两条会话两个 thread、state 字段名守卫、`graph/` 里不许再读 `"session_id"`）。
  两条反证都验过会红（去掉透传 / consult 改回读 session_id）。
  **真机**：同用户 A/B 两条对话 —— A 填草稿并「确认」落单，B 全程看不到 A 的草稿（回"当前没有进行中的预约"）；
  `reset B` 之后 A 的预约仍在。
  **浏览器真机（走 UI，不是 curl）**：注册 → 发「预约血染钟楼…」→ 前端生成 `sessionStorage` 里的 UUID 并发出去，
  回复确认摘要；点「清空对话」→ 弹确认框 → 确认后 id **换新**（`36ead516… → 4cca4dc7…`）、屏幕只剩欢迎语；
  再发「我的预约」→ 回"当前没有进行中的预约"。
  服务端佐证：`checkpoints.db` 里新 thread `conv-3-4cca4dc7-…` 有 10 条检查点，
  **旧 thread `conv-3-36ead516…` 为 0 行**（`/chat/reset?conversation_id=` 真删了它），
  而同用户另一条 `conv-3-A`（37 条）纹丝不动 —— 重置只清当前。`grep -rn '"session_id"' graph/ api/ domain/` = **0**。

- [x] **2026/12/13_19:56:32 · 测试/评估不许写开发库（B 方案）+ 清理 304 个账号**（2026-12-13）——
  **触发**：`users` 表 306 行，其中 295 个是 `cookie-xxxxxxxx`（`display_name` 全是「小林」）。
  查代码纠正了上一轮的错误猜测（"页面匿名访问就建一个"）：应用里**没有**访客注册路径，
  真正来源是 `tests/test_auth_session.py` 用**真 app + 默认 DSN** 注册，**每跑一次 pytest 就多一个**
  （实测 294 → 295）；`tools/eval_conversations.py` 也在写（`user_behaviors = 'eval'` 78 行）。
  **B 方案三件事**：
  ①**隔离**：`tests/conftest.py` 新增 `app_client` 夹具（`auth_service.shared_router` 指到 `tmp_path`），
     `test_auth_session` 改用它；
  ②**守卫**：`pytest_sessionfinish` 比对开发库 `users/bookings/user_behaviors/turn_diagnostics/user_preferences`
     行数，变了就打印并 `exitstatus=1`。反证：把测试改回真库 → `users: 305 → 306`、退出码 **1**；还原后 0；
  ③**清数据**：删 304 个账号（保留 `DJ`/D酒红、`太一`）+ 连带行（行为 6、诊断 34、偏好 17）；
     额外清掉 `user_behaviors='eval'` 78 行、`turn_diagnostics` 孤儿 51 行（含 `user_id IS NULL`）。
  **顺带修的根因**：`build_live_deps(db_path=...)` 原本**只覆盖一半依赖** ——
  `ConsultationProcessor` 里 `provider.user_behavior()` 没带 dsn，咨询链路照样写开发库
  （实测评估跑完 12 → 17 行）。已让 `ConsultationProcessor` 接 `db_path` 并由 ports 传下去；
  `tools/eval_conversations.py` 改为**复制开发库做工作副本**再跑（要真实数据，不能空库）。
  **验证**：`pytest 442 passed` 且跑前跑后开发库行数一致；
  `eval_conversations --runs 1` → **34/34** 且开发库 `user_behaviors` **17 → 17**（修前是 +5）；
  最终开发库：`users 2 · bookings 0 · user_behaviors 12 · turn_diagnostics 12 · user_preferences 5`。
  备份：`data/backup-20261213-194804.db`。
  **约定（写在这儿免得第四次）**：测试与工具一律不许写 `data/boardgame_booking.db`；
  需要真数据就**复制副本**，需要假数据就用 Fake/Stub。

- [x] **2026/12/13_19:15:41 · 「那人明天有空吗」被判成 slot**（2026-12-13）——
  **根因**：上一轮给 slot 加的规则是"**带出至少一个槽位值**（…时间…）即可"，而「明天」就是时间
  → 机械命中了 slot，`question` 里那句"有人名和时间也算 question"被更强的规则压过去了。
  **修法（改判据的分类维度，不是加词表）**：把两者的区别从"有没有槽位值"改成**言语行为**——
  `question` = **询问**（整句在问别人有没有空/几点/谁），`slot` = **陈述或要求**（我要约、4个人、就明天三点吧、留4个位置）；
  并在 `slot` 的边界里明写"光有时间或人名不算，整句在问就是 question"。
  **探针扩容**（防过拟合到单句）：+5 条 —— `陈屿明天有空吗`、`四点还有位子吗`、`明天下午有人吗`（询问式带时间/人名）、
  `就明天三点吧`、`给我留4个位置`（陈述/祈使）。现在 **37 条**。
  **验证**：探针 **37/37 × 3 遍全过**（此前 32 条里这条 3 遍错 1 遍）；`pytest 442 passed`；
  `eval_conversations --runs 2` → **34/34、flaky 0**；
  真机：新会话「就明天三点吧，4个人」→ 预约助手记下槽位；「那人明天有空吗」→ **咨询助手**「没有找到这位主持人」
  （走咨询、不再开新单）；「陈屿明天有空吗」→ 咨询助手追问具体日期时间。
  **观察（不一定是问题）**：在一段连续问档期的对话后，用户再说「就明天三点吧」会被当成在回答
  「哪一天几点」而走咨询，不回"已记下"。这是上下文导致的解读，不是本次改动引入的；
  若要做成"陈述优先落单"，需要单独讨论。

- [x] **2026/12/13_11:49:05 · 「resume 判据形同虚设」是误诊，已纠正**（2026-12-13）——
  **原诊断（错）**：「继续/下一步吧」被 NLU 判成 slot，说明 resume 判据没生效。
  **实测（对）**：直接调模型，原始输出就是 `{"intent":"resume",...}` —— 提示词一直是对的；
  是 `graph/nlu.py::understand()` 里有一行**故意的改写** `if intent == "resume": → slot + slots={}`，
  语义是"没带新信息，让 commit 去问缺什么"，下游也没有任何节点真的处理 resume。
  这行从 `Rename orchestration to graph` 起就在（不是我加的）。
  **改动**：①6 条 resume 探针的期望改成折叠后的对外契约 `slot`，`why` 里写明原因；
  ②新增 `tests/test_nlu_resume.py`（3 条）钉住折叠语义：resume → slot、槽位清空、`clear=True`；
  ③`understand()` 注释补一句"返回值里永远不会出现 resume，别把它当判错"。
  **顺带**：改 `slot` 判据（判 slot 的前提是**带出槽位值或有明确预约动词**）后，
  「继续/接着弄/继续吧/然后呢」这类原本被判 slot 的，现在是"folded slot"（同一结论但来源正确）；
  探针 **32 条 × 3 遍 = 31/32**（剩下那 1 条是 `11:23:54` 的「那人明天有空吗」，3 遍里 1 遍错）。
  **验证**：`pytest 442 passed`；`eval_conversations --runs 2` → **34/34、flaky 0**（提示词改过，必须重跑）。

- [x] **2026/12/13_11:23:53 · 提示词三版 A/B：顺序 / 重排 / 分组**（2026-12-13）——
  **做法**：`render_rules()` 加 `order|reorder|group` 三变体（环境变量 `NLU_RULES_VARIANT` 切换）。
  reorder = 穷举 10! 得到的最优相邻顺序（两两相邻的易混边 4/12 → 8/12）；
  group = 按易混聚类分三组（预约信息流 / 确认与换人 / 兜底），每组前加一条组内决策链。
  **结果（2 把尺子）**：①34 条对话评估 × 2 遍 → 三版**都是 34/34、flaky 0**；
  ②26 条意图边界探针 × 3 遍（`tools/probe_intents.py`）→ 三版**都是 23/26，错的三条一模一样**。
  **结论：打平，不做分组。** 提示词长度 3317 字不变（group 版反而 +306 字，因为组标题和决策链要额外写），
  分组/重排的收益在数据上不存在，代码已删除（不留死开关和死分支）。
  **顺带产出**：`tests/fixtures/intent_probes.json`（26 条最小对立对，每条带 why）+ `tools/probe_intents.py`。
  这把尺子比对话评估灵敏得多 —— 34 条对话对提示词改动完全不敏感，探针一上手就抓出 3 条错。

- [x] **2026/12/12_23:45:09 · 意图判据表：提示词改结构**（2026-12-12）——
  起因：`SYSTEM_PROMPT` 2394 字符按"说话顺序"堆，`slot` 被提到 8 次、`question` 7 次、`cancel` 7 次，
  同一意图的判据散在 4 段里；**5 个意图（chitchat/agree_host/reject_host/agree_summary/reject_summary）
  从来没被描述过**。往中间插一句就会切断上一句（上一轮插 cancel 时把 status 那句切成两半，
  留下悬空的「哪怕句子里出现了人名和时间」）。
  **改动**：新建 `graph/intent_rules.py`（11 行 `IntentRule`：定义 / 用户会这么说 / 不是这个 /
  和谁容易混 / 边界），`render_rules()` 拼进提示词；`nlu.py` 改为 `_HEADER + render_rules() + _FIELD_RULES`
  三段拼接，字段约定与判据物理隔开；`intent 只能是…之一` 由表生成。
  **顺带修 `15:13:03`**：`chitchat` 定义收窄到"打招呼/客套/道谢"，域外事实问题归 `question`（走咨询、
  查不到就如实说"暂时没有相关资料"）；`classify.py` 的 `"好的。"` 改成说明能做什么；`graph/text.py`
  的空回复兜底同样改掉。
  **守卫**（`tests/test_intent_rules.py` 6 条 + `test_graph.py` 1 条）：表 ↔ 校验器意图集合一致、
  每行字段非空且有反例、渲染能进提示词、**判据不许以逗号/顿号结尾（句子被切断就红）**、无重复行、
  闲聊回复不许是"好的。"。三类反证都验过会红。
  **验证**：`pytest 439 passed`；`eval_conversations --runs 2` → **34 条全过、flaky 0**
  （新增「域外问题不落闲聊」「闲聊不只回一句好的」）；NLU 探针 11 句 ×2 全对；
  真机：火星/股市 → 咨询助手如实说没有资料，你好 → 说明能帮什么，营业时间/预约照旧。

- [x] **2026/12/12_12:03:45 · NLU 判不出「取消预约」**（2026-12-12）——
  **先量再改**：写了 A/B 脚本（同一批句子 × 3 遍，`temperature=0`），对比新旧提示词：
  旧提示词 **6/8 不合格** ——「我要取消明天下午的预约」三种结果（status/cancel/cancel）、
  「退订」出现 unclear、「不去了」2/3 判成 unclear、「取消第一个」有时判成 status、`cancel_targets` 恒为 None；
  新提示词 **0/8 不合格**。
  **改动**：① 提示词补 `cancel` 判据（"取消已经落下的预约"；"还能取消吗/怎么取消"仍是 status；
  **单独一句「取消」也是 cancel，只有带预约信息才是 slot**）+ 顶层字段 `cancel_targets`
  （候选序号，从 1 开始，可多个；"都取消"=全部；说不清不许猜）；
  ② `graph/nlu.py` 归一化 `cancel_targets`（只留 ≥1 的整数、字段恒存在、非 cancel 一律置 None）；
  ③ `graph/pending.py::read_answer`：候选选择类 pending（`known.cancel_ids`）**不再用词表解析**，
  返回 None 交给 NLU —— 否则"取消第一个"会被 `looks_like_cancel` 吞成"取消本次填写"；
  ④ `graph/nodes/entry.py`：`__cancel__` 只在**有草稿**、或**库里没有未开局的单**时按"放弃填写"处理；
  有未开局的单时让位给 NLU（否则"取消第二个"永远走不到取消分支）；
  ⑤ `graph/nodes/booking.py`：候选 pending 存 `cancel_ids` + `cancel_lines`，按 NLU 给的序号映射成 id，处理完清掉 pending。
  **回归**：`tools/eval_conversations.py --runs 2` → **32 条全过、flaky 0**（含原有的预约/咨询/状态用例）；
  新增 5 条取消用例（取消/退订/不去了/还能取消吗/填写中说取消）。
  **单测**：`test_nlu_cancel_targets.py` 3 条（归一化/非 cancel 丢弃/未给目标为 None）、
  图级 2 条（候选选择让位给 NLU、序号→id 映射）—— 都有"改回即红"的反证。**432 passed**。
  **真机**：两条未开始的单 → 「取消」列出 2 条候选 → 「取消第二个」只取消卡卡颂，血染仍 booked。
  注意：那次真机还暴露了「裸『取消』被判成 slot」——已补进提示词并复测。

- [x] **2026/12/12_11:55:58 · B 方案：`bookings` 表 + 真取消**（2026-12-12）——
  **数据层**：`db/models.py::Booking`（17 个字段 + 两个索引）、`db/repositories/booking_repository.py`
  （`create_with_schedule` / `get` / `get_by_user` / `get_upcoming` / `cancel`，取消用条件更新
  `WHERE status='booked'`）、`db_router.bookings` 挂上。
  **单事务**：`BookingService.save_booking` 走 `create_with_schedule` —— `bookings` 与
  `host_schedules(busy, booking_id=booking.id)` 一个 `session_scope`；失败一起回滚
  （测试 `test_failed_schedule_insert_leaves_no_booking` 用 monkeypatch 造了档期插入失败）。
  **取消规则**：`cancel_booking(user_id, ids)` —— 无单 → `no_booking`；多条且没指定 → `needs_choice`
  （**一单都不取消**）；指定 → 逐单校验归属与 `MIN_CANCEL_LEAD=2h`（初定值），
  能取消的置 `cancelled` 并释放档期，不足 2 小时的进 `too_late`。
  **展示**：`api/host.py` 四个排班接口一律只返回 `busy`（`cancelled` 只保留在库里，不对前端展示）；`classify.status` 改成先读库（跨会话），`last_saved` 仅兜底。
  **文案**：`message_builder` 新增 6 条（进行中列表 / 取消成功 / 太晚 / 候选列表 / 没有可取消 / 没找到）。
  **顺手修的两个**：① `needs_choice` 原来 `stop_reason=""`，会接着问"想玩哪款"→ 改成 `clarify_asked`
  （守卫 `test_multi_candidate_cancel_lists_them_and_stops`，改回即红）；② `entry` 里摘要在等"确认"时
  说"取消/算了"→ 只放弃本次填写，不再当成"不确认"重问一遍。
  **测试**：`tests/test_booking_cancel.py` 10 条（原子性/自助无档期/取消释放/重复取消/2 小时/多候选不猜/
  批量/别人的单/跨会话读库）+ 图级 2 条。**424 passed**。
  **真机**：落单 → 「取消」→ 回"已取消：…这段时间已经放出来了"，库里 `bookings.status=cancelled`、
  档期 `cancelled`、`is_host_available` 立刻 `True`；2 小时内 → 拒绝并让致电；多条 → 列出候选（见下）。
  **老库验证**：真实库副本 `DROP TABLE bookings` 后用新代码打开 → 表与两个索引自动建回，原有数据不动。
  **未完成**：① 多候选的"下一句选择"（"取消第一个"）要等 NLU 给结构化目标 —— 见 `2026/12/12_12:03:45`；
  ② `commit_write` 还没把 `booking.id` 写回 state（目前没有消费者，先不加）。

- [x] **2026/12/12_00:29:00 · 取消的止血（a）**（2026-12-12）——
  真机 bug：落单后说「取消」→ 回「预约已取消。」，但 `host_schedules` 那行仍 `busy`。
  **本次只做止血**（B 方案见下一条待办）：
  ① `graph/nodes/booking.py` 的 `intent == "cancel"` 文案改为
  「已取消本次填写；之前已经落单的预约不受影响，需要改约请提前 2 小时联系门店。」——
  不再声称取消已落单的预约；
  ② 顺手发现一个结构问题：`book → commit` 是**无条件边**，只在 book 里设 `stop_reason` 停不住，
  取消后仍会紧接一串"想玩哪款/几位/几点"。修法是在 `commit_check` 入口认 `stop_reason` → `commit_action="end"`。
  守卫两条：`test_cancel_after_a_saved_booking_does_not_claim_it_was_cancelled`（文案 + 不该再问槽位）、
  `test_commit_check_stops_when_the_turn_already_ended`（去掉短路即红：`assert 'ask' == 'end'`）。
  **412 passed**；真机：落单 → 「取消」→ 只回一条如实文案，不再追问，档期仍 busy（符合 A 的边界）。

- [x] **2026/12/09_13:56:56 · 推荐能力的数据层残留**（2026-12-11）——
  选择"一起删"：`db/models.py::UserRecommendation`（表 `user_recommendations`，开发库 0 行）、
  仓储三个方法 `create_recommendation` / `get_pending_recommendations` / `mark_recommendation_sent`、
  转换助手 `_recommendation_to_dict`、`db/base/interfaces.py` 里三处 `@abstractmethod`、
  `db/__init__.py` 的导出，全部删除。
  **注意区分**：`domain/booking` 里的 `is_recommendation` / `create_host_recommendation_message`
  是"点名的主持人没空时换一位"的**另一种功能**，与本次删的数据层无关，保留。
  **开发库**顺手 `DROP TABLE user_recommendations`（0 行），现在 8 张表与新库一致。
  守卫 `tests/test_bootstrap.py::test_new_database_has_no_recommendation_table`
  —— 把模型加回去立刻红（`assert 'user_recommendations' not in {…}`）。
  **410 passed**；真机：咨询/预约/确认全通，日志无 error。

- [x] **2026/12/11_14:05:24 + 13:45:00 · 种子数据移入 config/，读路径不再写库**（2026-12-11）——
  **数据**：`config/seed_hosts.py`(8) / `seed_games.py`(6) / `seed_knowledge.py`(13)，纯字面量，
  主持类型引用 `HostType.PRO_HOST.value` 等常量（写错立刻报错，而不是裸字符串）。
  **执行**：新增 `bootstrap/seed.py` —— `validate()`（重名、性别、人数区间、主持类型、知识字段）+
  `seed_hosts()` / `seed_games()` / `async seed_knowledge()` + `seed_all()`；**只在空表时写**、幂等；
  知识走 `service.add_document()`（而不是直接写仓储），这样向量与索引代次都由服务负责。
  原 `HostService._fill_missing_genders`（按名字补性别）**判断为不需要，直接删除** —— 老库兼容已在本轮前面砍掉，
  新库种子自带性别；保留它只会诱导"库里有半份数据也能凑合"的假设。
  **services 变纯 I/O**：删掉三个 `default_*` 字面量、`initialize_default_*`、
  `KnowledgeService._create_default_knowledge`；`get_host_by_name/by_id/by_type` 改成在缓存名单上内存过滤；
  `list_games` 纯查询；空表时只记 error（"是否漏了 bootstrap.seed_all()"），不写库。
  **app.py**：`await seed_all()` **在** `knowledge_service.initialize()` **之前** ——
  两者职责不同：种子写数据行，`initialize()` 建 FAISS 索引并把 `initialized` 置真
  （`search_with_meta` 有这个守卫：未初始化直接返回空）。顺序反过来空库会先报一次"知识表为空"的假警报。
  **测试**：5 个文件补显式种子（booking_rules / booking_write / host_cache / knowledge_semantics / knowledge_freshness）；
  新增 `tests/test_bootstrap.py` 7 条：种子模块只有字面量（塞个函数就红）、services 无种子痕迹（AST）、
  主持人/游戏幂等、知识幂等、**读路径不写库**（空库读出空表且库里仍为 0）、两条校验。
  **效果**：`get_host_by_name` **646 µs → 1 µs**；`409 passed`。
  **真机**：把 `data/boardgame_booking.db` 移走重启 → 日志 `主持人种子已写入：8 位 / 游戏目录种子已写入：6 款 /
  知识种子已写入：13 条` → 咨询「几点关门」答 22:00、预约血染+陈屿、确认成功；恢复原库后数据完好。

- [x] **缓存一致性收尾：删 hours 缓存 + hosts 版本号按库分**（2026-12-11）——
  **① 删掉 `domain/factual/hours.py` 的缓存与 `invalidate()`**：实测 `search_by_category` 中位 **0.45 ms**，
  而缓存要配一整套失效机制（知识可能被别的进程/脚本/后台任务改）。删掉后"改了知识下一次就生效"
  变成**结构上成立**，不再依赖 `api/knowledge.py` 记得调三处 `invalidate()`（那三行和 import 一并删了，
  守卫 `test_knowledge_writes_invalidate_hours` 也随之退役，替换成
  `test_a_knowledge_change_is_visible_on_the_next_call`）。
  **② `hosts` 版本号按库分**：`_hosts_versions: Dict[str, int]`，键用
  `HostRepository.cache_key()`（`engine.url` 字符串），读写都走 repo 的 `version()` / `_bump_version()`；
  写 A 库不再让 B 库缓存作废。守卫 `test_version_is_counted_per_database`。
  **404 passed**；真机：问「几点关门」→ 22:00；管理页 PUT 改成 10:00–23:00 →
  **同一进程、不重启**再问 → 23:00；改回 → 22:00。全程没有任何 `invalidate` 调用。
  **注意**：`db/base/session_manager.py` 的老库补列迁移在本轮里**第三次从工作区消失**
  （`git status` 干净、`HEAD` 也没有），已重新加回；建议尽快提交这个文件。

- [x] **2026/12/09_21:22:45 · services 杂项**（2026-12-11）——
  **① 主持人名单缓存（已改成「自己发现过期」）**：仓储层新增写入版本号
  （`db/repositories/host_repository.py` 的 `hosts_version()` / `_bump_hosts_version()`，
  `add_host` / `update_host` / `delete_host` 各 +1）；`HostService.get_all_hosts()` 比对版本，
  不一致就重读 —— 不再要求调用方「记得调 invalidate_cache()」（那个方法留着，只给「绕过仓储直接改库」用）。
  同时缓存从「全进程一格」改成**按 dsn 分格**（以前两个库会共用一个 slot），并加 `RLock` 防并发重建。
  守卫：写库后**不手动失效**也能读到新人；缓存每个库一格（结构守卫，故意改回单格即红）。
  **② 预约单号（改成真 id）**：`save_booking` 先插档期拿到 `schedule_id`，再用它回填 `booking_id`，
  删掉 `int(time.time()*1000)`（毫秒时间戳伪单号，同毫秒会撞、库里对不上任何行）；
  自助分支加注释说清「**不占档期，但预约事实记在 `user_behaviors(action_type=booking)`**」。
  （原条目写「自助 return True 但不写任何记录」**不成立**：`BookingDatabase.save_booking` 一直会记行为。）
  守卫 `tests/test_booking_write.py` 2 条：单号 == 档期行 id 且 < 10^10；自助不写档期但行为表有一单（含时长/人数）。
  **③ embedding 化石注释与废参数**：`services/text_embedding.py` 已在「Embedding: reuse + async」那轮清理干净，
  本次复核查无 `# utils/embedding_matcher.py`、`embed_input` 只剩 `input_text` 一个参数 —— 无需再改。
  **402 passed**；真机：预约血染+陈屿 → 档期 `id=3, booking_id=3` ✓；预约璀璨宝石+自助 →
  **没有新增档期行**，行为表出现一单（`game=璀璨宝石 2026-12-13 10:00 人数=3 host_id=None`）。

- [x] **2026/12/10_23:36:30 · 老库缺 hosts.gender 一开就崩**（2026-12-11）——
  根因：改名那轮（`3834887 appointment → booking`）把 `SessionManager._ensure_host_gender_column()`
  连同它的调用一起删了。`create_all` **只建缺的表，不给已有的表加列**，于是老库
  （升级前建的、hosts 没有 gender 列）一按新模型 `SELECT hosts.gender` 就 `No such column`，
  `initialize_default_hosts` 吞掉异常后返回空名单 —— 服务"能起来"但主持人全没了。
  修法：把补列方法原样恢复进 `db/base/session_manager.py`（`create_all` 之后立刻执行；
  非 SQLite 跳过；先查 `sqlite_master` 有没有 hosts，再 `PRAGMA table_info` 看有没有 gender，
  缺了才 `ALTER TABLE hosts ADD COLUMN gender VARCHAR`）。回填本来就还在：
  `HostService._fill_missing_genders()` 按默认名单补齐。
  **验证**：`tests/test_host_gender.py` 2 条通过；把调用删掉立刻复现生产报错
  （`no such column: hosts.gender` + `主持人初始化失败`）；拿**真实库**复制一份、`DROP COLUMN gender`
  后按新代码启动 → 不崩、8 位主持人性别全部回填、列已补上。
  **398 passed**（全量，0 失败）。
  **2026-12-11 决定**：**这段补列迁移与其测试已删除**。
  判断依据：`data/` 与 `*.db` 都在 `.gitignore`（`git ls-files data/` 为空），
  数据库只存在于跑过老版本的机器上；本项目没有「别人的老库」要兼容。
  代价写在「已知边界」：拿一份没有 `hosts.gender` 列的库启动会直接报
  `no such column: hosts.gender`；要救就手写一次 `ALTER TABLE`，或删库重建（种子里自带性别）。


- [x] **2026/12/09_22:41:56 · 短查询阈值 + 低于阈值问一次模型**（2026-12-10）——
  **先量再改**：新建 `tests/fixtures/kb_queries.json`（48 条标注：40 该答 + 8 不该答，13 篇真实知识）
  与 `tools/eval_kb_retrieval.py`（阈值扫描 / 词法兜底 / LLM 判官，带 `data/.eval_kb_cache.json`）。
  实测分布：正例 min 0.456、p25 0.621、median 0.684；负例 max 0.536 —— **正负重叠，单阈值切不开**。
  | 策略 | 答对 | 漏答 | 答错 | 误答 |
  |---|---|---|---|---|
  | 现状 0.60 | 31/40 | 8 | 1 | 0 |
  | 只降到 0.50 | 37/40 | 2 | 1 | 1 |
  | 0.50 + 2-gram | 39/40 | 0 | 1 | 1 |
  | **0.55 + LLM 判官** | **39/40** | 0 | 1 | 0 |
  **落地**：`MIN_SCORE` 0.6→0.55（一个数，服务层定义、检索器 import）；
  `KnowledgeRetriever(llm)` 改为两段式 —— 分数 ≥0.55 直接用，低于则问一次模型
  「这条知识能回答吗」，说能就留下。判官只在低于阈值时调用（实测 12/48 次、约 0.7s/次），
  判官自己报错则退回纯阈值（不连累检索）。`graph/ports.py` 把 llm 传进检索器。
  **走真实检索器复跑 48 条：39/40 答对、0 漏答、0 误答**（唯一"答错"是「可以自助玩吗」→[14,3]，
  第 3 篇在候选里，属标注歧义）。守卫 `tests/test_knowledge_gate.py` 6 条（高分不问模型 / 低分问 /
  模型说不能 / 无模型退回阈值 / 模型报错不炸 / 阈值只有一个数），把判官改成恒 False 即红。
  真机：「梅林是谁？」(0.456)、「地铁几号线？」(0.474) 现在都答得出来；「停车方便吗？」仍回
  「暂时没有相关资料」（知识库里确实没有停车信息）。**397 passed**（1 条既有失败见下）。

- [x] **2026/12/09_13:56:55 · 咨询行为没记进库**（2026-12-09）——
  根因：`_record_consultation_behavior` 只被 `process_consultation_stream` 调用，
  而**那个方法全仓零调用方**（图里调的是非流式的 `process_consultation`），
  所以 2026-11-26 之后 `user_behaviors` 再没出现过 `consultation` 记录。
  修法：`process_consultation(user_input, session_id="default_session")` 三条出口都记 ——
  命中（带 `knowledge_docs_used` / `categories`）、没命中（`docs=0`）、知识库故障三条都算"咨询发生过"；
  `consult` 节点把 `state["session_id"]` 传下去；**删掉死方法** `process_consultation_stream`
  （连带 `AsyncGenerator` / `REPLY_CONSULT` 两个没人用的 import）。
  顺带：记录从 `UserBehaviorFacade()`（构造时建一个 LLM 客户端）改为 `provider.user_behavior()`。
  守卫 `tests/test_personal_activity.py`：`test_consultation_record_uses_current_user`（改到 provider 的补丁点）
  + 新增 `test_every_consultation_is_recorded_even_without_a_hit`；删掉记录调用即红。
  **392 passed**；真机（登录用户 v60 两个问题）：
  「你们几点关门」→ 行为 1 条 `docs=1 cats=['营业时间']`；
  「你们支持开发票吗」→ 回复"暂时没有相关资料"，行为 1 条 `docs=0`。

- [x] **2026/12/09_21:22:44 · 错误语义分开 + 增量索引**（2026-12-09）——
  **① 故障不再伪装成"没查到"**：`KnowledgeService.search_with_meta` 的 `except` 从
  `return [], meta` 改成 `raise KnowledgeUnavailable(...)`（新异常类放在 `services/knowledge_service.py`）。
  上层分别处理：`ConsultationProcessor` 新增 `UNAVAILABLE_ANSWER`（"知识库暂时不可用，请稍后再试"），
  与原来的 `EMPTY_ANSWER`（"店里暂时没有相关资料"）**两句分开**；`/api/knowledge/search` 遇到它返回 **503**。
  **② 写路径改增量**：新增 `_index_add` / `_index_remove` / `_index_pos`（faiss `add` / `remove_ids`，
  删时同步 `document_ids.pop(pos)`，因为 faiss 会把后面的向量前移）；
  `add/update/delete` 只动一条，任一步失败才回退 `_build_vector_index()` 全量重建。
  **判断过不做**：`record_behavior` 失败仍返回 `False`、`get_user_behaviors` 失败仍返回 `[]` ——
  它们是**尽力而为的旁路**（记不上不该打断对话），和"检索坏了"不是一类；这条记在下面「已知边界」。
  守卫 `tests/test_knowledge_semantics.py` 6 条：故障抛异常 / 没命中不抛 / 新增不重建 /
  改一条替换向量（旧向量必须摘掉）/ 删一条摘掉 / 咨询的两句话必须不同。
  两条都做过"改回旧写法就红"的验证（`DID NOT RAISE KnowledgeUnavailable`、`新增一条不该重建整张索引`）。
  **391 passed**；真机：POST 后立刻搜到 0.728 → PUT 后搜到新内容 0.71、旧内容消失 → DELETE 后 0 条；
  全程 `构建向量索引完成` **只有启动那 1 次**（以前每次写都重建）。

- [x] **2026/12/09_13:56:57 + 21:22:43 · 进程级 router + 服务注入**（2026-12-09）——
  **一个进程一个 engine**：`db/db_router.py` 新增 `shared_router(dsn)`（threading + 按 dsn 缓存）
  与 `close_shared()`；六个服务的构造函数改成 `(db_path=..., router=None)` → `router or shared_router(db_path)`。
  **实例收口**：新增 `services/provider.py`（`host()` / `game_catalog()` / `booking()` / `knowledge()` /
  `user_behavior()`，`lru_cache`，按 dsn 区分）；domain 里所有 `XxxService()` 改成 `provider.xxx()`。
  **删掉“服务释放自己的 router”那套**：服务不再拥有 router，`close()`、`owns_router.py` mixin、
  `Deps.close()` / `_close_owned` 全部删除；`ChatRuntime` 淘汰/关闭只清缓存，不动数据库；
  `shutdown_system` 改调 `close_shared()`。`KnowledgeService.initialize()` 变幂等（共享实例不该被重复初始化）。
  **纠错**：原条目写“domain 12 处实例化”，实际是 **18 处** —— 之前的 grep 只数 `= XxxService(` 的形状，
  漏掉了 `return HostService()`、`BookingService(x) if ... else BookingService()`、`_catalog()` 这类。
  新守卫按正则扫全 `domain/`，第一次跑就抓出剩下 6 处（`booking_database` 2、`responder` 4）。
  守卫 `tests/test_runtime_cache.py` 8 条：缓存淘汰/LRU/stop 清理、服务共用一个 router、
  **服务里不许再定义 close()**、**服务不许自建 DatabaseRouter**、**domain 不许实例化服务**、
  **build_live_deps 不许新建 engine**。都做过“改回旧写法就红”的验证。
  **385 passed**；真机：启动 + 咨询 + 预约 + 确认全程 `从数据库加载了` **1 次**、`构建向量索引完成` **1 次**
  （之前每次咨询都要重建一次索引），日志无异常。

- [x] **2026/12/09_21:22:42 · embedding 客户端复用 + 异步化**（2026-12-09）——
  `services/text_embedding.py` 重写：
  ① 客户端**进程内懒建一次**（`_embeddings()` + 双检锁 + `reset_client()` 给测试）；
  ② `find_best_match_indices` 的候选改走 `embed_documents` **一次批量**：N 个候选从 N+1 次
     构造 + N+1 次请求降到 **2 次请求**；
  ③ 新增 `aembed_input` / `aembed_many`（`asyncio.to_thread`），
     `knowledge_service` 里 5 处 `embed_input` 全部改成 `await asyncio.to_thread(embed_input, …)`
     —— 之前同步 HTTP 直接跑在 `async def` 里，一次检索卡住整个 worker（SSE、健康检查一起停）；
  ④ 顺手删掉 `embed_input` 上那三个从来没用过的参数（`model` / `timeout=600` / `dimensions`）和首行化石注释。
  守卫 `tests/test_embedding_client.py` 3 条：客户端只建一次 / 候选一次批量 / 异步不阻塞事件循环
  （用 ticker 计数：阻塞时只转 1 次，`to_thread` 后 ≥3 次）。三条都做了"退回旧写法就变红"的验证。
  **377 passed**；真机 5 轮（咨询 ×3 / 预约 / 确认）正常，日志无异常。

- [x] **管理页搜得到、聊天搜不到（索引陈旧）**（2026-12-09）——
  现象：管理页「智能搜索测试」命中「停车」（相似度 0.832），页面聊天回「未找到与 '停车' 相关的知识」。
  根因：**FAISS 索引是实例状态，而实例不止一个** ——
  `api/knowledge` 每请求建一个（所以管理页看到的是新索引），
  `graph/ports.py` 给每个登录用户各建一个（咨询链路），
  写入时只 `_build_vector_index()` 重建"自己那份"，咨询那份永远停在启动时的索引上。
  修法：进程内**索引代次** `KnowledgeService._generation` ——
  `add/update/delete` 成功后 `_bump()`；`search_with_meta` 发现自己的代次对不上就重建。
  没有代次的（测试里 `__new__` 出来的替身）视为最新，不强制重建。
  守卫 `tests/test_knowledge_index_freshness.py` 2 条：跨实例写入必须可见 /
  没有数据时不许"搜什么都返回"。把重建检查改成 `if False`，第一条立刻红（已验证）。
  **374 passed**；真机：① 问「停车」命中"没有停车位" ② 运行中 POST 一条「会员日」知识
  ③ 同一会话再问「会员日」→ 命中新知识；日志 `知识库索引已过期（代次 0 → 1），重建中`。
  注意：这只是 `2026/12/09_21:22:43`（实例数与单例化）的**自愈补丁**，
  索引仍然一个实例一份、代次只在进程内有效（多 worker 要靠 DB 版本号）。

- [x] **2026/12/09_21:22:41 · api 新增知识接口 500 → 修好（两个 bug 叠在一起）**（2026-12-09）——
  **第一层（我第一轮只修到这里，验证方法错了）**：`add_knowledge` 里 `await app.get_knowledge_service()`
  这个函数从未存在、`app` 也没导入 → `NameError` → 被 `except` 吞成 500。
  修法：五个接口统一走 `_knowledge_service()` 一个入口，`KnowledgeService()` 实例化点 6 → 1。
  **第二层（用户第一次真机点页面才暴露）**：请求体模型是 `{question, answer}`，
  而页面 `knowledge_management.html` 一直发 `{content, category, keywords}` →
  FastAPI 在进函数前就 **422**。所以第一层修的那个 `NameError` 其实永远走不到；
  我当时的"真机验证"用的是自己编的 `question/answer` payload，**没走页面**，才漏掉。
  修法：`KnowledgeItem` 改成 `{content, category, keywords}`，`POST` / `PUT` 直接透传
  （PUT 同样受这个 422 影响，一起修了）。
  **第三层（顺手）**：页面 `clearAddForm()` 会把 `#addAlert` 也清空，成功提示一闪就没 ——
  调成"先清表单、再提示"，用户才看得到"知识添加成功"。
  守卫 `tests/test_knowledge_api.py` 4 条：裸 `app.xxx`、实例化点唯一、请求体字段、页面提交的 key
  逐一对齐。**372 passed**（370 + 2）；**真机走页面**：填表 → 确认 → 统计 13 → 14 → 15，
  提示区可见"知识添加成功！"，`keywords` 落库为 `['验证','会员日']`；PUT 用页面同款 payload 更新成功；
  两条验证知识删除后回到 13 篇。

- [x] **A3 · 删掉推荐调度骨架**（2026-12-08）—— `services/recommendation_service.py` 整份删除（129 行），
  `app.py` 的启动/关闭挂载、`services/__init__` 导出、`requirements.txt` 的 `schedule`、
  `test_lifespan.py` 的那条断言一并清掉，净删 **~150 行**。
  判据不是"没人 import"，而是**它跑起来什么也不做**：`generate_recommendations_job` 里
  `recommendations = []` 写死，定时任务唯一产出是两条日志；同时每 60 秒醒一次的 daemon 线程
  会一直挂在进程里。保留"预留"的正确形式是文档里的一句话，不是一个永远空转的线程。
  死属性 `behavior_agent`（建了 `UserBehaviorService` 从不调用）随之消失。
  三份 `.cursor` 文档里"调度框架在，生成逻辑待补全"的口径同步改成**未实现**。
  **368 passed**；真机：启动日志里再无推荐调度，咨询/预约正常。

- [x] **A2 · `UserBehaviorService` 收紧**（2026-12-08）—— `189 → 70` 行（−119）。
  删掉两样东西：① `analyze_user_patterns` + 3 个 helper（约 100 行，全仓零调用，
  且口径与 `PatternAnalyzer` 冲突：偏好主持人一个要出现 >1 次、一个取最大值）；
  ② `update_user_preference`（调 repo 多传了 `confidence_score`，repo 只收 3 参 →
  每次必抛 `TypeError` 又被 `except` 吞成 `False`；零调用所以从没暴露）。
  **一个差点删错的**：我按 `grep "user_behavior_service.get_user_preferences"` 判定它零调用，
  实际上 `tests/test_personal_activity.py` 是 `service = UserBehaviorService(...)` 之后调用的 ——
  pytest 当场报 `AttributeError`，方法已恢复。教训：按"接收者变量名"grep 会漏掉别名调用，
  删方法前先跑测试或者按**方法名**全局搜。最终保留 `record_behavior` / `get_user_behaviors` /
  `get_user_preferences` 三个方法，都是被真实调用且只做转发的。
  **结论：留着这一层**（不消掉）—— 它和 `booking_service` / `host_service` 同形，
  是 domain 的数据门面；删掉会让 `domain/user_behavior` 的 `behavior_db` 直接吃 repo，
  把 db 依赖推进领域层，而收益只是少一个 70 行的文件。
  **368 passed**；真机：预约落单 → `user_behaviors` +1、`user_preferences` +4 行、
  `dashboard_data` 返回真实分析、天气行正常。

- [x] **services 收紧 · 营业时间归位**（2026-12-08）—— 方案 A 第一刀：保留 `services/` 这个名字，
  把它身上唯一一处"业务判断"搬回 `domain/`。
  `services/store_hours.py` → `domain/factual/hours.py`（解析、默认 12–22、"缓存该不该清"都在 domain）；
  读知识库改为 `KnowledgeService.search_by_category`（domain → services，方向朝下），
  不再直接 `DatabaseRouter` 摸库。**`services → domain` 仍是 0 条。**
  **代价与解法**：`KnowledgeService` 原来反向调用 `store_hours.invalidate()`，搬迁后那条边必须删掉，
  于是"谁写谁清"上移到 `api/knowledge.py` 的三个写接口（增/改/删）。
  为此新增守卫 `test_knowledge_writes_invalidate_hours`（AST：凡是调 add/update/delete_document 的
  路由函数，体内必须有 `invalidate`），并**故意删掉一处验证它会红**（报出 `delete_knowledge`）。
  测试 `test_store_hours.py` → `test_hours.py`，断言不变。
  **368 passed**（367 + 1 条新守卫）；真机三段式验证：改前"11:00 不在营业时间 12:00–22:00" →
  经 API 把知识改成 10:00–23:00 → "陈屿有空" → 还原原文并重启 → 又变回"不在营业时间"。

- [x] **P3b · `UserBehaviorAgent` → `UserBehaviorFacade`**（2026-12-08）——
  `domain/user_behavior_agent.py` → `domain/user_behavior/facade.py`（收进已有的 `user_behavior/` 包），
  类 `UserBehaviorAgent` → `UserBehaviorFacade`；专项测试 `test_user_behavior_agent.py` → `test_user_behavior.py`。
  **为什么叫 facade 不叫 service**：`services/` 是本仓库的一层，且已有
  `services/user_behavior_service.py::UserBehaviorService`；再叫 service 会出现三个相似名。
  facade 描述的是它真正在做的事 —— 把 `BehaviorRecorder` / `PatternAnalyzer` / `PreferenceManager`
  和一个 LLM 组合成对外入口，自己不含规则。
  包内 import 从 `from .user_behavior import ...` 改成三个子模块的绝对名；
  `domain/__init__.py` 去掉无人使用的重导出（顺带删掉 `__all__`）。
  调用点 4 处：`consultation_processor`（记录咨询）、`api/user_behavior_analysis`（`_agent()` → `_facade()`）
  + 两个测试（monkeypatch 目标、文件路径断言）。
  **367 passed（同数）**；AST 无重复 import / 无语法错；domain 27 个模块逐个 import 通过；
  真机：咨询一轮 → `user_behaviors` 真的多了一行（证明 facade 被实例化并写入）、
  `/api/user-behavior/dashboard_data` 返回真实分析、预约 + 落单 + 天气正常；两图 `--check` 一致。

- [x] **P3a · `agents/` → `domain/`**（2026-12-08）—— 名字改成它的实际身份：领域实现层。
  原来的 `agents/` 会让人以为"多个 Agent 各自跑"，而项目恰恰是"单图编排 + 领域模块"；
  连 `UserBehaviorAgent`（现 `domain/user_behavior/facade.py::UserBehaviorFacade`）都不是 agent（一次 `llm.ainvoke`、无工具循环）。
  56 个文件、6 条**锚定**替换规则（`from agents.` / `agents/` / `` `agents` `` / `"agents"` / 箭头）；
  **裸 `agents` 不动** —— 它是英文常用词，全局替换会改坏散文（如 "user-behavior agents to understand…"）。
  漏网的 4 处全部靠 `grep` 复查抓到，并且都是"非路径形态"：
  `tests/test_architecture.py` 的字符串前缀 `"agents.booking"` / `"agents.factual"`、
  一个混血元组 `("from agents", "import domain")`、`tools/gen_factual_golden.py` 的注释、
  `.cursor` 里一句英文散文。**教训：锚定规则只能覆盖"路径形态"，剩下的必须人工过。**
  顺带修 README 里过期的 `348 passed`（实际 367）。
  **367 passed（同数）**；评估 27 × 2 全过；两图 `--check` 一致；真机四轮（营业时间 / 档期 / 预约 / 确认+天气）全对。

- [x] **P2 · `agent_graph/` → `graph/`**（2026-12-08）—— 目录名是迁移期的化石（当初为区别旧
  `AgentExecutor`），现在它就是"图"。同批：`graph/commit_graph.py` → `graph/subgraphs/commit.py`
  （子图一族归目录）、`tests/test_agent_graph.py` → `tests/test_graph.py`。
  替换 60 个文件里的模块路径（`.py` / `.md` / `.cursor/` / 两张 `.mmd` 的生成头），
  **顺序敏感**：`agent_graph.commit_graph` → `graph.subgraphs.commit` 必须排在
  `agent_graph` → `graph` 之前，否则前者已经被后者拆坏。
  漏掉的两处靠复查抓到：README 目录树里的 `commit_graph.py`（没有反引号，规则匹配不到）、
  README 的"天气：LangChain 工具调用"（接 MCP 后就没改过）。
  **`domain/` 保持不动**：名字不算错，33 个 import 的纯改名收益低于改动面。
  **367 passed（与改前同数）**；评估 27 条 × 2 遍全过；两张图 `--check` 一致；
  真机四轮（营业时间 / 档期 / 预约 / 确认）全对，天气行正常追加。

- [x] **P1 · MCP 归位**（2026-12-04 结构标准化第 1 步）——
  `domain/booking/weather_client.py` → `adapters/mcp/weather_client.py`；
  `mcp-server/weather_server.py` → `mcp_servers/weather/server.py`；
  新增 `config/mcp_servers.py`（`ServerSpec`：脚本路径、调用超时、env 白名单），
  客户端不再自己拼 `parents[2]` 路径 —— 那正是"一搬家就指错、还被业务层吞掉"的根源。
  `adapters/` 定为**叶子层**：新增 `tests/test_adapters_mcp.py`（不许 import 业务层 /
  server 脚本必须存在 / 客户端默认值只能来自清单 / env 只透传白名单）。
  顺手收尾：`mcp-server/` 目录删除（只剩一个 `.gitkeep`）；`.cursor/` 里"MCP 知识层（规划）/ `mcp-server/` 尚未落地业务" 的旧口径全部改成"MCP 已落地（stdio 天气）+ RAG 仍应用内"（4 份文档）。
  **367 passed**；两张图 `--check` 一致；真机（无 key 路径）约成一单，天气行正常追加。

- [x] **#32 · `api` 直接 import `domain`：判断为"跳层合法"，并收口** ——
  查完代码后不改架构：这是**跳层**（API → 领域，方向仍朝下），不是反向；
  而收进 `services/` 会变成 `services → domain` —— 真正的反向依赖。理由写进模块 docstring。
  实际改动：① `UserBehaviorAgent`（现 `UserBehaviorFacade`）的构造收成一个 `_agent()`（现 `_facade()`）；② `favorite_host_name`
  不再 `from db import HostDBRouter`，改走 `HostService().get_host_by_id()`（API 隔层摸 db 是更深的越界）。
  新增守卫 `test_services_never_import_agents`。352 passed；真机：401 / `favorite_host_name: 周宁` / 个性化问候。

- [x] **#29a · 五个"结束"旗标 → 一个 `stop_reason`** ——
  `cancelled` / `asked_stop` / `resume_answered` / `answer_applied` / `guard_stop` 说的是同一件事
  （"本轮到此为止"），却用了五个字段、三个路由去读，排查时看不出是哪一条让它停的。
  现在 `stop_reason: Literal["cancelled","clarify_asked","resume_answered","pending_answered","draft_guard_asked"] | None`，
  三个路由统一成 `if state.get("stop_reason"): return "end_turn"`。
  `RESET` 从 19 项降到 15 项，turn 层字段 20 → 16（含 `diag` 是 21 → 17）。352 passed，零行为变化（评估见下）。

- [x] **#29c · 诊断记下 `stop_reason`** —— `turn_diagnostics` 加一列（含 `_add_missing_columns`
  对老库的迁移），`finish.end_turn` 写入，`summary()` 汇总，`tools/turn_stats.py` 直接能看到分布。
  **跑真数据发现覆盖太窄**：81 轮里只有 1 条有值 —— 因为大多数轮次是"某节点问了句就结束"，
  那 5 个显式原因都覆盖不到。补了兜底：没原因时记 `replied`（说了一句）/ `silent`（什么都没说），
  **`silent` 才是要排查的异常**，现在能直接查表。355 passed；真机分布 `{replied:3, cancelled:2}`。
  **仍未覆盖**（有意不做）：`consult` / `commit_ask` / `ask_unclear` 的"问完就结束"没有细分原因 ——
  在那些节点里设 `stop_reason` 会打断片段循环（同一句可能还有下一段），要单独设计。

- [x] **#30 · 提交阶段拆成子图** —— `graph/subgraphs/commit.py`：`commit_check` +
  `commit_ask` / `commit_lookup` / `commit_summary` / `commit_write` 装成子图，
  `lookup → check` 的回环留在子图内。
  **主图 17 节点 / 31 边 → 11 节点 / 19 边**；`docs/graph.mmd` 上"提交"是一个方块，
  子图内部另出 `docs/graph_commit.mmd`（7 节点 / 14 边，含自环），两张图都被
  `test_graph_doc_matches_code` 钉住。
  **为什么 `book` 不一起装**：主图有两条路进入（`dispatch --book-->` 与 `dispatch --commit-->`），
  后者不该再跑 `book`；包进来就得把 `route_next` 的判断抄第二遍。
  因此 #29b（三个旗标收进 booking）**仍然不做** —— 边界没有跨过 `book`。
  355 passed；真机「预约卡卡颂…自助」→「确认」→ 落单成功 + 天气；评估 27 条见下。

### 2026-12-03

- [x] **#27 · 消掉 `domain → graph` 的反向依赖** ——
  `has_clock_hint`（"这句话里有没有钟点"）从 `graph/parse/time.py` 搬到
  `domain/common/text_rules.py`：它是**判断**，和 `is_status_question` 同族；
  而 `parse/` 在编排层，领域层不该往上依赖。
  `parse/time.py` 只剩 `candidate_days` / `CLOCK`（graph 自己用），`__all__` 同步收窄。
  新增守卫 `test_agents_never_import_the_orchestration_layer`：
  `domain/` 下一行 `from graph` 都不许有。350 passed。
  **验证过守卫会红**：临时加一个 `domain/_probe.py` 反向 import → 测试失败 → 删除 → 通过。
- [x] **评估夹具"保质期"（顺手修）** —— 跑 #27 的回归时发现两条用例 0/2：
  夹具里写死 `"start_time": "2026-12-04 13:00"`，到 15:02 就成了**过去**，
  草稿守卫把整单清掉，于是"放弃不能被无视""继续保留草稿"全挂 —— 看着像回归，其实是夹具老了。
  修法：`build_given` 支持相对时间 `"+120m"`（`_age_minutes` 只解决 `updated_at`，`start_time` 也得跟着走）；
  三条夹具改成相对值；新增守卫 `test_eval_fixtures_use_relative_times`（语料里出现绝对时间即失败，已验证会红）。
  351 passed；全量评估 27 条 × 2 遍见下。

- [x] **#31 · 从代码导出对话图** —— `tools/graph_mermaid.py` 用
  `compiled.get_graph().draw_mermaid()` 写 `docs/graph.mmd`（17 节点 / 31 条边），
  `--check` 比对；测试 `test_graph_doc_matches_code` 钉住"提交的图不许落后于代码"。
  **顺手得到一张真相图**：`commit_lookup` 那条 `lookup → lookup` 的自环、
  `dispatch` 的三条无标签边（book/consult/chat 因为映射键等于节点名），只有机器画的图才看得见。
  验证过守卫真的会红：删掉一行 `.mmd` → 测试失败 → 还原 → 通过。

- [x] **复盘更新：`docs/postmortem.md` 新增第 8 节** —— 结构整理阶段（分层 + 清遗留）的复盘：
  8.1 分层判据 / 8.2 修掉的 4 个真 bug / 8.3 迁移遗留 7 处（附证据）/
  **8.4 改代码时自己制造的事故 4 次**（全局替换误伤字段、区间删除吃掉邻居、
  import 没合并同类项、加了函数没接调用点）/ 8.5 四条新教训 / 8.6 守卫清单 9 条 / 8.7 数字。
  附录加了口径说明：那份 41 条只覆盖前一阶段，第 8 节不并入（混了功能 bug 和重构事故）。
  **8.8「如果重来一次」**：五个顺序问题（观测晚于修复、分层讨论三轮才写判据、两次不完整重构、
  清死代码与分层交错、改行为才发现没有评估用例）+ 下次同类重构的六步固定顺序。

- [x] **#24 · `consult` 不再读中文反推** —— `FactualResponder.reply()` 现在返回
  `Answer(text, ask)`：`ask` 是"我在追问哪个槽"（`start_time` / `host_name`），
  没有就是普通回答。`consult._asked_slot()`（`"请问" in text` + `"哪一天" in text`）整个删掉。
  **为什么非改不可**：旧实现靠中文字符串判断，改 `wording.ASK_TIME` 的措辞就**静默失效** ——
  追问不再是正式 pending，用户下一句"明天下午3点"就丢了上下文；而且测试断言也是中文，
  文案一改，测试跟着一起错。
  顺带收掉 `consult.py` 里自己抄的一份问句（`"…呢？"`，和 `wording.ASK_TIME` 已经分叉）——
  pending 的文本直接用事实层写好的那句。
  新测试 `test_structured_ask_survives_any_wording`：追问文案里**一个"请问"都没有**，
  照样能建出 `missing=["start_time"]` 的 pending。348 passed；真机「陈屿有空吗」→
  「明天下午3点」两轮接得上；评估 27 条 × 2 遍见下。

- [x] **import 收尾检查** —— 抽查"同一文件是否重复 import `config.speakers` / `config.host_types`"，
  找到 5 处（都是上一轮 AST 重写留下的：一行只有枚举、一行只有函数），合并成一行：
  `booking_processor`、`graph/text.py`、`chat_handler_graph`、`game_catalog_service`、
  `test_host_type`（后者把函数内的局部 import 提到文件头）。
  顺带删掉 `graph/demo.py` 里从没用过的 `REPLY_ASSISTANT`（它只是跟着那行一起搬过来的）。
  全仓再扫一遍：**顶层重复 import 0 处**；另有 34 处是同模块的函数内 lazy import，
  一个函数一份、互不影响，不动。

- [x] **config 按"家族"重组，`constants.py` 删除** ——
  · `config/host_types.py` = `HostType` + `HOST_TYPE_LABELS` + `host_type_label` + `join_host_type_labels`
  · `config/speakers.py` = `SPEAKER_*` + `reply_tag`/`thought_tag` + `REPLY_*`/`THOUGHT_*` + `has_reply_tag`
  · 删掉 `config/constants.py` 和 `config/host_labels.py`
  理由不是"文件更短"，而是**那个名字本身在吸杂物**：它先后装过 `normalize_host_type`、
  `parse_player_count`、`is_known`、`reply_tag`、`host_type_label` —— 每次都是"不知道放哪就放 constants"。
  24 个文件的 import 用**AST 定位重写**（不字符串替换），每行按名字归类到 speakers / host_types。
  守卫：`test_config_has_no_catch_all_module`（不许重建 constants.py）+ `test_config_families_are_self_contained`。
  347 passed；真机接口/页面/两轮预约对话/主持人档期查询都正常；评估 27 条 × 2 遍见下。

- [x] **NLU 给 `status` 一个定义（修真 bug）** —— 提示词里 `status` 只是列在允许值里、
  从没说明它是什么，于是「陈屿明天下午3点有空吗」有时被判成 `status`（查我的预约），
  回一句「当前没有进行中的预约」。失败日志 + 打点抓到原话后定案：**1/4 判错**。
  修法是给**判据**不给例子：`status` 的对象永远是「我的单」（我的预约/我约的/预约进度/约上了吗），
  问「某人某时有没有空」是 `question` —— 哪怕句子里有人名和时间。顺带给 `question` / `slot` 也各一句话。
  同时补一条评估用例（`我的预约到哪了`）—— 原来 26 条里**没有一条**覆盖 status，
  收紧定义却没有守卫，等于闭着眼改。27 条 × 2 遍全过，单条 8 遍 8/8。

- [x] **协议字面量收口 + 前端删死分支** ——
  ① `config/speakers.py` 新增 `REPLY_PREFIX` / `THOUGHT_PREFIX` / `has_reply_tag()`；
  `graph/text.py:ensure_line` 不再手写 `startswith("[REPLY]")`（改格式时会静默失效，
  前端表现为空气泡）。守卫：`tests/test_speakers.py`，谁在 domain/graph/api/services 里
  手写 `"[REPLY]"` 就失败。
  ② 前端 `index.html` 的正则里删掉 `[STATE]` —— **后端从来不发这个标签**（`grep "STATE]" --include=*.py`
  为 0），是迁移前流式协议的遗留。node 跑新旧正则对 5 组样本分段结果完全一致；真机打开首页注入
  `[THOUGHT]+[REPLY]` 消息，`bot-thought` 与 `bot-speaker` 节点都在、气泡正常。

- [x] **`config/constants.py` 变成纯数据（零 def）** —— 之前它同时装着访问器和常量，
  "为什么这几个 def 能留"要靠白名单解释；现在一条不需要解释的规则：
  **要行为就去别的文件**。
  · `config/host_labels.py`：`host_type_label` / `join_host_type_labels`（值 ↔ 中文）
  · `config/speakers.py`：`reply_tag` / `thought_tag`（`[REPLY][谁]` 拼接）
  · 17 个用 `SPEAKER_*` / `REPLY_*` 的文件**零改动**（`REPLY_* = reply_tag(SPEAKER_*)` 是赋值）
  守卫换成 `test_constants_is_pure_data`（AST 查顶层 def，一个都不许有）+ 访问器归位测试。
  **过程中的坑**：按"def A 到 def B"区间删代码，把夹在中间的 `SPEAKER_*` 一起切掉了 ——
  删除区间要先看一眼区间里还有什么。344 passed，真机接口/页面/对话三条都验过。

- [x] **`host_type_labels` → `join_host_type_labels`** —— 两个函数只差一个 `s`，而传错方向
  后果不对称：`host_type_label(["a"])` 会 TypeError，但 `host_type_labels("pro_host")` 会把字符串
  拆成字符、**静默**吐出「p、r、o、_、h、o、s、t」。改名 + 传单个值直接 `TypeError`。
  名字加 `join_` 是为了让"拼成一句话、要一串输入"这层意思写在脸上。
  **过程中的坑**：全局替换把 `api/host.py` 里同名的**响应字段** `host_type_labels` 一起改了 ——
  那是对外契约（前端模板读它），已恢复，并加测试 `test_api_field_name_is_not_the_function_name` 钉住。

- [x] **三件小修（顺手）** ——
  ① **评估失败落盘**：`tools/eval_conversations.py` 把没全过的用例连同实际回复追加到
  `data/eval_failures.jsonl`（时间、用例、wins/runs、说的什么、回的什么）—— 后台跑的 flaky
  终端里滚过去就没了，之前那条 `具体查询不吐机器时间` 一直定不了案就是缺这个；
  ② **`host_type_labels(types)`**：`config/constants.py` 加"多个主持类型 → 中文列表"，
  收掉 3 处 `"、".join(host_type_label(i) for i in ...)`（processor 4 处、game_catalog 1 处、
  factual 的 `type_labels` 整个删掉）；因为 `services` 也要用，所以它只能留在 config；
  ③ **文案病「店员带玩带」**：`《卡卡颂》只能由自助、店员带玩带` → `《卡卡颂》只能这样安排：自助、店员带玩`。
  341 passed，真机三条回复逐条验过。

- [x] **#26 · `config/constants.py` 只留一对一映射** —— 按"会不会随说话方式变"切，不是按"有没有 def"：
  · `is_known`（判断）→ `domain/common/values.py`；
  · `host_type_choices`（成句，含顿号与「，或」语序）→ 新建 `domain/common/wording.py`；
  · `host_type_label` / `reply_tag` / `thought_tag` 留在 config —— 前者被 `services` 和 `api` 用，
    搬进 `domain/common` 会让服务层反向依赖 agent 层。
  新增 `docs/layering.md`（判据 + 目录对照 + 两条硬边界 + 加东西前的三问）
  和守卫 `test_constants_only_holds_one_to_one_mappings`（白名单 3 个 def，多一个就红）。
  341 passed，真机「预约卡卡颂…」追问文案与「自助」确认链路正常。

- [x] **#23 · 主持类型可选清单收成一份** —— `config/constants.py: host_type_choices(style)`，
  三种形状（`or` 追问 / `plain` 说明规则 / `enum` 给模型），顺序跟着 `HostType` 走。
  四处硬写改成调用：`message_builder` 追问、`booking_processor` 规则说明、
  `input_parser` 解析提示、`nlu.SYSTEM_PROMPT`。
  守护：`domain/` 与 `graph/` 里出现「专业主持人、店员带玩」即失败。
  **真机抓到一个 bug**：`f` 前缀加在了 dict 的 key 上（`f"host_type": "…{host_type_choices()}…"`），
  用户会看到字面的 `{host_type_choices()}`。已修 + 加断言「文案里不许有没渲染的 `{`」。

- [x] **#25 · 清掉迁移遗留的死文件 / 死类** —— 全部先 grep + 可达性扫描确认零引用再删：
  · 删 `db/local_db.py`（163 行，`db/__init__.py` 都没 import 它）；
  · 删 `api/core/response_models.py`（78 行，6 个模型没被任何路由用）；
  · 删 `db/db_router.py: UserBehaviorDBRouter`（兼容类，`db/__init__.py` 只导出另外三个）；
  · 删 `graph/text.py: thought()`（`push_thought()` 在用，这个没有）；
  · 删 `api/user_behavior_analysis.py` 的 `router_underscore` 别名路由（`/api/user_behavior/dashboard_data`，
   前端只用连字符那套；实机验证现在 404，主路由仍 401 正常）。
  **顺带修**：`api/core/__init__.py` 的 `__all__` 原来列了 8 个不存在的名字（star-import 会炸，只是没人这么用），
  改成只导出真实存在的三个（`BusinessException` / 两个 handler）。
  删完 336 passed，`/health` 200、首页 200、静态 200。

- [x] **改名 + 删死状态 + 修一处漏接** ——
  ① `domain/common/parsing.py` → `values.py`（`parsing` 和 `graph/parse/` 撞名，
  一个是"认槽值"一个是"认时间形状"，同名会让人以为是同一套）；
  ② 删 `busy_periods_dict` + `BookingDatabase.update_memory_schedule()`（**只写不读**：
  往全局 dict 里 append 不带日期的 `"15:00"`，跨天就错，且没有任何读方）——
  连带 2 个调用点（`commit.py`、`booking_processor.py`）和 4 个测试替身；
  忙闲真正来源是 `hosts.get_host_schedules()`（DB），没丢功能；
  ③ **修自己的漏接**：上一轮加了 `wording.game_fields_many()`，但 `responder.py` 还在手写
  `prefix + game_fields(game)` 循环 —— 现在真接上了，真机复验「有阿瓦隆和血染吗」两行都对。

- [x] **`config` 只放配置，理解用户的话搬进 `domain/common/`** ——
  `normalize_host_type` / `parse_player_count` 从 `config/constants.py` 搬到
  `domain/common/parsing.py`；`is_status_question` 在 `common/text_rules.py`。
  分界：**config = 定一次就不动的配置契约**（枚举、标签、发言人、`is_known`）；
  **common = 会随用户说法演进的判断与转换**。新增守卫
  `test_config_holds_configuration_not_understanding`（config 不许再长出这两个函数）。

- [x] **#4 · 拆掉 `factual` → `booking` 的跨域依赖** —— `is_status_question` 搬到
  `domain/common/text_rules.py`（实现原样搬，行为不变）；`message_builder` 改成转出，
  老 import 路径仍可用。新增 `tests/test_architecture.py`：两个领域**顶层**都不许 import 对方
  （函数里的 lazy import 不算 —— 那是"用到时才取"）。

- [x] **#2 · `/health` 的开关** —— `fingerprint.exposed()` 读 `EXPOSE_FINGERPRINT`，
  只认明确关闭值（0/false/no/off）；关掉后 `/health` 只回 `{"ok": true}`。
  **启动日志照打**（日志在服务器侧，不是公开面）。`.env.example` 补了一行说明。
  真机验过两种模式：默认带 git/pid/知识数；设 0 后只剩 ok。

- [x] **文案层改名 + 营业时间移出代码** ——
  ① `copy.py` → `wording.py`（原名和标准库 `copy` 撞、又像"复制文件"）；
  ② 「有，」前缀与多款拼接收进 `wording.game_fields_many()`，分派里不再拼字符串；
  ③ **营业时间从知识库读**：`services/store_hours.py`（现 `domain/factual/hours.py`）按 `category=营业时间` 精确取一条、
  正则解析 `12:00 到 22:00`，缓存；`schedule.py` 与文案都改用它，解析失败回落 12–22 并 warning；
  知识库增删改后调用 `invalidate()`（真机验过：改知识 → 重新读 → 改回）。

- [x] **#5 · `responder.py` 拆文案层** —— 新增 `domain/factual/copy.py`（128 行，纯字符串：
  固定话术、`moment_free/busy/closed`、`who_*`、`day_*`、`profile_*`、`host_list`、`game_fields`）。
  `responder.py` 225 → 207 行，只剩分派 / 取数 / "算完交给文案层"。
  顺带按 `docs/reply-style.md` 把"某天的空档"也改成时间前置：「明天，陈屿的空档是 …」。
  320 passed；评估 26 条全过。

- [x] **#21 · `time_parser` 注入 `FactualResponder`** —— `ports` 新增 `_parse_time`
  （返回 datetime；`Deps.time_parser` 返回字符串，两者契约不同，不能共用一个函数），
  删掉 `_read_time` 里 `create_chat_model()` 的 fallback，改为**没注入直接报错**。
  测试：`test_time_reading_requires_injection`（不注入必炸）+ live deps 端口守卫加一条断言。

- [x] **#22 · 文案顺序规范** —— `docs/reply-style.md`：四类骨架（清单/问答/追问/拒绝冲突）、
  6W 当检查清单不当模板、**反例库**（比正例有用）、代码→规则对照表。
  顺带改掉一条真文案：「陈屿在明天 15:00有空」→「明天 15:00，陈屿有空」（`_moment` 时间前置），
  `tests/test_time_display.py` 钉住。三连问留到 `#5` 拆文案层时一起改。

- [x] **重命名 `time_parse.py` → `moment.py`** —— 三个时间文件（`parse/time.py` 形状、
  `moment.py` 时刻、`clock.py` 时间戳）原来两个几乎同音，改哪个全靠猜。`git mv` + 5 处 import。
- [x] **#16 · 解析器合并成 `graph/parse/`** —— `numbers.py`（中文数字，只换紧挨单位的）/
  `duration.py` / `time.py`（钟点线索、候选日、格式正则）；`clock.py` 只剩业务时刻。
  改边界只改一个文件。纯搬家：318 passed、评估 26 条全过。
  同一轮把 `domain/factual/time_parse.py` 改名 `moment.py` —— 原来三个文件都叫 time，选哪个靠猜。
- [x] **#18 · 多实体与否定** —— `_negated()` 只看匹配前 3 字（不要/不玩/除了/不选），
  `不要血染`→None；**「没有血染吗」不算否定**（那是在问有没有）。
  `existence_focus()` 让「血染钟楼有阿瓦隆吗」只答阿瓦隆。目录层 2 + 事实层 3 条测试。
- [x] **#20 · pending 过期：轮次为主，时间只做保险丝** —— 先做过"15 分钟"版被推翻
  （问一句去忙、三小时后回来，按分钟过期会把上下文砍断）。现在按轮次（yes_no 2 轮 /
  其余 6 轮）+ 24 小时保险丝；守卫另记 `resume_asked_at`，同一份草稿只问一次。
- [x] **#13 · pending 回答合并进 NLU** —— 提示词加 `answer_to_pending`；词表认不出时把原问题
  作为上下文交给**同一次**调用（不额外花钱）。**yes_no（摘要确认）故意不接** ——
  那一步判错就是落单、不可逆。
- [x] **#14 · 语义判断点盘点** —— `docs/judgment-map.md`：23 个判断点（语言 17 / 状态与数据 6）。
  结论：状态类一处都不该接模型；语言类当时还剩 3 处靠词表（`#13` `#18` 之后只剩「事实类别」，未立项）。
- [x] **#17 · 人数：这一层不猜中文数字** —— 删掉「一个人→1 / 两个人→2」两个特判。
  教训：只特判 1、2 的结果是"2 能过、3 不能过"——不是 3 少见，是有人先写了 1 和 2。
- [x] **草稿过期只看间隔，不看日历** —— 23:19 建的草稿 00:04 只隔 45 分钟，却因"跨天"被静默清掉。
  现在 30 分钟内静默续用 / 30 分钟~24 小时整单确认 / 超 24 小时作废 / 时间槽已过硬作废。
- [x] **#19 · `host_type` 合法值前移** —— 提示词写明四个枚举及中文对应；`normalize_host_type()`
  改精确映射，18 条测试（含「不专业」「专业主持人小姐姐」必须 None）。真机「…，专业主持人」能抽到。

### 2026-12-02

- [x] **#15 · 对话级评估集（轨迹级）** —— `tests/fixtures/conversations.json` +
  `tools/eval_conversations.py`（pass/flaky/fail/known，`_age_minutes` 让"旧草稿"永不过期）。
  **第一次跑就逮到两个真 bug**：事实层吐机器时间、`一个半小时`→30 分钟。
- [x] **#6 · `/admin` 报 500** —— 两个模板在 git 历史里从没存在过，路由从出生就 500、也没人链接。
  删掉两条路由（现在 404）+ `tests/test_admin_routes.py` 钉住"别加回来"。
- [x] **#7 · 前端不渲染 markdown** —— `web/static/markdown.js`：先转义 HTML 再渲染
  `**粗体**` / `` `代码` `` / 列表 / 标题。顺带修掉 `innerHTML = 原文` 的注入面。
- [x] **#10 · 重启本地服务** —— 旧进程 9:40 起、代码 13:15 改 → 确实在跑三小时前的代码。
- [x] **#12 · 语义判断评估集** —— `pending_answers.json` 45 条 + 4 种策略跑分。
  结论（`docs/postmortem.md` §7.7）：**朴素混合比纯 LLM 差**，词表的误报是唯一原因。
- [x] **修 · 「放弃」被无视 / 守卫重复追问** —— 否定词表缺「放弃」，同时守卫每轮重问。
  补词 + 已有同类 pending 就不再问。
- [x] **#3 · 主持人名单两套缓存** —— 收进 `HostService.get_all_hosts()`（类级、返回副本、可失效）；
  顺带发现 `initialize_default_hosts()` 每次都查库 → 改成冷启动才做种子检查。
- [x] **#1 · 检索"差多少分没过"** —— `search_with_meta()` 返回 `best_score`；诊断表加列（带迁移）。
  实测未命中最高 0.536，离 0.6 只差 0.064。

### 更早

- [x] **P0 · 端到端冒烟**：`pytest -m smoke`，19 条（真模型 + 真库）
- [x] **P1 · 规则表化**：`RULES` 有序表 + 行为快照 + 覆盖率断言、属性词表、实体只吃原话
- [x] **启动指纹**：`config/fingerprint.py` + `GET /health`
- [x] **每轮诊断落库**：`turn_diagnostics` + `tools/turn_stats.py`
- [x] **含糊时间**："今天、明天都行" 不写进草稿，直接追问
- [x] **知识库补齐 6 款游戏介绍**：写法规范见 `docs/knowledge-gaps.md`
