"""LLM 可靠性（测评+观测补强 e）：显式 timeout/retries 与失败分类落表。

全部离线：模型用替身，不访问厂商接口。
"""

from __future__ import annotations

import asyncio
import sqlite3

from boardgame_booking.config.model_provider import (
    DEFAULT_LLM_MAX_RETRIES,
    DEFAULT_LLM_TIMEOUT,
    create_chat_model,
    get_llm_max_retries,
    get_llm_timeout,
)
from boardgame_booking.domain.common.llm_errors import (
    classify_llm_error,
    current_llm_error,
    record_llm_error,
    track_llm_errors,
)
from tests.scripted_chat import ScriptedChatModel


def _fake_exc(status=None, name="FakeLLMError", **attrs):
    cls = type(name, (Exception,), {"status_code": status, **attrs})
    return cls("boom")


# ── timeout / retries 透传 ────────────────────────────────────────────────


def test_timeout_and_retries_defaults_and_env_override(monkeypatch):
    monkeypatch.delenv("LLM_TIMEOUT", raising=False)
    monkeypatch.delenv("LLM_MAX_RETRIES", raising=False)
    assert get_llm_timeout() == DEFAULT_LLM_TIMEOUT == 30.0
    assert get_llm_max_retries() == DEFAULT_LLM_MAX_RETRIES == 1

    monkeypatch.setenv("LLM_TIMEOUT", "12.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "3")
    assert get_llm_timeout() == 12.5
    assert get_llm_max_retries() == 3

    # 非法 / 非正 / 负数 → 初定值
    monkeypatch.setenv("LLM_TIMEOUT", "abc")
    monkeypatch.setenv("LLM_MAX_RETRIES", "-1")
    assert get_llm_timeout() == DEFAULT_LLM_TIMEOUT
    assert get_llm_max_retries() == DEFAULT_LLM_MAX_RETRIES


def test_both_providers_get_explicit_timeout_and_retries(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT", "9")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")

    monkeypatch.setenv("MODEL_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.com/v1")
    plain = create_chat_model()
    assert plain.request_timeout == 9.0
    assert plain.max_retries == 2

    monkeypatch.setenv("MODEL_PROVIDER", "azure")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "dep")
    monkeypatch.setenv("AZURE_OPENAI_VERSION", "2024-02-01")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    azure = create_chat_model()
    assert azure.request_timeout == 9.0
    assert azure.max_retries == 2


# ── 分类 + 收集盒 ─────────────────────────────────────────────────────────


def test_classify_llm_error_vocabulary():
    assert classify_llm_error(_fake_exc(429)) == "rate_limit"
    assert classify_llm_error(_fake_exc(401)) == "auth"
    assert classify_llm_error(_fake_exc(403)) == "auth"
    assert classify_llm_error(_fake_exc(408)) == "timeout"
    assert classify_llm_error(TimeoutError("slow")) == "timeout"
    assert classify_llm_error(_fake_exc(None, name="APITimeoutError")) == "timeout"
    assert classify_llm_error(_fake_exc(None, name="APIConnectionError")) == "other"
    assert classify_llm_error(RuntimeError("x")) == "other"


def test_error_box_keeps_first_kind_and_clears_after_exit():
    from boardgame_booking.domain.common import llm_errors

    assert current_llm_error() is None
    with track_llm_errors() as box:
        assert record_llm_error(_fake_exc(429)) == "rate_limit"
        assert record_llm_error(TimeoutError("slow")) == "timeout"
        assert box == ["rate_limit", "timeout"]
        assert current_llm_error() == "rate_limit"
    assert current_llm_error() is None
    # 盒子不在的时候只分类不记，不抛
    assert record_llm_error(_fake_exc(401)) == "auth"
    assert llm_errors.LLM_ERROR_KINDS == ("timeout", "rate_limit", "auth", "other")


# ── 既有 catch 点：兜底文案不变 + 记下分类 ────────────────────────────────


