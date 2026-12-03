"""根据说法和数据库事实生成一次性回复。"""

from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional

from agents.appointment.message_builder import is_status_question
from agents.factual.intent import classify_utterance, existence_focus
from agents.factual.schedule import assess_moment, free_windows, hosts_free_at, outside_business_hours
from agents.factual.moment import parse_moment
from config.constants import host_type_label, REPLY_CONSULT, REPLY_BOOKING
from config.time_config import time_config


ASK_TIME = f"{REPLY_CONSULT}请问要查哪一天、几点？"
ASK_HOST = f"{REPLY_CONSULT}请问要查哪一位主持人？"
UNKNOWN_HOST = f"{REPLY_CONSULT}抱歉，没有找到这位主持人。"
UNKNOWN_GAME = f"{REPLY_CONSULT}抱歉，目录里没有这款游戏，我不能确定人数或时长。"


def _reply(text: str) -> str:
    return f"{REPLY_CONSULT}{text}"


def _clock(value: datetime) -> str:
    return value.strftime("%H:%M")


def _ranges(intervals: Iterable[tuple]) -> str:
    return "、".join(f"{_clock(start)}–{_clock(end)}" for start, end in intervals)


def _type_labels(host_types: Optional[List[str]]) -> str:
    labels = [host_type_label(item) for item in host_types or []]
    return "、".join(label for label in labels if label)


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

    async def reply(self, text: str, appointment_agent: Any = None) -> Optional[str]:
        if is_status_question(text):
            return await self._own_status(appointment_agent)
        hosts = self._load_hosts()
        decision = classify_utterance(text, [host["name"] for host in hosts], self._resolve_game)
        kind = decision["kind"]
        if kind in ("booking", "none"):
            return None
        if kind == "ask_host":
            return ASK_HOST
        if kind == "unknown_host":
            return UNKNOWN_HOST
        if kind == "host_list":
            return _reply(self._host_list(hosts))
        if kind == "host_profile":
            host = self._by_name(hosts, decision["host"])
            return UNKNOWN_HOST if host is None else _reply(self._profile(text, host))
        if kind == "game_missing":
            return UNKNOWN_GAME
        # 一句话问了两款（"有血染、阿瓦隆吗"）：各答各的。
        # 只按一款答，另一款就会被当成"没资料"—— 用户看到的正是
        # "阿瓦隆这边我暂时没有具体信息"，其实目录里有。
        if kind in ("game_exists", "game_fields"):
            # 「血染钟楼有阿瓦隆吗」只该答阿瓦隆 —— 用动词后面的片段去数，
            # 否则前半句提到的游戏会被一起答进来。
            focus = existence_focus(text) if kind == "game_exists" else text
            mentioned = self._find_games(focus)
            if len(mentioned) > 1:
                prefix = "有，" if kind == "game_exists" else ""
                return _reply("\n".join(prefix + self._game_fields(game) for game in mentioned))
        if kind == "game_exists":
            return _reply("有，" + self._game_fields(decision["game"]))
        if kind == "game_fields":
            return _reply(self._game_fields(decision["game"]))
        if decision.get("needs_time"):
            return ASK_TIME
        moment = self._read_time(text)
        if moment is None:
            return ASK_TIME
        if kind == "who":
            return _reply(self._who(moment, hosts))
        host = self._by_name(hosts, decision["host"])
        if host is None:
            return UNKNOWN_HOST
        schedules = self._schedules(host, moment)
        if kind == "windows":
            return _reply(self._windows(host["name"], moment, schedules))
        return _reply(self._moment(host["name"], moment, schedules))

    async def _own_status(self, appointment_agent: Any) -> str:
        if appointment_agent is not None and hasattr(appointment_agent, "stream_status"):
            chunks = []
            async for token in appointment_agent.stream_status():
                chunks.append(token)
            return "".join(chunks)
        from agents.appointment.message_builder import MessageBuilder

        history = {}
        if appointment_agent is not None:
            history = getattr(appointment_agent, "appointment_history", None) or {}
        return f"{REPLY_BOOKING}{MessageBuilder().create_status_message(history, None)}"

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
        from services.host_service import HostService

        return HostService().get_all_hosts()

    def _resolve_game(self, text: str):
        if self._catalog is not None:
            return self._catalog.resolve_game(text)
        from services.game_catalog_service import GameCatalogService

        return GameCatalogService().resolve_game(text)

    def _find_games(self, text: str) -> List[Dict[str, Any]]:
        if self._catalog is not None:
            return self._catalog.find_games(text)
        from services.game_catalog_service import GameCatalogService

        return GameCatalogService().find_games(text)

    def _schedules(self, host: Dict[str, Any], moment: datetime) -> List[Dict[str, Any]]:
        if self._schedules_of is not None:
            return self._schedules_of(host["id"], moment)
        if host.get("schedules") is not None:
            return host["schedules"]
        from services.appointment_service import AppointmentService

        return AppointmentService().get_host_schedules(host["id"], moment)

    def _by_name(self, hosts: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
        for host in hosts:
            if host["name"] == name:
                return host
        return None

    def _moment(self, name: str, moment: datetime, schedules: List[Dict[str, Any]]) -> str:
        result = assess_moment(moment, schedules)
        when = time_config.format_display(moment)
        if result["outside"]:
            return f"{when} 不在营业时间 12:00–22:00 内，{name}这个时刻没有空。"
        busy = _ranges(result["day_busy"]) or "没有"
        if result["free"]:
            # 时间前置：读者第一眼要看到"说的是几点"，主语放后面（docs/reply-style.md §二）
            return f"{when}，{name}有空。当天忙碌时段：{busy}。"
        start, end = result["overlap"]
        return f"{when}，{name}没空，重叠排班是 {_clock(start)}–{_clock(end)}。当天忙碌时段：{busy}。"

    def _windows(self, name: str, moment: datetime, schedules: List[Dict[str, Any]]) -> str:
        windows = free_windows(moment, schedules)
        date_text = time_config.format_display_day(moment)
        if not windows:
            return f"{name}在{date_text}的营业时间内没有空档。"
        return f"{name}在{date_text}的空档是 {_ranges(windows)}。"

    def _who(self, moment: datetime, hosts: List[Dict[str, Any]]) -> str:
        when = time_config.format_display(moment)
        if outside_business_hours(moment):
            return f"{when}不在营业时间 12:00–22:00 内，这个时刻没有空。"
        enriched = []
        for host in hosts:
            item = dict(host)
            item["schedules"] = self._schedules(host, moment)
            enriched.append(item)
        names = hosts_free_at(moment, enriched)
        if not names:
            return f"{when}没有主持人有空。"
        return f"{when}有空的主持人：{'、'.join(names)}。"

    def _profile(self, text: str, host: Dict[str, Any]) -> str:
        name = host["name"]
        specialty = host.get("specialty") or "没有填写专长"
        gender = host.get("gender") or "未填写"
        types = _type_labels(host.get("host_types")) or "未填写"
        if "擅长" in text or "专长" in text:
            return f"{name}的专长是{specialty}。"
        if "性别" in text:
            return f"{name}的性别是{gender}。"
        if "主持" in text:
            return f"{name}的主持类型是{types}。"
        return f"{name}，{gender}，主持类型：{types}。专长：{specialty}。"

    def _host_list(self, hosts: List[Dict[str, Any]]) -> str:
        if not hosts:
            return "现在没有主持人档案。"
        body = "、".join(f"{host['name']}（{_type_labels(host.get('host_types')) or '未填写'}）" for host in hosts)
        return f"店里有{len(hosts)}位主持人：{body}。"

    def _game_fields(self, game: Dict[str, Any]) -> str:
        allowed = _type_labels(game.get("allowed_host_types")) or "未填写"
        hosting = "需要主持" if game.get("needs_host") else "可以不安排主持"
        return (
            f"《{game['name']}》适合 {game['min_players']}–{game['max_players']} 人，"
            f"建议时长 {game['duration_min']} 分钟，{hosting}。可选主持：{allowed}。"
        )
