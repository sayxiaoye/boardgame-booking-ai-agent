"""graph 的跨回合回归测试。

单句测试永远碰不到"回合之间那道缝"，所以这些场景旧套件覆盖不到。
每个用例内部只跑一个事件循环（ainvoke + AsyncSqliteSaver 都要求如此）。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from boardgame_booking.graph import (
    Deps,
    build_app,
    close_checkpointer,
    conv_thread_id,
    open_sqlite_checkpointer,
)
from boardgame_booking.graph.pending import expire, new_pending
from boardgame_booking.config.store import CITY
from boardgame_booking.domain.booking.host_finder import HostFinder
from boardgame_booking.domain.booking.message_builder import MessageBuilder
from boardgame_booking.domain.factual.responder import Answer
from tests.scripted_chat import ScriptedChatModel


def J(**kw) -> str:
    d = {"clear": True, "intent": "question", "slots": {}, "source": "db"}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


class Facts:
    """假的档期接口。行为要对齐真实实现：

    只有"主持人 / 谁有空 / 档期"这类才作答，其余（收费、玩法、营业时间…）返回 None，
    交给知识库。否则 db 一旦先答上，知识库就永远轮不到了。
    """

    async def reply(self, text, agent=None):
        if not any(word in text for word in ("主持人", "谁", "有空", "档期")):
            return None
        if "点" not in text and ":" not in text:
            return Answer("[REPLY][咨询助手]请问要查哪一天、几点？", ask="start_time")
        return Answer("[REPLY][咨询助手]陈屿在周六 15:00 有空。")


class Consultant:
    def __init__(self):
        self.calls = []

    async def process_consultation(self, text: str, session_id: str = "default_session") -> str:
        self.calls.append(text)
        return "[REPLY][咨询助手]场地费 50 元 / 小时。"


class FakeDB:
    def __init__(self):
        self.rows = []
        self.cancelled = []

    def save_booking(self, host_id, start, end, history, session_id):
        self.rows.append({"host_id": host_id, "start": str(start), "history": dict(history)})
        return True

    def get_upcoming_bookings(self):
        return []

    def cancel_booking(self, booking_ids=None):
        """取消：把要取消的"单"记下来，返回成功报告（真正的库逻辑在 test_booking_write）。"""
        if not self.rows:
            return {"status": "no_booking", "cancelled": [], "too_late": [], "candidates": [], "not_found": []}
        row = self.rows[-1]
        history = row.get("history") or {}
        target = {
            "id": len(self.cancelled) + 1,
            "game": history.get("game"),
            "start_time": row.get("start"),
            "player_count": history.get("player_count"),
            "host_name": history.get("host_name"),
            "host_type": history.get("host_type"),
        }
        self.cancelled.append(target)
        return {"status": "ok", "cancelled": [target], "too_late": [], "candidates": [], "not_found": []}


def deps(llm, *, consultant=None, db=None, processor=None, factual=None, catalog=None, weather=None) -> Deps:
    return Deps(
        llm=llm,
        factual=factual or Facts(),
        catalog=catalog,
        consultant=consultant,
        message_builder=MessageBuilder(),
        host_finder=HostFinder(),
        database=db,
        processor=processor,
        time_parser=lambda text: "2026-11-28 15:00" if "3点" in text else None,
        weather=weather,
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
        # 咨询是只读的：答案只用于这一问的查询，不落草稿
        assert second["draft"] == {}

    asyncio.run(case())


# ------------------------------------------------------------------ 2
def test_booking_chain_keeps_asking_one_thing_at_a_time():
    """追问的答案现在走 NLU 理解（不再硬塞 missing[0]），所以逐条脚本化模型输出。"""

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="slot", slots={}),                              # 帮我约一局
                J(intent="slot", slots={"game": "卡卡颂"}),               # 卡卡颂
                J(intent="slot", slots={"player_count": 4}),             # 4个人
            ]
        )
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


def test_chitchat_reply_tells_the_user_what_the_assistant_can_do():
    """闲聊不能只回「好的。」—— 用户看不出系统听懂了什么、也不会什么。"""

    async def case():
        app = build_app(deps(ScriptedChatModel(script={"*": J(intent="chitchat")})))
        out = await say(app, cfg("chat"), "你好")
        reply = out["replies"][0]
        assert "好的。" not in reply
        assert "预约" in reply, "至少要说明能帮上什么忙"

    asyncio.run(case())


def test_cancel_word_defers_to_nlu_when_a_real_booking_exists():
    """有未开局的单时，「取消第二个」不能被词表当成"放弃本次填写"。

    没有可取消的单时仍走老行为（清掉当前追问）—— 那条由
    `test_cancel_mid_clarification_clears_pending` 守着。
    """

    class WithUpcoming(FakeDB):
        def __init__(self):
            super().__init__()
            self.calls = []

        def get_upcoming_bookings(self):
            return [{"id": 1, "game": "血染钟楼", "start_time": "2026-12-15 15:00"}]

        def cancel_booking(self, booking_ids=None):
            self.calls.append(booking_ids)
            return {"status": "no_booking", "cancelled": [], "too_late": [],
                    "candidates": [], "not_found": []}

    async def case():
        db = WithUpcoming()
        llm = ScriptedChatModel(script={"*": J(intent="cancel", cancel_targets=[1])})
        app = build_app(deps(llm, db=db))
        c = cfg("defer")
        await app.aupdate_state(c, {"pending": {
            "p1": {"id": "p1", "source": "router", "expected": "free_text",
                   "text": "你是想预约、想咨询，还是查一下进度？", "missing": [], "known": {}}
        }})

        out = await say(app, c, "取消第二个")
        assert db.calls == [None], "应当走到真正的取消查询（没有候选所以按未指定处理）"
        assert "这次填写先取消" not in out["replies"][0]

    asyncio.run(case())


def test_cancel_choice_pending_is_left_to_nlu():
    """候选选择不能被词表吞成"取消本次填写"。"""
    from boardgame_booking.graph.pending import read_answer

    pq = {"id": "p1", "expected": "choice", "text": "要取消哪一个？",
          "known": {"cancel_ids": [7, 8]}}
    assert read_answer("取消第一个", pq) is None
    assert read_answer("算了", pq) is None, "这一句也不是\"取消本次填写\"，它是在回答选哪个"

    # 没有候选时不改变行为：仍按"取消本次填写"处理
    plain = {"id": "p2", "expected": "free_text", "text": "还缺什么？", "known": {}}
    assert read_answer("算了", plain) == {"__cancel__": True}


def test_cancel_targets_map_to_booking_ids():
    """NLU 给序号，节点按 pending.known.cancel_ids 映射成 id 再取消。"""
    from datetime import datetime

    class ChoiceDB(FakeDB):
        def __init__(self):
            super().__init__()
            self.calls = []
            self.candidates = [
                {"id": 7, "game": "血染钟楼", "start_time": datetime(2026, 12, 13, 15, 0),
                 "player_count": 6, "host_name": "陈屿", "host_type": "pro_host"},
                {"id": 8, "game": "卡卡颂", "start_time": datetime(2026, 12, 14, 14, 0),
                 "player_count": 4, "host_type": "self_play"},
            ]

        def cancel_booking(self, booking_ids=None):
            self.calls.append(booking_ids)
            if booking_ids is None:
                return {"status": "needs_choice", "cancelled": [], "too_late": [],
                        "candidates": self.candidates, "not_found": []}
            picked = [b for b in self.candidates if b["id"] in booking_ids]
            return {"status": "ok", "cancelled": picked, "too_late": [],
                    "candidates": self.candidates, "not_found": []}

    async def case():
        db = ChoiceDB()
        llm = ScriptedChatModel(script={
            "取消第一个": J(intent="cancel", cancel_targets=[1]),
            "取消第二个": J(intent="cancel", cancel_targets=[2]),
            "*": J(intent="cancel"),
        })
        app = build_app(deps(llm, db=db))
        c = cfg("choice")

        first = await say(app, c, "取消")
        assert "2 个未开始的预约" in first["replies"][0]
        assert first["pending"], "候选要挂在 pending 上"

        second = await say(app, c, "取消第二个")
        assert db.calls == [None, [8]], f"序号 2 应该映射成 id 8：{db.calls}"
        assert "卡卡颂" in second["replies"][0]
        assert second["pending"] == {}, "处理完就不该再挂着候选问题"

    asyncio.run(case())


def test_multi_candidate_cancel_lists_them_and_stops():
    """两条未开始的单：列出来问，并且**本轮必须停住** —— 不能接着问"想玩哪款"。"""
    from datetime import datetime

    class TwoUpcomingDB(FakeDB):
        def cancel_booking(self, booking_ids=None):
            return {
                "status": "needs_choice", "cancelled": [], "too_late": [], "not_found": [],
                "candidates": [
                    {"id": 1, "game": "血染钟楼", "start_time": datetime(2026, 12, 13, 15, 0),
                     "player_count": 6, "host_name": "陈屿", "host_type": "pro_host"},
                    {"id": 2, "game": "卡卡颂", "start_time": datetime(2026, 12, 14, 14, 0),
                     "player_count": 4, "host_type": "self_play"},
                ],
            }

    async def case():
        app = build_app(deps(ScriptedChatModel(script={"*": J(intent="cancel")}), db=TwoUpcomingDB()))
        out = await say(app, cfg("multi"), "取消")
        text = out["replies"][0]
        assert "2 个未开始的预约" in text
        assert "血染钟楼" in text and "卡卡颂" in text
        assert not out.get("ask"), f"列完候选不该接着问槽位：{out.get('ask')!r}"
        assert out["stop_reason"] == "clarify_asked"
        assert out["pending"], "候选要挂在 pending 上，等用户说取消哪一个"

    asyncio.run(case())


def test_commit_check_stops_when_the_turn_already_ended():
    """`book → commit` 是无条件边：取消后必须由 `commit_check` 认 stop_reason 才停得住。

    （只断言行文是不够的 —— 用户会看到"已取消本次填写"后面紧跟一串"想玩哪款/几位/几点"。）
    """
    from boardgame_booking.graph.nodes.commit import make_commit_nodes

    nodes = make_commit_nodes(deps(ScriptedChatModel(script={"*": J()})))
    out = asyncio.run(nodes["commit_check"]({"touched_booking": True, "stop_reason": "cancelled", "draft": {}}))
    assert out["commit_action"] == "end"


def test_cancel_with_a_draft_only_clears_the_draft():
    """还在填写时取消：只放弃这次填写，不碰数据库、也不声称取消了已落单的预约。"""

    async def case():
        db = FakeDB()
        slots = {"game": "卡卡颂", "player_count": 4, "host_type": "self_play",
                 "duration": "90分钟", "start_time": "2026-11-28 15:00"}
        llm = ScriptedChatModel(script={
            "取消": J(intent="cancel"),
            "*": J(intent="slot", slots=slots),
        })
        app = build_app(deps(llm, db=db))
        c = cfg("cancel-draft")

        await say(app, c, "帮我预约周六3点，卡卡颂，4个人，自助，90分钟")
        out = await say(app, c, "取消")

        text = out["replies"][0]
        assert "这次填写先取消" in text or "已取消本次填写" in text
        assert "预约已取消" not in text
        assert out["draft"] == {}
        assert db.cancelled == [], "还在填草稿时不该动数据库"
        assert not out.get("ask"), "取消之后不该紧接着问新单的槽位"

    asyncio.run(case())


class _StubWeather:
    """天气替身：记下调用参数，按给定文本作答。"""

    def __init__(self, text="大连市当前天气：晴天，气温-6°C"):
        self.text = text
        self.last_status = "ok" if text else "no_city"
        self.cities = []
        self.whens = []

    async def fetch(self, city="", when=""):
        self.cities.append(city)
        self.whens.append(when)
        return self.text


async def _book_and_confirm(weather):
    db = FakeDB()
    slots = {"game": "卡卡颂", "player_count": 4, "host_type": "self_play",
             "duration": "90分钟", "start_time": "2026-11-28 15:00"}
    llm = ScriptedChatModel(script={
        "确认": J(intent="agree_summary"),
        "*": J(intent="slot", slots=slots),
    })
    app = build_app(deps(llm, db=db, weather=weather))
    c = cfg("weather-reply")
    await say(app, c, "帮我预约周六3点，卡卡颂，4个人，自助，90分钟")
    return await say(app, c, "确认")


def test_weather_text_arrives_after_the_booking_success_text():
    """按节点流式：成功文案先到，天气晚到（不是同一刻一起吐）。

    这是"拆成独立节点"的全部意义 —— `commit` 完成就先把话说出去，
    `weather_after_commit` 慢慢取，取到了再补一条。
    """
    import time

    from boardgame_booking.api import chat_handler_graph as ch

    class SlowWeather(_StubWeather):
        async def fetch(self, city="", when=""):
            await asyncio.sleep(0.3)
            return await super().fetch(city, when)

    async def case():
        db = FakeDB()
        slots = {"game": "卡卡颂", "player_count": 4, "host_type": "self_play",
                 "duration": "90分钟", "start_time": "2026-11-28 15:00"}
        llm = ScriptedChatModel(script={
            "确认": J(intent="agree_summary"),
            "*": J(intent="slot", slots=slots),
        })
        app = build_app(deps(llm, db=db, weather=SlowWeather()))

        class Runtime:
            async def get_app(self, key):
                return app

        # 必须和 ProcessUserInput_stream 用同一条 thread（它固定用 conversation_id="default"）
        c = {"configurable": {"thread_id": conv_thread_id("u1", "default")}, "recursion_limit": 80}
        await app.ainvoke({"user_input": "帮我预约周六3点，卡卡颂，4个人，自助，90分钟"}, c)

        stamps = []
        async for piece in ch.ProcessUserInput_stream("确认", "u1", Runtime()):
            stamps.append((time.perf_counter(), piece))

        success_at = next(t for t, piece in stamps if "预约成功" in piece)
        weather_at = next(t for t, piece in stamps if "当前天气" in piece)
        assert success_at < weather_at
        assert weather_at - success_at >= 0.2, f"天气应该明显晚到：{weather_at - success_at:.2f}s"

    asyncio.run(case())


def test_weather_gets_its_own_reply_after_the_success_message():
    """落单成功与天气是**两条**回复：先成功，后天气助手。

    前端见到 `[REPLY][天气助手]` 会另起一只气泡 —— 两条挤在一起就没法分开。
    """

    async def case():
        weather = _StubWeather()
        out = await _book_and_confirm(weather)

        # `end_turn` 把一轮拼成一段文本（前端再按 [REPLY] 切段）。
        # 这里断言的是"两段、顺序对、内容不混" —— 前端见到天气那个发言人会另起气泡。
        text = out["replies"][0]
        assert text.count("[REPLY]") == 2, text
        success_at = text.index("[REPLY][预约助手]")
        weather_at = text.index("[REPLY][天气助手]")
        assert success_at < weather_at, "先预约成功、再天气"
        assert "当前天气" not in text[success_at:weather_at], "天气不该混进成功文案里"
        assert "当前天气" in text[weather_at:]
        assert weather.cities == [CITY], "问的必须是门店城市"
        assert weather.whens == ["2026-11-28 15:00"], "问的必须是这一单的预约时刻，不是当前"

    asyncio.run(case())


def test_no_weather_means_no_second_reply():
    """取不到天气就只回一条 —— 不能留一只空气泡。"""

    async def case():
        text = (await _book_and_confirm(_StubWeather(text="")))["replies"][0]
        assert text.count("[REPLY]") == 1, text
        assert "预约成功" in text

    asyncio.run(case())


def test_weather_not_emitted_when_next_turn_only_asks_missing_slot():
    """落单后的下一轮只追问缺槽时，不能拿上一轮的 last_saved 再冒天气。

    回归场景：成功落单一单 → 新开一单但没说主持类型 → 本轮只追问「哪种主持」，
    天气节点必须因为 saved_now=False 而不调用天气接口、不输出天气气泡。
    """

    async def case():
        db = FakeDB()
        weather = _StubWeather()
        full_slots = {"game": "卡卡颂", "player_count": 4, "host_type": "self_play",
                      "duration": "90分钟", "start_time": "2026-11-28 15:00"}
        next_slots = {"game": "卡卡颂", "player_count": 4,
                      "duration": "90分钟", "start_time": "2026-11-28 15:00"}
        llm = ScriptedChatModel(script={
            "确认": J(intent="agree_summary"),
            "新单": J(intent="slot", slots=next_slots),
            "*": J(intent="slot", slots=full_slots),
        })
        app = build_app(deps(llm, db=db, weather=weather))
        c = cfg("weather-only-on-save")

        await say(app, c, "帮我预约周六3点，卡卡颂，4个人，自助，90分钟")
        done = await say(app, c, "确认")
        assert "预约成功" in done["replies"][0]
        assert done.get("saved_now") is True
        assert len(weather.whens) == 1

        third = await say(app, c, "新单卡卡颂，4个人，明天3点，90分钟")
        text = third["replies"][0]
        assert "哪种主持" in text
        assert "[REPLY][天气助手]" not in text
        assert "预约成功" not in text
        assert len(weather.whens) == 1, "缺槽追问轮不该再查天气"
        assert third.get("saved_now") is False

    asyncio.run(case())


def test_cancel_after_a_booking_cancels_the_real_one():
    """落单之后取消：走 BookingDatabase 真取消，回复说的是这一单，不是"已经取消了"。"""

    async def case():
        db = FakeDB()
        slots = {"game": "卡卡颂", "player_count": 4, "host_type": "self_play",
                 "duration": "90分钟", "start_time": "2026-11-28 15:00"}
        llm = ScriptedChatModel(script={
            "取消": J(intent="cancel"),
            "*": J(intent="slot", slots=slots),
        })
        app = build_app(deps(llm, db=db))
        c = cfg("cancel-real")

        await say(app, c, "帮我预约周六3点，卡卡颂，4个人，自助，90分钟")
        done = await say(app, c, "确认")
        assert "预约成功" in done["replies"][0]

        out = await say(app, c, "取消")
        text = out["replies"][0]
        assert "已取消：" in text, text
        assert "已取消本次填写" not in text
        assert len(db.cancelled) == 1, "必须真的调一次取消"
        assert out["stop_reason"] == "cancelled"

    asyncio.run(case())


def test_commit_check_stops_when_the_turn_already_ended():
    """`book → commit` 是无条件边：取消后必须由 `commit_check` 认 stop_reason 才停得住。

    （只断言行文是不够的 —— 用户会看到"已取消本次填写"后面紧跟一串"想玩哪款/几位/几点"。）
    """
    from boardgame_booking.graph.nodes.commit import make_commit_nodes

    nodes = make_commit_nodes(deps(ScriptedChatModel(script={"*": J()})))
    out = asyncio.run(nodes["commit_check"]({"touched_booking": True, "stop_reason": "cancelled", "draft": {}}))
    assert out["commit_action"] == "end"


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
def test_booking_fragment_does_not_drop_following_fragment():
    """预约片段后面还有句子时，必须继续处理后续片段。

    回归：用户说「约《璀璨宝石》，4人，明天13:00，时长60分钟。这场是自助」，
    拆句后第二句是单独的 host_type 槽；graph 以前 book→commit 直接跳走，
    第二句被丢掉，于是一直追问「哪种主持」。
    """

    async def case():
        llm = ScriptedChatModel(replies=[
            J(intent="slot", slots={
                "game": "璀璨宝石", "player_count": 4,
                "start_time": "2026-12-23 13:00", "duration": "60分钟",
            }, source_pref="db"),
            J(intent="slot", slots={"host_type": "self_play"}, source_pref="db"),
        ])
        app = build_app(deps(llm))
        c = cfg("booking-fragments")

        out = await say(app, c, "约《璀璨宝石》，4人，明天 13:00，时长60分钟。这场是自助")
        draft = out.get("draft") or {}
        assert draft.get("host_type") == "self_play"
        assert draft.get("game") == "璀璨宝石"
        assert "请确认预约" in out["replies"][0]
        assert "哪种主持" not in out["replies"][0]

    asyncio.run(case())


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
def test_expire_counts_turns_not_minutes():
    """轮次是主判据：岔开几轮才决定问题还算不算数。

    时间只做保险丝 —— 用户很可能是"问一句就去忙，几小时后回来接着说"，
    按分钟过期会把整段上下文砍断（回来那句变成没有上下文的新句子）。
    """
    from datetime import datetime, timedelta

    from boardgame_booking.config.time_config import time_config

    now = datetime.now(time_config.BEIJING_TZ)

    def pq(expected, turn=0):
        return new_pending(
            source="booking",
            original_question="q",
            missing=[],
            expected=expected,
            turn=turn,
            text="t",
        )

    slot = pq("slot_value")
    yes = pq("yes_no")
    later = now + timedelta(hours=3)      # 三小时，但只隔 1 轮

    assert expire({slot["id"]: slot}, 6, later) == {slot["id"]: slot}
    assert expire({slot["id"]: slot}, 7, later) == {}
    # 摘要确认离写库最近，只给 2 轮
    assert expire({yes["id"]: yes}, 2, later) == {yes["id"]: yes}
    assert expire({yes["id"]: yes}, 3, later) == {}


def test_expire_has_a_24h_safety_cap():
    """轮次没超，但隔了 25 小时 → 也要清（半年后一句"好"不该被当答案）。"""
    from datetime import datetime, timedelta

    from boardgame_booking.config.time_config import time_config

    now = datetime.now(time_config.BEIJING_TZ)
    pq = new_pending(
        source="booking",
        original_question="q",
        missing=[],
        expected="slot_value",
        turn=0,
        text="t",
    )
    assert expire({pq["id"]: pq}, 1, now + timedelta(hours=25)) == {}


def test_three_hours_later_still_answers_the_question():
    """问一句去忙，三小时后回来说"明天下午3点"—— 问题必须还在。"""
    from datetime import datetime, timedelta

    from boardgame_booking.config.time_config import time_config

    now = datetime.now(time_config.BEIJING_TZ)
    pq = new_pending(
        source="consult",
        original_question="谁有空",
        missing=["start_time"],
        expected="slot_value",
        turn=7,
        text="请问要查哪一天、几点呢？",
    )
    kept = expire({pq["id"]: pq}, 8, now + timedelta(hours=3))
    assert pq["id"] in kept


def test_old_pending_without_timestamp_is_kept():
    """没有 asked_at 的老数据不清理 —— 宁可多问一次，也别把上下文扔掉。"""
    from datetime import datetime

    from boardgame_booking.config.time_config import time_config

    legacy = {"id": "x", "expected": "yes_no", "missing": [], "text": "确认吗？"}
    assert expire({"x": legacy}, datetime.now(time_config.BEIJING_TZ)) == {"x": legacy}


# ------------------------------------------------------------------ 10
class FactsMentioningHosts:
    async def reply(self, text, agent=None):
        return Answer("[REPLY][咨询助手]2026-11-28 15:00 有空的主持人：陈屿、林可。")


def test_answer_mentioning_hosts_is_not_mistaken_for_a_question():
    """答案里含"主持人"不能被当成追问 → 直接作答，不建 pending。

    以前上层靠中文字符串反推（`"主持人" in text`），把"…有空的主持人：陈屿、林可"
    这种**答案**误判成追问（真机第一跑就踩了），后来打了"必须有「请问」"的补丁。
    现在由事实层自报 `ask`：没有 `ask` 就是回答，跟文案里出现什么词无关。
    """

    async def case():
        llm = ScriptedChatModel(
            script={"*": J(intent="question", source="db", understood="查询主持人")}
        )
        d = deps(llm)
        d.factual = FactsMentioningHosts()
        app = build_app(d)
        c = cfg("i")

        state = await say(app, c, "店里有哪些主持人")
        assert "陈屿" in state["replies"][0]
        assert state["pending"] == {}

    asyncio.run(case())


class FactsAskingWithPlainWords:
    """追问，但**文案里一个"请问"都没有** —— 老实现一定会漏。"""

    async def reply(self, text, agent=None):
        return Answer("想查哪天？", ask="start_time")


def test_structured_ask_survives_any_wording():
    """`ask` 是字段，不是从文案里猜的 —— 换句话说法照样能建 pending。"""

    async def case():
        llm = ScriptedChatModel(
            script={"*": J(intent="question", source="db", understood="查询档期")}
        )
        d = deps(llm)
        d.factual = FactsAskingWithPlainWords()
        app = build_app(d)

        state = await say(app, cfg("ask"), "陈屿有空吗")

        pendings = list((state.get("pending") or {}).values())
        assert len(pendings) == 1, "自报的缺参没被转成 pending"
        assert pendings[0]["missing"] == ["start_time"]
        assert pendings[0]["expected"] == "slot_value"

    asyncio.run(case())


# ------------------------------------------------------------------ 11
def test_two_users_do_not_share_state():
    """per-user 的 deps + per-conversation 的 thread_id → 状态互不串。"""

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="question", source="db", understood="查询有空的主持人"),  # alice
                J(intent="slot", slots={}),                                     # bob：要开一单
            ]
        )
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


# ------------------------------------------------------------------ 12
class FactsListingHosts:
    async def reply(self, text, agent=None):
        return Answer("[REPLY][咨询助手]店里有2位主持人：陈屿（专业主持人）、林可（店员带玩）。")


def test_listing_hosts_does_not_ask_for_time():
    """列主持人名单不需要时间。

    回归：consult 曾经"只要查库就必须先有时间"，导致
    "店里有哪些主持人" 被追问"哪一天、几点"。
    """

    async def case():
        llm = ScriptedChatModel(
            script={"*": J(intent="question", source="db", understood="店里有哪些主持人")}
        )
        d = deps(llm)
        d.factual = FactsListingHosts()
        app = build_app(d)
        c = cfg("j")

        state = await say(app, c, "店里有哪些主持人")
        assert "陈屿" in state["replies"][0]
        assert "哪一天" not in state["replies"][0]
        assert state["pending"] == {}

    asyncio.run(case())


# ------------------------------------------------------------------ 13
def test_multi_slot_answer_is_understood_not_dumped():
    """一句话答多个槽：不能被整句塞进 missing[0]（真机出现过"3个小时"变游戏名）。"""

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="slot", slots={}),
                J(
                    intent="slot",
                    slots={
                        "game": "恐龙小镇",
                        "player_count": 6,
                        "start_time": "2026-11-30 17:00",
                    },
                ),
            ]
        )
        app = build_app(deps(llm))
        c = cfg("multi")

        first = await say(app, c, "帮我约一局")
        assert len(first["pending"]) == 1

        second = await say(app, c, "恐龙小镇、6个人、今天下午5点后")
        assert second["draft"]["game"] == "恐龙小镇"
        assert second["draft"]["player_count"] == 6
        assert second["draft"]["start_time"] == "2026-11-30 17:00"
        # 关键回归：整句不能变成游戏名
        assert second["draft"]["game"] != "恐龙小镇、6个人、今天下午5点后"
        # 只剩时长待补
        assert len(second["pending"]) == 1

    asyncio.run(case())


# ------------------------------------------------------------------ 14
def test_booking_pending_replaces_instead_of_stacking():
    """重复追问不能堆积 —— 堆两条时 first() 会取到过期的那条。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="slot", slots={})})
        app = build_app(deps(llm))
        c = cfg("stack")

        assert len((await say(app, c, "帮我约一局"))["pending"]) == 1
        assert len((await say(app, c, "嗯"))["pending"]) == 1
        assert len((await say(app, c, "嗯"))["pending"]) == 1

    asyncio.run(case())


