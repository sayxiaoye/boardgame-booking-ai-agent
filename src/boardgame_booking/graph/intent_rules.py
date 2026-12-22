"""意图判据表 —— NLU 提示词里「什么算哪种意图」的唯一来源。

为什么不是一整段 prompt 字符串：

1. 之前是按**说话顺序**堆句子，同一个意图的判据散在 4 段里（`slot` 被提到 8 次、
   `question` 7 次），而 `cancel` / `status` / `slot` 三者的边界句又挨在一起。
   往中间插一句就会切断上一句 —— 真出过：插 cancel 时把 status 那句切成两半，
   留下悬空的「哪怕句子里出现了人名和时间」，读起来像在修饰下一段。
2. 11 个意图里有 5 个（chitchat / agree_host / reject_host / agree_summary /
   reject_summary）从来没被描述过，模型只能猜 —— 「火星上有矿吗」被塞进 chitchat
   就是这么来的。

所以：**一行一个意图**，字段固定，边界单独一栏（`confusable` + `distinction`）。
改判据只改这张表，`render_rules()` 负责拼进提示词；`nlu.py` 不再关心文案。
"""

from __future__ import annotations

from typing import NamedTuple, Tuple


class IntentRule(NamedTuple):
    """一个意图的判据。

    `counterexamples`（不是这个）**必须**取自相邻意图 —— 写不出反例，
    说明这个意图的边界本身没想清楚；`tests/test_intent_rules.py` 会拦。
    """

    intent: str
    definition: str
    examples: Tuple[str, ...]
    counterexamples: Tuple[str, ...]
    confusable: str
    distinction: str


