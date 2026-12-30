"""公共只读查询工具：8 个只读工具（不写库、不改草稿）。

约定：
- 每个工具只调用现有领域查询（factual / consultant / catalog / weather），不写库、不改草稿；
- 工具返回统一的 JSON 文本 payload（`json_text`），模型据此决定下一步；
- 参数与返回由工具自身兜底校验；`ask` 表示缺少参数，由通用
  `ToolExecutionMiddleware` 统一解析为 pending_ask。
- `subject_game` / `conversation_id` 由调用方在构造时注入，工具层不读取全局状态。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from langchain_core.tools import StructuredTool

from boardgame_booking.config.host_types import join_host_type_labels
from boardgame_booking.config.store import CITY
from boardgame_booking.domain.factual.schedule import (
    assess_moment,
    free_windows,
    hosts_free_at,
    outside_business_hours,
)
from boardgame_booking.graph.tools.payload import json_text, truncate_observation
from boardgame_booking.services.knowledge_service import KnowledgeUnavailable

READ_ONLY_TOOL_NAMES = (
    "search_knowledge",
    "list_games",
    "get_game_info",
    "get_host_profile",
    "list_hosts",
    "who_is_free",
    "get_host_schedule",
    "get_weather",
)
_EVIDENCE_CHARS = 700


def _fmt_dt(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    try:
        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return str(value)


def _game_fields(game: Dict[str, Any]) -> Dict[str, Any]:
    allowed = list(game.get("allowed_host_types") or [])
    return {
        "name": game.get("name"),
        "min_players": game.get("min_players"),
        "max_players": game.get("max_players"),
        "duration_min": game.get("duration_min"),
        "needs_host": bool(game.get("needs_host")),
        "allowed_host_types": allowed,
        "allowed_host_labels": join_host_type_labels(allowed),
    }


def _host_fields(host: Dict[str, Any]) -> Dict[str, Any]:
    types = list(host.get("host_types") or [])
    return {
        "name": host.get("name"),
        "gender": host.get("gender"),
        "host_types": types,
        "host_type_labels": join_host_type_labels(types),
        "specialty": host.get("specialty"),
    }


def build_readonly_tools(
    deps,
    conversation_id: str = "default",
    subject_game: Optional[str] = None,
) -> List[StructuredTool]:
    """把现有只读能力包装成结构化工具（不新增数据源）。

    事实类拆成按问题类型命名的工具（游戏参数 / 主持人档案 / 主持人列表 /
    谁有空 / 某位主持人档期），每个工具只调用现有领域查询，不写库。
    `subject_game` 是本轮已经确定的主语（例如上一片段说了「血染钟楼」）；
    知识检索即使只收到「怎么玩」，查询也会补上主语，避免被旧历史带偏。
    """

    def _with_subject(query: str) -> str:
        text = str(query or "").strip()
        if subject_game and subject_game not in text:
            return f"{subject_game} {text}".strip()
        return text

    def _facts():
        return getattr(deps, "factual", None)

    def _parse_when(facts, when: str):
        text = str(when or "").strip()
        if not text:
            return None
        try:
            return facts.parse_when(text)
        except Exception:
            return None

    async def search_knowledge(query: str) -> str:
        """检索门店知识库，返回命中文档原文与相关度；不直接生成结论。

        status 约定：
        - ok：有证据，docs 为命中文档；
        - empty：检索成功但无命中，docs 为空，不是服务故障；
        - unavailable：知识库/检索接口不可用，不能当成“没查到”；
        - error：其他未预期查询失败，同样不是“没查到”。
        """
        consultant = getattr(deps, "consultant", None)
        retriever = getattr(consultant, "knowledge_retriever", None)
        search = getattr(retriever, "search_knowledge_with_meta", None)
        search_query = _with_subject(query)

        async def _record(docs: List[Dict[str, Any]]) -> None:
            recorder = getattr(consultant, "record_consultation", None)
            if callable(recorder):
                try:
                    await recorder(search_query, docs, conversation_id)
                except Exception:
                    pass

        if consultant is None or not callable(search):
            await _record([])
            return json_text({
                "ok": False,
                "status": "unavailable",
                "error": "knowledge_unavailable",
                "text": "知识库暂时不可用，请稍后再试。",
                "meta": {},
            })
        try:
            docs, meta = await search(search_query, top_k=3)
        except KnowledgeUnavailable:
            await _record([])
            return json_text({
                "ok": False,
                "status": "unavailable",
                "error": "knowledge_unavailable",
                "text": "知识库暂时不可用，请稍后再试。",
                "meta": {},
            })
        except Exception:
            await _record([])
            return json_text({
                "ok": False,
                "status": "error",
                "error": "knowledge_query_failed",
                "text": "知识库查询失败，请稍后再试。",
                "meta": {},
            })
        evidence = []
        for doc in docs or []:
            if not isinstance(doc, dict):
                continue
            score = doc.get("score")
            evidence.append({
                "id": doc.get("id"),
                "category": doc.get("category"),
                "score": round(float(score), 3) if isinstance(score, (int, float)) else score,
                "content": truncate_observation(str(doc.get("content") or ""))[:_EVIDENCE_CHARS],
            })
        meta_out = {}
        if isinstance(meta, dict):
            meta_out = {
                key: meta.get(key)
                for key in ("best_score", "cut", "gate", "kept", "judged_ok")
                if key in meta
            }
        scores = [
            float(doc["score"])
            for doc in evidence
            if isinstance(doc.get("score"), (int, float))
        ]
        meta_out["top_score"] = max(scores) if scores else None
        meta_out.setdefault(
            "best_score", meta.get("best_score") if isinstance(meta, dict) else None
        )
        await _record(docs or [])
        payload = {
            "ok": True,
            "status": "ok" if evidence else "empty",
            "docs": evidence,
            "meta": meta_out,
        }
        if not evidence:
            payload["text"] = "暂时没有检索到相关资料。"
        return truncate_observation(json_text(payload))

    async def list_games() -> str:
        """列出游戏目录里的全部游戏：人数、建议时长、主持要求。"""
        catalog = getattr(deps, "catalog", None)
        if catalog is None:
            return json_text({"ok": False, "error": "游戏目录不可用"})
        try:
            games = catalog.list_games()
        except Exception:
            return json_text({"ok": False, "error": "游戏目录查询失败"})
        items = [
            _game_fields(game)
            for game in (games or [])
            if isinstance(game, dict)
        ]
        payload: Dict[str, Any] = {
            "ok": True,
            "games": items,
            "count": len(items),
        }
        if not items:
            payload["text"] = "目前目录里还没有可预约的游戏。"
        return truncate_observation(json_text(payload))

    async def get_game_info(game_name: str) -> str:
        """查游戏目录：适合人数、建议时长、是否需要主持、可选主持类型。"""
        catalog = getattr(deps, "catalog", None)
        if catalog is None:
            return json_text({"ok": False, "error": "游戏目录不可用"})
        name = str(game_name or "").strip() or (subject_game or "")
        try:
            game = catalog.resolve_game(name) if name else None
        except Exception:
            game = None
        if not game:
            return json_text({"ok": False, "error": "unknown_game", "text": f"目录里没有《{name or '未知'}》"})
        return json_text({"ok": True, "game": _game_fields(game)})

    async def get_host_profile(host_name: str = "") -> str:
        """查某位主持人的档案：性别、主持类型、专长。"""
        facts = _facts()
        if facts is None:
            return json_text({"ok": False, "error": "门店事实库不可用"})
        name = str(host_name or "").strip()
        if not name:
            return json_text({"ok": False, "ask": "host_name", "text": "请问要查哪一位主持人？"})
        try:
            host = facts.get_host(name)
        except Exception:
            return json_text({"ok": False, "error": "主持人档案查询失败"})
        if not host:
            return json_text({"ok": False, "error": "unknown_host", "text": f"没有找到主持人：{name}"})
        return json_text({"ok": True, "host": _host_fields(host)})

    async def list_hosts() -> str:
        """列出全部门店主持人及其主持类型、专长。"""
        facts = _facts()
        if facts is None:
            return json_text({"ok": False, "error": "门店事实库不可用"})
        try:
            hosts = facts.list_hosts()
        except Exception:
            return json_text({"ok": False, "error": "主持人列表查询失败"})
        return json_text({"ok": True, "hosts": [_host_fields(host) for host in hosts]})

    async def who_is_free(when: str = "") -> str:
        """查某个时刻哪些主持人有空；when 传用户说的时间（如“明天下午3点”）。"""
        facts = _facts()
        if facts is None:
            return json_text({"ok": False, "error": "门店事实库不可用"})
        moment = _parse_when(facts, when)
        if moment is None:
            return json_text({"ok": False, "ask": "start_time", "text": "请问要查哪一天、几点？"})
        try:
            enriched = []
            for host in facts.list_hosts():
                item = dict(host)
                item["schedules"] = facts.schedules_for(host, moment)
                enriched.append(item)
            names = hosts_free_at(moment, enriched)
        except Exception:
            return json_text({"ok": False, "error": "档期查询失败"})
        outside = bool(outside_business_hours(moment))
        return json_text({
            "ok": True,
            "when": _fmt_dt(moment),
            "outside_business_hours": outside,
            "free_hosts": [] if outside else names,
        })

    async def get_host_schedule(host_name: str = "", when: str = "") -> str:
        """查某位主持人在某天/某时刻的忙碌区间与空闲窗口。"""
        facts = _facts()
        if facts is None:
            return json_text({"ok": False, "error": "门店事实库不可用"})
        name = str(host_name or "").strip()
        if not name:
            return json_text({"ok": False, "ask": "host_name", "text": "请问要查哪一位主持人？"})
        try:
            host = facts.get_host(name)
        except Exception:
            return json_text({"ok": False, "error": "主持人档案查询失败"})
        if not host:
            return json_text({"ok": False, "error": "unknown_host", "text": f"没有找到主持人：{name}"})
        moment = _parse_when(facts, when)
        if moment is None:
            return json_text({"ok": False, "ask": "start_time", "text": "请问要查哪一天、几点？"})
        try:
            schedules = facts.schedules_for(host, moment)
            result = assess_moment(moment, schedules)
            windows = free_windows(moment, schedules)
        except Exception:
            return json_text({"ok": False, "error": "档期查询失败"})
        overlap = result.get("overlap")
        return json_text({
            "ok": True,
            "host": host.get("name"),
            "when": _fmt_dt(moment),
            "outside_business_hours": bool(result.get("outside")),
            "free_at_when": bool(result.get("free")),
            "overlap": [_fmt_dt(overlap[0]), _fmt_dt(overlap[1])] if overlap else None,
            "day_busy": [[_fmt_dt(start), _fmt_dt(end)] for start, end in (result.get("day_busy") or [])],
            "free_windows": [[_fmt_dt(start), _fmt_dt(end)] for start, end in windows],
        })

    async def get_weather(when: str = "") -> str:
        """查询门店城市天气；when 用 YYYY-MM-DD HH:MM，不确定时留空查当前天气。"""
        weather = getattr(deps, "weather", None)
        if weather is None:
            return json_text({"ok": False, "error": "天气服务不可用"})
        try:
            text = await weather.fetch(CITY, when) or ""
        except Exception:
            return json_text({"ok": False, "status": "error", "text": ""})
        status = getattr(weather, "last_status", None) or ("ok" if text else "fail")
        return truncate_observation(json_text({"ok": bool(text), "status": status, "text": text}))

    return [
        StructuredTool.from_function(
            coroutine=search_knowledge,
            name="search_knowledge",
            description="检索门店知识库，返回命中文档原文与相关度（玩法/规则/收费/地址等）；不直接给最终结论。",
        ),
        StructuredTool.from_function(
            coroutine=list_games,
            name="list_games",
            description="列出游戏目录里的全部游戏（人数、时长、主持要求）；回答有哪些游戏/完整清单时使用。",
        ),
        StructuredTool.from_function(
            coroutine=get_game_info,
            name="get_game_info",
            description="查游戏目录：适合人数、建议时长、是否需要主持、可选主持类型。",
        ),
        StructuredTool.from_function(
            coroutine=get_host_profile,
            name="get_host_profile",
            description="查某位主持人的档案：性别、主持类型、专长。",
        ),
        StructuredTool.from_function(
            coroutine=list_hosts,
            name="list_hosts",
            description="列出全部门店主持人及其主持类型、专长。",
        ),
        StructuredTool.from_function(
            coroutine=who_is_free,
            name="who_is_free",
            description="查某个时刻哪些主持人有空；when 传用户说的时间（如“明天下午3点”）。",
        ),
        StructuredTool.from_function(
            coroutine=get_host_schedule,
            name="get_host_schedule",
            description="查某位主持人在某天/某时刻的忙碌区间与空闲窗口。",
        ),
        StructuredTool.from_function(
            coroutine=get_weather,
            name="get_weather",
            description="查询门店所在城市的天气；when 用 YYYY-MM-DD HH:MM，不确定时留空查当前天气。",
        ),
    ]