# ------------------------------------------------------------------ 15
def test_duration_in_hours_is_normalized():
    """'3个小时' 不能变成 3 分钟（HostFinder 只取数字不看单位）。"""

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(
                    intent="slot",
                    slots={
                        "game": "卡卡颂",
                        "player_count": 4,
                        "host_type": "self_play",
                        "start_time": "2026-11-30 17:00",
                    },
                ),
                J(intent="slot", slots={"duration": "3个小时"}),
            ]
        )
        app = build_app(deps(llm))
        c = cfg("dur")

        first = await say(app, c, "帮我约卡卡颂，4个人，自助，明天17点")
        assert "请确认预约" not in first["replies"][0]

        second = await say(app, c, "3个小时")
        assert second["draft"]["duration"] == "180分钟"
        assert "180分钟" in second["replies"][0]

    asyncio.run(case())


# ------------------------------------------------------------------ 16
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("90分钟", "90分钟"),
        ("3个小时", "180分钟"),
        ("3小时", "180分钟"),
        ("2h", "120分钟"),
        ("半小时", "30分钟"),
        ("一个半小时", "90分钟"),
        ("1.5小时", "90分钟"),
        ("一个小时半", "90分钟"),
        ("180", "180分钟"),
        ("未定", "未定"),
    ],
)
def test_normalize_duration(raw, expected):
    from boardgame_booking.graph.nodes.booking import normalize_duration

    assert normalize_duration(raw) == expected


