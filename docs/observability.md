# 观测落库：每轮对话的"判断依据"留痕

> 状态：已落地。`src/boardgame_booking/graph/diagnostics.py` + `tools/turn_stats.py` + 661 passed / 19 deselected（冒烟 19 条）。
> 范围：只记"这一轮系统凭什么这么答"，不碰业务数据。

---

## 1. 为什么做

三个具体的痛点，都真实发生过：

| 痛点 | 具体表现 |
|---|---|
| **调阈值凭感觉** | 知识库相似度阈值是 0.6，但"没过线的那一半差多少"完全看不到 —— `search()` 在阈值处就把候选丢了。每次调参都要另写脚本跑 16 个问题。 |
| **NLU 判断无法回看** | 模型猜 `source_pref = db / kb`，猜错就整句走错路。错在哪些句子、错了几次，日志里翻不出来。 |
| **`missing` 枚举没有样本** | 设计里留了 `intent / entity / when` 三类"缺什么"，但值从来没落库 —— 12 句样本里 `entity` 命中 0 次，到底是真的用不上还是没记，说不清。 |

一句话：**系统在"答完之后"没有留下任何可分析的东西**，只能靠临时脚本 + 重跑对话来猜。

---

## 2. 设计目标与取舍

| 目标 | 做法 | 为什么 |
|---|---|---|
| 不侵入业务 | 独立表 `turn_diagnostics`，无外键、无 ORM 关系 | 它是观测数据，不是领域数据；删表不影响任何业务查询 |
| 不拖慢对话 | 只写一行 SQLite insert，异常全吞 | 诊断写不进去，用户也必须看到回复 |
| 单一写入点 | 只在 `end_turn` 写 | 一个回合只可能有一条记录，不会重复也不会漏 |
| 只存判断依据 | 最初 6 个判断字段（意图、来源偏好、实际路径、检索最高分、缺哪类、回复长度）+ 后加的观测列（stop_reason / best_score / weather / elapsed_ms / llm_calls / llm_error） | 回答"为什么这么答 / 这轮多慢 / 调了几次模型 / 错在哪"；存全文没意义 |
| 隐私最小化 | 用户原话只留前 60 字；不存回复正文 | 标定阈值需要查询文本，但不需要全量留存 |
| 自动过期 | 保留 7 天，每 200 次写入清一次 | 开发期不需要定时任务；量级可控 |

**没选的路**：

- **结构化日志（JSON 行）** —— 写起来最快，但"按 intent 分组统计""分数分位"要自己解析日志文件，不如一句 SQL。
- **套一套监控系统（Prometheus / OpenTelemetry）** —— 对一个单体 MVP 是过度设计；将来真有需要，这张表就是最省事的导出源。
- **写进 `user_behaviors`** —— 那张表是业务语义（用户偏好），混进技术诊断会污染两边的含义。

---

## 3. 数据模型

```sql
create table if not exists turn_diagnostics (
    id          integer primary key autoincrement,
    created_at  text    not null,   -- 本地时间 ISO（秒级）
    user_id     text,               -- 谁问的（不做外键）
    turn_no     integer,            -- 该会话第几轮
    fragment    text,               -- 用户原话，前 60 字
    intent      text,               -- slot / question / unclear / chat ...
    source_pref text,               -- 模型猜"先查哪边"：db / kb / both
    path        text,               -- 实际走了哪条路：db / kb / both / none
    stop_reason text,               -- 为什么停（没记时是 replied / silent）
    top_score   real,               -- 知识库检索最高分（没走 kb 就是 NULL）
    best_score  real,               -- 没命中时最接近阈值的那次分数（后加列）
    missing     text,               -- 缺哪类信息：intent / entity / when / []
    reply_len   integer,
    weather     text,               -- 约成后天气：ok / no_city / out_of_range / upstream / timeout / error / skip
    elapsed_ms  integer,            -- 本轮耗时（毫秒）：chat 入口开始 → end_turn 前
    llm_calls   integer,            -- 本轮聊天模型调用次数（on_chat_model_start 计数，不含 embedding）
    llm_error   text                -- 本轮第一次被捕获的 LLM 异常：timeout / rate_limit / auth / other
)
```

