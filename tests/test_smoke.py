"""端到端冒烟：真模型 + 真库 + 真图。

分工说清楚：
  **单元测试**证明"分支逻辑对"；
  **冒烟**证明"这条链路真的接上了"。

这次踩的坑大多在后者：`build_live_deps` 漏传 `time_parser`（时间归一整套失效）、
`_load_hosts` 只 return 没赋值（缓存形同虚设）、知识库分支拼裸文本（前端白气泡）——
单测一条都抓不到，因为它们全都"不报错"。

跑法：
    pytest -m smoke               只跑冒烟
    pytest -m smoke -k 阿瓦隆      单独跑一句
    pytest                        默认跳过（见 pyproject.toml 的 [tool.pytest.ini_options].addopts）

**不要在这里加"会真的落单"的用例** —— 跑的是开发库，只读不改。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Tuple

import pytest

from boardgame_booking.graph import build_app, build_live_deps, conv_thread_id

pytestmark = pytest.mark.smoke


@pytest.fixture(scope="module")
def deps():
    """整个模块共用一份依赖 —— 知识库索引只建一次，省时间也省额度。"""
    try:
        return build_live_deps(user_id="smoke")
    except Exception as exc:  # 没配模型 / 没网
        pytest.skip(f"模型或依赖没准备好，跳过冒烟：{exc}")


def ask(deps, text: str, thread: str) -> str:
    app = build_app(deps)
    config = {
        "configurable": {"thread_id": conv_thread_id("smoke", thread)},
        "recursion_limit": 80,
    }
    state = asyncio.run(app.ainvoke({"user_input": text}, config))
    return "\n".join(state.get("replies") or [])


CASES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "营业时间",
        "text": "你们几点开门",
        "any": ("12:00", "12 点", "12点", "22:00"),
        "not": ("没有相关资料",),
    },
    {
        "id": "收费",
        "text": "开桌费多少钱",
        "all": ("68",),
    },
    {
        "id": "玩法-阿瓦隆",
        "text": "阿瓦隆怎么玩",
        "any": ("梅林", "身份", "阵营"),
        "not": ("没有相关资料",),
    },
    {
        "id": "玩法-晴日岛",
        "text": "晴日岛怎么玩",
        "any": ("岛屿", "轻中度", "策略"),
        "not": ("没有相关资料",),
    },
    {
        # "适合新手吗"是属性问题，该由知识库答，不能被存在性规则抢走。
        # 只断言"不是存在性模板"：具体措辞由模型决定，押上去就会随机报红。
        "id": "属性-适合新手",
        "text": "璀璨宝石适合新手吗",
        "not": ("有，《璀璨宝石》",),
    },
    {
        # 带"有…吗"但问的是内容：「血染钟楼有攻略吗」以前会答成"有，《血染钟楼》适合…"
        "id": "属性-有攻略",
        "text": "血染钟楼有攻略吗",
        "not": ("有，《血染钟楼》",),
    },
    {
        "id": "存在性-单款",
        "text": "有血染吗",
        "all": ("血染钟楼",),
        "not": ("没有相关资料",),
    },
    {
        "id": "存在性-多款",
        "text": "有血染、恐龙小镇、阿瓦隆吗",
        "all": ("血染钟楼", "恐龙小镇", "阿瓦隆"),
    },
    {
        "id": "参数走数据库",
        "text": "卡卡颂几个人",
        "all": ("45",),
        "any": ("2–5", "2-5", "2 到 5"),
    },
    {
        "id": "时间归一-不反问",
        # 用"明天"不用"今天"：这句话的守卫是"时间被理解，不该反问哪天几点"，
        # 而"今天下午5点"过了 17 点就变成过去时，跑在几点会决定它是不是合法输入。
        "text": "明天下午5点后谁有空",
        "any": ("陈", "周", "有空", "没有找到"),
        "not": ("请问要查哪一天", "请问您想查哪一天"),
    },
    {
        "id": "缺参数要追问",
        "text": "谁有空",
        "any": ("哪一天", "几点"),
    },
    {
        "id": "听不清话术",
        "text": "嗯……那个",
        "any": ("没太听清",),
    },
    {
        "id": "无资料要说清楚",
        "text": "有停车位吗",
        "any": ("没有相关资料", "致电"),
    },
    {
        "id": "列举全部游戏",
        "text": "游戏都有什么",
        "all": ("血染钟楼", "卡卡颂", "晴日岛", "阿瓦隆", "璀璨宝石", "恐龙小镇"),
    },
    {
        "id": "预约开单",
        "text": "我想玩血染",
        "any": ("已记下", "几位", "哪一天"),
        "not": ("没有相关资料",),
    },
)


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_smoke(deps, case):
    reply = ask(deps, case["text"], case["id"])

    assert reply.strip(), f"【{case['text']}】回了空内容（白气泡）\n{reply}"

    for word in case.get("all", ()):
        assert word in reply, f"【{case['text']}】缺「{word}」\n{reply}"

    if case.get("any"):
        assert any(word in reply for word in case["any"]), (
            f"【{case['text']}】应含其一 {case['any']}\n{reply}"
        )

    for word in case.get("not", ()):
        assert word not in reply, f"【{case['text']}】不该出现「{word}」\n{reply}"


def test_ambiguous_days_get_a_choice_question(deps):
    """「今天、明天都行」→ 直接问"今天还是明天"，不再靠模型猜。

    以前这条用例被迫删掉：同一个输入模型时好时坏（抽成时间槽 / 判"没太听清"）。
    现在它是入口处的确定性规则（`candidate_days`），可以稳定断言了。
    """
    app = build_app(deps)
    config = {
        "configurable": {"thread_id": conv_thread_id("smoke", "两个候选日")},
        "recursion_limit": 80,
    }

    async def two_turns():
        await app.ainvoke({"user_input": "我想玩血染"}, config)
        return await app.ainvoke({"user_input": "今天、明天都行"}, config)

    state = asyncio.run(two_turns())
    reply = "\n".join(state.get("replies") or [])

    assert "还是" in reply, reply
    assert "没太听清" not in reply, reply
    assert state.get("pending"), "问完还得等用户回答，pending 不能丢"


def test_volunteered_time_reaches_host_lookup(deps):
    """用户主动给时间（不是回答追问）时，时间槽也要归一。

    以前只有「回答 pending」那条路会调归一，NLU 直接抽到 `start_time` 时
    草稿里存的是原文"周六下午3点"，检索主持人就报"预约时间或时长不完整"。
    修法：归一函数搬到 `graph/clock.py`，`booking` 写槽位时也过一遍。
    """
    app = build_app(deps)
    config = {
        "configurable": {"thread_id": conv_thread_id("smoke", "主动给时间")},
        "recursion_limit": 80,
    }

    async def flow():
        for text in ("我想玩血染", "6个人", "周六下午3点", "需要专业主持"):
            state = await app.ainvoke({"user_input": text}, config)
        return "\n".join(state.get("replies") or [])

    reply = asyncio.run(flow())
    assert "无法检索" not in reply, reply
    # 草稿里存 ISO，但念给用户听的必须是"12月5日（周六）15:00"这种人话
    assert "2026-" not in reply, reply


def test_draft_game_does_not_leak_into_a_new_question(deps):
    """草稿里是血染钟楼时问「阿瓦隆几个人」，不能把两款都答一遍。

    查询串 = 原话 + 已确认槽位；槽位里的旧游戏被当成"用户也提到了它"，
    于是回答里冒出《血染钟楼》。修法：用户点名了游戏，草稿的游戏不进查询。
    """
    app = build_app(deps)
    config = {
        "configurable": {"thread_id": conv_thread_id("smoke", "草稿串味")},
        "recursion_limit": 80,
    }

    async def two_turns():
        await app.ainvoke({"user_input": "我想玩血染"}, config)
        return await app.ainvoke({"user_input": "阿瓦隆几个人"}, config)

    state = asyncio.run(two_turns())
    reply = "\n".join(state.get("replies") or [])

    assert "阿瓦隆" in reply, reply
    assert "血染钟楼" not in reply, reply


def test_ports_are_all_wired(deps):
    """防"定义了没传进去"。

    `build_live_deps` 曾定义了 `_time_parser` 却没塞进 `Deps(...)`，
    真实链路的时间归一从来没生效过，而 demo 手动注入端口把问题盖住了。
    """
    for name in (
        "llm",
        "factual",
        "catalog",
        "host_finder",
        "database",
        "message_builder",
        "processor",
        "consultant",
        "time_parser",
    ):
        assert getattr(deps, name, None) is not None, f"端口 {name} 没接上"
