# P1 设计：把"一句话"变成"结构化意图"

> 来源：`docs/postmortem.md` 第 6 节 P1。
> 状态：**四步均已落地**（见 §5）。本文保留为当时的设计与取舍记录，不是现行待办。
> `ask.targets` / NLU `games` 字段仍按文中触发条件暂不做。

---

## 1. 为什么改（用已经发生的 bug 说话）

postmortem 附录里，A 类（解析/规则）14 条中，有 **9 条**是同一个病根：

| # | 现象 | 病根 |
|---|---|---|
| 9 | 「有血染吗」没有规则命中 | 规则是 if 链，没有"这类问题"的稳定分类 |
| 10 | 「我想玩血染」认不出游戏 | 下游拿**自由文本**做字符串匹配 |
| 11 | 一句话三款 → 判"不唯一"→ `None` | 槽位只有一个 `game` |
| 12 | 按顿号切句 → 「今天、明天都行」崩 | 想用切句解决"多实体" |
| 13 | 省略式放宽 → 「璀璨宝石适合新手吗」被抢答 | 规则之间没有优先级 |
| 14 | 「谁有空」被判不明确 | NLU 的判断与业务层没有分工 |

**共同点**：系统把"用户说了什么"压成一句话（`understood` 字符串），下游再靠猜解析。
每加一种说法就打一个补丁，补丁之间互相踩。

---

## 2. 现状（代码事实）

**Item 就是 NLU 的 JSON 原样**，在 `src/boardgame_booking/graph/nodes/classify.py:43-46` 直接 append：

```python
items.append(await understand(chain, fragment, draft, history, pending_text))
```

字段（`src/boardgame_booking/graph/nlu.py:115` `understand()`）：

| 字段 | 类型 | 谁写 | 谁读 | 问题 |
|---|---|---|---|---|
| `fragment` | str | 入口切句 | consult / booking | — |
| `understood` | str | 模型改写 | `consult.py:118` 当检索查询 | **模型改写会丢名字/改顺序** |
| `intent` | 单值 | 模型 | `route_next` | 与 `ask` 语义重叠 |
| `source` | `db/kb/both/auto` | 模型**猜** | `consult.py` | 猜错就整句废弃（已用"先库后 kb"兜底，但仍是猜） |
| `slots.game` | 单值 | 模型 | booking / consult | 多款只能靠 `find_games(text)` 二次解析 |
| `question_time/game/host` | 散字段 | `consult.py` 自己抽 | `build_query` | 与 `slots` 重复，容易不一致 |
| `_replayed` | bool | `entry.py` | consult | 内部标记混进业务字段 |

**已知后果**（都有真机证据）：

- 同一句 `有血染、阿瓦隆吗`，喂原句和喂 `understood` 解析出**不同**游戏（11 号 bug 的实拍）。
- `find_games()` 现在是从**文本**里扫名字 —— 它治的是症状：模型没标、或者标错时，只能靠扫。

---

## 3. 目标契约（Item v2）

只加两个字段、改一个字段的语义，**不重写节点**：

```python
Item = {
    "id": "f0",
    "text": "有血染、恐龙小镇、阿瓦隆吗",     # 原话，唯一真相；understood 降级为辅助线索
    "intent": "question",
    "clear": True,
    "ask": {                                  # ★ 新增：问的是哪一类 + 问的是谁
        "kind": "existence",                  # existence/fields/availability/narrative/
                                              # price/store/list/booking/status/chitchat/unclear
        "targets": ["game:血染钟楼", "game:恐龙小镇", "game:阿瓦隆"],
    },
    "source_pref": "any",                     # ★ 原 source 降级成"偏好顺序"，不再是硬判定
    "slots": {...},                           # 保留：预约槽位仍走它
    "missing": None,
}
```

三条约定：

> **实施说明**：`ask` / `ask.targets` **暂未落地**（见 §5 步骤 3 的"修正原计划"）。
> 现在实体仍由 `find_games()` 从**用户原话**里解析 —— 确定性、不用多花 token。
> 这一步只保留了它真正需要的部分：**实体解析不读查询串**。

1. **`text` 是唯一真相。** `understood` 只用来补上下文（指代消解），不再拿去做实体解析或检索查询。
2. **`ask.targets` 是复数。** 一句问三款就是三条 target；回答层按 target 循环，不再扫文本。
3. **`source_pref` 只表达顺序**（`any` / `db_first` / `kb_first`），实际策略仍是"先库，答不上再知识库"。

---

## 4. 规则表（顺序即优先级）

把 `src/boardgame_booking/domain/factual/intent.py:87` 的 if 链搬成数据表。**顺序就是优先级**，这是治"规则互相踩"的关键。

