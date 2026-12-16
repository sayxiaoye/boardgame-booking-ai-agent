"""索引是「实例状态」—— 一个实例写入后，另一个实例必须能看到。

真实现象（2026-12-09）：管理页的「智能搜索测试」能搜到「停车」（相似度 0.832），
但页面聊天说「未找到与 '停车' 相关的知识」。

原因：`KnowledgeService` 的 FAISS 索引挂在实例上，而实例不止一个 ——
`api/knowledge` 每请求建一个（所以管理页能看到新数据），
`graph/ports.py` 给每个登录用户各建一个（咨询链路）。写入只重建「自己那份」，
咨询链路那份永远停在启动时的索引上。

修法：进程内一个「索引代次」，写入 +1；搜索前对不上就重建自己这份。
这条测试把"两个实例"这个场景钉住 —— 单实例测试永远发现不了这个 bug。
"""

from __future__ import annotations

import asyncio

import pytest

import boardgame_booking.services.knowledge_service as ks
from boardgame_booking.services.knowledge_service import KnowledgeService


def _fake_embed(text: str):
    """确定的假向量：含"停车"的向量与查询同向（相似度 1），其余正交（0）。

    这样"能不能搜到停车"只取决于索引里有没有那条，而不是假向量碰巧像不像。
    """
    return [1.0, 0.0, 0.0, 0.0] if "停车" in text else [0.0, 1.0, 0.0, 0.0]


def test_a_write_in_one_instance_is_visible_to_another(tmp_path, monkeypatch):
    monkeypatch.setattr(ks, "embed_input", _fake_embed)
    dsn = f"sqlite:///{tmp_path / 'kb.db'}"

    from boardgame_booking.bootstrap.seed import seed_knowledge

    writer = KnowledgeService(dsn)
    asyncio.run(writer.initialize())
    asyncio.run(seed_knowledge(writer))       # 种子只在启动期写，测试里显式种

    reader = KnowledgeService(dsn)
    asyncio.run(reader.initialize())          # reader 的索引此刻已经落后于后续写入

    asyncio.run(writer.add_document("没有停车位，建议地铁过来", "营业咨询", ["停车"]))

    docs, _ = asyncio.run(reader.search_with_meta("停车", top_k=3, min_score=0.0))
    assert any("停车" in d["content"] for d in docs), "写入后另一个实例应该能搜到"


def test_reader_without_the_write_still_reports_nothing_to_find(tmp_path, monkeypatch):
    """反向确认：不是"搜什么都返回"，库里没有就是没有。"""
    monkeypatch.setattr(ks, "embed_input", _fake_embed)
    dsn = f"sqlite:///{tmp_path / 'kb2.db'}"

    from boardgame_booking.bootstrap.seed import seed_knowledge

    service = KnowledgeService(dsn)
    asyncio.run(service.initialize())
    asyncio.run(seed_knowledge(service))

    docs, meta = asyncio.run(service.search_with_meta("停车", top_k=3, min_score=0.99))
    assert docs == []
    assert meta["best_score"] is not None, "没命中也要留下最高分，便于调阈值"
