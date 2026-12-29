"""分层守卫：平级的领域不该互相 import。

真实来源：`domain/factual` 为了判"这句话是不是在查进度"，`import domain.booking.message_builder`
—— 咨询域依赖预约域，于是改预约域之前得先读咨询域有没有在用。

正确的形状是：**共用的小判断放 `domain/common/`**，领域能力留在各自域里。
只看**模块顶层** import：函数里的 lazy import（比如真要生成进度文案）不算越界，
那是"用到时才取"，不会形成静态耦合。
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from boardgame_booking.config.paths import PACKAGE_DIR


def _top_level_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:          # 只看顶层，不进函数体
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return [n.removeprefix("boardgame_booking.") for n in names]


def _modules(package: str) -> list[Path]:
    base = PACKAGE_DIR / "domain" / package
    return sorted(p for p in base.glob("*.py") if p.name != "__init__.py")


def test_factual_does_not_depend_on_booking():
    for path in _modules("factual"):
        offenders = [m for m in _top_level_imports(path) if m.startswith("domain.booking")]
        assert not offenders, f"{path.name} 顶层 import 了 {offenders}"


def test_booking_does_not_depend_on_factual():
    for path in _modules("booking"):
        offenders = [m for m in _top_level_imports(path) if m.startswith("domain.factual")]
        assert not offenders, f"{path.name} 顶层 import 了 {offenders}"


def test_status_question_is_shared_not_owned():
    """那句话的判断住在 common，两个域都从那里取。"""
    from boardgame_booking.domain.common.text_rules import is_status_question

    assert is_status_question("我的预约到哪了") is True
    assert is_status_question("我要预约血染钟楼") is False
    assert is_status_question("我想预约，顺便看下状态") is False   # "状态"出现过，仍按发起算


def test_config_holds_configuration_not_understanding():
    """`config` 只放"定一次就不动"的东西；"用户这么说算什么"住在 `domain/common/`。

    以前 `normalize_host_type` / `parse_player_count` / `is_known` 都在 `config/constants.py`，
    而 config 被所有层 import（web、db、tests 都在读）—— 改一次词表，diff 落在
    所有人都在看的那个文件里。现在按职责分：

        config/host_types.py       枚举、中文、两者的转换（一个家族一个文件）
        config/speakers.py         发言人名字与 [REPLY][谁] 前缀
        domain/common/text_rules.py 这是不是某类问题
        domain/common/values.py    一句话里的值是什么 + 值有没有效
        domain/common/wording.py   成句的文案
    """
    import boardgame_booking.config.host_types as host_types

    for moved in ("normalize_host_type", "parse_player_count", "is_known", "reply_tag"):
        assert not hasattr(host_types, moved), f"{moved} 不该在 config/host_types.py"

    from boardgame_booking.domain.common.values import is_known, normalize_host_type, parse_player_count

    assert normalize_host_type("专业主持人") == "pro_host"
    assert parse_player_count("6") == 6
    assert parse_player_count("五个人") is None   # 中文交给 NLU，这层不猜
    assert is_known("陈屿") is True


def test_config_has_no_catch_all_module():
    """`config/constants.py` 不许再出现 —— 那是个吸杂物的名字。

    它曾经同时装着：`normalize_host_type`、`parse_player_count`、`is_known`、
    `reply_tag`、`host_type_label` —— 每一次都是"不知道放哪，就放 constants 吧"。
    现在按家族分文件：host_types / speakers / time_config / fingerprint / model_provider。
    """
    assert not (PACKAGE_DIR / "config" / "constants.py").exists(), (
        "config/ 按家族分文件；别再建 constants.py 这类通用名"
    )


def test_config_families_are_self_contained():
    """一个家族一个文件：主持类型（枚举+中文+转换）、发言协议（名字+前缀）。"""
    from boardgame_booking.config.host_types import HostType, host_type_label, join_host_type_labels
    from boardgame_booking.config.speakers import REPLY_BOOKING, SPEAKER_BOOKING, reply_tag, thought_tag

    assert host_type_label("pro_host") == "专业主持人"
    assert join_host_type_labels(["pro_host", "kids_host"]) == "专业主持人、少儿向主持"
    assert list(HostType) and HostType.PRO_HOST.value == "pro_host"

    assert reply_tag("预约助手") == "[REPLY][预约助手]"
    assert thought_tag("咨询助手") == "[THOUGHT][咨询助手]"
    assert REPLY_BOOKING == "[REPLY][预约助手]"
    assert SPEAKER_BOOKING == "预约助手"


def test_graph_doc_matches_code():
    """`docs/graph*.mmd` 必须和代码一致（主图 + 提交子图 + consult ReAct 子图三张）。

    手画的图漂过一次（README 漏了 `draft_guard`）。现在图从**编译后的图**导出，
    改了节点/边却忘了重新生成，这条会红。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "graph_mermaid", ROOT / "tools" / "graph_mermaid.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    for path, factory in mod.targets():
        assert path.exists(), f"{path.name} 不存在：跑 python tools/graph_mermaid.py"
        assert path.read_text(encoding="utf-8").strip() == mod.render(factory).strip(), (
            f"{path.name} 落后于代码：跑 python tools/graph_mermaid.py"
        )


