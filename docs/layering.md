# 代码分层：这个东西该放哪

> 不是为了好看。这份文件存在的唯一原因是——**同一个问题我们讨论过三遍**：
> `is_status_question` 该在预约域还是咨询域、`normalize_host_type` 该在 config 还是 common、
> `host_type_choices` 算配置还是文案。写下来，下次按表查，不再重辩。

---

## 一、判据：不看"是不是 def"，看"**会不会随说话方式变**"

| 东西的性质 | 例子 | 放哪 | 理由 |
|---|---|---|---|
| **数据**：枚举、标签表、阈值、时区 | `HostType`、`HOST_TYPE_LABELS`、`BEIJING_TZ` | `config/` | 改一次就不动 |
| **一对一映射 / 纯模板** | `host_type_label(code)`、`join_host_type_labels(list)`、`reply_tag(speaker)` | `config/constants.py` | 只是换个写法，不产生句子 |
| **成句话**：连接词、语序、语气 | `host_type_choices(style)` | `agents/common/wording.py` | 会随着"我们想怎么说话"变 |
| **判断**：这句话/这个值算什么 | `is_known`、`is_status_question` | `agents/common/values.py`、`text_rules.py` | 逻辑，不是配置 |
| **解析用户的话 → 值** | `normalize_host_type`、`parse_player_count` | `agents/common/values.py` | 词表随用户说法演进 |
| **认文本形状（时间、时长、中文数字）** | `parse/duration.py` | `agent_graph/parse/` | 纯正则、无 IO、无模型 |
| **领域自己的能力** | 生成预约成功文案 | `agents/<领域>/` | 只有一个领域用 |

三条最容易混的，记住这三句：

1. **一进一出、不加工 → config**（`pro_host → 专业主持人`）
2. **要拼成一句话 → 文案层**（`A、B、C，或D`）
3. **要判断"这算不算" → 判断层**（`"未知" 算没填`）

---

## 二、目录对照

```
config/host_types.py       HostType、HOST_TYPE_LABELS、host_type_label、join_…（一个家族一个文件）
config/speakers.py         SPEAKER_*、reply_tag/thought_tag、REPLY_*、has_reply_tag
                           ← 名字 → 模板 → 派生前缀，读一个文件就懂整套发言协议
（没有 config/constants.py：那是个吸杂物的名字，已删除；守卫 test_config_has_no_catch_all_module）

config/time_config.py      时区、机器格式 / 展示格式
config/fingerprint.py      启动指纹（git、知识篇数、pid）
config/model_provider.py   模型工厂

agents/common/text_rules.py    这句话是不是某类问题（is_status_question）
agents/common/values.py        把用户的话变成值 + 判值有效性（normalize/parse/is_known）
agents/common/wording.py       多领域共用的句子（host_type_choices）

agents/<领域>/wording.py       单个领域自己的话术
agent_graph/parse/             时间、时长、中文数字的形状识别（纯正则）
```

---

## 三、两条硬边界

**1. `services/` 与 `api/` 不依赖 `agents/`**

```
services/*.py  →  0 处 import agents          ← 现在是这样，保持住
```

所以凡是被 `services/` 或 `api/` 用到的东西，**不能搬进 `agents/common/`** ——
否则服务层反向依赖 agent 层。`host_type_label` 就是因此留在 `config/` 的。

**2. 平级的领域不互相 import**

`agents/factual` 与 `agents/appointment` 只允许通过 `agents/common/` 或 `config/` 共享。
函数体内的 lazy import 不算（那是"用到时才取"，不构成静态耦合）。

---

## 四、往文件里加东西之前的三个问题

1. 它会不会因为**用户换个说法**而要改？ → 是：`agents/common/values.py` / `text_rules.py`
2. 它会不会因为**我们想换个说法**而要改？ → 是：`agents/common/wording.py`
3. 它是不是**一对一、不加工**？ → 是：`config/constants.py`

三个都不是 → 多半是领域自己的能力，留在 `agents/<领域>/`。

---

## 五、守卫（说得到就要查得到）

| 规则 | 测试 |
|---|---|
| 不许重建 `config/constants.py` 这类通用名 | `test_config_has_no_catch_all_module` |
| 平级领域顶层不许互相 import | `test_factual_does_not_depend_on_appointment` 等两条 |
| 可选清单只许在一处定义 | `test_the_choice_list_is_written_once` |
| 每个家族自包含（枚举+中文+转换；名字+前缀） | `test_config_families_are_self_contained` |
| 文案里不许留没渲染的 `{}` | `test_prompts_are_rendered_not_left_as_placeholders` |
