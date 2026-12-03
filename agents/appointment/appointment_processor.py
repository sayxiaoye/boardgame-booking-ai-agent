"""
预约处理器

负责协调整个桌游预约流程
"""

import os
import asyncio
import aiohttp
from typing import Dict, Any, AsyncGenerator, Optional
from .input_parser import InputParser
from .host_finder import HostFinder
from .message_builder import MessageBuilder
from .appointment_database import AppointmentDatabase
from langchain.tools import BaseTool
from agents.common.values import is_known, normalize_host_type, parse_player_count
from agents.common.wording import host_type_choices
from config.constants import HostType, host_type_label, REPLY_BOOKING, THOUGHT_BOOKING


class WeatherMCPTool(BaseTool):
    """Weather API 工具"""
    name: str = "get_current_weather"
    description: str = "获取指定城市的当前天气信息"

    def __init__(self):
        super().__init__()
        self._api_key = os.getenv("OPENWEATHER_API_KEY")
        self._base_url = "https://api.openweathermap.org/data/2.5/weather"

    async def _get_weather_data(self, city: str = "Beijing") -> str:
        if not self._api_key:
            return "北京今天天气晴朗，温度适宜，建议您注意防晒"

        try:
            params = {
                "q": city,
                "appid": self._api_key,
                "units": "metric",
                "lang": "zh_cn",
            }
            async with aiohttp.ClientSession() as session:
                async with session.get(self._base_url, params=params) as response:
                    if response.status == 200:
                        data = await response.json()
                        temp = data["main"]["temp"]
                        feels_like = data["main"]["feels_like"]
                        description = data["weather"][0]["description"]
                        humidity = data["main"]["humidity"]
                        wind_speed = data.get("wind", {}).get("speed", 0)
                        return f"北京当前天气：{description}，气温{temp}°C（体感{feels_like}°C），湿度{humidity}%，风速{wind_speed}m/s"
                    return "北京今天天气晴朗，温度适宜，建议您出行注意防晒"
        except Exception:
            return "北京今天天气宜人，温度适中，适合出行"

    def _run(self, city: str = "Beijing") -> str:
        return asyncio.run(self._get_weather_data(city))

    async def _arun(self, city: str = "Beijing") -> str:
        return await self._get_weather_data(city)


