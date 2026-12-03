"""分层守卫：平级的领域不该互相 import。

真实来源：`agents/factual` 为了判"这句话是不是在查进度"，`import agents.appointment.message_builder`
—— 咨询域依赖预约域，于是改预约域之前得先读咨询域有没有在用。

正确的形状是：**共用的小判断放 `agents/common/`**，领域能力留在各自域里。
只看**模块顶层** import：函数里的 lazy import（比如真要生成进度文案）不算越界，
那是"用到时才取"，不会形成静态耦合。
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _top_level_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:          # 只看顶层，不进函数体
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def _modules(package: str) -> list[Path]:
    base = ROOT / "agents" / package
    return sorted(p for p in base.glob("*.py") if p.name != "__init__.py")


def test_factual_does_not_depend_on_appointment():
    for path in _modules("factual"):
        offenders = [m for m in _top_level_imports(path) if m.startswith("agents.appointment")]
        assert not offenders, f"{path.name} 顶层 import 了 {offenders}"


def test_appointment_does_not_depend_on_factual():
    for path in _modules("appointment"):
        offenders = [m for m in _top_level_imports(path) if m.startswith("agents.factual")]
        assert not offenders, f"{path.name} 顶层 import 了 {offenders}"


def test_status_question_is_shared_not_owned():
    """那句话的判断住在 common，两个域都从那里取。"""
    from agents.common.text_rules import is_status_question

    assert is_status_question("我的预约到哪了") is True
    assert is_status_question("我要预约血染钟楼") is False
    assert is_status_question("我想预约，顺便看下状态") is False   # "状态"出现过，仍按发起算


def test_config_holds_configuration_not_understanding():
    """`config` 只放"定一次就不动"的东西；"用户这么说算什么"住在 `agents/common/`。

    以前 `normalize_host_type` / `parse_player_count` 都在 `config/constants.py`，
    而 config 被所有层 import（web、db、tests 都在读）—— 改一次词表，diff 落在
    所有人都在看的那个文件里。现在按职责分：

        config/constants.py            枚举、标签、发言人、`is_known`（数据契约）
        agents/common/text_rules.py    这是不是某类问题
        agents/common/values.py        一句话里的值是什么
    """
    import config.constants as config

    assert not hasattr(config, "normalize_host_type"), "主持类型归一该在 agents/common/values.py"
    assert not hasattr(config, "parse_player_count"), "人数解析该在 agents/common/values.py"
    assert not hasattr(config, "is_known"), "is_known 是判断，该在 agents/common/values.py"

    from agents.common.values import is_known, normalize_host_type, parse_player_count

    assert normalize_host_type("专业主持人") == "pro_host"
    assert parse_player_count("6") == 6
    assert parse_player_count("五个人") is None   # 中文交给 NLU，这层不猜


def test_constants_is_pure_data():
    """`config/constants.py` 里**一个 def 都不许有**。

    文件名就叫 constants。它曾经同时装着 `host_type_label` / `reply_tag` / `is_known`，
    于是每次都要解释"为什么这几个 def 能留" —— 白名单永远维护不完。
    现在是一条不需要解释的规则：要行为就去 host_labels.py / speakers.py。

    （`REPLY_BOOKING = reply_tag(...)` 是赋值调用，不是 def，允许。）
    """
    import ast

    source = (ROOT / "config" / "constants.py").read_text(encoding="utf-8")
    defined = [
        node.name
        for node in ast.parse(source).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    assert not defined, (
        f"config/constants.py 出现了 {defined}："
        "值到中文去 config/host_labels.py，发言前缀去 config/speakers.py，"
        "判断去 agents/common/values.py，成句文案去 agents/common/wording.py"
    )


def test_config_accessors_live_in_their_own_files():
    """访问器各有各的家，别又塞回 constants。"""
    from config.host_labels import host_type_label, join_host_type_labels
    from config.speakers import reply_tag, thought_tag

    assert host_type_label("pro_host") == "专业主持人"
    assert join_host_type_labels(["pro_host", "kids_host"]) == "专业主持人、少儿向主持"
    assert reply_tag("预约助手") == "[REPLY][预约助手]"
    assert thought_tag("咨询助手") == "[THOUGHT][咨询助手]"