# ------------------------------------------------------------------ 17
class ClarifyProcessor:
    """只做一件事：指定了主持人但没说主持类型时，要求用户选一种。"""

    def update_history_from_data(self, draft, data):
        for key, value in (data or {}).items():
            if value not in (None, "", "未知"):
                draft[key] = value
        if draft.get("host_name") and not draft.get("host_type"):
            draft["clarify_question"] = (
                f"{draft['host_name']}可以做这些主持：店员带玩、专业主持人。请选一种。"
            )
        return False

    def check_combination(self, draft):
        return None


def test_clarification_answer_still_extracts_slots():
    """在澄清里回答多个槽，槽位不能丢（真机第 4 轮出现过）。"""

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="slot", slots={"host_name": "周宁"}),
                J(
                    intent="slot",
                    slots={
                        "game": "恐龙小镇",
                        "player_count": 6,
                        "start_time": "2026-11-30 17:00",
                    },
                ),
            ]
        )
        d = deps(llm)
        d.processor = ClarifyProcessor()
        app = build_app(d)
        c = cfg("clar")

        first = await say(app, c, "约周宁吧")
        assert "请选一种" in first["replies"][0]
        assert len(first["pending"]) == 1
        assert next(iter(first["pending"].values()))["source"] == "router"

        second = await say(app, c, "恐龙小镇、6个人、今天下午5点后")
        assert second["draft"]["game"] == "恐龙小镇"
        assert second["draft"]["player_count"] == 6
        assert second["draft"]["start_time"] == "2026-11-30 17:00"
        # 原问题作为上下文传进去了，而不是拼成一句话
        assert "请选一种" in llm.seen[-1]

    asyncio.run(case())