| 序 | kind | 触发（示意） | 数据源 | 输出 |
|---|---|---|---|---|
| 1 | cancel | 取消 / 不约了 | 草稿 | 清草稿 |
| 2 | booking | 我想约 / 加两个 / 改到 | 草稿 | 追问或更新 |
| 3 | availability | 谁有空 / 有无空档 / 档期 | DB 排班 | 名单，或问时间 |
| 4 | profile | 谁擅长 / 有哪些主持人 | DB | 档案 |
| 5 | list | 都有什么游戏 / 有哪些桌游 | catalog | 清单 |
| 6 | fields | 几个人 / 多久 / 谁带 | catalog | 参数行 |
| 7 | narrative | 怎么玩 / 规则 / 适合新手吗 / 好玩吗 / 难吗 | KB | 段落 |
| 8 | price | 多少钱 / 收费 | KB | 段落 |
| 9 | store | 营业时间 / 地址 / 取消政策 / 会员 | KB | 段落 |
| 10 | existence | 有 X 吗 / 有没有 X / X 吗 | catalog | "有，《X》…" |
| 11 | status | 我的预约 / 进度 | session | 进度 |
| 12 | chitchat | 其余 | — | 简短回应 |

**为什么 narrative 排在 existence 前**：`璀璨宝石适合新手吗`、`阿瓦隆好玩吗` 都带"吗"，
旧实现靠"长度守卫"才没被 existence 抢走；顺序表从根上解决，长度守卫退化为兜底。

**冲突检测（表的自检）**：维护一张 `语料 → 期望 kind` 表（先 40 句，逐步加）。
对每一句跑全表，断言**第一个命中的就是期望的**。命中顺序不对 = 表写错了，测试直接红。

---

## 5. 迁移步骤（每步独立可合、可回滚）

### 步骤 1 · 抽表，行为零变化 ✅ 已落地

> 验收（实际）：`pytest` 204 passed；语料 46 句 + `tests/fixtures/factual_intent_golden.json`；
> 重生成快照后哈希 `8793470b…` 前后一致（**行为确实没变**）；
> `pytest -m smoke` 15 条保持绿（当时还没加属性用例）。
>
> 实施时比原计划**更收敛**：没有单独建 `rules.py`，而是直接并进 `intent.py` ——
> 判定细则都很短（合计 295 行），拆成"25 行空壳 + 264 行实心"两个文件只会多一次跳转。
> 拆分阈值写进了模块 docstring：**规则超过 15 行、或某类细则需要自己的依赖时再拆**。

- 在 `src/boardgame_booking/domain/factual/intent.py` 里把 if 链改成 `RULES` 表 + `match()`。**单文件**：判定细则都很短（一个文件 295 行），拆两半会让"空壳 + 实心"各占一个文件。
- `classify_utterance()` 保留为唯一对外入口，签名不变。
- 行为快照：46 句语料 + `tests/fixtures/factual_intent_golden.json` 逐条比对；外加"每条规则都要被语料命中"的覆盖率断言。
- 落地后 `intent.py` 约 295 行；**超过 15 行规则、或某类细则开始需要自己的依赖**，再拆 `rules/` 子包。
- 验收：`pytest` 全绿 + `pytest -m smoke` 15 条不变。

### 步骤 2 · 修优先级（唯一的行为变化）✅ 已落地

> **修正原判断**：文档原来写"把 narrative 提到 existence 之前" —— 实测发现顺序**本来就是** narrative 在前，
> 真正缺的是**词表**：`NARRATIVE_MARKERS` 只有「怎么玩 / 规则」，于是「血染钟楼有攻略吗」
> （带"有…吗"）被存在性规则认领，答成"有，《血染钟楼》适合 5–12 人…"，答非所问。

- 扩充属性词：`攻略 / 好玩 / 难玩 / 难不难 / 上手 / 新手 / 入门 / 推荐`。
- 新增 `_SUITABLE = 适合.{0,4}(新手|小白|入门|孩子|亲子|儿童|聚会|朋友|我)` ——
  **只认"适合+人群"**，不认光秃秃的"适合"，否则「血染钟楼适合几个人」会被抢成属性问题。
- 行为审计：语料 46 → 50 句，**只有新增的 4 句有结果，原有 46 句一字未动**。
- 冒烟 15 → 17 条（新增「属性-适合新手」「属性-有攻略」）。
- 验收：`pytest` 204 passed + `pytest -m smoke` 17 passed。

### 步骤 3 · 实体解析只吃用户原话 ✅ 已落地（范围比原计划小）

