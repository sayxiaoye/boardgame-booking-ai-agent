"""运行期路径（`config/paths.py`）的契约：与 cwd 无关、可用环境变量覆盖。

背景：模板、静态文件、数据库、checkpoint 的路径以前是相对 cwd 的字面量，
只有从仓库根启动才对。这些用例钉住"换个目录启动也对"。
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("SKIP_SYSTEM_INIT", "1")   # 用 app_client 时不要真初始化

from boardgame_booking.config import paths  # noqa: E402


def test_paths_are_absolute_and_cwd_independent(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    assert paths.PACKAGE_DIR == Path(paths.__file__).resolve().parents[1]
    assert (paths.REPO_ROOT / "pyproject.toml").is_file()
    assert paths.TEMPLATES_DIR == paths.PACKAGE_DIR / "web" / "templates"
    assert paths.TEMPLATES_DIR.is_dir()
    assert (paths.TEMPLATES_DIR / "index.html").exists()
    assert paths.STATIC_DIR.is_dir()
    assert paths.DB_FILE.is_absolute()
    assert paths.DB_FILE.parent == paths.DATA_DIR
    assert paths.CHECKPOINT_FILE.parent == paths.DATA_DIR
    # DSN 是绝对路径，不再是 `sqlite:///data/...` 这种相对 cwd 的写法
    assert paths.DEFAULT_DSN.startswith("sqlite:///")
    assert paths.DEFAULT_DSN != "sqlite:///data/boardgame_booking.db"
    assert Path(paths.DEFAULT_DSN.removeprefix("sqlite:///")).is_absolute()


def test_data_dir_env_override(tmp_path):
    assert paths._resolve_data_dir({"DATA_DIR": str(tmp_path)}) == tmp_path
    # 相对路径按仓库根解析，而不是按 cwd
    assert paths._resolve_data_dir({"DATA_DIR": "custom-data"}) == paths.REPO_ROOT / "custom-data"
    assert paths._resolve_data_dir({}) == paths.REPO_ROOT / "data"
    assert paths._resolve_data_dir({"DATA_DIR": "   "}) == paths.REPO_ROOT / "data"


def test_database_dsn_prefers_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user@host/db")
    assert paths.database_dsn() == "postgresql://user@host/db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert paths.database_dsn() == paths._BASE_DSN
    assert paths.database_dsn() == f"sqlite:///{paths.DB_FILE.as_posix()}"


def test_ensure_data_dir_creates_and_is_idempotent(monkeypatch, tmp_path):
    target = tmp_path / "brand-new-data"
    monkeypatch.setattr(paths, "DATA_DIR", target)
    assert not target.exists()

    assert paths.ensure_data_dir() == target
    assert target.is_dir()
    paths.ensure_data_dir()   # 幂等：已有目录不报错


def test_app_serves_pages_when_cwd_is_elsewhere(app_client, monkeypatch, tmp_path):
    """从别的目录起服务，首页照样渲染 —— 模板目录不再依赖 cwd。"""
    monkeypatch.chdir(tmp_path)
    response = app_client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")


def test_tests_use_session_tempdir_not_repo_data():
    """conftest 在任何 app import 之前就把 DATA_DIR / DATABASE_URL 指到会话临时目录。"""
    assert paths.DATA_DIR == Path(os.environ["DATA_DIR"])
    assert paths.DATA_DIR != paths.REPO_ROOT / "data"
    assert paths.DEFAULT_DSN == f"sqlite:///{paths.DB_FILE.as_posix()}"
    assert Path(paths.DEFAULT_DSN.removeprefix("sqlite:///")).parent == paths.DATA_DIR