# ------------------------------------------------------------------ 18
def test_live_deps_wire_every_port():
    """结构守卫：`build_live_deps` 少接一个端口，真机就会静默降级。

    真实踩过：`_time_parser` 定义了却没传进 Deps，导致时间归一永远返回原文，
    而单测因为是手动注入 deps，完全看不出来。
    """
    from boardgame_booking.graph import build_live_deps

    d = build_live_deps(user_id="wire", knowledge=False)
    for name in (
        "llm",
        "factual",
        "catalog",
        "host_finder",
        "database",
        "message_builder",
        "processor",
        "weather",
        "time_parser",
    ):
        assert getattr(d, name) is not None, f"{name} 没有接上"

    # factual 自己也要拿到解析口 —— 它不走 Deps.time_parser（那个返回字符串）
    assert getattr(d.factual, "_parse_time", None) is not None, "FactualResponder 的 parse_time 没接上"


# ------------------------------------------------------------------ 19
def test_switching_game_keeps_named_host_but_drops_recommendation():
    """换游戏不等于换人：用户点名的人保留，系统推荐的人作废。"""
    from boardgame_booking.graph.nodes.booking import make_booking_nodes

    async def case():
        nodes = make_booking_nodes(deps(ScriptedChatModel(script={"*": J()})))
        state = {
            "items": [{"intent": "slot", "slots": {"game": "阿瓦隆"}}],
            "cursor": 0,
            "draft": {"game": "恐龙小镇", "host_name": "周宁"},
            "booking": {"recommended_host": {"name": "苏晚"}, "awaiting_confirmation": True},
        }
        out = await nodes["book"](state)

        assert out["draft"]["host_name"] == "周宁", "点名的人不能被清掉"
        assert out["draft"]["host_carried"] is True
        assert out["booking"]["recommended_host"] is None, "推荐的人基于旧游戏，必须作废"
        assert out["booking"]["awaiting_confirmation"] is False

    asyncio.run(case())


# ------------------------------------------------------------------ 20
def test_ask_echoes_slots_already_collected():
    """追问不能是哑重复：先说已记下什么，再问缺的。"""
    from boardgame_booking.graph.nodes.commit import make_commit_nodes
    from boardgame_booking.graph.text import known_slots_note

    assert known_slots_note({}) == ""
    note = known_slots_note({"game": "恐龙小镇", "player_count": 6, "duration": "180分钟"})
    assert note.startswith("已记下：")
    assert "《恐龙小镇》" in note and "6人" in note and "180分钟" in note

    async def case():
        nodes = make_commit_nodes(deps(ScriptedChatModel(script={"*": J()})))
        state = {
            "touched_booking": True,
            "draft": {"game": "卡卡颂", "player_count": 4, "start_time": "2026-11-28 15:00"},
            "booking": {},
        }
        out = await nodes["commit_ask"](state)
        assert out["ask"].count("已记下") == 1
        assert "《卡卡颂》" in out["ask"]

    asyncio.run(case())


# ------------------------------------------------------------------ 21
class StrictProcessor:
    """只做一件事：人数超了就报冲突。"""

    def update_history_from_data(self, draft, data):
        draft.update(data)

    def check_combination(self, draft):
        if draft.get("player_count") == 6:
            return "《恐龙小镇》适合 2–5 人，现在是 6 人。换个游戏或换一位主持人。"
        return None


def test_impossible_combination_is_reported_instead_of_asking_host_type():
    """组合不可能成立时，先说清楚，不要继续追问主持类型。"""

    async def case():
        llm = ScriptedChatModel(
            script={"*": J(intent="slot", slots={"game": "恐龙小镇", "player_count": 6})}
        )
        app = build_app(deps(llm, processor=StrictProcessor()))
        s = await say(app, cfg("conflict"), "恐龙小镇，6个人")
        assert "2–5" in s["replies"][0]
        # 冲突优先，不该再叠一句"请选主持类型"
        assert s["pending"] == {}

    asyncio.run(case())


# ------------------------------------------------------------------ 22
def test_check_combination_on_real_catalog_data():
    """真库数据：恐龙小镇只收少儿向主持，周宁只做店员/专业。"""
    from boardgame_booking.services.host_service import HostService
    from boardgame_booking.domain.booking.booking_processor import BookingProcessor

    if HostService().get_host_by_name("周宁") is None:
        pytest.skip("演示数据里没有周宁")

    processor = BookingProcessor()

    assert processor.check_combination({"game": "恐龙小镇", "host_name": "周宁", "player_count": 4})
    assert processor.check_combination({"game": "恐龙小镇", "player_count": 6})
    # 阿瓦隆允许专业主持，周宁能做 → 不冲突
    assert processor.check_combination(
        {"game": "阿瓦隆", "host_name": "周宁", "player_count": 8}
    ) is None


# ------------------------------------------------------------------ 23
def test_summary_marks_host_carried_over():
    """换游戏沿用旧主持人时，摘要要说清是他自己上次点的。"""
    text = MessageBuilder().create_booking_summary(
        {
            "game": "阿瓦隆",
            "player_count": 8,
            "start_time": "2026-12-01 15:00",
            "duration": "120分钟",
            "host_name": "周宁",
            "host_type": "pro_host",
            "host_carried": True,
        }
    )
    assert "周宁（沿用上次选的）" in text

    plain = MessageBuilder().create_booking_summary(
        {"game": "阿瓦隆", "player_count": 8, "start_time": "2026-12-01 15:00",
         "duration": "120分钟", "host_name": "周宁", "host_type": "pro_host"}
    )
    assert "沿用" not in plain


def test_success_message_uses_human_time_not_machine_timestamp(monkeypatch):
    """成功文案跟确认摘要同口径：`明天 15:00`，不再出现 `YYYY-MM-DD HH:MM`。"""
    import re
    from datetime import datetime
    from boardgame_booking.config.time_config import TimeConfig, time_config

    fixed = datetime(2026, 11, 27, 9, 0, tzinfo=time_config.BEIJING_TZ)
    monkeypatch.setattr(TimeConfig, "now", classmethod(lambda cls: fixed))

    draft = {
        "game": "卡卡颂",
        "player_count": 4,
        "start_time": "2026-11-28 15:00",
        "duration": "45分钟",
        "host_type": "self_play",
        "duration_defaulted": True,
    }
    builder = MessageBuilder()
    self_play = builder.create_self_play_success_message(draft)
    hosted = builder.create_booking_success_message(
        {"name": "周宁"}, {**draft, "host_type": "pro_host"}
    )

    for text in (self_play, hosted):
        assert "明天 15:00" in text
        assert not re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text)


