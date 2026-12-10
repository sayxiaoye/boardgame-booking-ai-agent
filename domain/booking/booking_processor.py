"""
预约处理器

负责协调整个桌游预约流程
"""

from typing import Dict, Any, AsyncGenerator, Optional
from .input_parser import InputParser
from .host_finder import HostFinder
from .message_builder import MessageBuilder
from .booking_database import BookingDatabase
from domain.common.values import is_known, normalize_host_type, parse_player_count
from domain.common.wording import host_type_choices
from config.host_types import HostType, host_type_label, join_host_type_labels
from config.speakers import REPLY_BOOKING, THOUGHT_BOOKING


class BookingProcessor:
    """预约处理器"""

    def __init__(self, input_parser: InputParser, host_finder: HostFinder,
                 message_builder: MessageBuilder, booking_database: BookingDatabase,
                 llm=None, catalog=None, host_service=None, weather_tool=None):
        self.input_parser = input_parser
        self.host_finder = host_finder
        self.message_builder = message_builder
        self.booking_database = booking_database
        self.llm = llm
        self.catalog = catalog
        self.host_service = host_service
        # 约成后调 `fetch` 取天气；由 ports / ChatRuntime 注入真正的 MCP 客户端。
        self.weather_tool = weather_tool

    def requires_host(self, draft: Dict[str, Any]) -> bool:
        return draft.get("host_type") != HostType.SELF_PLAY.value

    def update_history_from_data(self, draft: Dict[str, Any], data: Dict[str, Any]) -> bool:
        if draft.get("awaiting_confirmation"):
            return self._handle_recommendation_response(draft, data)

        draft.pop("clarify_question", None)
        draft.pop("invalid_fields", None)

        for key in ("game", "player_count", "start_time", "duration", "host_name", "preference"):
            if is_known(data.get(key)):
                draft[key] = data[key]
                if key == "duration":
                    draft["duration_defaulted"] = False

        player_count = parse_player_count(draft.get("player_count"))
        if player_count is not None:
            draft["player_count"] = player_count
        elif is_known(draft.get("player_count")):
            draft["clarify_question"] = "人数我没识别出来，请直接告诉我几位玩家。"
            draft["player_count"] = None

        game = self._resolve_game(draft)

        if is_known(data.get("host_type")):
            normalized = normalize_host_type(data.get("host_type"))
            if not normalized:
                draft["host_type"] = None
                draft["clarify_question"] = (
                    f"主持类型请从{host_type_choices('plain')}里选择。"
                )
            else:
                draft["host_type"] = normalized

        if draft.get("clarify_question"):
            return False

        self._infer_host_type(draft)
        if draft.get("clarify_question"):
            return False

        if game and player_count is not None and draft.get("host_type"):
            validation = self._catalog().validate_selection(game, player_count, draft["host_type"])
            if not validation["valid"]:
                draft["invalid_fields"] = validation["invalid_fields"]
                draft["clarify_question"] = validation["clarify_question"]
                return False
            if not self._named_host_supports_type(draft):
                return False

        return self._has_required_fields(draft)

    def _catalog(self):
        if self.catalog is None:
            from services import provider
            self.catalog = provider.game_catalog()
        return self.catalog

    def _hosts(self):
        if self.host_service is None:
            from services import provider
            self.host_service = provider.host()
        return self.host_service

    def _resolve_game(self, draft: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not is_known(draft.get("game")):
            draft["game_id"] = None
            return None
        game = self._catalog().resolve_game(draft["game"])
        if not game:
            names = "、".join(self._catalog().list_game_names())
            draft["clarify_question"] = f"没有找到「{draft['game']}」。目前可约：{names}。"
            draft["game"] = None
            draft["game_id"] = None
            return None
        draft["game"] = game["name"]
        draft["game_id"] = game["id"]
        if not is_known(draft.get("duration")) or draft.get("duration_defaulted"):
            draft["duration"] = f"{game['duration_min']}分钟"
            draft["duration_defaulted"] = True
        return game

    def _infer_host_type(self, draft: Dict[str, Any]) -> None:
        if draft.get("host_type") or not is_known(draft.get("host_name")):
            return
        host = self._hosts().get_host_by_name(str(draft["host_name"]))
        if not host:
            return
        types = [item for item in (host.get("host_types") or []) if item != HostType.SELF_PLAY.value]

        # 游戏限定了主持方式时，只在允许的里面挑：
        # 血染钟楼只允许专业主持人，周宁会两种 —— 但不该问"选一种"，答案只有一个。
        # 交集为空说明他根本带不了这款游戏，这里不问，交给 check_combination 报冲突。
        game = None
        if is_known(draft.get("game")):
            game = self._catalog().resolve_game(draft["game"])
        if game and game.get("allowed_host_types"):
            narrowed = [item for item in types if item in game["allowed_host_types"]]
            if not narrowed:
                return
            types = narrowed

        if len(types) == 1:
            draft["host_type"] = types[0]
        else:
            labels = join_host_type_labels(types)
            draft["clarify_question"] = f"{host['name']}可以做这些主持：{labels}。请选一种。"

    def _named_host_supports_type(self, draft: Dict[str, Any]) -> bool:
        host_name = draft.get("host_name")
        host_type = draft.get("host_type")
        if not is_known(host_name) or host_type == HostType.SELF_PLAY.value:
            return True
        host = self._hosts().get_host_by_name(host_name)
        if not host:
            return True
        if host_type not in (host.get("host_types") or []):
            labels = join_host_type_labels(host.get("host_types"))
            draft["clarify_question"] = (
                f"{host['name']}不能做{host_type_label(host_type)}，可以做：{labels}。"
            )
            return False
        return True

    def check_combination(self, draft: Dict[str, Any]) -> Optional[str]:
        """游戏、人数、主持人三样凑一块能不能约。不自洽时返回一句人话。

        `validate_selection` 只看"用户选的类型"，漏了"点名的人能不能带这款游戏"：
        恐龙小镇只允许少儿向主持，周宁只做店员/专业 —— 这种组合永远约不成，
        继续问"选哪种主持"就是把用户往死胡同里引。
        """
        if not is_known(draft.get("game")):
            return None
        game = self._catalog().resolve_game(draft["game"])
        if not game:
            return None

        allowed = game.get("allowed_host_types") or []
        allowed_labels = join_host_type_labels(allowed)
        problems = []

        players = parse_player_count(draft.get("player_count"))
        if players is not None and not game["min_players"] <= players <= game["max_players"]:
            problems.append(
                f"《{game['name']}》适合 {game['min_players']}–{game['max_players']} 人，现在是 {players} 人。"
            )

        host_type = draft.get("host_type")
        if host_type and host_type not in allowed:
            problems.append(f"《{game['name']}》只能这样安排：{allowed_labels}。")

        host_name = draft.get("host_name")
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

    def _has_required_fields(self, draft: Dict[str, Any]) -> bool:
        required = ["start_time", "game", "player_count", "duration"]
        if self.requires_host(draft):
            if not is_known(draft.get("host_name")) or not draft.get("host_type"):
                required.append("host_type")
        return all(is_known(draft.get(field)) for field in required)

    def _handle_recommendation_response(self, draft: Dict[str, Any], data: Dict[str, Any]) -> bool:
        user_response = str(data.get("confirmation") or "").lower()
        positive_responses = ["是", "好", "可以", "同意", "确定", "yes", "ok", "行"]
        negative_responses = ["不", "不要", "不行", "不同意", "换", "no"]
        is_positive = any(item in user_response for item in positive_responses)
        is_negative = any(item in user_response for item in negative_responses)

        if is_positive and not is_negative:
            recommended = draft.get("recommended_host")
            if recommended:
                draft["confirmed_host"] = recommended
                draft["awaiting_confirmation"] = False
                return True
        elif is_negative:
            draft["recommendation_declined"] = True
            draft["awaiting_confirmation"] = False
            return True
        return False

    async def handle_complete_booking(self, draft: Dict[str, Any],
                                        session_id: str) -> AsyncGenerator[str, None]:
        if draft.get("recommendation_declined"):
            reply = self.message_builder.create_recommendation_declined_message(self.llm)
            yield f"{REPLY_BOOKING}{reply}"
            draft.pop("recommendation_declined", None)
            draft.pop("recommended_host", None)
            draft.pop("original_host", None)
            return

        if draft.get("confirmed_host"):
            host = draft["confirmed_host"]
            host["is_recommendation"] = True
            host["original_host"] = draft.get("original_host")
            reply = await self._process_successful_booking(host, draft, session_id)
            yield f"{REPLY_BOOKING}{reply}"
            draft.pop("confirmed_host", None)
            draft.pop("recommended_host", None)
            draft.pop("original_host", None)
            return

        if draft.get("awaiting_confirmation"):
            yield f"{REPLY_BOOKING}\n请明确回复「是」或「不」，我再为您安排。\n"
            return

        if not self.requires_host(draft):
            reply = await self._process_self_play(draft, session_id)
            yield f"{REPLY_BOOKING}{reply}"
            return

        thought_msgs = []

        def collect_thoughts(msg):
            thought_msgs.append(msg)

        host = self.host_finder.find_host_with_thought(draft, collect_thoughts)
        for msg in thought_msgs:
            yield msg

        host_name = draft.get("host_name")
        if host and host.get("requires_confirmation"):
            recommendation_msg = self.message_builder.create_host_recommendation_message(
                host.get("original_host"), host.get("recommended_host"), draft, self.llm
            )
            yield f"{REPLY_BOOKING}{recommendation_msg}"
            draft["recommended_host"] = host.get("recommended_host")
            draft["original_host"] = host.get("original_host")
            draft["awaiting_confirmation"] = True
            yield "[SIGNAL]recommendation_pending"
            return

        if host:
            reply = await self._process_successful_booking(host, draft, session_id)
            yield f"{REPLY_BOOKING}{reply}"
            return

        reply = self.message_builder.create_booking_failure_message(host_name)
        yield f"{REPLY_BOOKING}{reply}"

    async def _process_self_play(self, draft: Dict[str, Any], session_id: str) -> str:
        start_time, end_time, _ = self.host_finder.parse_time_and_duration(
            draft["start_time"], draft["duration"]
        )
        if not start_time or not end_time:
            return self.message_builder.create_booking_failure_message(None)
        success = self.booking_database.save_booking(
            None, start_time, end_time, draft, session_id
        )
        if success:
            summary = self.message_builder.create_self_play_success_message(draft)
            return await self._attach_weather(summary)
        return self.message_builder.create_save_failure_message()

    async def _attach_weather(self, summary: str) -> str:
        """约成之后只调用一次天气工具，失败不影响已经写入的预约。"""
        tool = getattr(self, "weather_tool", None)
        if tool is None:
            return summary
        try:
            fetch = getattr(tool, "fetch", None) or tool._arun
            weather = await fetch("Beijing")
        except Exception:
            return summary
        if not weather:
            return summary
        return f"{summary.rstrip()}\n{weather}"

    async def _process_successful_booking(self, host: Dict[str, Any],
                                           draft: Dict[str, Any], session_id: str) -> str:
        start_time, end_time, _ = self.host_finder.parse_time_and_duration(
            draft["start_time"], draft["duration"]
        )
        success = self.booking_database.save_booking(
            host["id"], start_time, end_time, draft, session_id
        )
        if not success:
            return self.message_builder.create_save_failure_message()

        summary = self.message_builder.create_booking_success_message(host, draft)
        return await self._attach_weather(summary)

    async def handle_incomplete_info(self, data: Dict[str, Any], draft: Dict[str, Any]) -> AsyncGenerator[str, None]:
        if draft.get("clarify_question"):
            reply = self.message_builder.create_clarify_message(
                draft["clarify_question"], draft
            )
            yield f"{THOUGHT_BOOKING}预约信息需要澄清，先告诉用户哪里不合适"
            yield f"{REPLY_BOOKING}{reply}"
            return

        missing = []
        if not is_known(draft.get("game")):
            missing.append("game")
        if not is_known(draft.get("player_count")):
            missing.append("player_count")
        if not is_known(draft.get("start_time")):
            missing.append("start_time")
        if not is_known(draft.get("duration")):
            missing.append("duration")
        if self.requires_host(draft) and not draft.get("host_type"):
            if not is_known(draft.get("host_name")) or not draft.get("host_type"):
                missing.append("host_type")

        reply = self.message_builder.create_missing_info_questions(missing, draft)
        yield f"{THOUGHT_BOOKING}预约信息不完整，缺少：{', '.join(missing)}"
        yield f"{REPLY_BOOKING}{reply}"