**`elapsed_ms` / `llm_calls`**（后加列，老库打开时自动 `ALTER TABLE` 补列）：由
`graph/turn_metrics.py` 的 contextvar 传给 `end_turn` —— 聊天入口 `track_turn()` 记
`time.monotonic()` 起点，挂在 `astream` config 上的 `LlmCallCounter`（LangChain
`BaseCallbackHandler`）在每次 `on_chat_model_start` +1（**不数 embedding**）。
这两项不进 state、不持久化；直接跑图（单测 / 评估脚本）没有这层，两列记 NULL。

**`llm_error`**（后加列，老库自动补列）：各处既有 `except`（NLU、咨询生成、判官、时间解析、
推荐文案）在兜底前调 `record_llm_error(exc)`，把异常归成 `timeout / rate_limit / auth / other`
放进同一个 contextvar 小盒子（`domain/common/llm_errors.py`）；分类靠 `status_code` 与异常类名，
不直接 import openai。异常打断整轮时 `end_turn` 没跑到，chat 入口会补一条 `stop_reason=error`
的诊断并带上分类。模型调用的超时/重试由 `LLM_TIMEOUT`（初定 30s）/ `LLM_MAX_RETRIES`（初定 1）
透传给两个 provider，不是上线设定。

两个字段值得单独说：

**`source_pref` vs `path`** —— 前者是模型的**判断**，后者是系统的**行为**。
两者不一致才是最有价值的数据：模型说查知识库、实际走了数据库，说明兜底策略在起作用；
模型说 db、结果两条路都空，说明这一句我们压根答不了。

**`top_score` 的 NULL 有三种含义**，靠 `path` 区分（被阈值挡掉时看 `best_score`：阈值之前的最高分）：

| path | top_score | 含义 |
|---|---|---|
| `kb` | `0.83` | 知识库答上了，这是命中分 |
| `kb` | `NULL` | 查了知识库，**一条都没过阈值** |
| `db` | `NULL` | 没走知识库，没有分数可记 |
| `reason_act` | `0.83` / `NULL` | 本轮完成的 `search_knowledge` 里最高的 `meta.top_score`；没调用知识工具或本轮检索全部失败则为 `NULL` |

---

## 4. 写入链路

```
consult 节点
  ├─ 事实层答上 → used.append("db") → path = "db"
  ├─ 知识库答上 → used.append("kb") → path = "kb"，top_score 来自 consultant.last_meta
  └─ 都空     → path = "none"
        ↓
  out["diag"] = {"path": ..., "top_score": ...}      ← 写进 state
        ↓
end_turn 节点（唯一写库点）
  └─ diagnostics.record(...)                          ← 一行 insert，异常全吞
        ↓
turn_diagnostics 表
        ↓
tools/turn_stats.py                                  ← 读侧
```

`consultant.last_meta` 是 `ConsultationProcessor` 上的一个字典：

> ReAct 分支不使用 `consultant.last_meta`：`search_knowledge` 返回的 `meta` 会由 `ToolExecutionMiddleware` 写进本轮 trace，ReAct 子图内部汇总成本轮完成检索的最高分并作为 `ReasonActConsultResult.kb_diag` 返回。失败步骤（`meta` 为空）不参与；没有调用知识工具或本轮检索全部失败时分数为 `None`，不会误用上一轮旧值。追问短路时同样返回同一份 `kb_diag`。

```python
self.last_meta = {"kb_docs": 2, "top_score": 0.759}
```

在 `process_consultation()` 里**每轮先清空**、检索后写入，供上层读取。

---

## 5. 读侧：`tools/turn_stats.py`

```bash
.venv/Scripts/python.exe tools/turn_stats.py        # 默认 7 天
.venv/Scripts/python.exe tools/turn_stats.py 30     # 最近 30 天
```

真机跑 3 句的输出：

