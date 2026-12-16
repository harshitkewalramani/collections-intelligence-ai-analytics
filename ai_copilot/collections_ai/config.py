"""Paths and environment configuration."""
from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
AI_DIR = PACKAGE_DIR.parent
REPO_DIR = AI_DIR.parent


def _raw_setting(key: str) -> str:
    """Value from the environment, else from .env (only this key is read), else empty."""
    value = os.getenv(key)
    env_file = REPO_DIR / ".env"
    if not value and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, raw = line.strip().partition("=")
            if sep and name.strip() == key:
                value = raw.strip().strip('"').strip("'")
    return value or ""


def _setting(key: str, default: Path) -> Path:
    """Path setting from the environment, else from .env, else default. Relative paths start at the repo."""
    value = _raw_setting(key)
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_DIR / path


DATA_DIR = REPO_DIR / "data"
# COLLECTIONS_DEMO=1 switches the defaults to the generated synthetic package (see make_demo_data.py).
DEMO = (_raw_setting("COLLECTIONS_DEMO") or "1").lower() in ("1", "true", "yes")
DEMO_DIR = DATA_DIR / "demo"
DEMO_RELEASE_DIR = DEMO_DIR / "release"
DEMO_DB_PATH = DEMO_DIR / "collections_ai_demo.duckdb"
RELEASE_DIR = _setting("COLLECTIONS_RELEASE_DIR", DEMO_RELEASE_DIR if DEMO else DATA_DIR / "release")
DB_PATH = _setting("COLLECTIONS_DB", DEMO_DB_PATH if DEMO else DATA_DIR / "collections_ai.duckdb")
DEFAULT_ARCHIVE = DATA_DIR / "release.zip"
METRICS_PATH = AI_DIR / "config" / "metrics.yaml"
CACHE_DIR = REPO_DIR / ".cache"
DOCS_DIR = REPO_DIR / "docs"


def load_env_file(path: Path = REPO_DIR / ".env") -> None:
    """Load KEY=VALUE lines from .env without overriding real environment variables."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
