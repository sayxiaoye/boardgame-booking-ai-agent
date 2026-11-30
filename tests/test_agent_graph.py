"""agent_graph 的跨回合回归测试。

单句测试永远碰不到"回合之间那道缝"，所以这些场景旧套件覆盖不到。
每个用例内部只跑一个事件循环（ainvoke + AsyncSqliteSaver 都要求如此）。
"""

from __future__ import annotations

import asyncio
import json

from agent_graph import (
    Deps,
    build_app,
    close_checkpointer,
    conv_thread_id,
    open_sqlite_checkpointer,
)
from agent_graph.pending import expire, new_pending
from agents.appointment.host_finder import HostFinder
from agents.appointment.message_builder import MessageBuilder
from tests.scripted_chat import ScriptedChatModel


def J(**kw) -> str:
    d = {"clear": True, "intent": "question", "slots": {}, "source": "db"}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


class Facts:
    async def reply(self, text, agent=None):
        if "点" not in text and ":" not in text:
            return "[REPLY][归类机器人]请问要查哪一天、几点？"
        return "[REPLY][归类机器人]陈屿在周六 15:00 有空。"


class Consultant:
    def __init__(self):
        self.calls = []

    async def process_consultation(self, text: str) -> str:
        self.calls.append(text)
        return "[REPLY][咨询机器人]场地费 50 元 / 小时。"


class FakeDB:
    def __init__(self):
        self.rows = []

    def save_appointment(self, host_id, start, end, history, session_id):
        self.rows.append({"host_id": host_id, "start": str(start), "history": dict(history)})
        return True

    def update_memory_schedule(self, host_id, start, end):
        return None


def deps(llm, *, consultant=None, db=None) -> Deps:
    return Deps(
        llm=llm,
        factual=Facts(),
        consultant=consultant,
        message_builder=MessageBuilder(),
        host_finder=HostFinder(),
        database=db,
        time_parser=lambda text: "2026-11-28 15:00" if "3点" in text else None,
    )


def cfg(name="t"):
    return {"configurable": {"thread_id": conv_thread_id("u1", name)}, "recursion_limit": 80}


async def say(app, c, text):
    return await app.ainvoke({"user_input": text}, c)


