"""根据说法和数据库事实生成一次性回复。

三件事，界限分明：

    分派      `reply()` 按 `classify_utterance` 的 kind 决定走哪条
    取数      `_load_hosts` / `_schedules` / `_resolve_game` …（只碰服务，不造句子）
    文案      `domain/factual/wording.py`（只造句子，不碰服务）

算出来的值（时刻、名单、重叠区间）交给文案层拼成句子 —— 顺序规则在
`docs/reply-style.md`，改措辞不用翻查询函数，改查询也不用看措辞。
"""

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from boardgame_booking.domain.common.text_rules import is_status_question
from boardgame_booking.domain.factual import wording as replies
from boardgame_booking.domain.factual.wording import ASK_HOST, ASK_TIME, UNKNOWN_GAME, UNKNOWN_HOST  # noqa: F401
from boardgame_booking.domain.factual.intent import classify_utterance, existence_focus
from boardgame_booking.domain.factual.moment import parse_moment  # noqa: F401  (调用方从这里取)
from boardgame_booking.domain.factual.schedule import assess_moment, free_windows, hosts_free_at, outside_business_hours
from dataclasses import dataclass

from boardgame_booking.config.speakers import REPLY_BOOKING
from boardgame_booking.config.host_types import join_host_type_labels
from boardgame_booking.config.time_config import time_config


@dataclass(frozen=True)
class Answer:
    """事实层的一句话，外加它自报的**缺参**。

    `ask` 为 None：这只是回答。
    `ask` 有值（`start_time` / `host_name`）：这句话是个追问，上层要把它转成正式 pending，
    否则用户下一句是在答谁，就没人记得了。

    为什么要这个字段：以前上层靠中文字符串反推（`"哪一天" in text`），改一句文案就**静默失效**
    —— 追问不再是 pending，用户接着说"明天"就丢了上下文；而且测试断言的也是中文，
    改文案时测试跟着一起错。现在"我在问哪个槽"由事实层自己说清楚。
    """

    text: str
    ask: Optional[str] = None