> **修正原计划**：原打算给 NLU 加 `games` 字段 + `ask.targets` 循环。动手前先体检，两件事：
>
> 1. 多款游戏**已经**能答对 —— `find_games` + `responder` 的多款分支覆盖 14/14 种说法，
>    让模型再标一遍名字只会多一个失败点（标错/漏标），还多花 token；
> 2. 真正坏的是**查询串污染**：查询串 = 原话 + 草稿槽位，草稿里的旧游戏会被当成
>    "用户也提到了它"。实测：草稿是血染钟楼时问「阿瓦隆几个人」，答成两款都介绍一遍。

- 修法（`src/boardgame_booking/graph/nodes/consult.py`）：用户**已经点名**游戏时，不把草稿的 `game` 拼进查询；
  没点名时（"几个人能玩"）仍然拼 —— 那种情况草稿就是必要上下文。
- 单测：`test_named_game_is_not_polluted_by_the_draft`（记录事实层实际收到的查询串）。
- 冒烟：`test_draft_game_does_not_leak_into_a_new_question`（开单血染 → 问阿瓦隆，不许提血染）。
- 验收：`pytest` 205 passed + `pytest -m smoke` 18 passed。

**暂不做**：NLU 的 `games` 字段、`ask.targets`。
什么时候才需要：`find_games` 开始误判（简称/别名太多），或出现"这两款哪个更便宜"这类
**跨实体比较** —— 那时才值一个结构化的实体列表。

### 步骤 4 · 收尾（去重复）✅ 已落地（有一项**驳回**）

- `_replayed` → **`is_replay`**：纯内部标记，`entry.py` 写、`consult.py` 读，改名不影响行为。
- `source` → **`source_pref`**：提示词改成让模型输出 `source_pref`（措辞为"表示**先查哪一边**"），
  代码读 `source_pref or source or "auto"` —— **保留旧键做兼容**，因为模型可能还吐老字段，
  读不到就降级成 `auto`（行为与今天一致）。
- ❌ **不删 `question_time / question_game / question_host`**（原计划的一部分，现驳回）。
  理由：它们不是死字段 —— 提示词里写死了"**只属于这一问，不能写进 slots**"。
  一旦删掉，模型会把"明天3点"塞进 `slots.start_time`，而 `slots` 是要进预约草稿的，
  等于"用户随口问一句几点"就把草稿的时间改了。语义上这两者必须分开。
- 附带：`game_fields` 移到 `existence` 之前，「几个人能玩」不再被答成"有，《X》…"（多了个"有，"）。
- 验收：`pytest` 208 passed + `pytest -m smoke` 18 passed。

---

## 6. 测试清单

**单元**

- 规则表：每个 kind 至少 1 正 1 反；
- 冲突：语料表逐句断言"首个命中 = 期望"；
- 等价：步骤 1 的新旧输出比对；
- targets：`find_games` 与 `catalog.resolve` 在 6 款游戏上的 12 种叫法一致。

**冒烟（在现有 15 条上增补，不替换）**

| 新增用例 | 守的东西 |
|---|---|
| 璀璨宝石适合新手吗 | 属性问题不被 existence 抢答 |
| 阿瓦隆好玩吗 | 同上（不同措辞） |
| 有攻略吗（带"吗"但问内容） | 长度守卫兜底仍有效 |
| 有血染、恐龙小镇、阿瓦隆吗（已有） | 收敛到 targets=3 |

---

## 7. 不做的事

- **不换 NLU**（不上分级路由/小模型）：12 类够用，换模型解决不了"字段形状"问题。
- **不动预约域**：`slots` 与 `booking` 的规则照旧。
- **不做完整 intent taxonomy**：表里 12 行是上限，加第 13 行要先说明它不能被现有 12 行表达。
- **不用切句解决多实体**（已试过，`今天、明天都行` 崩）。

## 8. 待标定与风险

| 项 | 说明 |
|---|---|
| 规则表顺序 | 现在是**现状行为的快照**，不是最优解。调顺序必须跑语料表 + 冒烟。 |
| entities 由谁产出 | 先"模型标 + catalog 归一 + 扫文本兜底"，两条都留；语料够多后再决定砍哪条。 |
| 语料表规模 | 先 40 句（现有 22 + 新 18）。低于 40 不足以发现顺序冲突。 |
| 步骤 3 的提示词成本 | NLU 多一个字段，token +10% 左右；可接受，但不该再加。 |

---

## 9. 一句话

**把"猜字符串"换成"读结构"，顺序写进表里，冲突用测试钉住。**
四步走完，postmortem 里 A 类 9 条同源 bug 的复发路径就断了。