def test_response_generator_fallback_copy_unchanged_and_error_recorded():
    from boardgame_booking.domain.consultant.response_generator import ResponseGenerator

    class BoomLLM:
        async def ainvoke(self, prompt):
            raise _fake_exc(429)

    with track_llm_errors() as box:
        text = asyncio.run(ResponseGenerator(BoomLLM()).generate_response("怎么玩", [{"content": "x"}]))
        assert text == "抱歉，处理您的问题时出现了错误。请稍后再试。"
        assert box == ["rate_limit"]
        assert current_llm_error() == "rate_limit"


def test_recommendation_fallback_copy_unchanged_and_error_recorded():
    from boardgame_booking.domain.booking.message_builder import MessageBuilder

    class TimeoutLLM:
        def invoke(self, prompt):
            raise TimeoutError("slow")

    draft = {"game": "阿瓦隆", "host_type": "pro_host", "start_time": "2026-11-28 15:00"}
    with track_llm_errors() as box:
        text = MessageBuilder().create_host_recommendation_message(
            {"name": "周宁"}, {"name": "林可"}, draft, llm=TimeoutLLM()
        )
        assert "抱歉，周宁在" in text
        assert "要改约林可吗" in text
        assert box == ["timeout"]


# ── 整轮异常：chat 入口补诊断，兜底文案照旧 ───────────────────────────────


def test_nlu_failure_keeps_fallback_copy_and_writes_llm_error(monkeypatch, tmp_path):
    from boardgame_booking.api import chat_handler_graph as ch
    from boardgame_booking.config.speakers import SPEAKER_ASSISTANT, reply_tag
    from boardgame_booking.graph import build_app, diagnostics
    from tests.test_graph import FakeDB, deps

    class AuthError(Exception):
        status_code = 401

    class AuthFailLLM(ScriptedChatModel):
        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            raise AuthError("bad key")

    db = tmp_path / "diag.db"
    monkeypatch.setattr(diagnostics, "DB_PATH", str(db))

    async def case():
        app = build_app(deps(AuthFailLLM(script={"*": "x"}), db=FakeDB()))
        runtime = ch.ChatRuntime()
        runtime.apps["u1"] = app
        return "".join([p async for p in ch.ProcessUserInput_stream("你好", "u1", runtime)])

    text = asyncio.run(case())
    assert text == f"{reply_tag(SPEAKER_ASSISTANT)}处理时出了点问题，请再试一次。"

    conn = sqlite3.connect(db)
    rows = conn.execute(
        "select stop_reason, llm_error, elapsed_ms from turn_diagnostics"
    ).fetchall()
    conn.close()
    assert len(rows) == 1
    stop_reason, llm_error, elapsed_ms = rows[0]
    assert stop_reason == "error"
    assert llm_error == "auth"
    assert isinstance(elapsed_ms, int) and elapsed_ms >= 0


# ── 表结构 / 汇总 ─────────────────────────────────────────────────────────


def test_diagnostics_records_llm_error_and_summary_counts_it(tmp_path):
    from boardgame_booking.graph import diagnostics

    db = str(tmp_path / "d.db")
    assert diagnostics.record(fragment="a", llm_error="timeout", db_path=db)
    assert diagnostics.record(fragment="b", llm_error="rate_limit", db_path=db)
    assert diagnostics.record(fragment="c", db_path=db)

    data = diagnostics.summary(db_path=db)
    assert data["llm_error"] == {"timeout": 1, "rate_limit": 1, "-": 1}


def test_old_table_without_llm_error_gets_column_added(tmp_path):
    from boardgame_booking.graph import diagnostics

    db = str(tmp_path / "old.db")
    conn = sqlite3.connect(db)
    conn.execute(
        "create table turn_diagnostics (id integer primary key autoincrement, created_at text,"
        " user_id text, turn_no integer, fragment text, intent text, source_pref text,"
        " path text, stop_reason text, top_score real, best_score real, missing text,"
        " reply_len integer, weather text, elapsed_ms integer, llm_calls integer)"
    )
    conn.commit()
    conn.close()

    assert diagnostics.record(fragment="x", llm_error="timeout", db_path=db)
    conn = sqlite3.connect(db)
    cols = {row[1] for row in conn.execute("pragma table_info(turn_diagnostics)")}
    row = conn.execute("select llm_error from turn_diagnostics").fetchone()
    conn.close()
    assert "llm_error" in cols
    assert row == ("timeout",)
