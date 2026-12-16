"""低于阈值的检索结果：问一次模型，别直接判"没答案"。

待办 2026/12/09_22:41:56：短问题对长文档的向量分只有 0.45–0.59，
而 0.60 的阈值把它们全挡了。`tools/eval_kb_retrieval.py` 在 48 条标注上实测：
正例最低 0.456、负例最高 0.536 —— **一个阈值切不开**，所以在 0.55 以下补一个模型判官。
"""

from __future__ import annotations

import asyncio

import pytest

from boardgame_booking.domain.consultant.knowledge_retriever import KnowledgeRetriever
from boardgame_booking.services.knowledge_service import MIN_SCORE


class FakeSvc:
    def __init__(self, docs):
        self.docs = docs
        self.calls = []

    async def initialize(self):
        return None

    async def search_with_meta(self, query, top_k=3, min_score=None):
        self.calls.append({"query": query, "min_score": min_score})
        return list(self.docs), {"cut": min_score, "best_score": self.docs[0]["score"] if self.docs else None}


class SpyLLM:
    def __init__(self, answer="能"):
        self.answer = answer
        self.calls = 0

    async def ainvoke(self, prompt):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer

        class R:
            content = self.answer

        return R()


def make(docs, llm=None):
    r = KnowledgeRetriever(llm)
    r.knowledge_service = FakeSvc(docs)
    r.kb_initialized = True
    return r


def doc(score, doc_id=3):
    return {"id": doc_id, "content": "主持方式有四种……", "category": "主持方式", "score": score}


def test_high_score_never_calls_the_model():
    llm = SpyLLM()
    r = make([doc(0.82)], llm)
    kept, meta = asyncio.run(r.search_knowledge_with_meta("主持方式", top_k=3))
    assert [d["id"] for d in kept] == [3]
    assert llm.calls == 0, "分数够了就不该问模型"
    assert meta["gate"] == "score"


def test_below_threshold_asks_the_model_and_keeps_the_doc():
    """「梅林是谁」实测只有 0.456 —— 模型说能答，就该留给用户。"""
    llm = SpyLLM("能")
    r = make([doc(0.456, 12)], llm)
    kept, meta = asyncio.run(r.search_knowledge_with_meta("梅林是谁", top_k=3))
    assert [d["id"] for d in kept] == [12]
    assert llm.calls == 1
    assert meta["gate"] == "model" and meta["judged_ok"] is True


def test_below_threshold_and_model_says_no():
    llm = SpyLLM("不能")
    r = make([doc(0.50, 4)], llm)
    kept, meta = asyncio.run(r.search_knowledge_with_meta("有停车位吗", top_k=3))
    assert kept == []
    assert meta["gate"] == "model" and meta["judged_ok"] is False


def test_without_a_model_it_falls_back_to_the_threshold():
    r = make([doc(0.50, 4)], llm=None)
    kept, _ = asyncio.run(r.search_knowledge_with_meta("有停车位吗", top_k=3))
    assert kept == [], "没有判官时保持旧行为：低于阈值就是没有"


def test_model_failure_does_not_break_retrieval():
    llm = SpyLLM(RuntimeError("模型 500"))
    r = make([doc(0.50, 4)], llm)
    kept, meta = asyncio.run(r.search_knowledge_with_meta("有停车位吗", top_k=3))
    assert kept == []
    assert meta["gate"] == "model"


def test_threshold_comes_from_one_place():
    """阈值只留一个数：服务层 MIN_SCORE，检索器不许自己写常量。"""
    from boardgame_booking.domain.consultant import knowledge_retriever as kr

    assert hasattr(kr, "MIN_SCORE")
    assert kr.MIN_SCORE == pytest.approx(0.55)
