from typing import Dict, Any, List, Optional, Tuple
from db.db_router import DatabaseRouter, shared_router
from config.host_types import HOST_TYPE_LABELS, HostType, join_host_type_labels
import logging

logger = logging.getLogger(__name__)


class GameCatalogService:
    """桌游目录：种子数据、名称解析、人数与主持类型校验"""

    def __init__(self, db_path: str = "sqlite:///data/smart_appointment.db", router=None):
        self.db = router or shared_router(db_path)
        self.default_games = [
            {
                "name": "血染钟楼",
                "min_players": 5,
                "max_players": 12,
                "duration_min": 90,
                "needs_host": True,
                "allowed_host_types": ["pro_host"],
            },
            {
                "name": "卡卡颂",
                "min_players": 2,
                "max_players": 5,
                "duration_min": 45,
                "needs_host": False,
                "allowed_host_types": ["self_play", "staff_guide"],
            },
            {
                "name": "晴日岛",
                "min_players": 2,
                "max_players": 4,
                "duration_min": 60,
                "needs_host": False,
                "allowed_host_types": ["self_play", "staff_guide", "pro_host"],
            },
            {
                "name": "阿瓦隆",
                "min_players": 5,
                "max_players": 10,
                "duration_min": 45,
                "needs_host": True,
                "allowed_host_types": ["pro_host", "staff_guide"],
            },
            {
                "name": "璀璨宝石",
                "min_players": 2,
                "max_players": 4,
                "duration_min": 30,
                "needs_host": False,
                "allowed_host_types": ["self_play", "staff_guide"],
            },
            {
                "name": "恐龙小镇",
                "min_players": 2,
                "max_players": 5,
                "duration_min": 40,
                "needs_host": True,
                "allowed_host_types": ["kids_host"],
            },
        ]

    def initialize_default_games(self) -> bool:
        try:
            existing = self.db.games.get_all_games()
            if existing:
                logger.info("数据库中已有 %s 款游戏，跳过初始化", len(existing))
                return True
            for game in self.default_games:
                self.db.games.add_game(**game)
            logger.info("游戏目录初始化完成，共 %s 款", len(self.default_games))
            return True
        except Exception as exc:
            logger.error("游戏目录初始化失败: %s", exc)
            return False

    def list_games(self) -> List[Dict[str, Any]]:
        self.initialize_default_games()
        return self.db.games.get_all_games()

    def list_game_names(self) -> List[str]:
        return [game["name"] for game in self.list_games()]

    @staticmethod
    def _negated(text: str, index: int) -> bool:
        """这个位置提到的游戏，是不是被否定的（"不要血染"）。

        只看紧挨着的前 3 个字 —— "除了血染还有啥""别给我血染"。
        **不把"没有"算进来**：「没有血染吗」是在问有没有它，不是否定。
        """
        window = text[max(0, index - 3):index]
        return any(word in window for word in ("不要", "不玩", "不想", "不约", "别", "除了", "不选"))

    def resolve_game(self, name: str) -> Optional[Dict[str, Any]]:
        """把用户说的话对上目录里的一款游戏。

        三段匹配，从严到松：

        1. 完全相等（"血染钟楼"）；
        2. 整串包含（"那个血染钟楼" / "血染"）；
        3. **从句子中找名字** —— 取游戏名的最长前缀在文本里的出现位置。

        第 3 段是必须的：用户说"有血染吗""我想玩血染""能约血染吗"，
        整串包含一条都对不上（句子比名字长，名字又没完整出现），
        于是明明目录里有血染钟楼，却回"没有这款游戏"。
        """
        if not name or str(name).strip() in ("未知", "无"):
            return None
        cleaned = str(name).strip().strip("《》\"' ")
        if len(cleaned) < 2:
            return None
        games = self.list_games()
        for game in games:
            if game["name"] == cleaned:
                return game
        matches = [game for game in games if cleaned in game["name"] or game["name"] in cleaned]
        if len(matches) == 1:
            return matches[0]

        # 一句话里提到多款时，认"最先说出来的那款"；同一位置取最长的名字。
        # 例："我想玩血染钟楼和卡卡颂" -> 血染钟楼（先出现）。
        best_game: Optional[Dict[str, Any]] = None
        best_key: Optional[Tuple[int, int]] = None
        for game in games:
            full = game["name"]
            for size in range(len(full), 1, -1):
                index = cleaned.find(full[:size])
                if index >= 0:
                    if self._negated(cleaned, index):
                        break          # 「不要血染」不该被认成"选了血染"
                    key = (index, -size)
                    if best_key is None or key < best_key:
                        best_game, best_key = game, key
                    break
        return best_game

    def find_games(self, text: str) -> List[Dict[str, Any]]:
        """列出文本里提到的**所有**游戏，按出现顺序。

        `resolve_game` 只给一款（预约只需要一个槽位），但问答场景里
        用户会一句话问两款（"有血染、阿瓦隆吗"）。只取一款就会把另一款
        静默丢掉 —— 用户看到的是"阿瓦隆这边暂时没有具体信息"。
        """
        cleaned = str(text or "").strip().strip("《》\"' ")
        if len(cleaned) < 2:
            return []
        hits: List[Tuple[int, int, Dict[str, Any]]] = []
        for game in self.list_games():
            full = game["name"]
            for size in range(len(full), 1, -1):
                index = cleaned.find(full[:size])
                if index >= 0:
                    if not self._negated(cleaned, index):
                        hits.append((index, -size, game))
                    break
        hits.sort(key=lambda item: (item[0], item[1]))
        return [game for _, _, game in hits]

    def validate_selection(self, game: Dict[str, Any], player_count: Optional[int], host_type: Optional[str]) -> Dict[str, Any]:
        """校验人数区间，以及主持类型是否被该游戏允许。"""
        invalid_fields: List[str] = []
        messages: List[str] = []
        allowed = game.get("allowed_host_types") or []
        allowed_labels = join_host_type_labels(allowed)

        if player_count is not None:
            if player_count < game["min_players"] or player_count > game["max_players"]:
                invalid_fields.append("player_count")
                messages.append(
                    f"《{game['name']}》适合 {game['min_players']}–{game['max_players']} 人，"
                    f"当前 {player_count} 人不在范围内。"
                )

        if host_type:
            if host_type not in allowed:
                invalid_fields.append("host_type")
                if game.get("needs_host") and host_type == HostType.SELF_PLAY.value:
                    messages.append(f"《{game['name']}》需要有人带玩，不能自助。可选：{allowed_labels}。")
                else:
                    messages.append(f"《{game['name']}》不支持这种主持方式，可选：{allowed_labels}。")
            elif game.get("needs_host") and host_type == HostType.SELF_PLAY.value:
                invalid_fields.append("host_type")
                messages.append(f"《{game['name']}》需要有人带玩，不能自助。可选：{allowed_labels}。")

        return {
            "valid": not invalid_fields,
            "invalid_fields": invalid_fields,
            "clarify_question": "".join(messages),
        }

    def allowed_labels(self, game: Dict[str, Any]) -> str:
        return "、".join(HOST_TYPE_LABELS.get(item, item) for item in (game.get("allowed_host_types") or []))