```json
{
  "turns": 3,
  "intent":  {"question": 3},
  "path":    {"kb": 2, "db": 1},
  "missing": {"-": 2, "[]": 1},
  "top_score": {"n": 1, "min": 0.759, "p50": 0.759, "p90": 0.759, "max": 0.759}
}
```

怎么用它做决策：

- **`path` 里 `none` 变多** → 有环节在漏答，去看是哪一类问题；
- **`kb` + `top_score: null` 变多** → 阈值太高，或者知识库缺内容；
- **`intent` 里 `unclear` 变多** → 提示词或规则需要收紧；
- **`missing` 分布** → 决定那三个枚举值要不要继续留着。

---

## 6. 踩到的坑：分数会从上一位"漏"过来

### 现象

第一跑出来是这样的：

```
阿瓦隆怎么玩    kb   0.759
卡卡颂几个人    db   0.759   ← 走的是数据库，哪来的分数？
有停车位吗      kb   0.759   ← 也是假的
```

### 根因

`ConsultationProcessor.last_meta` 是**实例属性**，而 `deps.consultant` 是每用户一份、长期复用的。
没走知识库的那一轮，`process_consultation()` 根本不会被调用 → `last_meta` 保留着上一轮的值。
而 `consult` 无条件读了它：

```python
kb_meta = getattr(deps.consultant, "last_meta", None) or {}   # ← 旧值就在这里
```

### 修法（两处，缺一不可）

```python
# 1) 每轮先清空，杜绝跨轮残留
self.last_meta = {}

# 2) 只有真的走了知识库才读分数
kb_meta = (...) if "kb" in used else {}
```

### 为什么这个坑值得单独写

它不会报错、不会空白，只会给你**一份看起来很像真的假数据**。
如果没发现，拿这批数字去调阈值，会把 0.6 调到 0.75 —— 然后抱怨"检索变差了"。
观测数据的第一要求不是"有"，是"**这份数字属于这一轮**"。

回归测试：`test_diagnostic_score_does_not_leak_from_the_previous_turn`
（先跑一个 kb 回合，再跑一个 db 回合，断言后者 `top_score is None`）。

---

## 7. 测试策略

| 层 | 内容 |
|---|---|
| 单元（`tests/test_diagnostics.py`，15 条） | 写入后能汇总；窗口外的不计入；库不可用返回 `False` 而不抛；原话截断；过期清理；耗时/调用次数落库与分位、老库自动补列 |
| 集成（`tests/test_graph.py`，2 条） | `end_turn` 只写一条且字段来源正确；分数不跨轮泄漏 |
| 轮次指标 / 可靠性（`tests/test_turn_metrics.py` 5 条、`tests/test_llm_reliability.py` 9 条、`tests/test_langsmith_wiring.py` 5 条） | contextvar 计数与 LangGraph 传播、老库补列、LLM 异常四分类与兜底文案不变、LangSmith 硬关与 `@traceable` 元数据 |
| 评估工具（`tests/test_eval_tools.py`，5 条） | `--report` 报告字段、env 指纹不泄密钥、覆盖统计 |
| 偏好记忆（`tests/test_preference_hints.py` 9 条、`tests/test_preference_memory.py` 14 条） | 偏好只进追问不预填、`duration` 两选追问、`host` 先问再约/拒绝换人、无偏好文案不变 |
| 文档约定（`tests/test_doc_conventions.py`，3 条） | `.cursor` skill 不引用 `docs/`、不出现带字母的选项代号、引用的仓库路径必须存在 |
| 隔离（`tests/conftest.py`） | 顶部（任何 app import 之前）把 `DATA_DIR` / `DATABASE_URL` 指到会话临时库，`pytest_configure` 用 `config/seed_*.py` 播种 hosts/games；`_diagnostics_in_tmp` autouse 夹具再把 `diagnostics.DB_PATH` 指到 `tmp_path`；开发库行数守卫兜底 |

那条隔离夹具很重要：观测代码是"每条路径都会执行"的副作用，**测试一旦漏隔离，污染的是别人手里的数据库**。