# ------------------------------------------------------------------ 1
def test_consult_follow_up_resumes_without_reclassifying():
    """用户的原始症状：咨询追问之后，下一句被当成了新意图。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(understood="查询有空的主持人")})
        app = build_app(deps(llm))
        c = cfg("a")

        first = await say(app, c, "主持人都谁有空")
        assert "哪一天" in first["replies"][0]
        assert len(first["pending"]) == 1
        calls = len(llm.seen)
        assert calls == 1

        second = await say(app, c, "周六下午3点")
        # 核心断言：第 2 轮一次分类都不能发生
        assert len(llm.seen) == calls
        assert "有空" in second["replies"][0]
        assert second["pending"] == {}
        assert second["draft"]["start_time"] == "2026-11-28 15:00"

    asyncio.run(case())


# ------------------------------------------------------------------ 2
def test_booking_chain_keeps_asking_one_thing_at_a_time():
    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="slot", slots={})})
        app = build_app(deps(llm))
        c = cfg("b")

        s1 = await say(app, c, "帮我约一局")
        assert "哪款桌游" in s1["replies"][0]
        assert len(s1["pending"]) == 1

        s2 = await say(app, c, "卡卡颂")
        assert s2["draft"]["game"] == "卡卡颂"
        assert len(s2["pending"]) == 1

        s3 = await say(app, c, "4个人")
        assert s3["draft"]["player_count"] == 4
        assert len(s3["pending"]) == 1

    asyncio.run(case())


# ------------------------------------------------------------------ 3
def test_topic_switch_keeps_the_pending():
    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="question", source="db", understood="查询有空的主持人"),
                J(intent="question", source="kb", understood="营业时间"),
            ]
        )
        consultant = Consultant()
        app = build_app(deps(llm, consultant=consultant))
        c = cfg("c")

        first = await say(app, c, "主持人都谁有空")
        head = next(iter(first["pending"].values()))
        # 「谁有空」会保留原句（避免转述丢掉"谁"）
        assert "谁有空" in head["original_question"]

        second = await say(app, c, "你们几点开门？")
        assert "场地费" in second["replies"][0]
        # 换话题之后，原来那条追问必须还在
        assert len(second["pending"]) == 1
        kept = next(iter(second["pending"].values()))
        assert kept["original_question"] == head["original_question"]
        assert "start_time" not in second["draft"]

    asyncio.run(case())


# ------------------------------------------------------------------ 4
def test_cancel_mid_clarification_clears_pending():
    async def case():
        llm = ScriptedChatModel(script={"*": J(understood="查询有空的主持人")})
        app = build_app(deps(llm))
        c = cfg("d")

        assert len((await say(app, c, "主持人都谁有空"))["pending"]) == 1
        second = await say(app, c, "算了")
        assert second["pending"] == {}
        assert "取消" in second["replies"][0]

    asyncio.run(case())


# ------------------------------------------------------------------ 5
def test_summary_then_write():
    async def case():
        db = FakeDB()
        slots = {
            "game": "卡卡颂",
            "player_count": 4,
            "host_type": "self_play",
            "duration": "90分钟",
            "start_time": "2026-11-28 15:00",
        }
        llm = ScriptedChatModel(script={"*": J(intent="slot", slots=slots)})
        app = build_app(deps(llm, db=db))
        c = cfg("e")

        s = await say(app, c, "帮我预约周六3点，卡卡颂，4个人，自助，90分钟")
        assert "请确认预约" in s["replies"][0]
        assert db.rows == []

        done = await say(app, c, "确认")
        assert "预约成功" in done["replies"][0]
        assert done["draft"] == {}
        assert len(db.rows) == 1

    asyncio.run(case())


# ------------------------------------------------------------------ 6
def test_two_fragments_both_answered():
    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="question", source="db", understood="查询周六谁有空"),
                J(intent="question", source="kb", understood="场地怎么收费"),
            ]
        )
        app = build_app(deps(llm, consultant=Consultant()))
        c = cfg("f")

        s = await say(app, c, "周六谁有空。还有怎么收费？")
        reply = s["replies"][0]
        # 两段都要出现：旧实现会被后一段覆盖
        assert "哪一天" in reply or "几点" in reply
        assert "场地费" in reply

    asyncio.run(case())


# ------------------------------------------------------------------ 7
def test_pending_survives_process_restart(tmp_path):
    """持久 checkpointer：新连接 + 新 app（等价于重启进程）仍能接上。"""

    async def case():
        path = str(tmp_path / "cp.db")
        llm = ScriptedChatModel(script={"*": J(understood="查询有空的主持人")})
        c = cfg("g")

        saver1 = await open_sqlite_checkpointer(path)
        app1 = build_app(deps(llm), checkpointer=saver1)
        first = await say(app1, c, "主持人都谁有空")
        assert len(first["pending"]) == 1

        # 新进程：新连接、新 app、新内存
        saver2 = await open_sqlite_checkpointer(path)
        llm2 = ScriptedChatModel(script={"*": J(intent="question", source="db")})
        app2 = build_app(deps(llm2), checkpointer=saver2)
        second = await say(app2, c, "周六下午3点")

        assert "有空" in second["replies"][0]
        assert second["pending"] == {}
        assert len(llm2.seen) == 0  # 完全没走分类

        await close_checkpointer(saver1)
        await close_checkpointer(saver2)

    asyncio.run(case())


# ------------------------------------------------------------------ 8
def test_garbage_answer_does_not_consume_pending():
    """不能把"嗯"当成预约时间：时间归一失败就不算答案。"""

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="question", source="db", understood="查询有空的主持人"),
                J(intent="chitchat", clear=True),
            ]
        )
        app = build_app(deps(llm))
        c = cfg("h")

        assert len((await say(app, c, "主持人都谁有空"))["pending"]) == 1
        second = await say(app, c, "嗯")
        assert len(second["pending"]) == 1
        assert "start_time" not in second["draft"]

    asyncio.run(case())


# ------------------------------------------------------------------ 9
def test_expire_is_a_pure_function():
    pq = new_pending(
        source="consult",
        original_question="查档期",
        missing=["start_time"],
        expected="slot_value",
        turn=1,
        text="请问哪天？",
    )
    pending = {pq["id"]: pq}
    assert expire(pending, 3) == pending
    assert expire(pending, 99) == {}


# ------------------------------------------------------------------ 10
class FactsMentioningHosts:
    async def reply(self, text, agent=None):
        return "[REPLY][归类机器人]2026-11-28 15:00 有空的主持人：陈屿、林可。"


def test_answer_mentioning_hosts_is_not_mistaken_for_a_question():
    """真机第一跑踩到的坑：答案里含"主持人"不能被当成追问。"""

    async def case():
        llm = ScriptedChatModel(
            script={"*": J(intent="question", source="db", understood="查询有空的主持人")}
        )
        d = deps(llm)
        d.factual = FactsMentioningHosts()
        app = build_app(d)
        c = cfg("i")

        first = await say(app, c, "主持人都谁有空")
        assert len(first["pending"]) == 1

        second = await say(app, c, "明天下午3点")
        assert "陈屿" in second["replies"][0]
        assert second["pending"] == {}

    asyncio.run(case())


# ------------------------------------------------------------------ 11
def test_two_users_do_not_share_state():
    """per-user 的 deps + per-conversation 的 thread_id → 状态互不串。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(understood="查询有空的主持人")})
        cp = build_app(deps(llm)).checkpointer  # 共享 checkpointer
        app = build_app(deps(llm), checkpointer=cp)

        a = {"configurable": {"thread_id": conv_thread_id("alice", "default")}, "recursion_limit": 80}
        b = {"configurable": {"thread_id": conv_thread_id("bob", "default")}, "recursion_limit": 80}

        await say(app, a, "主持人都谁有空")
        bob = await say(app, b, "帮我约一局")

        # bob 的开始不影响 alice 的 pending
        again = await app.ainvoke({"user_input": "周六下午3点"}, a)
        assert again["pending"] == {}
        assert "有空" in again["replies"][0]
        assert bob["pending"] != {}

    asyncio.run(case())