def test_consult_reason_act_subgraph_layers_are_one_way():
    """consult ReAct 子图按「变更理由」拆三块，依赖只能从 Loop 层往下走。

        state.py    私有状态与边界返回契约
        prompts.py  Policy 面（提示词文本）
        graph.py    Loop 面（节点 / 路由 / 编译 / runner）

    公共只读工具与执行/澄清中间件位于 `graph/tools/`；本包不反向 import 主图 `graph.state`
    —— 子图状态私有，和主图之间只靠 `run_reason_act_consult` 的入参/返回值转换。
    """
    base = PACKAGE_DIR / "graph" / "subgraphs" / "consult_reason_act"
    stems = {"state", "prompts", "graph"}
    modules = {p.stem: p for p in base.glob("*.py") if p.name != "__init__.py"}
    assert set(modules) == stems, f"consult_reason_act 按三块拆：{sorted(modules)}"

    pkg = "graph.subgraphs.consult_reason_act"
    for stem, path in modules.items():
        imports = _top_level_imports(path)
        assert "graph.state" not in imports, f"{stem}.py 顶层 import 了主图 State（子图状态要私有）"
        if stem == "graph":
            continue
        siblings = [
            m for m in imports
            if m.startswith(pkg) or (m.split(".")[0] in stems and m.split(".")[-1] in stems)
        ]
        assert not siblings, f"{stem}.py 是叶子层，不该 import 同包：{siblings}"


def test_public_tools_layer_does_not_import_subgraphs_or_nodes():
    """公共工具层可被多个子图复用，不能反向依赖某个子图或主图节点。"""
    base = PACKAGE_DIR / "graph" / "tools"
    modules = sorted(p for p in base.glob("*.py") if p.name != "__init__.py")
    assert {p.stem for p in modules} == {"readonly", "clarify", "middleware", "payload"}
    for path in modules:
        imports = _top_level_imports(path)
        offenders = [
            m for m in imports
            if m.startswith(("graph.subgraphs", "graph.nodes", "graph.graph"))
        ]
        assert not offenders, f"{path.name} 反向依赖了具体子图/节点：{offenders}"


def test_agents_never_import_the_orchestration_layer():
    """领域层不许 import `graph` —— 编排在上面，只会往下调。

    曾经 `domain/factual/moment.py` 为了 `has_clock_hint` 反向 import 了
    `graph/parse/time.py`：一个纯正则判断被编排层独占，领域层只能往上依赖。
    现在那个判断住在 `domain/common/text_rules.py`，两边都从那里取。
    """
    offenders = []
    for path in (PACKAGE_DIR / "domain").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(("from boardgame_booking.graph", "import boardgame_booking.graph")):
                offenders.append(f"{path.relative_to(ROOT)}: {stripped}")
    assert not offenders, f"领域层反向依赖了编排层：{offenders}"


def test_eval_fixtures_use_relative_times():
    """`tests/fixtures/conversations.json` 里不许写死日期。

    2026-12-04 15:02 那天，两条用例突然从"通过"变成"失败" —— 因为夹具里的
    `"start_time": "2026-12-04 13:00"` 变成了过去，草稿守卫直接把整单清掉了。
    看着像回归，其实是夹具老了。现在用 `"+120m"`，由 `build_given` 换算成相对当前时刻。
    """
    import re

    raw = (ROOT / "tests" / "fixtures" / "conversations.json").read_text(encoding="utf-8")
    found = sorted(set(re.findall(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}", raw)))
    assert not found, f"语料里写死了绝对时间（会过期）：{found}"


def test_services_never_import_agents():
    """`services/` 在领域层**下面**，不许 import `domain/`。

    这是 #32 否掉"把 `UserBehaviorFacade` 收进 services"的原因 ——
    那会把当前的 `api → domain`（跳层，方向朝下）换成 `services → domain`（反向）。
    """
    offenders = []
    for path in (PACKAGE_DIR / "services").rglob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith(("from boardgame_booking.domain", "import boardgame_booking.domain")):
                offenders.append(f"{path.relative_to(ROOT)}: {stripped}")
    assert not offenders, f"服务层反向依赖了领域层：{offenders}"

def _string_literals(path: Path):
    """源码里的字符串字面量（跳过 docstring）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    doc_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                doc_ids.add(id(body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
            yield node.value


def test_cwd_relative_runtime_paths_come_from_config_paths():
    """`"data/…"` / `"web/…"` / `"sqlite:///data/…"` 这类相对 cwd 的字面量只许在 `config/paths.py`。

    它们以前散在 8 个模块里 → 只有从仓库根启动才对；换目录启动首页模板找不到、库指到别处，
    而且不报错。现在统一从 `config.paths` 取（绝对路径，`DATA_DIR` / `DATABASE_URL` 可覆盖）。
    """
    import re

    pattern = re.compile(r"^(?:\./)?(?:data|web)/|^sqlite:///data/")
    allowed = {PACKAGE_DIR / "config" / "paths.py"}
    production = [PACKAGE_DIR / "main.py"]
    for part in ("adapters", "api", "bootstrap", "config", "db", "domain", "graph",
                 "services", "web"):
        production.extend((PACKAGE_DIR / part).rglob("*.py"))
    production.extend((ROOT / "mcp_servers").rglob("*.py"))   # 独立进程，仍在包外

    offenders = []
    for path in production:
        if path in allowed or "__pycache__" in path.parts:
            continue
        for literal in _string_literals(path):
            if pattern.search(literal):
                offenders.append(f"{path.relative_to(ROOT)}: {literal!r}")

    assert not offenders, f"运行期路径请从 config.paths 取，不要写 cwd 相对字面量：{offenders}"

