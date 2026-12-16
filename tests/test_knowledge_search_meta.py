"""检索的"差多少分没过"：调阈值只能靠这个数。

`top_score` 只知道过线的有多高；如果一条都没过线，它就是 None ——
看不出是差 0.01 还是差 0.3。`best_score` 是**被阈值挡掉之前**的最高分。
"""

from __future__ import annotations

import asyncio

import numpy as np

import boardgame_booking.services.knowledge_service as ks
from boardgame_booking.services.knowledge_service import KnowledgeService


class FakeIndex:
    """按顺序返回预设分数，模拟 FAISS 的 (scores, indices) 形状。"""

    def __init__(self, scores):
        self._scores = scores

    def search(self, query_array, k):
        values = np.array([self._scores[:k]], dtype="float32")
        indices = np.arange(len(values[0])).reshape(1, -1)
        return values, indices


class FakeDb:
    def get_document(self, doc_id):
        return {"id": doc_id, "content": f"doc{doc_id}", "category": "游戏介绍"}


def _service(scores, monkeypatch):
    service = KnowledgeService.__new__(KnowledgeService)
    service.initialized = True
    service.document_ids = list(range(1, len(scores) + 1))
    service.index = FakeIndex(scores)
    service.db = FakeDb()
    service._built_generation = KnowledgeService._generation   # 手工造的实例：声称索引是最新的
    monkeypatch.setattr(ks, "embed_input", lambda query: [0.1] * 8)
    return service


def test_reports_the_best_score_before_the_cut(monkeypatch):
    service = _service([0.82, 0.55, 0.31], monkeypatch)

    docs, meta = asyncio.run(service.search_with_meta("随便", top_k=3, min_score=0.6))

    assert [round(d["score"], 2) for d in docs] == [0.82]
    assert round(meta["best_score"], 2) == 0.82
    assert meta["candidates"] == 3
    assert meta["cut"] == 0.6
    assert meta["kept"] == 1


def test_best_score_explains_a_total_miss(monkeypatch):
    """一条都没过线时，best_score 就是答案：差 0.08 分。"""
    service = _service([0.52, 0.41], monkeypatch)

    docs, meta = asyncio.run(service.search_with_meta("随便", top_k=3, min_score=0.6))

    assert docs == []
    assert round(meta["best_score"], 2) == 0.52
    assert meta["kept"] == 0


def test_search_still_returns_a_plain_list(monkeypatch):
    """老调用方不受影响。"""
    service = _service([0.82, 0.55], monkeypatch)

    docs = asyncio.run(service.search("随便", top_k=3, min_score=0.6))

    assert isinstance(docs, list)
    assert len(docs) == 1


def test_uninitialized_returns_empty_meta(monkeypatch):
    service = KnowledgeService.__new__(KnowledgeService)
    service.initialized = False
    service.index = None

    docs, meta = asyncio.run(service.search_with_meta("随便"))

    assert docs == []
    assert meta["best_score"] is None
