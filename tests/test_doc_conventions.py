"""文档/技能约定的守卫：`.cursor` skill 自包含；代码与现行文档不用「方案 A/B」这类选项代号。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cursor_skills_do_not_reference_docs():
    """`.cursor` 的 skill 应自包含，不从 `docs/` 引用（不能在 md 里写「详见 docs/xxx.md」）。"""
    offenders = []
    for path in (ROOT / ".cursor").rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        if "docs/" in text:
            offenders.append(str(path.relative_to(ROOT / ".cursor")))
    assert offenders == [], f".cursor skill 引用了 docs/：{offenders}"


def test_code_and_current_docs_do_not_use_option_letters():
    """现行代码/文档不保留「方案 A / 方案 B」这类与代码无关的选项代号（done.md 是历史记录，不扫）。"""
    targets = [
        *(ROOT / "src").rglob("*.py"),
        *(ROOT / "tests").glob("test_preference_*.py"),
        ROOT / "README.md",
        ROOT / "docs" / "preference-memory.md",
        ROOT / "docs" / "observability.md",
        ROOT / "docs" / "todo.md",
        *(ROOT / ".cursor").rglob("*.md"),
    ]
    pattern = re.compile(r"方案\s*[AB]")
    offenders = []
    for path in targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if pattern.search(text):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f"出现「方案 A/B」字样：{offenders}"


REPO_PATH_PREFIXES = ("src/", "tests/", "tools/", "mcp_servers/", ".cursor/")
REPO_ROOT_FILES = ("README.md", "pyproject.toml", ".env.example")
INLINE_CODE = re.compile(r"`([^`\n]+)`")


def test_cursor_skill_repo_paths_exist():
    """`.cursor/**/*.md` 中内联代码引用的仓库路径必须真实存在（支持简单通配符，跳过占位示例与说明性符号）。"""
    missing = []
    for path in sorted((ROOT / ".cursor").rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        for match in INLINE_CODE.finditer(text):
            token = match.group(1).strip().rstrip("。，,.;")
            if not token or any(ch in token for ch in ("<", ">", "|", "...", " ")):
                continue
            if token not in REPO_ROOT_FILES and not token.startswith(REPO_PATH_PREFIXES):
                continue
            if "*" in token:
                exists = any(ROOT.glob(token))
            else:
                exists = (ROOT / token).exists()
            if not exists:
                missing.append((str(path.relative_to(ROOT)), token))
    assert missing == [], f".cursor skill 引用了不存在的仓库路径：{missing}"
