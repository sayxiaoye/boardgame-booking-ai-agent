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
    pytest                        默认跳过（见 pytest.ini 的 addopts）

**不要在这里加"会真的落单"的用例** —— 跑的是开发库，只读不改。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Tuple

import pytest

from agent_graph import build_app, build_live_deps, conv_thread_id

pytestmark = pytest.mark.smoke


@pytest.fixture(scope="module")
def deps():
    """整个模块共用一份依赖 —— 知识库索引只建一次，省时间也省额度。"""
    try:
        return build_live_deps(user_id="smoke", session_id="smoke")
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
        "text": "今天下午5点后谁有空",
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


def test_ontime_enumeration_survives_the_booking_flow(deps):
    """「今天、明天都行」是在给预约补时间，不是听不懂。

    之前为了"一句话问两款游戏"把顿号加成句子分隔符，这句被切成
    「今天」「明天都行」，孤零零的"今天"直接判成听不清。
    注意必须在**预约中途**测：首轮无上下文时，模型本来就可能判不明确。
    """
    app = build_app(deps)
    config = {
        "configurable": {"thread_id": conv_thread_id("smoke", "顿号")},
        "recursion_limit": 80,
    }

    async def two_turns():
        first = await app.ainvoke({"user_input": "我想玩血染"}, config)
        second = await app.ainvoke({"user_input": "今天、明天都行"}, config)
        return (
            "\n".join(first.get("replies") or []),
            "\n".join(second.get("replies") or []),
        )

    opening, reply = asyncio.run(two_turns())

    assert "血染钟楼" in opening, opening
    assert "没太听清" not in reply, reply
    assert any(word in reply for word in ("今天", "明天", "点")), reply


@pytest.mark.xfail(
    reason="已知 bug：NLU 抽出的 start_time 走 booking 路径不归一，commit_lookup 报『时间不完整』",
    strict=False,
)
def test_volunteered_time_reaches_host_lookup(deps):
    """用户主动给时间（不是回答追问）时，时间槽也要归一。

    现在只有「回答 pending」那条路会调 `_normalize_time`；NLU 直接抽到
    `start_time` 时，草稿里存的是原文"周六下午3点"，检索主持人就报
    "预约时间或时长不完整"。等修好这条会 XPASS，把那行 xfail 删掉即可。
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