# ------------------------------------------------------------------ 24
def test_kb_answer_without_tag_gets_a_speaker():
    """知识库回答是裸文本（generate_response 不加标签），图必须补上。

    漏标的后果不是报错，是前端一个永远空着的白气泡 —— 用户看到的就是"卡住"。
    """
    from boardgame_booking.graph import Deps
    from boardgame_booking.graph.nodes.consult import make_consult_nodes

    class KB:
        async def process_consultation(self, q, session_id="default_session"):
            return "店里有 6 款桌游：血染钟楼、卡卡颂。"

    async def case():
        d = Deps(
            llm=None,
            factual=None,
            consultant=KB(),
            message_builder=None,
            host_finder=None,
            database=None,
        )
        nodes = make_consult_nodes(d)
        out = await nodes["consult"](
            {
                "items": [
                    {
                        "intent": "question",
                        "source": "kb",
                        "fragment": "游戏都有什么",
                        "understood": "游戏都有什么",
                        "slots": {},
                    }
                ],
                "cursor": 0,
                "draft": {},
                "pending": {},
            }
        )
        assert out["replies"][0].startswith("[REPLY][咨询助手]")
        assert "6 款桌游" in out["replies"][0]

    asyncio.run(case())


# ------------------------------------------------------------------ 25
def test_reply_text_helpers():
    from boardgame_booking.graph.text import ensure_line
    from boardgame_booking.api.chat_handler_graph import collect_reply_text

    assert ensure_line("咨询助手", "裸文本") == "[REPLY][咨询助手]裸文本"
    tagged = "[REPLY][咨询助手]已带标签"
    assert ensure_line("咨询助手", tagged) == tagged, "已带标签不能重复套"
    assert ensure_line("咨询助手", "   ") == ""

    assert collect_reply_text({"replies": ["a", "", "b"]}) == "a" + chr(10) + "b"
    assert collect_reply_text({}) == ""


# ------------------------------------------------------------------ 26
def test_search_drops_documents_below_threshold(monkeypatch):
    """top_k 是上限不是配额：低于阈值的片段必须丢掉，而不是凑满 3 条。"""
    from boardgame_booking.services import knowledge_service as ks

    class FakeIndex:
        def search(self, query_array, k):
            return [[0.82, 0.61, 0.52]], [[0, 1, 2]]

    class FakeDB:
        def get_document(self, doc_id):
            return {"id": doc_id, "content": f"doc{doc_id}", "category": "c"}

    monkeypatch.setattr(ks, "embed_input", lambda q: [0.0] * 4)

    svc = ks.KnowledgeService.__new__(ks.KnowledgeService)
    svc.initialized = True
    svc.index = FakeIndex()
    svc.document_ids = [10, 11, 12]
    svc.db = FakeDB()

    out = asyncio.run(svc.search("q", top_k=3))
    assert [d["id"] for d in out] == [10, 11], "0.52 低于 MIN_SCORE（0.55）应被丢掉"

    # 显式放宽阈值时三条都回来
    out_all = asyncio.run(svc.search("q", top_k=3, min_score=0.0))
    assert [d["id"] for d in out_all] == [10, 11, 12]


# ------------------------------------------------------------------ 27
def test_consult_says_no_source_instead_of_inventing():
    """一条都没过阈值时，不许带着空上下文去问模型。"""
    from boardgame_booking.domain.consultant.consultation_processor import EMPTY_ANSWER, ConsultationProcessor

    class Retriever:
        async def search_knowledge(self, query, top_k=3):
            return []

        async def search_knowledge_with_meta(self, query, top_k=3):
            return [], {"cut": 0.6, "candidates": 0, "best_score": None, "kept": 0}

    class ExplodingGenerator:
        async def generate_response(self, query, docs):
            raise AssertionError("没有依据时不该调模型")

    processor = ConsultationProcessor(Retriever(), None, ExplodingGenerator())
    text = asyncio.run(processor.process_consultation("游戏都有什么"))
    assert text == EMPTY_ANSWER


# ------------------------------------------------------------------ 28
def test_consult_queries_with_raw_words_not_the_paraphrase():
    """检索用用户原话：模型转述会把排序拉平，把相关文档挤出前 3。"""
    from boardgame_booking.graph import Deps
    from boardgame_booking.graph.nodes.consult import make_consult_nodes

    seen = []

    class Facts:
        async def reply(self, text, agent=None):
            seen.append(text)
            return Answer("[REPLY][咨询助手]好的。")

    async def case():
        d = Deps(
            llm=None,
            factual=Facts(),
            consultant=None,
            message_builder=None,
            host_finder=None,
            database=None,
        )
        nodes = make_consult_nodes(d)
        await nodes["consult"](
            {
                "items": [
                    {
                        "intent": "question",
                        "source": "db",
                        "fragment": "游戏都有什么",
                        "understood": "用户询问店内有哪些桌游可供选择。",
                        "slots": {},
                    }
                ],
                "cursor": 0,
                "draft": {},
                "pending": {},
            }
        )

    asyncio.run(case())
    assert seen, "事实接口应该被调用"
    assert "用户询问" not in seen[0], "不能拿模型转述去检索"
    assert "游戏都有什么" in seen[0]


# ------------------------------------------------------------------ 29
class FakeCatalog:
    """只实现列举要用的两个方法；resolve_game 用包含关系，和真实现一致。"""

    def __init__(self, games):
        self.games = games

    def list_games(self):
        return self.games

    def resolve_game(self, text):
        for game in self.games:
            if game["name"] in str(text):
                return game
        return None


GAMES = [
    {"id": 1, "name": "血染钟楼", "min_players": 5, "max_players": 12,
     "duration_min": 90, "needs_host": True, "allowed_host_types": ["pro_host"]},
    {"id": 2, "name": "恐龙小镇", "min_players": 2, "max_players": 5,
     "duration_min": 40, "needs_host": True, "allowed_host_types": ["kids_host"]},
]


def test_game_list_detection():
    from boardgame_booking.graph.nodes.consult import asks_for_game_list

    catalog = FakeCatalog(GAMES)
    assert asks_for_game_list("游戏都有什么", catalog)
    assert asks_for_game_list("店里有哪几款桌游", catalog)
    assert asks_for_game_list("可以玩哪些游戏", catalog)

    # 点名某一款 → 是在问细节，不是要清单
    assert not asks_for_game_list("血染钟楼有什么特色", catalog)
    assert not asks_for_game_list("恐龙小镇适合小孩吗", catalog)
    # 压根不是在问游戏
    assert not asks_for_game_list("营业时间到几点", catalog)
    assert not asks_for_game_list("", catalog)


# ------------------------------------------------------------------ 30
def test_consult_lists_games_from_catalog_without_llm():
    """列举类问题直接读目录：不调模型、不编，数据随库自动更新。"""
    from boardgame_booking.graph import Deps
    from boardgame_booking.graph.nodes.consult import make_consult_nodes

    calls = []

    class Boom:
        async def reply(self, text, agent=None):
            calls.append(("facts", text))
            raise AssertionError("列举类问题不该走事实接口")

        async def process_consultation(self, text, session_id="default_session"):
            calls.append(("kb", text))
            raise AssertionError("列举类问题不该走向量检索")

    async def case():
        d = Deps(
            llm=None,
            factual=Boom(),
            consultant=Boom(),
            message_builder=None,
            host_finder=None,
            database=None,
            catalog=FakeCatalog(GAMES),
        )
        nodes = make_consult_nodes(d)
        out = await nodes["consult"](
            {
                "items": [
                    {
                        "intent": "question",
                        "source": "kb",
                        "fragment": "游戏都有什么",
                        "understood": "用户询问店内有哪些桌游可供选择。",
                        "slots": {},
                    }
                ],
                "cursor": 0,
                "draft": {},
                "pending": {},
            }
        )
        text = out["replies"][0]
        assert text.startswith("[REPLY][咨询助手]")
        assert "血染钟楼" in text and "恐龙小镇" in text
        assert "5–12 人" in text
        assert "少儿向主持" in text

    asyncio.run(case())
    assert calls == [], "不该调用任何检索/模型"


# ------------------------------------------------------------------ 31
def test_format_game_list_handles_empty_catalog():
    from boardgame_booking.graph.nodes.consult import format_game_list

    assert "还没有" in format_game_list([])
    text = format_game_list(GAMES)
    assert text.count("·") == 2


# ------------------------------------------------------------------ 32
def test_stream_times_out_with_a_readable_message(monkeypatch):
    """卡住不能变成"永远等"：超时必须说一句话。"""
    from boardgame_booking.api import chat_handler_graph as ch

    class SlowApp:
        async def astream(self, payload, config, stream_mode=None):
            await asyncio.sleep(5)
            yield {"replies": ["不该走到这里"]}

    class Runtime:
        async def get_app(self, key):
            return SlowApp()

    monkeypatch.setattr(ch, "TURN_TIMEOUT", 0.05)

    async def run():
        return "".join([piece async for piece in ch.ProcessUserInput_stream("嗨", "u1", Runtime())])

    text = asyncio.run(run())
    assert text.startswith("[REPLY]")
    assert "太长" in text or "超时" in text


# ------------------------------------------------------------------ 33
def test_stream_turns_exceptions_into_a_sentence():
    """异常不能穿过生成器 —— 响应头已发出，客户端只会收到空内容。"""
    from boardgame_booking.api import chat_handler_graph as ch

    class BoomApp:
        async def ainvoke(self, payload, config):
            raise RuntimeError("boom")

    class Runtime:
        async def get_app(self, key):
            return BoomApp()

    async def run():
        return "".join([piece async for piece in ch.ProcessUserInput_stream("嗨", "u1", Runtime())])

    text = asyncio.run(run())
    assert text.startswith("[REPLY]")
    assert "出了点问题" in text


# ------------------------------------------------------------------ 34
def test_stream_falls_back_when_reply_is_empty():
    from boardgame_booking.api import chat_handler_graph as ch

    class EmptyApp:
        async def astream(self, payload, config, stream_mode=None):
            if False:   # 空流：一个片段都不发
                yield {}
            return

    class Runtime:
        async def get_app(self, key):
            return EmptyApp()

    async def run():
        return "".join([piece async for piece in ch.ProcessUserInput_stream("嗨", "u1", Runtime())])

    text = asyncio.run(run())
    assert "没有生成回复" in text