---

## 8. 已知局限

| 局限 | 影响 | 打算 |
|---|---|---|
| 单进程单写入点 | 没有并发控制，靠 SQLite 的锁 | 开发期够用；真要并发写，换 WAL 或独立库 |
| 只留 7 天、无导出 | 长期趋势看不到 | 需要时加一个 `--export csv` |
| 记录的是"单轮" | 跨轮效果（同一会话第 5 轮比第 1 轮好多少）要自己按 `user_id` 聚合 | 表里有 `user_id` 和 `turn_no`，聚合得到 |
| 预约侧只有通用字段 | 预约轮也有 `stop_reason / 耗时 / LLM 调用 / 失败分类`，但"草稿卡在哪个槽"还没有专门字段 | 需要时再加 draft 侧字段 |

---

## 9. 后续演进（按价值排）

1. **按会话聚合**：`turn_stats.py --by session`，看"同一用户第几轮开始放弃"。
2. **告警阈值**：连续 N 轮 `path=none` 就在日志里打一行 —— 不接监控系统也能起到兜底作用。
3. **预约侧对称记录**：`draft` 停在哪个槽、卡了多久。

---

## 10. 可选：LangSmith trace（单轮排查用）

上面 1–9 节是**本地诊断表**（离线 SQL 聚合，统计的唯一真相源）；这一节是**外部 trace 平台**，回答的是另一个问题："这一轮到底发生了什么 —— 哪个节点慢、prompt 长什么样、tokens 多少、哪里报错"。
两者分工：诊断表管统计，LangSmith 管单次排查；代码里不读 LangSmith 的数据。

- **接入方式零代码**：`LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY` + `LANGSMITH_PROJECT`，再配上老拼写 `LANGCHAIN_TRACING_V2=true`（langchain-core 0.3.x 还认它）；见 `.env.example` 末尾的注释块（默认注释掉）。
- **自动上树**：LangGraph 根 run → 每个节点一个子 run → 节点里每次 `ChatModel` 调用（带 prompt / 回复 / token 数 / 延迟）；`configurable.thread_id` 会进 metadata。
- **手动 span**：不是 Runnable 的东西（天气 MCP stdio 调用、本地 FAISS 检索、SQL）不会自动出现；`WeatherMcpClient.fetch` 加了 `@traceable(name="weather_mcp.fetch", run_type="tool")`，tracing 关着时是空操作。
- **为什么全项目只有一处 `import traceable`**：节点、Prompt、`ChatOpenAI` 本身都是 Runnable，callback manager 会自动挂 run；只有 MCP 的 `session.call_tool` 是普通异步函数，看不见，才需要手动画 span。
- **单测硬关**：`tests/conftest.py` 顶部（任何 app import 之前）把 `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` 直接赋成 `"false"`。
- **隐私 / 成本**：trace 上传 prompt 与回复原文（用户原话、预约信息、知识库内容），所以生产默认关闭，只在本地调试 / 评估时打开；上传在后台线程批量发，失败不影响请求本身。

---

# 面试说明

> 这段是给"讲这个项目"用的，可以照着说。分三层：30 秒 / 3 分钟 / 追问。

## A. 30 秒版

> 我给这个对话 Agent 加了一套"每轮留痕"的观测：把 NLU 的判断、实际走的数据源、检索分数、缺失信息落成一张表，
> 再用一个脚本汇总。做它的起因是调检索阈值时完全没数据 —— 只能每次写临时脚本重跑。
> 现在改阈值前先看分数分布，改完再看 `path=none` 有没有变多。
> 过程中还抓到一个 bug：上一轮的知识库分数会漏到这一轮的数据库回答里，一份看起来很像真的假数据。

## B. 3 分钟版（按 STAR）

**S（情境）**：这个项目是一个桌游预约 Agent，回答分两条路 —— 查数据库（人数、档期）和查知识库（玩法、收费）。
知识库有相似度阈值（0.6），低于就说"没有相关资料"。问题是：阈值该定多少、调完有没有变好，**完全没有数据**。

