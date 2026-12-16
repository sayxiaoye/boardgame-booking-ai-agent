"""tools/ 评估辅助的纯函数单测：JSON 报告（`--report`）与语料覆盖统计。

报告只写 `eval_conversations` 模块里的 `build_report` / `write_report` 纯函数，
不调模型、不连库；覆盖统计只读 `tests/fixtures/conversations.json`。
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


eval_conv = _load("_eval_conversations", "tools/eval_conversations.py")
eval_cov = _load("_eval_coverage", "tools/eval_coverage.py")


def test_report_summary_matches_terminal_counts():
    rows = [
        ({"name": "a"}, "pass", 2, []),
        ({"name": "b"}, "flaky", 1, [(["坏"], ["r1"])]),
        ({"name": "c"}, "FAIL", 0, [(["坏了"], ["r2"])]),
        ({"name": "d", "known_fail": True}, "known", 0, [(["已知"], ["r3"])]),
        ({"name": "e", "known_fail": True}, "known-ok", 2, []),
    ]
    report = eval_conv.build_report(rows, runs=2, at=datetime(2026, 12, 16, 21, 35, 0),
                                    git={"commit": "abc123", "dirty": False}, env={"MODEL_PROVIDER": "deepseek"})
    assert report["summary"] == {"total": 5, "pass": 1, "flaky": 1, "fail": 1, "known": 2}
    by_name = {c["name"]: c for c in report["cases"]}
    assert by_name["a"]["status"] == "pass"
    assert by_name["b"]["status"] == "flaky" and by_name["b"]["bad"] == ["坏"]
    assert by_name["c"]["status"] == "fail"
    assert by_name["d"]["status"] == "known" and by_name["d"]["known_fail"] is True
    assert by_name["e"]["status"] == "known"
    assert report["runs"] == 2
    assert report["keyword"] is None
    assert report["git"] == {"commit": "abc123", "dirty": False}
    assert report["env"] == {"MODEL_PROVIDER": "deepseek"}


def test_report_env_fingerprint_never_includes_keys(monkeypatch):
    # 其它用例/会话可能把 .env 的变量留在环境里：先清掉本模块认识的 5 个键
    for key in eval_conv._MODEL_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MODEL_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_API_KEY", "sk-should-not-leak")
    env = eval_conv._env_fingerprint()
    assert env == {"MODEL_PROVIDER": "deepseek"}
    assert "sk-should-not-leak" not in json.dumps(env)


def test_write_report_timestamped_and_no_overwrite(tmp_path):
    report = {"timestamp": "2026-12-16T21:35:00", "summary": {}, "cases": []}
    first = eval_conv.write_report(report, tmp_path)
    second = eval_conv.write_report(report, tmp_path)
    assert first.name == "20261216_213500.json"
    assert second.name == "20261216_213500-2.json"
    assert json.loads(first.read_text(encoding="utf-8")) == report


def test_coverage_flags_zero_expect_keys_and_zero_scenarios():
    cases = [
        {
            "name": "有 draft 的一轮",
            "given": {"draft": {"game": "卡卡颂"}, "_age_minutes": 10},
            "said": ["确认"],
            "expect": {"draft_empty": True},
        },
        {
            "name": "没 given",
            "said": ["有血染吗"],
            "expect": {"replies_any": [["血染"]]},
        },
    ]
    cov = eval_cov.collect_coverage(cases)
    assert cov["total"] == 2
    assert cov["given_present"] == 1 and cov["given_absent"] == 1
    assert cov["given_keys"] == {"_age_minutes": 1, "draft": 1}
    assert cov["draft_keys"] == {"game": 1}
    assert cov["expect_keys"]["draft_empty"] == 1
    assert cov["expect_keys"]["replies_any"] == 1
    assert set(cov["zero_expect_keys"]) == set(eval_cov.EXPECT_KEYS) - {"draft_empty", "replies_any"}
    assert cov["scenarios"]["确认落单"] == 1
    assert cov["scenarios"]["存在性提问"] == 1
    assert "天气" in cov["zero_scenarios"]
    assert "确认落单" not in cov["zero_scenarios"]
    text = eval_cov.render(cov)
    assert "零覆盖清单" in text
    assert "天气" in text


def test_coverage_renders_real_corpus():
    cases = json.loads(eval_cov.CORPUS.read_text(encoding="utf-8"))["cases"]
    cov = eval_cov.collect_coverage(cases)
    assert cov["total"] == len(cases) > 0
    assert cov["unknown_expect_keys"] == []
    text = eval_cov.render(cov)
    assert f"（{len(cases)} 条）" in text