# ------------------------------------------------------------------ 35
def test_consult_answer_never_pollutes_the_booking_draft():
    """咨询里回答"周宁"只是在说"查谁"，不能变成下一单的默认主持人。"""

    class Facts:
        def __init__(self):
            self.seen = []

        async def reply(self, text, agent=None):
            self.seen.append(text)
            if "周宁" not in text:
                return Answer("[REPLY][咨询助手]请问要查哪一位主持人呢？", ask="host_name")
            return Answer("[REPLY][咨询助手]周宁今天 17:00 之后有空。")

    async def case():
        facts = Facts()
        d = Deps(
            llm=ScriptedChatModel(script={"*": J(understood="主持人都有谁")}),
            factual=facts,
            consultant=None,
            message_builder=MessageBuilder(),
            host_finder=HostFinder(),
            database=None,
            time_parser=lambda text: None,
        )
        app = build_app(d)
        c = cfg("clean")

        first = await say(app, c, "主持人都有谁")
        assert "哪一位" in first["replies"][0]

        second = await say(app, c, "周宁")
        assert second["draft"] == {}, "咨询答案不能写进预约草稿"
        assert "周宁" in facts.seen[-1], "但这一问的查询必须带上这个人"
        assert "周宁" in second["replies"][0]

    asyncio.run(case())


# ------------------------------------------------------------------ 36
def test_reset_thread_deletes_only_that_conversation():
    """「清空对话」要真的把服务端那条 thread 删掉，而不是只清屏幕。"""
    from boardgame_booking.api.chat_handler_graph import ChatRuntime

    class FakeCheckpointer:
        def __init__(self):
            self.deleted = []

        async def adelete_thread(self, thread_id):
            self.deleted.append(thread_id)

    async def case():
        cp = FakeCheckpointer()
        runtime = ChatRuntime(checkpointer=cp)
        assert await runtime.reset_thread("7") is True
        assert cp.deleted == [conv_thread_id("7", "default")]

        # 没有 checkpointer 时不能炸
        assert await ChatRuntime(checkpointer=None).reset_thread("7") is False

    asyncio.run(case())


# ------------------------------------------------------------------ 37
def test_pending_records_when_it_was_asked():
    """pending 现在同时记回合和时间；时间维度将来用于过期判断。"""
    from datetime import datetime
    from boardgame_booking.graph.pending import new_pending

    pq = new_pending(
        source="booking",
        original_question="继续当前预约",
        missing=["start_time"],
        expected="free_text",
        turn=3,
        text="请问想约哪一天、几点开局？",
    )
    assert pq["asked_turn"] == 3
    stamp = datetime.fromisoformat(pq["asked_at"])
    assert stamp.tzinfo is not None, "必须是带时区的北京时间"


# ------------------------------------------------------------------ 38
def test_draft_updated_at_only_moves_when_slots_change():
    """闲聊或重复同一句不该延长草稿寿命，否则「过期」永远不会发生。"""
    from boardgame_booking.graph.nodes.booking import make_booking_nodes

    OLD = "2000-01-01T00:00:00+08:00"

    async def case():
        nodes = make_booking_nodes(deps(ScriptedChatModel(script={"*": J()})))

        state = {
            "items": [{"intent": "slot", "slots": {"game": "卡卡颂"}}],
            "cursor": 0,
            "draft": {"game": "卡卡颂", "updated_at": OLD},
            "booking": {},
        }
        out = await nodes["book"](state)
        assert out["draft"]["updated_at"] == OLD, "没改槽就不该刷新时间戳"

        state["items"] = [{"intent": "slot", "slots": {"player_count": 4}}]
        out = await nodes["book"](state)
        assert out["draft"]["updated_at"] != OLD
        assert out["draft"]["player_count"] == 4

    asyncio.run(case())


# ------------------------------------------------------------------ 39
def test_turn_entry_records_when_the_user_last_spoke(monkeypatch):
    """last_seen_at 每轮都刷新 —— 它和 draft.updated_at 的差就是「沉默多久」。"""
    from datetime import datetime
    from boardgame_booking.graph.nodes import entry as entry_mod

    marks = iter(["2026-01-01T10:00:00+08:00", "2026-01-01T10:30:00+08:00"])
    monkeypatch.setattr(entry_mod, "now_iso", lambda: next(marks))

    async def case():
        nodes = entry_mod.make_entry_nodes(
            Deps(
                llm=None,
                factual=None,
                consultant=None,
                message_builder=None,
                host_finder=None,
                database=None,
            )
        )
        first = await nodes["turn_entry"]({"turn_no": 0, "pending": {}, "draft": {}, "user_input": "嗨"})
        second = await nodes["turn_entry"]({"turn_no": 1, "pending": {}, "draft": {}, "user_input": "在吗"})

        assert datetime.fromisoformat(first["last_seen_at"]).tzinfo is not None
        assert first["last_seen_at"] == "2026-01-01T10:00:00+08:00"
        assert second["last_seen_at"] == "2026-01-01T10:30:00+08:00"

    asyncio.run(case())


# ------------------------------------------------------------------ 40
def test_draft_policy_thresholds():
    """策略层纯函数：30 分钟 / 24 小时 / 时间槽已过。

    **不再按"跨天"作废** —— 只看距上次沟通多久（23:19 建、00:04 回，只隔 45 分钟，该问一句）。
    """
    from datetime import datetime, timedelta

    from boardgame_booking.graph import draft_policy as policy
    from boardgame_booking.config.time_config import time_config

    now = datetime(2026, 11, 27, 9, 0, tzinfo=time_config.BEIJING_TZ)

    def draft(minutes_ago):
        stamp = (now - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        return {"game": "卡卡颂", "updated_at": stamp}

    assert policy.decide({}, now) == policy.OK
    assert policy.decide({"game": "卡卡颂"}, now) == policy.OK, "老数据没时间戳，别乱清"
    assert policy.decide(draft(5), now) == policy.OK
    assert policy.decide(draft(31), now) == policy.ASK
    assert policy.decide(draft(24 * 60 + 1), now) == policy.DROP

    # 跨零点但只隔 45 分钟 → 仍然问一句，不当"另一单"
    night_now = datetime(2026, 11, 27, 0, 4, tzinfo=time_config.BEIJING_TZ)
    cross_midnight = {"game": "卡卡颂", "updated_at": "2026-11-26T23:19:00+08:00"}
    assert policy.decide(cross_midnight, night_now) == policy.ASK

    # 跨天但只隔 9.5 小时 → 也在 ASK 区间（旧规则会直接 DROP）
    cross_day = {"game": "卡卡颂", "updated_at": "2026-11-26T23:30:00+08:00"}
    assert policy.decide(cross_day, now) == policy.ASK

    # 满 24 小时 → 作废，不管是不是同一天
    full_day = {"game": "卡卡颂", "updated_at": "2026-11-26T09:00:00+08:00"}
    assert policy.decide(full_day, now) == policy.DROP

    assert policy.start_time_passed({"start_time": "2026-11-26 15:00"}, now) is True
    assert policy.start_time_passed({"start_time": "2026-11-28 15:00"}, now) is False
    assert policy.start_time_passed({}, now) is False


# ------------------------------------------------------------------ 41
def test_stale_draft_asks_before_doing_anything_else():
    """45 分钟前的草稿：先整单确认，别把它当成本次的新需求。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="slot", slots={"player_count": 4})})
        app = build_app(deps(llm))
        c = cfg("guard-ask")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {
                    "game": "卡卡颂",
                    "player_count": 3,
                    "updated_at": "2026-11-27T08:15:00+08:00",   # 比夹具的 09:00 早 45 分钟
                },
            },
        )

        s = await say(app, c, "4个人")
        assert "还要接着这单吗" in s["replies"][0]
        assert "卡卡颂" in s["replies"][0]
        pq = next(iter(s["pending"].values()))
        assert pq["expected"] == "resume_or_new"
        # 本轮不该继续处理"4个人"，草稿也不能被改
        assert s["draft"]["player_count"] == 3
        assert llm.seen == [], "守卫问话时不该调模型"

    asyncio.run(case())


# ------------------------------------------------------------------ 42
def test_resume_keeps_the_draft_and_restart_clears_it():
    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="slot", slots={})})
        app = build_app(deps(llm))
        c = cfg("guard-answer")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {
                    "game": "卡卡颂",
                    "player_count": 3,
                    "updated_at": "2026-11-27T08:15:00+08:00",
                },
            },
        )
        await say(app, c, "随便说点什么")

        kept = await say(app, c, "接着约")
        assert kept["draft"]["game"] == "卡卡颂"
        assert kept["booking"]["draft_resumed"] is True
        assert kept["pending"] == {}

        # 再来一单：把草稿放回过期状态，然后选择重新开
        await app.aupdate_state(
            c,
            {
                "turn_no": 6,
                "draft": {
                    "game": "卡卡颂",
                    "player_count": 3,
                    "updated_at": "2026-11-27T08:15:00+08:00",
                },
                "booking": {},
            },
        )
        await say(app, c, "随便说点什么")
        fresh = await say(app, c, "重新开一单")
        assert fresh["draft"] == {}

    asyncio.run(case())


# ------------------------------------------------------------------ 43
def test_past_start_time_is_wiped_without_asking():
    """时间槽过期不用问 —— 问"还用昨天下午5点吗"没有意义。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="slot", slots={})})
        app = build_app(deps(llm))
        c = cfg("guard-past")
        await app.aupdate_state(
            c,
            {
                "turn_no": 1,
                "draft": {
                    "game": "卡卡颂",
                    "player_count": 4,
                    "start_time": "2026-11-26 15:00",
                    "updated_at": "2026-11-27T08:55:00+08:00",   # 5 分钟前，不算旧
                },
            },
        )

        s = await say(app, c, "嗯")
        assert "时间已经过了" in s["replies"][0]
        assert "start_time" not in s["draft"]
        assert s["draft"]["game"] == "卡卡颂", "只清时间，别把整单都扔了"

    asyncio.run(case())