**T（任务）**：让"系统为什么这么答"变成可查询的事实，而不是靠重跑对话去猜。

**A（行动）**：
1. 先定**观测边界**：只记判断依据（当时 6 个字段；现在的列见 §3），不记回复正文；用户原话只留前 60 字。
2. 选**独立表**而不是塞进业务表：它是技术数据，删表不影响业务查询。
3. **单一写入点**放在 `end_turn`：一轮只可能一条，不会重也不会漏。
4. 写库**全部 try/except**：诊断失败不能让用户看不到回复 —— 观测代码最忌讳影响主链路。
5. 读侧配一个 `turn_stats.py`，输出意图分布、路径分布、分数分位、缺什么 —— 直接对上"我该怎么调"。
6. 测试上把 `DB_PATH` 用 autouse 夹具指到 `tmp_path`（现在还有顶部 `DATA_DIR`/`DATABASE_URL` 主隔离，见 §7）：每条路径都会执行这个副作用，没隔离就会污染开发库。

**R（结果）**：跑 3 句就能看到 `path: {kb:2, db:1}`、`top_score: 0.759`；调阈值从"凭感觉"变成"看分布"。
抓到的那个分数泄漏 bug，如果不修，会让人把 0.6 调到 0.75 还以为是改进。

## C. 可能的追问

**Q：为什么不用日志，非要建表？**
日志能写，但没法做"按 intent 分组统计""p50/p90 分位"这类分析。要分析就得先解析日志文件，
本质是把 SQL 用 Python 再实现一遍。数据量小的时候，一张表 + 一条 `group by` 是最省的。

**Q：为什么不用 Prometheus / OpenTelemetry？**
对一个单体 MVP 是过度设计 —— 引入 exporter、服务、面板，成本远超收益。
我的判断标准是"有没有人要**持续**看这个指标"。现在是我自己调参时看，一张表够了；
真上生产、要值班，再导出成时序指标也不迟（这张表就是最省事的导出源）。

**Q：为什么写在 `end_turn`？**
这是图里唯一的汇合点。写在 `consult` 只能覆盖咨询路径，写在中间节点会漏掉"提前 return"的分支
（比如转成 pending 追问那条路）。**一个回合一次的记录，就该写在一回合的结尾。**

**Q：写库不会拖慢对话吗？**
一次 SQLite insert，毫秒级；相对于每轮至少一次模型调用（几百毫秒到几秒）可以忽略。
更重要的是**失败不致命**：`record()` 里所有异常都吞掉，返回 `False`，调用方不看返回值。

**Q：隐私怎么办？**
用户原话存前 60 字、回复正文完全不存。
之所以还留一点原话，是因为标定阈值必须知道"用户在问什么"；只留长度就没法判断这个分数合不合理。

**Q：怎么保证数据不歪？**
两个手段：一是**隔离**（测试写 `tmp_path`，不污染开发库）；二是**回归测试**那个分数泄漏的 bug ——
"上一轮的值不许出现在这一轮"。这是我踩出来的教训：观测数据的第一要求不是"有"，是"属于这一轮"。

**Q：如果量很大怎么办？**
三件事按顺序做：① 加索引（`created_at`）；② 采样（每 N 轮记一条）；③ 换独立库或导出到列存。
现在的设计（独立表、单写入点、7 天过期）已经保证"删了不影响业务"，降级路径很清楚。

**Q：这个改动体现了你什么能力？**
我觉得是两点：**先想清楚"这个数据给谁用、用来做什么决定"**，再决定存什么、存在哪；
以及**观测代码的失败不能影响主链路** —— 这两个判断在日志、监控、埋点里都通用。

## D. 别夸大的地方

- 它不是"监控系统"，只是一张诊断表 + 一个汇总脚本；说成"可观测性建设"就过了。
- 它没有解决"阈值该定多少"，只是让下次调参**有依据**；真正的阈值还是要用真实用户问题重新标定。
- 单进程、无并发控制，别说得像能扛生产流量。