class AppointmentProcessor:
    """预约处理器"""

    def __init__(self, input_parser: InputParser, host_finder: HostFinder,
                 message_builder: MessageBuilder, appointment_database: AppointmentDatabase,
                 llm=None, catalog=None, host_service=None):
        self.input_parser = input_parser
        self.host_finder = host_finder
        self.message_builder = message_builder
        self.appointment_database = appointment_database
        self.llm = llm
        self.catalog = catalog
        self.host_service = host_service

        if self.llm:
            # 只需要这一个工具：约成后直接调 `_arun` 取天气。
            # 旧代码在这里还建了一个 AgentExecutor，但从来没被调用过 —— 已删除。
            self.weather_tool = WeatherMCPTool()

    def requires_host(self, appointment_history: Dict[str, Any]) -> bool:
        return appointment_history.get("host_type") != HostType.SELF_PLAY.value

    def update_history_from_data(self, appointment_history: Dict[str, Any], data: Dict[str, Any]) -> bool:
        if appointment_history.get("awaiting_confirmation"):
            return self._handle_recommendation_response(appointment_history, data)

        appointment_history.pop("clarify_question", None)
        appointment_history.pop("invalid_fields", None)

        for key in ("game", "player_count", "start_time", "duration", "host_name", "preference"):
            if is_known(data.get(key)):
                appointment_history[key] = data[key]
                if key == "duration":
                    appointment_history["duration_defaulted"] = False

        player_count = parse_player_count(appointment_history.get("player_count"))
        if player_count is not None:
            appointment_history["player_count"] = player_count
        elif is_known(appointment_history.get("player_count")):
            appointment_history["clarify_question"] = "人数我没识别出来，请直接告诉我几位玩家。"
            appointment_history["player_count"] = None

        game = self._resolve_game(appointment_history)

        if is_known(data.get("host_type")):
            normalized = normalize_host_type(data.get("host_type"))
            if not normalized:
                appointment_history["host_type"] = None
                appointment_history["clarify_question"] = (
                    f"主持类型请从{host_type_choices('plain')}里选择。"
                )
            else:
                appointment_history["host_type"] = normalized

        if appointment_history.get("clarify_question"):
            return False

        self._infer_host_type(appointment_history)
        if appointment_history.get("clarify_question"):
            return False

        if game and player_count is not None and appointment_history.get("host_type"):
            validation = self._catalog().validate_selection(game, player_count, appointment_history["host_type"])
            if not validation["valid"]:
                appointment_history["invalid_fields"] = validation["invalid_fields"]
                appointment_history["clarify_question"] = validation["clarify_question"]
                return False
            if not self._named_host_supports_type(appointment_history):
                return False

        return self._has_required_fields(appointment_history)

    def _catalog(self):
        if self.catalog is None:
            from services.game_catalog_service import GameCatalogService
            self.catalog = GameCatalogService()
        return self.catalog

    def _hosts(self):
        if self.host_service is None:
            from services.host_service import HostService
            self.host_service = HostService()
        return self.host_service

    def _resolve_game(self, appointment_history: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not is_known(appointment_history.get("game")):
            appointment_history["game_id"] = None
            return None
        game = self._catalog().resolve_game(appointment_history["game"])
        if not game:
            names = "、".join(self._catalog().list_game_names())
            appointment_history["clarify_question"] = f"没有找到「{appointment_history['game']}」。目前可约：{names}。"
            appointment_history["game"] = None
            appointment_history["game_id"] = None
            return None
        appointment_history["game"] = game["name"]
        appointment_history["game_id"] = game["id"]
        if not is_known(appointment_history.get("duration")) or appointment_history.get("duration_defaulted"):
            appointment_history["duration"] = f"{game['duration_min']}分钟"
            appointment_history["duration_defaulted"] = True
        return game

    def _infer_host_type(self, appointment_history: Dict[str, Any]) -> None:
        if appointment_history.get("host_type") or not is_known(appointment_history.get("host_name")):
            return
        host = self._hosts().get_host_by_name(str(appointment_history["host_name"]))
        if not host:
            return
        types = [item for item in (host.get("host_types") or []) if item != HostType.SELF_PLAY.value]

        # 游戏限定了主持方式时，只在允许的里面挑：
        # 血染钟楼只允许专业主持人，周宁会两种 —— 但不该问"选一种"，答案只有一个。
        # 交集为空说明他根本带不了这款游戏，这里不问，交给 check_combination 报冲突。
        game = None
        if is_known(appointment_history.get("game")):
            game = self._catalog().resolve_game(appointment_history["game"])
        if game and game.get("allowed_host_types"):
            narrowed = [item for item in types if item in game["allowed_host_types"]]
            if not narrowed:
                return
            types = narrowed

        if len(types) == 1:
            appointment_history["host_type"] = types[0]
        else:
            labels = "、".join(host_type_label(item) for item in types)
            appointment_history["clarify_question"] = f"{host['name']}可以做这些主持：{labels}。请选一种。"

    def _named_host_supports_type(self, appointment_history: Dict[str, Any]) -> bool:
        host_name = appointment_history.get("host_name")
        host_type = appointment_history.get("host_type")
        if not is_known(host_name) or host_type == HostType.SELF_PLAY.value:
            return True
        host = self._hosts().get_host_by_name(host_name)
        if not host:
            return True
        if host_type not in (host.get("host_types") or []):
            labels = "、".join(host_type_label(item) for item in (host.get("host_types") or []))
            appointment_history["clarify_question"] = (
                f"{host['name']}不能做{host_type_label(host_type)}，可以做：{labels}。"
            )
            return False
        return True

    def check_combination(self, appointment_history: Dict[str, Any]) -> Optional[str]:
        """游戏、人数、主持人三样凑一块能不能约。不自洽时返回一句人话。

        `validate_selection` 只看"用户选的类型"，漏了"点名的人能不能带这款游戏"：
        恐龙小镇只允许少儿向主持，周宁只做店员/专业 —— 这种组合永远约不成，
        继续问"选哪种主持"就是把用户往死胡同里引。
        """
        if not is_known(appointment_history.get("game")):
            return None
        game = self._catalog().resolve_game(appointment_history["game"])
        if not game:
            return None

        allowed = game.get("allowed_host_types") or []
        allowed_labels = "、".join(host_type_label(item) for item in allowed)
        problems = []

        players = parse_player_count(appointment_history.get("player_count"))
        if players is not None and not game["min_players"] <= players <= game["max_players"]:
            problems.append(
                f"《{game['name']}》适合 {game['min_players']}–{game['max_players']} 人，现在是 {players} 人。"
            )

        host_type = appointment_history.get("host_type")
        if host_type and host_type not in allowed:
            problems.append(f"《{game['name']}》只能由{allowed_labels}带。")

        host_name = appointment_history.get("host_name")
        if is_known(host_name):
            host = self._hosts().get_host_by_name(str(host_name))
            if host:
                types = [item for item in (host.get("host_types") or []) if item != HostType.SELF_PLAY.value]
                if types and not set(types) & set(allowed):
                    labels = "、".join(host_type_label(item) for item in types)
                    problems.append(f"{host_name}只做{labels}，带不了《{game['name']}》。")

        if not problems:
            return None
        return " ".join(problems) + " 换个游戏或换一位主持人，我再帮你看档期。"

    def _has_required_fields(self, appointment_history: Dict[str, Any]) -> bool:
        required = ["start_time", "game", "player_count", "duration"]
        if self.requires_host(appointment_history):
            if not is_known(appointment_history.get("host_name")) or not appointment_history.get("host_type"):
                required.append("host_type")
        return all(is_known(appointment_history.get(field)) for field in required)

    def _handle_recommendation_response(self, appointment_history: Dict[str, Any], data: Dict[str, Any]) -> bool:
        user_response = str(data.get("confirmation") or "").lower()
        positive_responses = ["是", "好", "可以", "同意", "确定", "yes", "ok", "行"]
        negative_responses = ["不", "不要", "不行", "不同意", "换", "no"]
        is_positive = any(item in user_response for item in positive_responses)
        is_negative = any(item in user_response for item in negative_responses)

        if is_positive and not is_negative:
            recommended = appointment_history.get("recommended_host")
            if recommended:
                appointment_history["confirmed_host"] = recommended
                appointment_history["awaiting_confirmation"] = False
                return True
        elif is_negative:
            appointment_history["recommendation_declined"] = True
            appointment_history["awaiting_confirmation"] = False
            return True
        return False

    async def handle_complete_appointment(self, appointment_history: Dict[str, Any],
                                        session_id: str) -> AsyncGenerator[str, None]:
        if appointment_history.get("recommendation_declined"):
            reply = self.message_builder.create_recommendation_declined_message(self.llm)
            yield f"{REPLY_BOOKING}{reply}"
            appointment_history.pop("recommendation_declined", None)
            appointment_history.pop("recommended_host", None)
            appointment_history.pop("original_host", None)
            return

        if appointment_history.get("confirmed_host"):
            host = appointment_history["confirmed_host"]
            host["is_recommendation"] = True
            host["original_host"] = appointment_history.get("original_host")
            reply = await self._process_successful_appointment(host, appointment_history, session_id)
            yield f"{REPLY_BOOKING}{reply}"
            appointment_history.pop("confirmed_host", None)
            appointment_history.pop("recommended_host", None)
            appointment_history.pop("original_host", None)
            return

        if appointment_history.get("awaiting_confirmation"):
            yield f"{REPLY_BOOKING}\n请明确回复「是」或「不」，我再为您安排。\n"
            return

        if not self.requires_host(appointment_history):
            reply = await self._process_self_play(appointment_history, session_id)
            yield f"{REPLY_BOOKING}{reply}"
            return

        thought_msgs = []

        def collect_thoughts(msg):
            thought_msgs.append(msg)

        host = self.host_finder.find_host_with_thought(appointment_history, collect_thoughts)
        for msg in thought_msgs:
            yield msg

        host_name = appointment_history.get("host_name")
        if host and host.get("requires_confirmation"):
            recommendation_msg = self.message_builder.create_host_recommendation_message(
                host.get("original_host"), host.get("recommended_host"), appointment_history, self.llm
            )
            yield f"{REPLY_BOOKING}{recommendation_msg}"
            appointment_history["recommended_host"] = host.get("recommended_host")
            appointment_history["original_host"] = host.get("original_host")
            appointment_history["awaiting_confirmation"] = True
            yield "[SIGNAL]recommendation_pending"
            return

        if host:
            reply = await self._process_successful_appointment(host, appointment_history, session_id)
            yield f"{REPLY_BOOKING}{reply}"
            return

        reply = self.message_builder.create_appointment_failure_message(host_name)
        yield f"{REPLY_BOOKING}{reply}"

    async def _process_self_play(self, appointment_history: Dict[str, Any], session_id: str) -> str:
        start_time, end_time, _ = self.host_finder.parse_time_and_duration(
            appointment_history["start_time"], appointment_history["duration"]
        )
        if not start_time or not end_time:
            return self.message_builder.create_appointment_failure_message(None)
        success = self.appointment_database.save_appointment(
            None, start_time, end_time, appointment_history, session_id
        )
        if success:
            summary = self.message_builder.create_self_play_success_message(appointment_history)
            return await self._attach_weather(summary)
        return self.message_builder.create_save_failure_message()

    async def _attach_weather(self, summary: str) -> str:
        """约成之后只调用一次天气工具，失败不影响已经写入的预约。"""
        tool = getattr(self, "weather_tool", None)
        if tool is None:
            return summary
        try:
            weather = await tool._arun("Beijing")
        except Exception:
            return summary
        if not weather:
            return summary
        return f"{summary.rstrip()}\n{weather}"

    async def _process_successful_appointment(self, host: Dict[str, Any],
                                           appointment_history: Dict[str, Any], session_id: str) -> str:
        start_time, end_time, _ = self.host_finder.parse_time_and_duration(
            appointment_history["start_time"], appointment_history["duration"]
        )
        success = self.appointment_database.save_appointment(
            host["id"], start_time, end_time, appointment_history, session_id
        )
        if not success:
            return self.message_builder.create_save_failure_message()

        summary = self.message_builder.create_appointment_success_message(host, appointment_history)
        return await self._attach_weather(summary)

    async def handle_incomplete_info(self, data: Dict[str, Any], appointment_history: Dict[str, Any]) -> AsyncGenerator[str, None]:
        if appointment_history.get("clarify_question"):
            reply = self.message_builder.create_clarify_message(
                appointment_history["clarify_question"], appointment_history
            )
            yield f"{THOUGHT_BOOKING}预约信息需要澄清，先告诉用户哪里不合适"
            yield f"{REPLY_BOOKING}{reply}"
            return

        missing = []
        if not is_known(appointment_history.get("game")):
            missing.append("game")
        if not is_known(appointment_history.get("player_count")):
            missing.append("player_count")
        if not is_known(appointment_history.get("start_time")):
            missing.append("start_time")
        if not is_known(appointment_history.get("duration")):
            missing.append("duration")
        if self.requires_host(appointment_history) and not appointment_history.get("host_type"):
            if not is_known(appointment_history.get("host_name")) or not appointment_history.get("host_type"):
                missing.append("host_type")

        reply = self.message_builder.create_missing_info_questions(missing, appointment_history)
        yield f"{THOUGHT_BOOKING}预约信息不完整，缺少：{', '.join(missing)}"
        yield f"{REPLY_BOOKING}{reply}"