# ------------------------------------------------------------------ 44
def _processor():
    from boardgame_booking.domain.booking.booking_processor import BookingProcessor

    return BookingProcessor()


def test_host_type_is_narrowed_by_the_game():
    """周宁会两种主持，但血染钟楼只允许专业主持 —— 答案唯一，不该问。"""
    from boardgame_booking.services.host_service import HostService

    if HostService().get_host_by_name("周宁") is None:
        pytest.skip("演示数据里没有周宁")

    processor = _processor()

    # 血染钟楼：允许 pro_host → 直接定，不问
    d = {"game": "血染钟楼", "player_count": 9, "host_name": "周宁"}
    processor.update_history_from_data(d, {})
    assert d.get("host_type") == "pro_host"
    assert not d.get("clarify_question")

    # 卡卡颂：允许 self_play / staff_guide → 周宁只剩店员带玩
    d = {"game": "卡卡颂", "player_count": 4, "host_name": "周宁"}
    processor.update_history_from_data(d, {})
    assert d.get("host_type") == "staff_guide"
    assert not d.get("clarify_question")

    # 恐龙小镇：只允许少儿向主持，周宁不会 → 不当场问，留给冲突校验
    d = {"game": "恐龙小镇", "player_count": 4, "host_name": "周宁"}
    processor.update_history_from_data(d, {})
    assert not d.get("host_type")
    assert not d.get("clarify_question"), "交集为空时不要问，交给 check_combination"
    assert processor.check_combination(d)


# ------------------------------------------------------------------ 45
def test_resume_intent_asks_the_real_missing_slot():
    """"继续预约"不是新需求，也不该让模型自己编一个问题。"""

    async def case():
        llm = ScriptedChatModel(
            script={"*": J(intent="resume", clear=True, slots={}, understood="继续当前预约")}
        )
        app = build_app(deps(llm))
        c = cfg("resume-intent")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {
                    "game": "血染钟楼",
                    "game_id": 1,
                    "player_count": 9,
                    "host_name": "周宁",
                    "host_type": "pro_host",
                    "updated_at": "2026-11-27T08:55:00+08:00",
                },
            },
        )

        s = await say(app, c, "继续预约")
        reply = s["replies"][0]
        assert "哪一天" in reply, reply          # 真正缺的是时间
        assert "开始时间是什么" not in reply, "不该出现模型编的问法"
        assert s["draft"]["game"] == "血染钟楼"

    asyncio.run(case())


# ------------------------------------------------------------------ 46
def test_unclear_missing_is_normalized():
    """归一化在 understand() 里，且覆盖"intent 不是 unclear 但 clear=false"那半边。"""
    from boardgame_booking.graph.nlu import understand

    class Msg:
        def __init__(self, content):
            self.content = content

    class Chain:
        def __init__(self, payload):
            self.payload = payload

        async def ainvoke(self, _):
            return Msg(json.dumps(self.payload, ensure_ascii=False))

    async def case():
        ok = await understand(Chain({"intent": "unclear", "clear": False, "missing": "when"}), "x", {})
        assert ok["missing"] == "when"

        junk = await understand(Chain({"intent": "unclear", "clear": False, "missing": "随便"}), "x", {})
        assert junk["missing"] == "intent"

        # 真机踩过：模型给 intent=question + clear=false + missing=game
        mixed = await understand(Chain({"intent": "question", "clear": False, "missing": "game"}), "x", {})
        assert mixed["missing"] == "intent"

        absent = await understand(Chain({"intent": "unclear", "clear": False}), "x", {})
        assert absent["missing"] == "intent"
        assert "ask" not in absent

    asyncio.run(case())


# ------------------------------------------------------------------ 47
def test_unclear_uses_the_system_template_not_the_model_wording():
    """模型写的问句一律不用 —— 它会问出"只有唯一答案的问题"。"""

    async def case():
        llm = ScriptedChatModel(
            script={
                "*": J(
                    intent="unclear",
                    clear=False,
                    missing="when",
                    ask="请选择主持类型：店员带玩还是专业主持人？",
                )
            }
        )
        app = build_app(deps(llm))
        s = await say(app, cfg("unclear-when"), "嗯……那个")
        reply = s["replies"][0]

        assert "哪一天、几点" in reply, reply
        assert "请选择主持类型" not in reply, "模型自己编的问句不能出现在回复里"

        pq = next(iter(s["pending"].values()))
        assert pq["source"] == "router"
        assert pq["expected"] == "free_text"

    asyncio.run(case())


# ------------------------------------------------------------------ 48
def test_unclear_without_kind_falls_back_to_intent_template():
    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="unclear", clear=False)})
        app = build_app(deps(llm))
        s = await say(app, cfg("unclear-default"), "帮我弄一下")
        assert "你是想预约、想咨询" in s["replies"][0]
    asyncio.run(case())

def test_split_does_not_break_ontime_enumerations():
    """顿号不能当分隔符：切开会把「今天」变成孤立片段，被判成听不清。"""
    from boardgame_booking.graph.nlu import split_fragments

    assert split_fragments("今天、明天都行") == ["今天、明天都行"]
    assert split_fragments("有血染、阿瓦隆吗") == ["有血染、阿瓦隆吗"]
    assert split_fragments("有血染吗？有阿瓦隆吗") == ["有血染吗", "有阿瓦隆吗"]


def test_named_game_is_not_polluted_by_the_draft():
    """草稿里是血染钟楼时，「阿瓦隆几个人」不能把两款都答一遍。

    查询串是"原话 + 已确认槽位"，槽位里的旧游戏混进来会被当成"用户提到了它"。
    用户已经点名时，草稿的游戏不该进查询；没点名时（"几个人能玩"）才需要它当上下文。
    """
    seen = []

    class Recorder(Facts):
        async def reply(self, text, agent=None):
            seen.append(text)
            return Answer("[REPLY][咨询助手]《阿瓦隆》适合 5–10 人。")

    async def case():
        from boardgame_booking.services.game_catalog_service import GameCatalogService

        llm = ScriptedChatModel(
            replies=[
                J(intent="question", source="db", understood="阿瓦隆几个人"),
                J(intent="question", source="db", understood="查询人数"),
            ]
        )
        app = build_app(deps(llm, factual=Recorder(), catalog=GameCatalogService()))
        c = cfg("draft-game")
        await app.ainvoke({"user_input": "阿瓦隆几个人", "draft": {"game": "血染钟楼"}}, c)
        await app.ainvoke({"user_input": "几个人能玩", "draft": {"game": "血染钟楼"}}, c)

    asyncio.run(case())

    assert "血染钟楼" not in seen[0], seen[0]
    assert "血染钟楼" in seen[1], seen[1]


def test_two_candidate_days_get_a_choice_question():
    """「今天、明天都行」是在给选项，该直接问，不该丢给 NLU 猜。

    这条是确定性规则：命中就在入口处问完并结束本回合（`stop_reason="clarify_asked"`），
    不消耗模型调用 —— 所以 ScriptedChatModel 只备了一条回复。
    """
    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="slot", slots={"game": "血染钟楼"}),
                J(intent="slot", slots={"start_time": "明天下午3点"}),
            ]
        )
        app = build_app(deps(llm))
        c = cfg("days")

        first = await say(app, c, "我想玩血染")
        assert "哪一天" in first["replies"][0], first["replies"][0]

        second = await say(app, c, "今天、明天都行")
        assert "今天还是明天" in second["replies"][0], second["replies"][0]
        assert "没太听清" not in second["replies"][0]
        assert second["pending"], "问完还得等用户回答，pending 不能丢"

        # 回答具体时间后，时间槽被归一（deps 里的 time_parser 固定回 2026-11-28 15:00）
        third = await say(app, c, "明天下午3点")
        assert "15:00" in third["replies"][0], third["replies"][0]

    asyncio.run(case())


def test_end_turn_records_one_diagnostic_row(monkeypatch):
    """每轮只写一条诊断，字段来自本轮的 item 与 consult 的 diag。"""
    captured = []

    import boardgame_booking.graph.nodes.finish as finish_mod

    monkeypatch.setattr(
        finish_mod.diagnostics, "record", lambda **kw: captured.append(kw) or True
    )

    class AnsweringFacts:
        async def reply(self, text, agent=None):
            return Answer("[REPLY][咨询助手]《阿瓦隆》适合 5–10 人。")

    async def case():
        llm = ScriptedChatModel(replies=[J(intent="question", source="db", understood="阿瓦隆几个人")])
        app = build_app(deps(llm, factual=AnsweringFacts()))
        await say(app, cfg("diag"), "阿瓦隆几个人")

    asyncio.run(case())

    assert len(captured) == 1, captured
    row = captured[0]
    assert row["fragment"] == "阿瓦隆几个人"
    assert row["intent"] == "question"
    assert row["source_pref"] == "db"
    assert row["path"] == "db", row          # 事实层答上了
    assert row["reply_len"] > 0


