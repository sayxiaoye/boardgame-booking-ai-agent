"""Embedding 层的两条约束：客户端只建一次；异步路径不许卡事件循环。

两个 bug 都是 2026-12-09 才查出来的：

- `embed_input()` 每次调用都 `create_embedding_model()` —— 新建 HTTP client、重读环境变量。
  `find_best_match_indices()` 在主持人推荐路径上，N 个候选就是 N+1 次构造 + N+1 次网络请求。
- `async def search_with_meta()` 里直接调同步的 `embed_input()` —— 一次检索把整个 worker 卡住，
  同进程的 SSE、健康检查全停。表现是"咨询时别人页面卡一下"。

这三条测试各自对应用户能感知的一种行为。
"""

from __future__ import annotations

import asyncio
import time

import pytest

import boardgame_booking.services.text_embedding as te


class FakeEmbeddings:
    def __init__(self):
        self.queries: list[str] = []
        self.batches: list[list[str]] = []

    def embed_query(self, text):
        self.queries.append(text)
        return [0.1, 0.2, 0.3]

    def embed_documents(self, texts):
        self.batches.append(list(texts))
        return [[0.1, 0.2, 0.3] for _ in texts]


@pytest.fixture(autouse=True)
def _fresh_client():
    te.reset_client()
    yield
    te.reset_client()


def test_client_is_built_once_per_process(monkeypatch):
    """连续两次 embed，只允许构造一次客户端。"""
    built = []
    fake = FakeEmbeddings()
    monkeypatch.setattr(te, "create_embedding_model", lambda: (built.append(1), fake)[1])

    te.embed_input("第一条")
    te.embed_input("第二条")

    assert len(built) == 1, f"客户端被构造了 {len(built)} 次"
    assert fake.queries == ["第一条", "第二条"]


def test_candidates_go_out_in_one_batch(monkeypatch):
    """N 个候选 = 1 次 embed_documents，不是 N 次 embed_query。"""
    fake = FakeEmbeddings()
    monkeypatch.setattr(te, "create_embedding_model", lambda: fake)

    order = te.find_best_match_indices("查询", ["甲", "乙", "丙"])

    assert len(fake.batches) == 1, f"批量请求发了 {len(fake.batches)} 次"
    assert fake.batches[0] == ["甲", "乙", "丙"]
    assert fake.queries == ["查询"], "查询单独一次"
    assert sorted(order) == [0, 1, 2]


def test_aembed_input_does_not_block_the_event_loop(monkeypatch):
    """把 200ms 的同步调用丢进线程池后，事件循环期间应该还在转。"""
    def slow_embed(text):
        time.sleep(0.2)
        return [0.1, 0.2, 0.3]

    monkeypatch.setattr(te, "embed_input", slow_embed)

    async def main():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        task = asyncio.create_task(ticker())
        await asyncio.sleep(0.02)          # 让 ticker 先跑起来
        await te.aembed_input("查询")
        task.cancel()
        return ticks

    ticks = asyncio.run(main())
    assert ticks >= 3, f"阻塞期间事件循环只转了 {ticks} 次 —— 说明还是同步调用"