INTENT_RULES: Tuple[IntentRule, ...] = (
    IntentRule(
        intent="question",
        definition="问事实，不改任何预约状态",
        examples=("谁有空", "血染钟楼几个人玩", "怎么收费", "几点关门", "那人明天有空吗", "四点还有位子吗"),
        counterexamples=("那我约明天三点", "4个人，明天三点", "取消吧"),
        confusable="slot / cancel",
        distinction=(
            "**询问 ≠ 提供**：整句在问（有没有空、几点、谁、能不能约）就是 question —— "
            "哪怕它带了人名、带了时间，因为问的是**别人**的情况。"
            "**跟门店和桌游无关的事实问题也是 question**（火星上有矿吗、今天股市怎么样）——"
            "系统查不到就如实说没有，不要当成闲聊。"
        ),
    ),
    IntentRule(
        intent="slot",
        definition="用户在给出要预约的信息（至少一个槽位值），或明确要求新建/修改这一单",
        examples=("我要预约", "4个人", "明天三点", "换成阿瓦隆", "90分钟", "这场是自助"),
        counterexamples=("谁有空", "那人明天有空吗", "继续", "取消吧", "我的预约到哪一步了"),
        confusable="question / cancel / status / resume",
        distinction=(
            "**slot 是「陈述」或「要求」，不是「询问」**：要么带出至少一个槽位值（游戏/人数/时间/时长/"
            "主持类型/主持人），要么有明确的预约动词（我要约、改成、换成、再来一单）。"
            "**但光有时间或人名不算** —— 整句在问「那人明天有没有空」「四点还有位子吗」，那是 question；"
            "**只陈述主持方式也算带槽的 slot**（例如「这场是自助」「用店员带玩」），不是闲聊或 resume；"
            "问自己那一单的进度是 status，说不要了是 cancel，只说「继续/下一步」是 resume。"
        ),
    ),
    IntentRule(
        intent="status",
        definition="问**自己已经落单的那一单**的情况（进度、约上了吗、还能不能取消）",
        examples=("我的预约", "我约上了吗", "我那一单怎么样了", "还能取消吗"),
        counterexamples=("我要预约", "取消吧", "你们几点关门"),
        confusable="cancel / question",
        distinction=(
            "对象永远是「我的单」；问规则、问玩法、问门店信息是 question。"
            "问「还能取消吗」「怎么取消」是 status（在问规则/状态），"
            "说「取消吧」「我要取消明天的」是 cancel（要执行）。"
        ),
    ),
    IntentRule(
        intent="cancel",
        definition="用户要**撤销已经落下的预约**",
        examples=("取消预约", "退订", "不去了", "那单不要了", "取消", "取消第二个"),
        counterexamples=("还能取消吗", "我要预约", "怎么取消"),
        confusable="status / slot",
        distinction=(
            "问「还能取消吗」「怎么取消」是 status；"
            "**单独一句「取消」「取消掉」也是 cancel**，不是 slot —— "
            "只有当句子里同时带了要预约的信息（游戏/人数/时间/主持）时才算 slot。"
            "候选列表存在时，用 cancel_targets 给出用户指到的序号。"
        ),
    ),
    IntentRule(
        intent="agree_host",
        definition="接受系统推荐的那位替代主持人",
        examples=("行", "可以", "就他吧", "换成他没问题"),
        counterexamples=("不用了", "换个人", "我要原来的那个"),
        confusable="agree_summary / reject_host",
        distinction=(
            "问的是「主持人没空，换这位可以吗」时才是 agree_host；"
            "问的是整单摘要「这样可以吗」时是 agree_summary。"
        ),
    ),
    IntentRule(
        intent="reject_host",
        definition="拒绝系统推荐的替代主持人",
        examples=("不用了", "换个人", "那还是算了", "我要原来的那个"),
        counterexamples=("行", "就他吧", "确认"),
        confusable="reject_summary / agree_host",
        distinction=(
            "拒绝的是「换这位主持人」这件事；拒绝整单摘要（要改人数/时间）是 reject_summary。"
        ),
    ),
    IntentRule(
        intent="agree_summary",
        definition="确认整单摘要，同意落单",
        examples=("确认", "对", "没问题", "就这样"),
        counterexamples=("不对", "改一下时间", "先别定"),
        confusable="agree_host",
        distinction=(
            "同意的是「地点、时间、人数、主持人」这一整单；"
            "只同意换某位主持人是 agree_host。"
        ),
    ),
    IntentRule(
        intent="reject_summary",
        definition="整单摘要不对，要改",
        examples=("不对", "人数改成四个", "时间换一下", "先别定"),
        counterexamples=("确认", "没问题", "就他吧"),
        confusable="reject_host",
        distinction=(
            "用户否掉的是整单信息（通常还说了要改成什么，那部分照样抽进 slots）；"
            "只否掉推荐的主持人是 reject_host。"
        ),
    ),
    IntentRule(
        intent="resume",
        definition="用户只想接着推进当前这单预约，没有给出新信息",
        examples=("继续", "接着弄", "下一步", "然后呢"),
        counterexamples=("换成阿瓦隆", "行", "确认", "我的预约呢"),
        confusable="slot / agree_host / agree_summary",
        distinction=(
            "**只要没带出任何槽位值、也没有预约动词，泛泛催流程就是 resume —— "
            "哪怕它正在回答系统的追问**（「继续」回答「想玩哪款」仍是 resume，不是 slot）。"
            "这时 slots 必须为空，缺什么由系统自己问，不要替用户编一个槽位值。"
            "注意区别：针对系统的**具体提议**表态（换这个人行不行、这单确认吗）说「行」「确认」"
            "是 agree_host / agree_summary，不是 resume。"
        ),
    ),
    IntentRule(
        intent="chitchat",
        definition="纯社交，没有任何要办的事和要问的事实",
        examples=("你好", "谢谢", "在吗", "辛苦了"),
        counterexamples=("火星上有矿吗", "你们几点关门", "我要预约"),
        confusable="question",
        distinction=(
            "**打招呼、客套、道谢才是 chitchat**；任何在问事实的都算 question，"
            "哪怕系统答不上来 —— 闲聊不能当垃圾桶。"
        ),
    ),
    IntentRule(
        intent="unclear",
        definition="真的听不懂在说什么（缺哪一类由 missing 指出）",
        examples=("那个", "嗯……", "你猜"),
        counterexamples=("谁有空", "4个人", "取消吧"),
        confusable="全部",
        distinction=(
            "「没说时间」不等于不明确：问「谁有空」「血染钟楼几个人」这类缺参数也算 clear=true，"
            "缺的参数由系统后续追问；clear=false 只用于真的听不懂。"
        ),
    ),
)

INTENT_NAMES: Tuple[str, ...] = tuple(rule.intent for rule in INTENT_RULES)


_BY_NAME = {rule.intent: rule for rule in INTENT_RULES}


def _block(rule: IntentRule) -> str:
    return chr(10).join(
        (
            f"{rule.intent}：{rule.definition}。",
            f"  用户会这么说：{'、'.join(rule.examples)}",
            f"  不是这个：{'、'.join(rule.counterexamples)}",
            f"  和 {rule.confusable} 的边界：{rule.distinction}",
        )
    )


def render_rules() -> str:
    """把表拼成提示词片段。格式固定，别再往这里塞一次性说明。

    A/B 结论（34 条对话 + 26 条边界探针 × 3 版）：**按易混关系重排**和
    **按易混聚类分组**与书写顺序**完全打平**（都是 23/26，错的三条一模一样）。
    所以这里只留书写顺序 —— 重排/分组的代码没有收益，留着就是死代码。
    """
    return chr(10).join(_block(rule) for rule in INTENT_RULES)