def test_diagnostic_score_does_not_leak_from_the_previous_turn(monkeypatch):
    """走 db 的那一轮，不能记到上一轮知识库的分数。

    `consultant.last_meta` 是实例属性；没走知识库时它保留着上一轮的值。
    真机上就发生过：问完「阿瓦隆怎么玩」（0.759），紧接着问「卡卡颂几个人」，
    后者明明走的是 db，却记了 0.759。
    """
    captured = []

    import boardgame_booking.graph.nodes.finish as finish_mod

    monkeypatch.setattr(
        finish_mod.diagnostics, "record", lambda **kw: captured.append(kw) or True
    )

    class FakeKb:
        def __init__(self):
            self.last_meta = {}

        async def process_consultation(self, text, session_id="default_session"):
            self.last_meta = {"kb_docs": 1, "top_score": 0.91}
            return "[REPLY][咨询助手]阿瓦隆靠发言和投票博弈。"

    class MixedFacts:
        """第一轮（玩法）答不上 → 走知识库；第二轮（参数）能答 → 走数据库。"""

        async def reply(self, text, agent=None):
            if "卡卡颂" in text:
                return Answer("[REPLY][咨询助手]《卡卡颂》适合 2–5 人。")
            return None

    async def case():
        llm = ScriptedChatModel(
            replies=[
                J(intent="question", source="kb", understood="阿瓦隆怎么玩"),
                J(intent="question", source="db", understood="卡卡颂几个人"),
            ]
        )
        app = build_app(deps(llm, factual=MixedFacts(), consultant=FakeKb()))
        c = cfg("leak")
        await say(app, c, "阿瓦隆怎么玩")
        await say(app, c, "卡卡颂几个人")

    asyncio.run(case())

    assert captured[0]["top_score"] == 0.91, captured[0]
    assert captured[1]["path"] == "db", captured[1]
    assert captured[1]["top_score"] is None, captured[1]


def test_ambiguous_time_is_never_written_to_the_draft():
    """「今天、明天都行」给的是选项，不许当槽值存下来。

    没有 pending 时（首轮、或 pending 已过期），以前会把"今天或明天"写进
    `draft.start_time`，然后到检索主持人时才报"时间不完整" —— 用户却以为
    自己已经说过时间了。
    """
    async def case():
        llm = ScriptedChatModel(replies=[J(intent="slot", slots={"start_time": "今天、明天都行"})])
        app = build_app(deps(llm))
        c = cfg("ambiguous")

        st = await app.ainvoke(
            {"user_input": "今天、明天都行", "draft": {"game": "血染钟楼", "player_count": 6}}, c
        )

        assert "start_time" not in (st.get("draft") or {}), st.get("draft")
        assert "还是" in st["replies"][0], st["replies"][0]
        assert [p.get("missing") for p in (st.get("pending") or {}).values()] == [["start_time"]]

    asyncio.run(case())


def test_resume_question_is_asked_once_not_every_turn():
    """用户没正面回答（说了句无关的）时，守卫不该每轮都问一遍。"""
    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat")})
        app = build_app(deps(llm))
        c = cfg("guard-once")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {"game": "卡卡颂", "player_count": 3, "updated_at": "2026-11-27T08:15:00+08:00"},
            },
        )

        first = await say(app, c, "今天天气不错")
        assert "还要接着这单吗" in first["replies"][0]

        second = await say(app, c, "你们几点开门")
        assert "还要接着这单吗" not in second["replies"][0], second["replies"][0]

    asyncio.run(case())


def test_give_up_closes_the_resume_question():
    """「放弃」必须被认出来。

    以前它不在否定词表里：答案被当成"没在回答"，守卫下一轮又问了一遍 ——
    用户看到的就是"我明明说了放弃，它又问一遍"。
    """
    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat")})
        app = build_app(deps(llm))
        c = cfg("guard-give-up")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {"game": "卡卡颂", "player_count": 3, "updated_at": "2026-11-27T08:15:00+08:00"},
            },
        )

        await say(app, c, "随便说点什么")
        given = await say(app, c, "放弃")

        assert given["draft"] == {}, given["draft"]
        assert not given["pending"], given["pending"]
        assert "重新开一单" in given["replies"][0], given["replies"][0]

    asyncio.run(case())


def test_give_up_words_are_negative_answers():
    from boardgame_booking.graph.pending import read_answer

    pq = {"id": "p", "expected": "resume_or_new", "missing": []}
    for word in ("放弃", "不要了", "算了", "不了", "重新来", "取消"):
        assert read_answer(word, pq) == {"__resume__": False}, word


# ------------------------------------------------------------------ #13 回答 pending 交给 NLU
def _resume_pending():
    from boardgame_booking.graph.pending import new_pending

    return new_pending(
        source="guard",
        original_question="接着这单吗",
        missing=[],
        expected="resume_or_new",
        turn=1,
        text="[REPLY][预约助手]上次你在约《卡卡颂》，还要接着这单吗？",
    )


def _seed_resume(app, c):
    import asyncio as _a

    pq = _resume_pending()
    _a.get_event_loop().run_until_complete(
        app.aupdate_state(
            c,
            {
                "turn_no": 1,
                "draft": {"game": "卡卡颂", "player_count": 4, "duration": "45分钟"},
                "pending": {pq["id"]: pq},
            },
        )
    )


def test_answer_to_pending_accepts_unlisted_wording():
    """「就这么办」不在词表里 —— 让同一次 NLU 判，而不是再问一遍。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat", answer_to_pending="accept")})
        app = build_app(deps(llm))
        c = cfg("resume-llm-accept")
        pq = _resume_pending()
        await app.aupdate_state(
            c,
            {
                "turn_no": 1,
                "draft": {"game": "卡卡颂", "player_count": 4},
                "pending": {pq["id"]: pq},
            },
        )

        s = await say(app, c, "就这么办")

        assert s["draft"].get("game") == "卡卡颂", s["draft"]
        assert not (s.get("pending") or {}), s.get("pending")
        assert "接着说" in s["replies"][0]

    asyncio.run(case())


def test_answer_to_pending_rejects_and_clears_the_draft():
    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat", answer_to_pending="reject")})
        app = build_app(deps(llm))
        c = cfg("resume-llm-reject")
        pq = _resume_pending()
        await app.aupdate_state(
            c,
            {
                "turn_no": 1,
                "draft": {"game": "卡卡颂", "player_count": 4},
                "pending": {pq["id"]: pq},
            },
        )

        s = await say(app, c, "先放一放吧")

        assert s["draft"] == {}, s["draft"]
        assert not (s.get("pending") or {})
        assert "重新开一单" in s["replies"][0]

    asyncio.run(case())


def test_answer_to_pending_unrelated_keeps_the_question():
    """模型说"没在回答" → 问题留着，正常走分类。"""

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat", answer_to_pending="unrelated")})
        app = build_app(deps(llm))
        c = cfg("resume-llm-unrelated")
        pq = _resume_pending()
        await app.aupdate_state(
            c,
            {
                "turn_no": 1,
                "draft": {"game": "卡卡颂", "player_count": 4},
                "pending": {pq["id"]: pq},
            },
        )

        s = await say(app, c, "你们几点开门")

        assert s["draft"].get("game") == "卡卡颂"
        assert (s.get("pending") or {}), "没在回答就该把问题留着"
        assert "还要接着这单吗" not in "".join(s["replies"]), "不要重复追问"

    asyncio.run(case())


def test_resume_question_is_not_re_asked_after_it_expires(frozen_guard_clock):
    """问题 15 分钟过期后，守卫不该接着再问一遍 —— 同一份草稿只问一次。

    时间必须从 `frozen_guard_clock` 推 —— 守卫的 `_now` 被 conftest 钉住了，
    用真实 `datetime.now()` 会让草稿"来自未来"（age < 0 → decide 返回 ok），测试假绿。
    """
    import asyncio as _a
    from datetime import timedelta

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat")})
        app = build_app(deps(llm))
        c = cfg("guard-no-repeat-after-expiry")

        asked = (frozen_guard_clock - timedelta(minutes=2)).isoformat(timespec="seconds")
        updated = (frozen_guard_clock - timedelta(minutes=40)).isoformat(timespec="seconds")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {"game": "卡卡颂", "player_count": 4, "updated_at": updated, "resume_asked_at": asked},
            },
        )

        s = await say(app, c, "你们几点开门")
        assert "还要接着这单吗" not in "".join(s["replies"]), s["replies"]

    asyncio.run(case())


def test_resume_question_can_be_asked_again_after_the_draft_changes(frozen_guard_clock):
    """草稿在问过之后又变了 → 值得再问一次。"""
    import asyncio as _a
    from datetime import timedelta

    async def case():
        llm = ScriptedChatModel(script={"*": J(intent="chitchat")})
        app = build_app(deps(llm))
        c = cfg("guard-ask-again-after-change")

        asked = (frozen_guard_clock - timedelta(minutes=40)).isoformat(timespec="seconds")
        updated = (frozen_guard_clock - timedelta(minutes=35)).isoformat(timespec="seconds")
        await app.aupdate_state(
            c,
            {
                "turn_no": 2,
                "draft": {"game": "卡卡颂", "player_count": 4, "updated_at": updated, "resume_asked_at": asked},
            },
        )

        s = await say(app, c, "今天天气不错")
        assert "还要接着这单吗" in "".join(s["replies"]), s["replies"]

    asyncio.run(case())
