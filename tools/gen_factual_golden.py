"""重新生成规则表的行为快照。

什么时候用：
  你**有意**改了 `domain/factual/intent.py` 的判定或顺序，并且已经想清楚哪几句该变。

怎么用：
    .venv/Scripts/python.exe tools/gen_factual_golden.py

生成前后请 `git diff tests/fixtures/factual_intent_golden.json`：
每一处变化都必须能在 PR 说明里讲清楚（哪一句、从什么变成什么、为什么）。
快照是"行为有意识变化"的证据，不是让测试变绿的工具。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 直接 `python tools/gen_factual_golden.py` 时，sys.path[0] 是 tools/，
# 不补仓库根就 import 不到 domain。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardgame_booking.domain.factual.intent import classify_utterance
from boardgame_booking.services.game_catalog_service import GameCatalogService

GAMES = [
    {"name": "血染钟楼", "min_players": 5, "max_players": 12, "duration_min": 90,
     "needs_host": True, "allowed_host_types": ["pro_host"]},
    {"name": "卡卡颂", "min_players": 2, "max_players": 5, "duration_min": 45,
     "needs_host": False, "allowed_host_types": ["self_play", "staff_guide"]},
    {"name": "晴日岛", "min_players": 2, "max_players": 4, "duration_min": 60,
     "needs_host": False, "allowed_host_types": ["self_play", "staff_guide", "pro_host"]},
    {"name": "阿瓦隆", "min_players": 5, "max_players": 10, "duration_min": 45,
     "needs_host": True, "allowed_host_types": ["pro_host", "staff_guide"]},
    {"name": "璀璨宝石", "min_players": 2, "max_players": 4, "duration_min": 30,
     "needs_host": False, "allowed_host_types": ["self_play", "staff_guide"]},
    {"name": "恐龙小镇", "min_players": 2, "max_players": 5, "duration_min": 40,
     "needs_host": True, "allowed_host_types": ["kids_host"]},
]


def resolve_game(text: str):
    service = GameCatalogService.__new__(GameCatalogService)
    service.list_games = lambda: GAMES
    return GameCatalogService.resolve_game(service, text)


def main() -> None:
    data_dir = Path("tests/fixtures")
    corpus = json.loads((data_dir / "factual_corpus.json").read_text(encoding="utf-8"))

    results = {
        sentence: classify_utterance(sentence, corpus["hosts"], resolve_game)
        for sentence in corpus["sentences"]
    }
    (data_dir / "factual_intent_golden.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )

    kinds: dict[str, int] = {}
    for result in results.values():
        kinds[result["kind"]] = kinds.get(result["kind"], 0) + 1
    print(f"语料 {len(results)} 句 | kind 分布: {dict(sorted(kinds.items()))}")


if __name__ == "__main__":
    main()
