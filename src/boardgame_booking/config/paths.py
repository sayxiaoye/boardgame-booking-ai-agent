"""运行期路径的唯一来源：与 cwd 无关。

安装后的布局（src 布局）：`src/boardgame_booking/`；本文件在 `config/paths.py`。

问题：模板、静态文件、数据库、checkpoint、embedding 缓存的路径以前是相对 cwd
的字面量（`"web/templates"`、`"data/boardgame_booking.db"` …）。只有从仓库根启动才对；
换个目录起服务 → 首页找不到模板、库指到别处，而且不报错（指纹里知识库会显示 -1 篇）。

规则：
- 仓库内资源（`web/…`）从 `__file__` 推出来，与 cwd 无关；
- 数据目录默认 `<repo>/data`，可用环境变量 `DATA_DIR` 覆盖（部署挂卷用）；
  相对路径的 `DATA_DIR` 按仓库根解析；
- 数据库 DSN 默认 `sqlite:///<DATA_DIR>/boardgame_booking.db`，可用 `DATABASE_URL` 覆盖
  （与 `config/database.py` 一直写在文档里的行为一致，现在真的生效）；
- `ensure_data_dir()` 在启动时建数据目录 —— SQLite 不会自己建目录，新机器 clone 下来没有 `data/`。

环境变量在 import 时读一次（和其它 config 一样，改了要重启进程）。
"""

from __future__ import annotations

import os
from pathlib import Path

# 包目录：src/boardgame_booking（web/ 在这里，随包走）
PACKAGE_DIR = Path(__file__).resolve().parents[1]


def _find_repo_root(start: Path) -> Path | None:
    """往上找带 `pyproject.toml` 的目录。装在 site-packages 里（非 editable）时找不到。"""
    for parent in (start, *start.parents):
        if (parent / "pyproject.toml").is_file():
            return parent
    return None


# 仓库根：editable/源码运行 = 仓库；装成 wheel 后退回 cwd（容器里就是 WORKDIR）
REPO_ROOT = _find_repo_root(PACKAGE_DIR) or Path.cwd()

# ---- 静态资源（随包走，用 `__file__` 推导，与 cwd 无关） ----
WEB_DIR = PACKAGE_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


def _resolve_data_dir(env: dict | None = None) -> Path:
    """数据目录：`DATA_DIR` 优先；相对路径按仓库根解析；默认 `<repo>/data`。"""
    source = os.environ if env is None else env
    raw = (source.get("DATA_DIR") or "").strip()
    if not raw:
        return REPO_ROOT / "data"
    path = Path(raw).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


DATA_DIR = _resolve_data_dir()

# ---- 数据文件（运行时生成，不入库） ----
DB_FILE = DATA_DIR / "boardgame_booking.db"
CHECKPOINT_FILE = DATA_DIR / "checkpoints.db"
HOST_EMBEDDINGS_FILE = DATA_DIR / "host_embeddings.pkl"

# 默认 SQLite DSN：绝对路径（SQLAlchemy 的 sqlite URL 用 as_posix()）。
_BASE_DSN = f"sqlite:///{DB_FILE.as_posix()}"


def database_dsn() -> str:
    """当前该用的 DSN：`DATABASE_URL` 优先，否则默认绝对路径。

    每次调用时看一次环境变量 —— 测试/工具 `setenv` 换库时不必重新 import。
    """
    return (os.getenv("DATABASE_URL") or "").strip() or _BASE_DSN


DEFAULT_DSN = database_dsn()


def ensure_data_dir() -> Path:
    """建数据目录（幂等）。SQLite 不会自己建目录。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR
