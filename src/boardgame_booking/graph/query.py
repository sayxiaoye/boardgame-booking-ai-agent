"""咨询查询准备：清洗模型抽取的 question_* 并拼装检索 query。

- `build_query` 只做纯字符串拼装；
- `prepare_consult_query` 通过 Deps 注入的端口做 query hygiene：
  - `question_host` 必须命中 `deps.factual.list_hosts()` 的真实主持人姓名集合；
  - `question_game` 必须能通过 `deps.catalog.resolve_game` 解析（不能用全名集合，
    否则「血染」这类简称会被误清理）；
  - 原始用户文本 `original` 永远保留，只过滤模型额外抽出的 hint。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional


def build_query(original: str, draft: Dict[str, Any], item: Dict[str, Any]) -> str:
    """把"原问题 + 已知槽位"拼成检索查询。

    单说一句「下午3点」时，原始问题「谁有空」会丢，所以两边都带上。
    """
    parts = [original]
    when = item.get("question_time") or draft.get("start_time") or ""
    if when and str(when) not in original:
        parts.append(str(when))
    host = item.get("question_host") or ""
    if host and str(host) not in original:
        parts.append(str(host))
    count = draft.get("player_count")
    if count and str(count) not in original:
        parts.append(f"{count}人")
    game = item.get("question_game") or draft.get("game") or ""
    if game and str(game) not in original:
        parts.append(str(game))
    return " ".join(p for p in parts if p)


def _host_names(deps) -> set:
    """通过 Deps 注入的 factual 端口读取真实主持人姓名，不在 graph 层缓存。"""
    facts = getattr(deps, "factual", None)
    list_hosts = getattr(facts, "list_hosts", None)
    if not callable(list_hosts):
        return set()
    try:
        return {
            str(host["name"])
            for host in list_hosts()
            if isinstance(host, dict) and host.get("name")
        }
    except Exception:
        return set()


def _clean_host(value: Any, host_names: Iterable[str]) -> str:
    host = str(value or "").strip()
    if not host:
        return ""
    return host if host in set(host_names) else ""


def _clean_game(value: Any, resolve_game) -> str:
    game = str(value or "").strip()
    if not game:
        return ""
    if not callable(resolve_game):
        return ""
    try:
        resolved = resolve_game(game)
    except Exception:
        resolved = None
    return game if resolved else ""


def prepare_consult_query(
    deps,
    original: str,
    draft: Dict[str, Any],
    item: Dict[str, Any],
    *,
    slots: Optional[Dict[str, Any]] = None,
) -> str:
    """清洗模型抽取的问题实体，再拼成检索 query。

    - host 必须是 `deps.factual.list_hosts()` 中的真实姓名；端口缺失/失败时清空 hint；
    - game 必须能通过 `deps.catalog.resolve_game` 解析；解析器缺失/异常/无结果时清空 hint；
    - 用户原话 `original` 不改，草稿槽位不修改；
    - 若 catalog 的 `find_games(original)` 命中，排除草稿里的旧 game，避免拼入旧游戏。
    """
    slots = (item.get("slots") or {}) if slots is None else slots
    q_time = item.get("question_time") or slots.get("start_time") or ""
    q_game = item.get("question_game") or slots.get("game") or ""
    q_host = item.get("question_host") or slots.get("host_name") or ""

    q_host = _clean_host(q_host, _host_names(deps))

    catalog = getattr(deps, "catalog", None)
    resolve_game = getattr(catalog, "resolve_game", None)
    find_games = getattr(catalog, "find_games", None)
    q_game = _clean_game(q_game, resolve_game)

    use_draft = dict(draft or {})
    if callable(find_games):
        try:
            original_has_game = bool(find_games(original))
        except Exception:
            original_has_game = False
        if original_has_game:
            use_draft = {k: v for k, v in use_draft.items() if k != "game"}

    return build_query(
        original,
        use_draft,
        {
            "question_time": q_time,
            "question_host": q_host,
            "question_game": q_game,
        },
    )
