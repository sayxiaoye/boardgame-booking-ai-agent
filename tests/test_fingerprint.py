"""启动指纹：一眼看出"跑的是哪份代码、几篇知识、哪个端口"。

背景：本次会话两次因为「进程里不是你以为的代码」浪费时间 ——
点「清空对话」404（进程比代码早 47 分钟）、新写的知识检索不到（索引只在启动时建）。
"""

from __future__ import annotations

import sqlite3

import pytest

from boardgame_booking.config import fingerprint


def test_git_revision_is_a_short_hash_or_nogit():
    revision = fingerprint.git_revision()
    if revision == "nogit":
        pytest.skip("当前环境没有 git 信息")
    assert revision.split("+")[0]


def test_knowledge_docs_counts_only_active_rows(tmp_path):
    db = tmp_path / "k.db"
    conn = sqlite3.connect(db)
    conn.execute("create table knowledge_documents (id integer, is_active integer)")
    conn.executemany("insert into knowledge_documents values (?, ?)", [(1, 1), (2, 1), (3, 0)])
    conn.commit()
    conn.close()

    assert fingerprint.knowledge_docs(str(db)) == 2


def test_knowledge_docs_returns_minus_one_when_it_cannot_read(tmp_path):
    """表不存在就返回 -1，不许让启动因为一个诊断数字崩掉。"""
    assert fingerprint.knowledge_docs(str(tmp_path / "empty.db")) == -1


def test_runtime_flags_reads_uvicorn_argv():
    flags = fingerprint.runtime_flags(["uvicorn", "app:app", "--port", "8001", "--reload"])

    assert flags["port"] == "8001"
    assert flags["reload"] is True
    assert flags["pid"] > 0

    plain = fingerprint.runtime_flags(["uvicorn", "app:app"])
    assert plain["port"] == ""
    assert plain["reload"] is False


def test_startup_line_says_the_four_things_that_matter():
    line = fingerprint.startup_line(
        {"git": "abc1234+dirty", "knowledge_docs": 13, "pid": 4242, "port": "8001", "reload": False}
    )

    for fragment in ("abc1234+dirty", "13 篇", "4242", "8001", "--reload=否"):
        assert fragment in line, line


def test_health_reports_the_fingerprint():
    """/health 不跑 lifespan 也能答（退化成现算一次）。"""
    from boardgame_booking import main as app_module
    from fastapi.testclient import TestClient

    body = TestClient(app_module.app).get("/health").json()

    assert body["ok"] is True
    assert body["git"]
    assert isinstance(body["knowledge_docs"], int)
    assert body["pid"] > 0


def test_health_hides_the_fingerprint_when_disabled(monkeypatch):
    """生产关掉之后，`/health` 只回 `{"ok": true}` —— 别把 git hash 晾在公开面上。"""
    monkeypatch.setenv("EXPOSE_FINGERPRINT", "0")
    from boardgame_booking import main as app_module
    from fastapi.testclient import TestClient

    body = TestClient(app_module.app).get("/health").json()

    assert body == {"ok": True}


def test_exposed_defaults_to_on(monkeypatch):
    """没设、或设成别的值都当开启 —— 开发环境默认看得见，才有意义。"""
    monkeypatch.delenv("EXPOSE_FINGERPRINT", raising=False)
    assert fingerprint.exposed() is True
    monkeypatch.setenv("EXPOSE_FINGERPRINT", "whatever")
    assert fingerprint.exposed() is True
    for value in ("0", "false", "NO", "off"):
        monkeypatch.setenv("EXPOSE_FINGERPRINT", value)
        assert fingerprint.exposed() is False, value
