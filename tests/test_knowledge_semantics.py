"""检索的两种"没结果"必须分开；写路径不再全量重建索引。

两件事对应同一块代码（`KnowledgeService`），它们一起坏、一起好的地方在：

1. **故障被伪装成"没查到"**：`search_with_meta` 以前 `except Exception: return [], meta`，
   上层只能回"店里没有相关资料" —— 用户被告知"没这个信息"，其实是系统坏了。
2. **改一条知识要重建整张索引**：每次 add/update/delete 都 `_build_vector_index()`，
   全表读 + 全量 add；文档多了就是"改一句知识卡一两秒"。
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

import boardgame_booking.services.knowledge_service as ks
from boardgame_booking.services.knowledge_service import KnowledgeService, KnowledgeUnavailable


def _embed(text: str):
    """按关键词给正交向量：好判断"索引里到底有没有这条"。"""
    if "停车" in text:
        return [1.0, 0.0, 0.0, 0.0]
    if "会员" in text:
        return [0.0, 1.0, 0.0, 0.0]
    if "火星" in text:
        return [0.0, 0.0, 1.0, 0.0]      # 谁都不像，用来验证"没命中不等于报错"
    return [0.0, 0.0, 0.0, 1.0]


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(ks, "embed_input", _embed)
    svc = KnowledgeService(f"sqlite:///{tmp_path / 'kb.db'}")
    asyncio.run(svc.initialize())
    # 种子现在只在启动期写（读路径不写库），测试里要显式种一次
    from boardgame_booking.bootstrap.seed import seed_knowledge
    asyncio.run(seed_knowledge(svc))
    return svc


def test_retrieval_failure_raises_instead_of_looking_empty(service, monkeypatch):
    class Boom:
        def search(self, *a, **k):
            raise RuntimeError("faiss 崩了")

    monkeypatch.setattr(service, "index", Boom())
    monkeypatch.setattr(service, "_built_generation", KnowledgeService._generation)

    with pytest.raises(KnowledgeUnavailable):
        asyncio.run(service.search_with_meta("随便问点什么", min_score=0.0))


def test_no_match_is_not_an_error(service):
    """没有任何一条过阈值：返回空列表，不抛。"""
    docs, meta = asyncio.run(service.search_with_meta("火星上有矿吗", min_score=0.99))
    assert docs == []
    assert meta["best_score"] is not None, "没命中也要留下最高分"


def test_add_appends_without_full_rebuild(service, monkeypatch):
    builds = []
    original = service._build_vector_index

    async def counting():
        builds.append(1)
        await original()

    monkeypatch.setattr(service, "_build_vector_index", counting)
    asyncio.run(service.add_document("没有停车位，建议地铁", "营业咨询", ["停车"]))

    assert builds == [], "新增一条不该重建整张索引"
    docs, _ = asyncio.run(service.search_with_meta("停车", top_k=3, min_score=0.5))
    assert any("停车" in d["content"] for d in docs), "增量加进去之后要能搜到"


def test_update_replaces_the_vector_in_place(service, monkeypatch):
    asyncio.run(service.add_document("周三会员日", "会员服务", ["会员"]))

    builds = []

    async def counting():
        builds.append(1)

    monkeypatch.setattr(service, "_build_vector_index", counting)

    doc_id = [d for d in service.get_all_documents() if "会员日" in d["content"]][0]["id"]
    asyncio.run(service.update_document(doc_id, content="现在改成讲停车位", keywords=["停车"]))

    assert builds == [], "改一条不该重建整张索引"
    hit, _ = asyncio.run(service.search_with_meta("停车", top_k=3, min_score=0.5))
    assert any(d["id"] == doc_id for d in hit), "改完之后应按新内容命中"
    miss, _ = asyncio.run(service.search_with_meta("会员", top_k=3, min_score=0.5))
    assert all(d["id"] != doc_id for d in miss), "旧向量必须被摘掉"


def test_delete_drops_it_from_the_index(service):
    asyncio.run(service.add_document("没有停车位", "营业咨询", ["停车"]))
    doc_id = [d for d in service.get_all_documents() if "停车" in d["content"]][0]["id"]
    before = service.index.ntotal

    asyncio.run(service.delete_document(doc_id))

    assert service.index.ntotal == before - 1, "删一条应从索引里摘掉"
    docs, _ = asyncio.run(service.search_with_meta("停车", top_k=3, min_score=0.5))
    assert all(d["id"] != doc_id for d in docs)


def test_consult_says_unavailable_not_missing_info():
    """检索坏了 → "稍后再试"；没查到 → "换句话问"。这两句不能混。"""
    from boardgame_booking.domain.consultant.consultation_processor import (
        EMPTY_ANSWER,
        UNAVAILABLE_ANSWER,
        ConsultationProcessor,
    )

    class BoomRetriever:
        async def search_knowledge_with_meta(self, query, top_k=3):
            raise KnowledgeUnavailable("faiss 崩了")

    class EmptyRetriever:
        async def search_knowledge_with_meta(self, query, top_k=3):
            return [], {"cut": 0.6, "best_score": 0.4}

    boom = ConsultationProcessor(BoomRetriever(), None, None)
    empty = ConsultationProcessor(EmptyRetriever(), None, None)

    assert asyncio.run(boom.process_consultation("停车在哪")) == UNAVAILABLE_ANSWER
    assert asyncio.run(empty.process_consultation("停车在哪")) == EMPTY_ANSWER
    assert UNAVAILABLE_ANSWER != EMPTY_ANSWER
