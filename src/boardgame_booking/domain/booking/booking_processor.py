"""预约规则：槽位校验与组合自洽性。

编排在 `graph/`；这里只保留图会调用的纯规则：
`update_history_from_data` / `check_combination` / `requires_host`。
"""

from typing import Dict, Any, Optional

from boardgame_booking.domain.common.values import is_known, normalize_host_type, parse_player_count
from boardgame_booking.domain.common.wording import host_type_choices
from boardgame_booking.config.host_types import HostType, host_type_label, join_host_type_labels


class BookingProcessor:
    """预约槽位与组合规则。"""

    def __init__(self, catalog=None, host_service=None):
        self.catalog = catalog
        self.host_service = host_service

    def requires_host(self, draft: Dict[str, Any]) -> bool:
        return draft.get("host_type") != HostType.SELF_PLAY.value

    def update_history_from_data(self, draft: Dict[str, Any], data: Dict[str, Any]) -> bool:
        draft.pop("clarify_question", None)
        draft.pop("invalid_fields", None)

        for key in ("game", "player_count", "start_time", "duration", "host_name", "preference"):
            if is_known(data.get(key)):
                draft[key] = data[key]
                if key == "duration":
                    draft["duration_defaulted"] = False
                    draft.pop("duration_pref_pending", None)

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
            from boardgame_booking.services import provider
            self.catalog = provider.game_catalog()
        return self.catalog

    def _hosts(self):
        if self.host_service is None:
            from boardgame_booking.services import provider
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
            # 正在等用户选「上次时长 vs 目录建议」时不静默补默认
            if draft.get("duration_pref_pending"):
                return game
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