class FactualResponder:
    def __init__(
        self,
        hosts: Optional[List[Dict[str, Any]]] = None,
        schedules_of: Optional[Callable[[int, datetime], List[Dict[str, Any]]]] = None,
        catalog: Any = None,
        parse_time: Optional[Callable[[str, datetime], Optional[datetime]]] = None,
        now: Optional[Callable[[], datetime]] = None,
    ):
        self._hosts = hosts
        self._schedules_of = schedules_of
        self._catalog = catalog
        self._parse_time = parse_time
        self._now = now or time_config.now

    # ------------------------------------------------------------------ 分派

    async def reply(self, text: str, draft: Any = None) -> Optional[Answer]:
        if is_status_question(text):
            return Answer(self._own_status(draft))
        hosts = self._load_hosts()
        decision = classify_utterance(text, [host["name"] for host in hosts], self._resolve_game)
        kind = decision["kind"]
        if kind in ("booking", "none"):
            return None
        if kind == "ask_host":
            return Answer(ASK_HOST, ask="host_name")
        if kind == "unknown_host":
            return Answer(UNKNOWN_HOST)
        if kind == "host_list":
            return Answer(replies.reply(replies.host_list(hosts)))
        if kind == "host_profile":
            host = self._by_name(hosts, decision["host"])
            return Answer(UNKNOWN_HOST if host is None else replies.reply(self._profile(text, host)))
        if kind == "game_missing":
            return Answer(UNKNOWN_GAME)
        # 一句话问了两款（"有血染、阿瓦隆吗"）：各答各的。
        # 只按一款答，另一款就会被当成"没资料"—— 用户看到的正是
        # "阿瓦隆这边我暂时没有具体信息"，其实目录里有。
        if kind in ("game_exists", "game_fields"):
            # 「血染钟楼有阿瓦隆吗」只该答阿瓦隆 —— 用动词后面的片段去数，
            # 否则前半句提到的游戏会被一起答进来。
            focus = existence_focus(text) if kind == "game_exists" else text
            mentioned = self._find_games(focus)
            if len(mentioned) > 1:
                return Answer(
                    replies.reply(replies.game_fields_many(mentioned, exists=kind == "game_exists"))
                )
        if kind == "game_exists":
            return Answer(replies.reply("有，" + replies.game_fields(decision["game"])))
        if kind == "game_fields":
            return Answer(replies.reply(replies.game_fields(decision["game"])))
        if decision.get("needs_time"):
            return Answer(ASK_TIME, ask="start_time")
        moment = self._read_time(text)
        if moment is None:
            return Answer(ASK_TIME, ask="start_time")
        if kind == "who":
            return Answer(replies.reply(self._who(moment, hosts)))
        host = self._by_name(hosts, decision["host"])
        if host is None:
            return Answer(UNKNOWN_HOST)
        schedules = self._schedules(host, moment)
        if kind == "windows":
            return Answer(replies.reply(self._windows(host["name"], moment, schedules)))
        return Answer(replies.reply(self._moment(host["name"], moment, schedules)))

    # ------------------------------------------------------------------ 只读查询接口（供 ReAct 工具等编排层复用）

    def list_hosts(self) -> List[Dict[str, Any]]:
        """返回全部主持人档案副本；不在这里另做缓存或写库。"""
        return [dict(host) for host in self._load_hosts()]

    def get_host(self, name: str) -> Optional[Dict[str, Any]]:
        return self._by_name(self._load_hosts(), str(name or "").strip())

    def parse_when(self, text: str) -> Optional[datetime]:
        """把自然语言时间解析成 datetime；解析失败返回 None。"""
        return self._read_time(text)

    def schedules_for(self, host: Dict[str, Any], moment: datetime) -> List[Dict[str, Any]]:
        return self._schedules(host, moment)

    # ------------------------------------------------------------------ 取数

    def _read_time(self, text: str) -> Optional[datetime]:
        """把"明天下午3点"读成时刻。**必须注入** `parse_time`。

        以前没注入时会在这里 `create_chat_model()` 新建一个客户端 ——
        每条时间问答多花约 28ms，还多一个没人关的 httpx client。
        现在没注入直接报错：宁可启动就炸，也别悄悄走第二条路。
        """
        if self._parse_time is None:
            raise RuntimeError(
                "FactualResponder 需要注入 parse_time（见 ports.build_live_deps）"
            )
        return self._parse_time(text, self._now())

    def _load_hosts(self) -> List[Dict[str, Any]]:
        """名单缓存只在 `HostService` 里一份，这里不再存第二份。

        `self._hosts` 只用于**注入**（测试传固定名单）；没注入就走服务。
        """
        if self._hosts is not None:
            return self._hosts
        from boardgame_booking.services import provider

        return provider.host().get_all_hosts()

    def _resolve_game(self, text: str):
        if self._catalog is not None:
            return self._catalog.resolve_game(text)
        from boardgame_booking.services import provider

        return provider.game_catalog().resolve_game(text)

    def _find_games(self, text: str) -> List[Dict[str, Any]]:
        if self._catalog is not None:
            return self._catalog.find_games(text)
        from boardgame_booking.services import provider

        return provider.game_catalog().find_games(text)

    def _schedules(self, host: Dict[str, Any], moment: datetime) -> List[Dict[str, Any]]:
        if self._schedules_of is not None:
            return self._schedules_of(host["id"], moment)
        if host.get("schedules") is not None:
            return host["schedules"]
        from boardgame_booking.services import provider

        return provider.booking().get_host_schedules(host["id"], moment)

    def _by_name(self, hosts: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
        for host in hosts:
            if host["name"] == name:
                return host
        return None

    def _own_status(self, draft: Any) -> str:
        from boardgame_booking.domain.booking.message_builder import MessageBuilder

        history = draft if isinstance(draft, dict) else {}
        return f"{REPLY_BOOKING}{MessageBuilder().create_status_message(history, None)}"

    # ------------------------------------------------------------------ 算 + 交给文案层

    def _moment(self, name: str, moment: datetime, schedules: List[Dict[str, Any]]) -> str:
        result = assess_moment(moment, schedules)
        when = time_config.format_display(moment)
        if result["outside"]:
            return replies.moment_closed(when, name)
        busy = replies.ranges(result["day_busy"]) or "没有"
        if result["free"]:
            return replies.moment_free(when, name, busy)
        start, end = result["overlap"]
        return replies.moment_busy(when, name, start, end, busy)

    def _windows(self, name: str, moment: datetime, schedules: List[Dict[str, Any]]) -> str:
        windows = free_windows(moment, schedules)
        date_text = time_config.format_display_day(moment)
        if not windows:
            return replies.day_closed(date_text, name)
        return replies.day_windows(date_text, name, replies.ranges(windows))

    def _who(self, moment: datetime, hosts: List[Dict[str, Any]]) -> str:
        when = time_config.format_display(moment)
        if outside_business_hours(moment):
            return replies.who_closed(when)
        enriched = []
        for host in hosts:
            item = dict(host)
            item["schedules"] = self._schedules(host, moment)
            enriched.append(item)
        names = hosts_free_at(moment, enriched)
        if not names:
            return replies.who_none(when)
        return replies.who_free(when, names)

    def _profile(self, text: str, host: Dict[str, Any]) -> str:
        name = host["name"]
        specialty = host.get("specialty") or "没有填写专长"
        gender = host.get("gender") or "未填写"
        types = join_host_type_labels(host.get("host_types")) or "未填写"
        if "擅长" in text or "专长" in text:
            return replies.profile_specialty(name, specialty)
        if "性别" in text:
            return replies.profile_gender(name, gender)
        if "主持" in text:
            return replies.profile_types(name, types)
        return replies.profile_all(name, gender, types, specialty)
